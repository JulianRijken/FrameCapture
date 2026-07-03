"""Decode the on-screen game-frame marker drawn by unity/FrameMarker.cs.

The marker is a horizontal strip of solid squares in a captured frame:

    [RED][GREEN][BLUE][b0][b1]...[b(BITS-1)]

RED/GREEN/BLUE is a finder anchor: locating it gives the marker's position and
square size (so the Game view can sit anywhere and at any scale). The BITS data
squares are white=1 / black=0, LSB first, encoding Unity's Time.frameCount.

Typical use from analysis.py:

    loc = locate_marker(frame)          # find once (anchor doesn't move mid-session)
    counter = decode_at(frame, loc)     # decode each frame; None if marker absent
"""

import cv2
import numpy as np

BITS = 24  # data squares; MUST match FrameMarker.Bits in FrameMarker.cs

# A frame is BGR uint8. Anchor colors are pure primaries, which survive gamma
# and lossless PNG exactly; thresholds stay loose to tolerate edge softening
# when the Game view is displayed at a non-integer scale.
_PRIMARY_HI = 150
_PRIMARY_LO = 90


def _color_masks(bgr: np.ndarray):
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)
    red = ((r > _PRIMARY_HI) & (g < _PRIMARY_LO) & (b < _PRIMARY_LO)).astype(np.uint8)
    green = ((g > _PRIMARY_HI) & (r < _PRIMARY_LO) & (b < _PRIMARY_LO)).astype(np.uint8)
    blue = ((b > _PRIMARY_HI) & (r < _PRIMARY_LO) & (g < _PRIMARY_LO)).astype(np.uint8)
    return red, green, blue


def _blocks(mask: np.ndarray, min_area: int = 25):
    """Roughly-square connected components as (x, y, w, h)."""
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area < min_area or w == 0 or h == 0:
            continue
        if not (0.6 < w / h < 1.7):  # square-ish
            continue
        out.append((int(x), int(y), int(w), int(h)))
    return out


def locate_marker(bgr: np.ndarray):
    """Find the RED-GREEN-BLUE anchor. Returns (x0, y0, square_size) of the
    RED square, or None if no valid anchor is present."""
    red, green, blue = _color_masks(bgr)
    reds, greens, blues = _blocks(red), _blocks(green), _blocks(blue)
    if not reds or not greens or not blues:
        return None

    best = None
    for rx, ry, rw, rh in reds:
        tol = max(4.0, rw * 0.5)
        gmatch = [g for g in greens
                  if abs(g[0] - (rx + rw)) < tol and abs(g[1] - ry) < tol and abs(g[2] - rw) < tol * 1.5]
        if not gmatch:
            continue
        gx, gy, gw, gh = min(gmatch, key=lambda g: abs(g[0] - (rx + rw)))
        bmatch = [b for b in blues
                  if abs(b[0] - (gx + gw)) < tol and abs(b[1] - ry) < tol and abs(b[2] - gw) < tol * 1.5]
        if not bmatch:
            continue
        s = float(np.median([rw, gw, min(bmatch, key=lambda b: abs(b[0] - (gx + gw)))[2]]))
        # prefer the top-most, then left-most anchor
        if best is None or (ry, rx) < (best[1], best[0]):
            best = (int(rx), int(ry), s)
    return best


def _find_br_corner(bgr: np.ndarray):
    """Find the bottom-right corner registration mark drawn by FrameMarker.cs:
    three equal squares in reversed order blue-green-red, left to right. Returns
    (right, bottom) = the pixel just past the red square's bottom-right corner,
    which is the Game view's bottom-right corner. None if not found."""
    red, green, blue = _color_masks(bgr)
    reds, greens, blues = _blocks(red), _blocks(green), _blocks(blue)
    if not reds or not greens or not blues:
        return None

    best = None
    for bx, by, bw, bh in blues:
        tol = max(4.0, bw * 0.5)
        gmatch = [g for g in greens
                  if abs(g[0] - (bx + bw)) < tol and abs(g[1] - by) < tol and abs(g[2] - bw) < tol * 1.5]
        if not gmatch:
            continue
        gx, gy, gw, gh = min(gmatch, key=lambda g: abs(g[0] - (bx + bw)))
        rmatch = [r for r in reds
                  if abs(r[0] - (gx + gw)) < tol and abs(r[1] - by) < tol and abs(r[2] - gw) < tol * 1.5]
        if not rmatch:
            continue
        rx, ry, rw, rh = min(rmatch, key=lambda r: abs(r[0] - (gx + gw)))
        right, bottom = rx + rw, max(by + bh, gy + gh, ry + rh)
        # prefer the bottom-most, then right-most mark
        if best is None or (bottom, right) > (best[1], best[0]):
            best = (int(right), int(bottom))
    return best


def find_game_region(bgr: np.ndarray):
    """Auto-detect the Game-view rectangle from the FrameMarker corner marks:
    top-left from the RGB frame-counter anchor, bottom-right from the reversed
    corner mark. Returns (left, top, right, bottom) in the frame's pixels, or
    None if either mark is missing (e.g. the game isn't running the marker)."""
    tl = locate_marker(bgr)
    br = _find_br_corner(bgr)
    if tl is None or br is None:
        return None
    left, top = int(tl[0]), int(tl[1])
    right, bottom = br
    if right - left < 16 or bottom - top < 16:
        return None
    return (left, top, right, bottom)


def _patch_bgr(bgr: np.ndarray, cx: float, cy: float, s: float):
    """Mean BGR of the central ~40% of the square centered at (cx, cy)."""
    h, w = bgr.shape[:2]
    rad = max(1, int(s * 0.2))
    x0, x1 = max(0, int(cx) - rad), min(w, int(cx) + rad + 1)
    y0, y1 = max(0, int(cy) - rad), min(h, int(cy) + rad + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return bgr[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)


def _anchor_ok(bgr, x0, y0, s) -> bool:
    """Confirm the R/G/B anchor squares are still where we expect."""
    for k, (hi_ch, lo_a, lo_b) in enumerate([(2, 1, 0), (1, 2, 0), (0, 2, 1)]):
        c = _patch_bgr(bgr, x0 + (k + 0.5) * s, y0 + 0.5 * s, s)
        if c is None or not (c[hi_ch] > _PRIMARY_HI and c[lo_a] < _PRIMARY_LO and c[lo_b] < _PRIMARY_LO):
            return False
    return True


def decode_at(bgr: np.ndarray, loc, bits: int = BITS):
    """Decode the frame counter at a known anchor location. Returns the integer
    counter, or None if the anchor isn't valid there (marker missing/occluded)."""
    if loc is None:
        return None
    x0, y0, s = loc
    if not _anchor_ok(bgr, x0, y0, s):
        return None
    value = 0
    for i in range(bits):
        patch = _patch_bgr(bgr, x0 + (3 + i + 0.5) * s, y0 + 0.5 * s, s)
        if patch is None:
            return None
        if patch.mean() > 128:  # white square = 1
            value |= (1 << i)
    return value
