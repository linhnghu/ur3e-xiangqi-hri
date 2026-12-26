"""Overhead RGB camera board perception for /xiangqi/camera and physical tabletop setups."""

import math
from dataclasses import dataclass
from time import monotonic

import numpy as np

from .layout import CENTRE, FILES, HEIGHT, RADIUS, SITES, SURFACE, TILES

CAMERA_Z = 0.800
CAMERA_HFOV = 0.405
IMAGE_WIDTH = 480
IMAGE_HEIGHT = 640
BOARD_CELLS = tuple(f'{f}{r}' for f in FILES for r in range(1, 11))


@dataclass(frozen=True)
class VisionSnapshot:
    cells: dict
    occluded: bool
    red_count: int
    black_count: int


def default_projection(width=IMAGE_WIDTH, height=IMAGE_HEIGHT, hfov=CAMERA_HFOV):
    """Project metric site (x, y) onto the overhead camera image plane (u, v, radius_px)."""
    fx = (width * 0.5) / math.tan(hfov * 0.5)
    depth = CAMERA_Z - (SURFACE + HEIGHT)
    scale = fx / depth
    radius_px = max(5, round(RADIUS * scale))
    pixels = {}
    for name, (x, y) in SITES.items():
        u = round(width * 0.5 + (x - CENTRE) * scale)
        v = round(height * 0.5 - y * scale)
        if radius_px <= u < width - radius_px and radius_px <= v < height - radius_px:
            pixels[name] = (u, v, radius_px)
    return pixels


def fit_homography(src_xy, dst_uv):
    """Fit a planar 3x3 homography from >= 4 calibrated board intersections using SVD."""
    pts_src = np.asarray(src_xy, dtype=np.float64)
    pts_dst = np.asarray(dst_uv, dtype=np.float64)
    if pts_src.shape != pts_dst.shape or pts_src.ndim != 2 or pts_src.shape[0] < 4:
        raise ValueError('Cần ít nhất 4 điểm góc bàn cờ để hiệu chuẩn homography.')
    rows = []
    for (x, y), (u, v) in zip(pts_src, pts_dst):
        rows.append([-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u])
        rows.append([0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v])
    _, _, vh = np.linalg.svd(np.asarray(rows, dtype=np.float64))
    h = vh[-1].reshape(3, 3)
    if abs(h[2, 2]) < 1e-12:
        raise ValueError('Ma trận homography suy biến.')
    return h / h[2, 2]


def classify_patch(patch_rgb):
    """Classify a circular disc ROI into 'red', 'black', 'empty', or 'occluded'."""
    if patch_rgb.size == 0 or patch_rgb.ndim != 3 or patch_rgb.shape[2] < 3:
        return 'occluded'
    h, w, _ = patch_rgb.shape
    yy, xx = np.ogrid[:h, :w]
    cy, cx = (h - 1) * 0.5, (w - 1) * 0.5
    r = min(h, w) * 0.5
    dist2 = (xx - cx) ** 2 + (yy - cy) ** 2
    inner = patch_rgb[dist2 <= (0.82 * r) ** 2].astype(np.float32)
    if inner.size == 0:
        return 'occluded'

    r_ch, g_ch, b_ch = inner[:, 0], inner[:, 1], inner[:, 2]
    # Teal suction ring (JADE #20c7bf) or neutral steel arm passing above the board.
    teal_pixels = np.count_nonzero((b_ch > r_ch + 35) & (g_ch > r_ch + 35))
    gray_metal = np.count_nonzero(
        (np.abs(r_ch - g_ch) < 14) & (np.abs(g_ch - b_ch) < 14) & (b_ch > 110) & (b_ch < 225)
    )
    if teal_pixels > len(inner) * 0.08 or gray_metal > len(inner) * 0.45:
        return 'occluded'

    # Ivory piece body (#fff1ca) creates bright cream pixels absent on wood (#e8ba78, max B ~171).
    ivory = np.count_nonzero((r_ch > 240) & (g_ch > 224) & (b_ch > 192))
    red_ink = np.count_nonzero((r_ch > 135) & (r_ch - g_ch > 55) & (r_ch - b_ch > 55))
    # Under Ogre2 ambient+sun lighting, navy ink (#1d3240) renders around RGB ~90-125 with R ~ G.
    dark_ink = np.count_nonzero((r_ch < 132) & (g_ch < 136) & (r_ch - g_ch < 22))

    min_ivory = max(3, int(len(inner) * 0.08))
    if ivory < min_ivory and red_ink < len(inner) * 0.06 and dark_ink < len(inner) * 0.06:
        return 'empty'
    if red_ink > dark_ink * 0.5 and red_ink >= max(3, int(len(inner) * 0.03)):
        return 'red'
    if ivory >= min_ivory or dark_ink >= max(3, int(len(inner) * 0.04)):
        return 'black'
    return 'empty'


def infer_red_move(before_cells, after_cells):
    """Detect a single human-moved Red piece between two unoccluded board snapshots."""
    vacated = [
        c for c in BOARD_CELLS if before_cells.get(c) == 'red' and after_cells.get(c) == 'empty'
    ]
    arrived = [
        c for c in BOARD_CELLS if before_cells.get(c) != 'red' and after_cells.get(c) == 'red'
    ]
    other_changes = [
        c
        for c in BOARD_CELLS
        if c not in vacated
        and c not in arrived
        and before_cells.get(c) != after_cells.get(c)
    ]
    if len(vacated) == 1 and len(arrived) == 1 and not other_changes:
        return vacated[0] + arrived[0]
    return None


class BoardVision:
    """Decode /xiangqi/camera RGB frames and verify board color occupancy."""

    def __init__(self, homography=None):
        self.homography = homography
        self._projection_cache = {}
        self.latest: VisionSnapshot | None = None
        self.seen = None

    def _sites_uv(self, width, height):
        if self.homography is not None:
            h = self.homography
            step_px = max(
                6,
                round(
                    math.hypot(
                        h[0, 0] * 0.0108,
                        h[1, 0] * 0.0108,
                    )
                ),
            )
            mapped = {}
            for name, (x, y) in SITES.items():
                vec = h @ np.array([x, y, 1.0], dtype=np.float64)
                if abs(vec[2]) > 1e-9:
                    u, v = round(vec[0] / vec[2]), round(vec[1] / vec[2])
                    if step_px <= u < width - step_px and step_px <= v < height - step_px:
                        mapped[name] = (u, v, step_px)
            return mapped
        key = (width, height)
        if key not in self._projection_cache:
            self._projection_cache[key] = default_projection(width, height)
        return self._projection_cache[key]

    def analyze_rgb(self, rgb_image: np.ndarray) -> VisionSnapshot:
        if rgb_image.ndim != 3 or rgb_image.shape[2] < 3:
            raise ValueError('Ảnh camera cần có 3 kênh RGB.')
        height, width = rgb_image.shape[:2]
        uv_map = self._sites_uv(width, height)
        cells = {}
        occluded = False
        for name in BOARD_CELLS:
            uvr = uv_map.get(name)
            if uvr is None:
                occluded = True
                continue
            u, v, rad = uvr
            patch = rgb_image[v - rad : v + rad + 1, u - rad : u + rad + 1, :3]
            label = classify_patch(patch)
            if label == 'occluded':
                occluded = True
            cells[name] = label
        red_count = sum(v == 'red' for v in cells.values())
        black_count = sum(v == 'black' for v in cells.values())
        self.latest = VisionSnapshot(cells, occluded, red_count, black_count)
        self.seen = monotonic()
        return self.latest

    def expected_colors(self, positions):
        board = dict.fromkeys(BOARD_CELLS, 'empty')
        for tile, loc in positions.items():
            if not loc.startswith('@') and loc in board:
                board[loc] = 'red' if TILES[tile].isupper() else 'black'
        return board

    def matches_board(self, positions) -> bool:
        if self.seen is None or not 0 <= monotonic() - self.seen < 1.5:
            return False
        if self.latest is None or self.latest.occluded:
            return False
        expected = self.expected_colors(positions)
        return all(self.latest.cells.get(cell) == color for cell, color in expected.items())
