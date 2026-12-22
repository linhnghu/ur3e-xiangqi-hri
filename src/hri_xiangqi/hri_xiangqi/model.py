"""Procedural geometry shared by Gazebo and RViz. Dimensions in metres."""

import math
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

import xacro
from PIL import ImageFont

from .layout import (
    CENTRE,
    GLYPHS,
    HEIGHT,
    JOINTS,
    PARK,
    RADIUS,
    SITES,
    STEP,
    SURFACE,
    TILES,
    TOOL,
    joints,
)

INK, RED = '1d3240', 'b22323'
WOOD, GOLD = 'e8ba78', 'd69a52'
STEEL, SLATE, RUBBER, JADE = 'bacad3', '314554', '242b36', '20c7bf'
FONT = '/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc'
FALLBACK_FONTS = (
    (FONT, 2),
    (FONT, 0),
    ('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc', 2),
    ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 0),
)


@lru_cache(maxsize=4)
def _load_cjk_font(size=76):
    for path, index in FALLBACK_FONTS:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size, index=index)
            except OSError:
                continue
    if shutil.which('fc-match'):
        try:
            matched = subprocess.check_output(
                ['fc-match', '-f', '%{file}', 'Noto Serif CJK SC:style=Bold'],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).strip()
            if matched and Path(matched).is_file():
                return ImageFont.truetype(matched, size)
        except (OSError, subprocess.SubprocessError):
            pass
    return ImageFont.load_default()


def rgb(value):
    return tuple(c / 255 for c in bytes.fromhex(value))


def ring(radius, half_width, z, n=80):
    def point(i, r):
        theta = 2 * math.pi * i / n
        return (r * math.cos(theta), r * math.sin(theta), z)

    for i in range(n):
        a, b, c, d = (
            point(i, radius - half_width),
            point(i, radius + half_width),
            point(i + 1, radius + half_width),
            point(i + 1, radius - half_width),
        )
        yield a, b, c
        yield a, c, d


def inscription(glyph):
    # Tessellate runs of font coverage into raised enamel, so even renderers
    # without a CJK text engine show the same characters as the playing window.
    z = HEIGHT / 2 + 0.00012
    yield from ring(0.0091, 0.00033, z)
    yield from ring(0.00825, 0.00010, z)
    font = _load_cjk_font(76)
    mask = font.getmask(glyph, 'L')
    w, h = mask.size
    unit = 0.0128 / max(w, h)
    for j in range(h):
        start = None
        for i in range(w + 1):
            if i < w and mask[j * w + i] > 95:
                if start is None:
                    start = i
            elif start is not None:
                x, y = (start - w / 2) * unit, (h / 2 - j) * unit
                u, v = (i - w / 2) * unit, y - unit
                yield (x, v, z), (u, v, z), (u, y, z)
                yield (x, v, z), (u, y, z), (x, y, z)
                start = None


def make_meshes(folder):
    for p in set(TILES.values()):
        faces = list(inscription(GLYPHS[p]))
        with (folder / (p + '.stl')).open('wb') as stream:
            stream.write(struct.pack('<80sI', b'Xiangqi', len(faces)))
            for a, b, c in faces:
                stream.write(struct.pack('<12fH', 0, 0, 1, *a, *b, *c, 0))


def arm_description(folder, config):
    from ament_index_python.packages import get_package_share_directory

    positions = folder / 'initial.yaml'
    positions.write_text(''.join(f'{j}: {q}\n' for j, q in zip(JOINTS, joints(*PARK))))
    path = Path(get_package_share_directory('ur_description')) / 'urdf/ur.urdf.xacro'
    robot = ET.fromstring(
        xacro.process_file(
            str(path),
            mappings={
                'name': 'ur',
                'ur_type': 'ur3e',
                'sim_ignition': 'true',
                'initial_positions_file': str(positions),
                'simulation_controllers': str(config / 'controllers.yaml'),
            },
        ).toxml()
    )
    for tag in ('link[@name="ground_plane"]', 'joint[@name="ground_plane_joint"]'):
        node = robot.find(tag)
        if node is not None:
            robot.remove(node)
    link = ET.SubElement(robot, 'link', name='vacuum_tool')
    link.append(
        ET.fromstring(
            '<inertial><origin xyz="0 0 .042"/><mass value=".23"/>'
            '<inertia ixx=".00026" iyy=".00026" izz=".00009" ixy="0" ixz="0" iyz="0"/></inertial>'
        )
    )
    robot.append(
        ET.fromstring(
            '<joint name="vacuum_mount" type="fixed">'
            '<parent link="tool0"/><child link="vacuum_tool"/></joint>'
        )
    )

    # RViz shares a material across primitive visuals belonging to one link.
    # Keep each finish on its own rigid subassembly.
    shells = {STEEL: link}

    def part(rad, z1, z2, color, x=0, y=0, collision=False):
        if color not in shells and not collision:
            name = 'vacuum_' + color
            shells[color] = ET.SubElement(robot, 'link', name=name)
            robot.append(
                ET.fromstring(
                    f'<joint name="mount_{color}" type="fixed">'
                    f'<parent link="vacuum_tool"/><child link="{name}"/></joint>'
                )
            )
        owner = link if collision else shells[color]
        tag = 'collision' if collision else 'visual'
        item = ET.SubElement(owner, tag, name=f'{tag}_{color}_{len(owner)}')
        ET.SubElement(item, 'origin', xyz=f'{x} {y} {(z1 + z2) / 2}')
        ET.SubElement(ET.SubElement(item, 'geometry'), 'cylinder', radius=str(rad), length=str(z2 - z1))
        if not collision:
            material = ET.SubElement(item, 'material', name=f'finish_{color}_{len(owner)}')
            ET.SubElement(material, 'color', rgba=' '.join(map(str, rgb(color))) + ' 1')

    # Anodized flange, pump shell, status light, hose port and corrugated seal.
    for radius, z1, z2, color in (
        (31, 0, 6, STEEL),
        (30, 6, 9, SLATE),
        (28, 9, 12, STEEL),
        (25, 12, 15, INK),
        (24, 15, 37, SLATE),
        (24.4, 37, 41, JADE),
        (24, 41, 44, INK),
        (23, 44, 48, STEEL),
        (21, 48, 51, SLATE),
        (18, 51, 54, SLATE),
        (14, 54, 57, INK),
        (10, 57, 63, GOLD),
        (7, 63, 90, STEEL),
        (9, 88, 94, GOLD),
        (6, 94, 104, SLATE),
        (5, 104, 120, RUBBER),
        (8.5, 119, 122, JADE),
    ):
        part(radius / 1000, z1 / 1000, z2 / 1000, color)
    for i in range(8):
        x, y = 0.026 * math.cos(i * math.pi / 4), 0.026 * math.sin(i * math.pi / 4)
        part(0.0017, 0.012, 0.0135, INK, x, y)
    for i in range(4):
        part(0.0074, 0.102 + 0.004 * i, 0.104 + 0.004 * i, RUBBER)
    for i in range(5):
        part(0.0244, 0.017 + 0.003 * i, 0.018 + 0.003 * i, INK)
    part(0.005, 0.024, 0.047, STEEL, 0.024)
    part(0.0055, 0.042, 0.050, JADE, 0.024)
    part(0.025, 0.002, 0.054, SLATE, collision=True)
    part(0.008, 0.054, TOOL - 0.0018, RUBBER, collision=True)
    plugin = ET.SubElement(
        ET.SubElement(robot, 'gazebo'),
        'plugin',
        filename='libxiangqi_suction.so',
        name='xiangqi::Suction',
    )
    ET.SubElement(plugin, 'tool_length').text = str(TOOL)
    ET.SubElement(plugin, 'piece_height').text = str(HEIGHT)
    return ET.tostring(robot, encoding='unicode')


def furniture():
    # x,y,z, width,depth,height, yaw, colour. The playing surface and racks
    # share one flush collision plane; engravings have no collision geometry.
    yield (0.16, 0, -0.026, 0.71, 0.56, 0.051, 0, '263e47')
    yield (CENTRE, 0, 0.003, 0.256, 0.282, 0.009, 0, '784b35')
    yield (CENTRE, 0, 0.008, 0.25, 0.276, 0.002, 0, WOOD)
    for side in (-1, 1):
        yield (CENTRE, side * 0.173, 0.004, 0.236, 0.056, 0.010, 0, '986746')
        for i in range(8):
            for j in range(2):
                yield (
                    CENTRE + (i - 3.5) * STEP,
                    side * (0.160 + 0.026 * j),
                    0.009,
                    0.023,
                    0.023,
                    0.0002,
                    0,
                    'c5975e',
                )

    def stroke(a, b, thick=0.001):
        x, y = SITES[a]
        u, v = SITES[b]
        return (
            (x + u) / 2,
            (y + v) / 2,
            SURFACE + 0.00008,
            math.hypot(x - u, y - v) + thick,
            thick,
            0.00012,
            math.atan2(v - y, u - x),
            '603c2e',
        )

    for row in range(1, 11):
        yield stroke(f'A{row}', f'I{row}')
    for f in 'BCDEFGH':
        yield stroke(f + '1', f + '5')
        yield stroke(f + '6', f + '10')
    for f in 'AI':
        yield stroke(f + '1', f + '10')
    for a, b in (('D1', 'F3'), ('F1', 'D3'), ('D8', 'F10'), ('F8', 'D10')):
        yield stroke(a, b)


def make_world(folder):
    make_meshes(folder)
    sdf = ET.Element('sdf', version='1.8')
    world = ET.SubElement(sdf, 'world', name='xiangqi')
    for key, name in [
        ('physics', 'Physics'),
        ('user-commands', 'UserCommands'),
        ('scene-broadcaster', 'SceneBroadcaster'),
        ('sensors', 'Sensors'),
    ]:
        plugin = ET.SubElement(
            world,
            'plugin',
            filename=f'ignition-gazebo-{key}-system',
            name=f'ignition::gazebo::systems::{name}',
        )
        if key == 'sensors':
            ET.SubElement(plugin, 'render_engine').text = 'ogre2'
    world.append(
        ET.fromstring("""<light type="directional" name="sun"><pose>0 0 3 0 0 0</pose>
      <diffuse>.95 .92 .85 1</diffuse><direction>.1 .2 -1</direction></light>""")
    )
    table = ET.SubElement(world, 'model', name='table')
    ET.SubElement(table, 'static').text = 'true'
    link = ET.SubElement(table, 'link', name='surface')
    link.append(
        ET.fromstring(
            '<collision name="slab"><pose>.33 0 -.011 0 0 0</pose>'
            '<geometry><box><size>.29 .45 .040</size></box></geometry></collision>'
        )
    )

    def visual(node, geom, color, pose='0 0 0 0 0 0'):
        rgba = ' '.join(map(str, rgb(color))) + ' 1'
        node.append(
            ET.fromstring(
                f'<visual name="v{len(node)}"><pose>{pose}</pose>'
                f'<geometry>{geom}</geometry><material><ambient>{rgba}</ambient>'
                f'<diffuse>{rgba}</diffuse></material></visual>'
            )
        )

    for x, y, z, w, d, h, a, c in furniture():
        visual(link, f'<box><size>{w} {d} {h}</size></box>', c, f'{x} {y} {z} 0 0 {a}')
    for name, p in TILES.items():
        x, y = SITES[name]
        model = ET.SubElement(world, 'model', name='tile_' + name)
        ET.SubElement(model, 'pose').text = f'{x} {y} {SURFACE + HEIGHT / 2 + 0.00005} 0 0 0'
        disc = ET.SubElement(model, 'link', name='disc')
        disc.append(
            ET.fromstring(
                '<inertial><mass>.018</mass><inertia><ixx>.000000675</ixx>'
                '<iyy>.000000675</iyy><izz>.00000105</izz></inertia></inertial>'
            )
        )
        cylinder = f'<cylinder><radius>{RADIUS}</radius><length>{HEIGHT}</length></cylinder>'
        disc.append(
            ET.fromstring(f'<collision name="piece"><geometry>{cylinder}</geometry></collision>')
        )
        visual(disc, cylinder, 'fff1ca')
        visual(
            disc,
            f'<mesh><uri>{(folder / (p + ".stl")).as_uri()}</uri></mesh>',
            RED if p.isupper() else INK,
        )
    world.append(
        ET.fromstring(f"""<model name="overhead"><static>true</static>
        <pose>{CENTRE} 0 .8 0 1.570796327 1.570796327</pose><link name="optics">
        <sensor name="camera" type="camera"><topic>/xiangqi/camera</topic>
        <always_on>true</always_on><update_rate>8</update_rate>
        <camera><horizontal_fov>.405</horizontal_fov><image><width>480</width><height>640</height>
        <format>R8G8B8</format></image><clip><near>.03</near><far>1.5</far></clip></camera>
        </sensor></link></model>""")
    )
    ET.ElementTree(sdf).write(folder / 'xiangqi.sdf')
