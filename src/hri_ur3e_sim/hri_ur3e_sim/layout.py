"""Square names follow the interface: A1 is Red's lower-left corner."""

import itertools
from dataclasses import dataclass
from math import acos, asin, atan2, hypot, pi, sqrt

FILES = 'ABCDEFGHI'
GLYPHS = dict(zip('RNBAKCP rnbakcp', '俥傌相仕帥炮兵 車馬象士將砲卒'))
NAMES = dict(zip('RNBAKCP', ('Xe', 'Mã', 'Tượng', 'Sĩ', 'Tướng', 'Pháo', 'Tốt')))
TILES = {}
for rank, row in enumerate(
    ('RNBAKABNR', '', '.C.....C.', 'P.P.P.P.P', '', '', 'p.p.p.p.p', '.c.....c.', '', 'rnbakabnr'), 1
):
    TILES.update({f'{f}{rank}': p for f, p in zip(FILES, row) if p != '.'})

# Each disc retains its initial square as its unique model ID.
CENTRE, STEP = 0.328, 0.026
SURFACE, HEIGHT, RADIUS = 0.009, 0.010, 0.0108
TOOL = 0.122
TOUCH = SURFACE + HEIGHT - 0.00045
CLEAR = TOUCH + 0.054
PARK = (0.232, 0.226, CLEAR)
JOINTS = [
    j + '_joint' for j in ('shoulder_pan', 'shoulder_lift', 'elbow', 'wrist_1', 'wrist_2', 'wrist_3')
]
SITES = {
    f'{file}{rank}': (CENTRE + STEP * (i - 4), STEP * (rank - 5.5))
    for i, file in enumerate(FILES)
    for rank in range(1, 11)
}
for k, piece in enumerate(TILES):
    side = -1 if k < 16 else 1
    SITES['@' + piece] = (CENTRE + STEP * (k % 8 - 3.5), side * (0.160 + STEP * ((k % 16) // 8)))

NOMINAL_DH = {
    'a': 0.24355,
    'b': 0.21320,
    'd4': 0.13105,
    'wrist2': 0.08535,
    'wrist3': 0.09210,
    'shoulder_z': 0.15185,
    'tool': TOOL,
}


@dataclass(frozen=True)
class Transfer:
    tile: str
    source: str
    target: str


def after(positions, step):
    if (
        positions.get(step.tile) != step.source
        or step.target not in SITES
        or step.target in positions.values()
        or step.target.startswith('@')
        and step.target != '@' + step.tile
    ):
        raise ValueError('Lệnh gắp không khớp vị trí các quân.')
    return {**positions, step.tile: step.target}


def _safe_acos(value):
    if abs(value) <= 1.0 + 1e-9:
        return acos(max(-1.0, min(1.0, value)))
    raise ValueError('Điểm nằm ngoài tầm với động học UR3e')


def _safe_asin(value):
    if abs(value) <= 1.0 + 1e-9:
        return asin(max(-1.0, min(1.0, value)))
    raise ValueError('Điểm nằm ngoài tầm với động học UR3e')


def joints(x, y, z, *, dh=None):
    """Closed form for UR3e kinematics, vertical tool, elbow up."""
    if not (0.220 <= x <= 0.436 and abs(y) <= 0.230 and TOUCH - 0.001 <= z <= CLEAR + 0.002):
        raise ValueError('Điểm nằm ngoài không gian mô phỏng')
    cfg = NOMINAL_DH if dh is None else {**NOMINAL_DH, **dh}
    a, b, d4 = cfg['a'], cfg['b'], cfg['d4']
    r = hypot(x, y)
    if r <= d4:
        raise ValueError('Điểm quá gần trục đế UR3e')
    pan = atan2(y, x) - _safe_asin(d4 / r)
    length = sqrt(r * r - d4 * d4) - cfg['wrist2']
    rise = z + cfg['tool'] + cfg['wrist3'] - cfg['shoulder_z']
    reach = hypot(length, rise)
    if reach < 1e-9:
        raise ValueError('Điểm suy biến động học UR3e')
    elbow = _safe_acos((length * length + rise * rise - a * a - b * b) / (2 * a * b))
    lift = -atan2(rise, length) - _safe_acos(
        (length * length + rise * rise + a * a - b * b) / (2 * a * reach)
    )
    return (pan, lift, elbow, -pi / 2 - lift - elbow, -pi / 2, pan)


def trajectory(start, end, speed):
    """Straight, jerk-limited-endpoint motion. Enforce simulation joint limits by retiming."""
    if not 0.5 <= speed <= 1.5:
        raise ValueError('Tốc độ mô phỏng từ 0.5 đến 1.5')
    span = sum((a - b) ** 2 for a, b in zip(start, end)) ** 0.5
    count = max(18, int(span / 0.003))
    points = []
    for i in range(count + 1):
        t = i / count
        u = t**3 * (10 - 15 * t + 6 * t * t)
        points.append(joints(*(a + (b - a) * u for a, b in zip(start, end))))
    v = max(abs(b - a) for row, nxt in itertools.pairwise(points) for a, b in zip(row, nxt))
    accel = max(
        abs(c - 2 * b + a) for rows in zip(points, points[1:], points[2:]) for a, b, c in zip(*rows)
    )
    dt = max(0.006, v / min(2.7, 2.15 * speed), sqrt(accel / (9 * speed)), span / (count * 0.29 * speed))
    return [(q, dt * i) for i, q in enumerate(points)]


def _blended_polyline(waypoints, blend_radius):
    """Build smooth Cartesian pieces: straight lines with quadratic Bezier blends at CLEAR."""
    clean = [tuple(waypoints[0])]
    for pt in waypoints[1:]:
        if hypot(pt[0] - clean[-1][0], hypot(pt[1] - clean[-1][1], pt[2] - clean[-1][2])) > 1e-6:
            clean.append(tuple(pt))
    if len(clean) < 2:
        return [('line', clean[0], clean[0], 0.0)]
    if len(clean) == 2 or blend_radius <= 0:
        span = sum((a - b) ** 2 for a, b in zip(clean[0], clean[1])) ** 0.5
        return [('line', clean[0], clean[1], span)]

    n = len(clean)
    lengths = [
        sum((a - b) ** 2 for a, b in zip(clean[i], clean[i + 1])) ** 0.5 for i in range(n - 1)
    ]
    radii = [0.0] * n
    for i in range(1, n - 1):
        if clean[i][2] >= CLEAR - 0.001:
            radii[i] = min(blend_radius, 0.35 * lengths[i - 1], 0.35 * lengths[i])

    pieces = []
    cursor = clean[0]
    for i in range(1, n - 1):
        corner = clean[i]
        r = radii[i]
        if r <= 1e-5:
            seg_len = sum((a - b) ** 2 for a, b in zip(cursor, corner)) ** 0.5
            if seg_len > 1e-6:
                pieces.append(('line', cursor, corner, seg_len))
            cursor = corner
            continue
        prev_len, next_len = lengths[i - 1], lengths[i]
        entry = tuple(corner[k] - (corner[k] - clean[i - 1][k]) * (r / prev_len) for k in range(3))
        leave = tuple(corner[k] + (clean[i + 1][k] - corner[k]) * (r / next_len) for k in range(3))
        line_len = sum((a - b) ** 2 for a, b in zip(cursor, entry)) ** 0.5
        if line_len > 1e-6:
            pieces.append(('line', cursor, entry, line_len))
        arc_len = 0.5 * (
            r + r + sum((a - b) ** 2 for a, b in zip(entry, leave)) ** 0.5
        )
        pieces.append(('bezier', entry, corner, leave, arc_len))
        cursor = leave
    tail_len = sum((a - b) ** 2 for a, b in zip(cursor, clean[-1])) ** 0.5
    if tail_len > 1e-6:
        pieces.append(('line', cursor, clean[-1], tail_len))
    return pieces


def _eval_pieces(pieces, u):
    total = sum(p[-1] for p in pieces)
    if total <= 1e-9:
        return pieces[0][1]
    target = max(0.0, min(total, u * total))
    acc = 0.0
    for piece in pieces:
        seg = piece[-1]
        if acc + seg >= target or piece is pieces[-1]:
            local = 0.0 if seg <= 1e-9 else max(0.0, min(1.0, (target - acc) / seg))
            if piece[0] == 'line':
                _, a, b, _ = piece
                return tuple(a[k] + (b[k] - a[k]) * local for k in range(3))
            _, a, corner, b, _ = piece
            w0, w1, w2 = (1 - local) ** 2, 2 * (1 - local) * local, local**2
            return tuple(w0 * a[k] + w1 * corner[k] + w2 * b[k] for k in range(3))
        acc += seg
    return pieces[-1][-2]


def trajectory_profile(waypoints, speed, *, start_joints=None, blend_radius=0.012, dh=None):
    """Generate C2-continuous joint positions, velocities, accelerations and timestamps.

    Blends upper CLEAR corners smoothly while preserving strictly vertical pick/place
    near the board and decaying any small initial joint tracking offset smoothly.
    """
    if not 0.5 <= speed <= 1.5:
        raise ValueError('Tốc độ mô phỏng từ 0.5 đến 1.5')
    if len(waypoints) < 2:
        raise ValueError('Cần ít nhất điểm đầu và điểm cuối')
    pieces = _blended_polyline(waypoints, blend_radius)
    total_span = sum(p[-1] for p in pieces)
    nominal_start = joints(*waypoints[0], dh=dh)
    offset = (0.0,) * 6
    if start_joints is not None and len(start_joints) == 6:
        diff = tuple(a - b for a, b in zip(start_joints, nominal_start))
        if max(abs(d) for d in diff) <= 0.08:
            offset = diff
    if total_span <= 1e-6 and max(abs(d) for d in offset) <= 1e-5:
        zero = (0.0,) * 6
        return [(nominal_start, zero, zero, 0.0)]

    count = max(20, int(total_span / 0.003))
    samples = []
    for i in range(count + 1):
        tau = i / count
        u = tau**3 * (10 - 15 * tau + 6 * tau * tau)
        xyz = _eval_pieces(pieces, u)
        q_nom = joints(*xyz, dh=dh)
        decay = 1.0 - u
        samples.append(tuple(q_nom[k] + decay * offset[k] for k in range(6)))

    v_step = max(abs(b - a) for row, nxt in itertools.pairwise(samples) for a, b in zip(row, nxt))
    a_step = max(
        abs(c - 2 * b + a)
        for rows in zip(samples, samples[1:], samples[2:])
        for a, b, c in zip(*rows)
    )
    dt = max(
        0.006,
        v_step / min(2.7, 2.15 * speed),
        sqrt(a_step / (9.0 * speed)),
        max(total_span, 0.015) / (count * 0.29 * speed),
    )

    zero = (0.0,) * 6
    profile = []
    for i, q in enumerate(samples):
        if i == 0 or i == count:
            vel, acc = zero, zero
        else:
            prev_q, next_q = samples[i - 1], samples[i + 1]
            vel = tuple((next_q[k] - prev_q[k]) / (2.0 * dt) for k in range(6))
            acc = tuple((next_q[k] - 2.0 * q[k] + prev_q[k]) / (dt * dt) for k in range(6))
        profile.append((q, vel, acc, dt * i))
    return profile
