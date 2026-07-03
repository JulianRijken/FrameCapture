"""Per-frame metrics for a captured session.

Capture is event-driven, so every stored frame is a distinct present. The
stutter signal therefore comes from *timing*, not pixel identity: using the
display's refresh rate as a reference, we compute how many refreshes each
frame stayed on screen. A frame held for >= 2 refreshes means the app failed
to present new content in time - a dropped/held frame - which is what a
"stall" flags here.

Per frame we also record pixel diff vs the previous frame (mean abs diff,
percent changed, luma) for the viewer's overlays, a rarely-hit "duplicate"
flag for the case where the app genuinely re-presented an identical image,
and a tearing heuristic.

Results are cached to <session>/metrics.json so the viewer opens fast.

CLI:
    python analysis.py sessions/<name>            # print summary report
    python analysis.py sessions/<name> --csv m.csv
    python analysis.py sessions/<name> --force    # recompute cache
"""

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np

import gameframe

METRICS_VERSION = 4

DUPLICATE_DIFF_THRESHOLD = 0.02   # mean abs diff (0-255 scale) below this = pixel-identical frame
PIXEL_CHANGE_THRESHOLD = 8        # per-pixel abs diff above this counts as "changed"
STALL_REFRESHES = 1.5             # frame held >= this many refreshes = dropped/held frame
TEAR_ROW_DIFF = 4.0               # per-row mean diff above this = row changed
TEAR_MIN_FRACTION = 0.08          # tear region must cover 8-92% of screen height
TEAR_MAX_FRACTION = 0.92


def resolve_refresh_hz(meta: dict, stamps: list[int]) -> float:
    """Refresh rate to measure held frames against. Prefer what capture
    recorded; fall back to older sessions' target_fps; otherwise infer it
    from the most common frame interval (the modal delta ~= one refresh)."""
    hz = meta.get("refresh_hz") or meta.get("target_fps") or 0.0
    if hz:
        return float(hz)
    if len(stamps) > 2:
        deltas_ms = np.diff(stamps) / 1e6
        typical = float(np.median(deltas_ms))
        if typical > 0:
            return 1000.0 / typical
    return 0.0


def load_meta(session_dir: Path) -> dict:
    return json.loads((session_dir / "meta.json").read_text())


def frame_path(session_dir: Path, index: int) -> Path:
    return session_dir / "frames" / f"{index:05d}.png"


def load_frame(session_dir: Path, index: int) -> np.ndarray:
    frame = cv2.imread(str(frame_path(session_dir, index)), cv2.IMREAD_COLOR)
    if frame is None:
        raise FileNotFoundError(frame_path(session_dir, index))
    return frame


REGION_SAMPLE = 60        # frames sampled to estimate the content region
REGION_ROW_FRACTION = 0.1  # a row/col counts as active if it changed in >=10% of samples


def estimate_content_region(session_dir: Path, n: int, width: int, height: int) -> dict:
    """Find the rectangle that actually contains moving content (e.g. the Unity
    Game view sitting on an otherwise static desktop). We sample frames across
    the session, mark rows/columns that change, and take their bounding box.

    Scoping tear detection to this region is what stops a full-monitor capture
    of a windowed game from reading every game update as a tear: within the
    region a full update changes *all* rows (not a partial band). Falls back to
    the whole frame when nothing clearly stands out."""
    full = {"x": 0, "y": 0, "w": width, "h": height}
    if n < 2:
        return full

    idxs = sorted(set(np.linspace(0, n - 1, min(REGION_SAMPLE, n)).astype(int).tolist()))
    row_active = np.zeros(height, dtype=np.int32)
    col_active = np.zeros(width, dtype=np.int32)
    pairs = 0
    prev = None
    for i in idxs:
        cur = load_frame(session_dir, i).astype(np.int16)
        if prev is not None:
            changed = np.abs(cur - prev).max(axis=2) > PIXEL_CHANGE_THRESHOLD
            row_active += changed.any(axis=1)
            col_active += changed.any(axis=0)
            pairs += 1
        prev = cur
    if pairs == 0:
        return full

    thresh = max(1, int(pairs * REGION_ROW_FRACTION))
    rows = np.flatnonzero(row_active >= thresh)
    cols = np.flatnonzero(col_active >= thresh)
    if rows.size == 0 or cols.size == 0:
        return full
    return {
        "x": int(cols[0]),
        "y": int(rows[0]),
        "w": int(cols[-1] - cols[0] + 1),
        "h": int(rows[-1] - rows[0] + 1),
    }


def _detect_tear(row_diff: np.ndarray) -> bool:
    """A tear splits the frame at one horizontal line: above the line is the
    new game frame, below is the previous one (or vice versa). Scoped to the
    content region, its signature is a single contiguous changed band that is
    *anchored to exactly one edge* of the region - the tear line is the other
    boundary. This edge test is what separates a real tear from ordinary
    partial motion (e.g. a sprite moving through the middle of the view, whose
    changed band floats between two unchanged margins and touches no edge)."""
    changed = (row_diff > TEAR_ROW_DIFF).astype(np.float32)
    kernel = np.ones(9, dtype=np.float32) / 9.0
    smooth = np.convolve(changed, kernel, mode="same") > 0.5
    frac = smooth.mean()
    if not (TEAR_MIN_FRACTION < frac < TEAR_MAX_FRACTION):
        return False
    transitions = np.count_nonzero(np.diff(smooth.astype(np.int8)))
    edge_anchored = bool(smooth[0]) != bool(smooth[-1])  # exactly one edge changed
    # plain bool: np.bool_ is not JSON serializable
    return bool(transitions <= 2 and edge_anchored)


def compute_metrics(session_dir: Path, force: bool = False, progress=None,
                    detect_tears: bool = False) -> dict:
    """detect_tears is opt-in: screen-captured tear detection is inherently
    ambiguous (a partial update near a region edge is pixel-identical to a
    real tear), and DWM/editor capture is vsync'd so it can't tear at all. Off
    by default; enable only when capturing a genuinely tearing source."""
    session_dir = Path(session_dir)
    cache_path = session_dir / "metrics.json"
    if cache_path.exists() and not force:
        cached = json.loads(cache_path.read_text())
        if cached.get("version") == METRICS_VERSION and \
                cached["summary"].get("tears_enabled", False) == detect_tears:
            return cached

    meta = load_meta(session_dir)
    stamps = meta["timestamps_ns"]
    n = meta["frame_count"]
    t0 = stamps[0]
    refresh_hz = resolve_refresh_hz(meta, stamps)
    refresh_ms = 1000.0 / refresh_hz if refresh_hz > 0 else 0.0

    # Where the moving content actually is; tear detection is scoped to it.
    region = estimate_content_region(session_dir, n, meta["width"], meta["height"])
    rx, ry, rw, rh = region["x"], region["y"], region["w"], region["h"]
    tear_ok = detect_tears and rh >= 30  # too thin a region can't hold a tear band

    frames_out = []
    prev = None
    marker_loc = None       # cached anchor location once found (it doesn't move)
    last_game_frame = None  # last successfully decoded counter
    for i in range(n):
        cur_u8 = load_frame(session_dir, i)
        cur = cur_u8.astype(np.int16)
        delta_ms = (stamps[i] - stamps[i - 1]) / 1e6 if i > 0 else None
        # how many refresh intervals the *previous* frame occupied before
        # this one appeared; ~1 is smooth, >=2 means a frame was held/dropped
        held = delta_ms / refresh_ms if (delta_ms is not None and refresh_ms) else None

        # Unity game-frame marker: locate once, then decode each frame. If the
        # cached spot stops decoding (marker moved/occluded), try to relocate.
        if marker_loc is None:
            marker_loc = gameframe.locate_marker(cur_u8)
        game_frame = gameframe.decode_at(cur_u8, marker_loc)
        if game_frame is None:
            relocated = gameframe.locate_marker(cur_u8)
            if relocated is not None:
                marker_loc = relocated
                game_frame = gameframe.decode_at(cur_u8, marker_loc)
        new_game_frame = game_frame is not None and game_frame != last_game_frame

        entry = {
            "index": i,
            "t_ms": (stamps[i] - t0) / 1e6,
            "delta_ms": delta_ms,
            "refreshes_held": held,
            "game_frame": game_frame,
            "new_game_frame": new_game_frame,
            "luma": float(cur.mean()),
            "diff_mean": None,
            "pct_changed": None,
            "duplicate": False,
            "stall": held is not None and held >= STALL_REFRESHES,
            "tear": False,
        }
        if game_frame is not None:
            last_game_frame = game_frame
        if prev is not None:
            diff = np.abs(cur - prev)
            entry["diff_mean"] = float(diff.mean())
            entry["pct_changed"] = float((diff.max(axis=2) > PIXEL_CHANGE_THRESHOLD).mean() * 100.0)
            entry["duplicate"] = entry["diff_mean"] < DUPLICATE_DIFF_THRESHOLD
            if not entry["duplicate"] and tear_ok:
                # per-row change profile within the content region only, so a
                # full game-view update spans all rows (not a partial tear band)
                sub = diff[ry:ry + rh, rx:rx + rw]
                entry["tear"] = _detect_tear(sub.mean(axis=(1, 2)))
        frames_out.append(entry)
        prev = cur
        if progress:
            progress(i + 1, n)

    deltas = np.array([f["delta_ms"] for f in frames_out if f["delta_ms"] is not None])
    median = float(np.median(deltas)) if len(deltas) else 0.0
    # total refreshes "lost" to held frames: each frame held k refreshes
    # cost k-1 missed presents
    dropped = sum(max(0, round(f["refreshes_held"]) - 1)
                  for f in frames_out if f["refreshes_held"] is not None)

    # Game-frame marker stats. "skipped" = game frames that were rendered
    # (counter advanced by >1) but never captured - e.g. the game ran faster
    # than the monitor could display.
    decoded = [f["game_frame"] for f in frames_out if f["game_frame"] is not None]
    marker_found = len(decoded) > 0
    new_game_count = sum(1 for f in frames_out if f["new_game_frame"])
    game_skipped = sum(max(0, b - a - 1) for a, b in zip(decoded, decoded[1:]) if b > a)

    duration_s = (stamps[-1] - t0) / 1e9 if n > 1 else 0.0
    game_duration = None
    if marker_found:
        gf_stamps = [stamps[f["index"]] for f in frames_out if f["new_game_frame"]]
        if len(gf_stamps) > 1:
            game_duration = (gf_stamps[-1] - gf_stamps[0]) / 1e9
    summary = {
        "frame_count": n,
        "duration_s": duration_s,
        "fps_avg": (n - 1) / duration_s if duration_s > 0 else 0.0,
        "refresh_hz": refresh_hz,
        "frame_ms_median": median,
        "frame_ms_p95": float(np.percentile(deltas, 95)) if len(deltas) else 0.0,
        "frame_ms_max": float(deltas.max()) if len(deltas) else 0.0,
        "dropped_frames": dropped,
        "content_region": region,
        "content_region_full": region["w"] == meta["width"] and region["h"] == meta["height"],
        "tears_enabled": detect_tears,
        "marker_found": marker_found,
        "game_frame_count": new_game_count,
        "game_fps_avg": (new_game_count - 1) / game_duration if game_duration else 0.0,
        "game_frames_skipped": game_skipped,
        "duplicates": [f["index"] for f in frames_out if f["duplicate"]],
        "stalls": [f["index"] for f in frames_out if f["stall"]],
        "tears": [f["index"] for f in frames_out if f["tear"]],
    }

    result = {"version": METRICS_VERSION, "summary": summary, "frames": frames_out}
    cache_path.write_text(json.dumps(result))
    return result


def format_summary(metrics: dict) -> str:
    s = metrics["summary"]
    hz = s.get("refresh_hz", 0.0)
    hz_txt = f"{hz:.0f} Hz" if hz else "unknown"
    lines = [
        f"frames:         {s['frame_count']} distinct over {s['duration_s']:.2f}s ({s['fps_avg']:.1f} fps avg)",
        f"refresh ref:    {hz_txt}",
        f"frame time:     median {s['frame_ms_median']:.2f} ms, p95 {s['frame_ms_p95']:.2f} ms, max {s['frame_ms_max']:.2f} ms",
        f"dropped frames: {s.get('dropped_frames', 0)} (refreshes with no new present)",
        f"held >={STALL_REFRESHES}x refresh: {len(s['stalls'])} " + (str(s["stalls"][:20]) if s["stalls"] else ""),
        f"repeated (identical): {len(s['duplicates'])} " + (str(s["duplicates"][:20]) if s["duplicates"] else ""),
    ]
    if s.get("tears_enabled"):
        region = s.get("content_region") or {}
        scope = "full frame" if s.get("content_region_full") else \
            f"{region.get('w')}x{region.get('h')} @ ({region.get('x')},{region.get('y')})"
        lines.append(f"tear suspects:  {len(s['tears'])} " + (str(s["tears"][:20]) if s["tears"] else ""))
        lines.append(f"  (scoped to content region {scope})")
    else:
        lines.append("tear detection: off (vsync'd/editor capture can't tear; enable with --tears)")
    if s.get("marker_found"):
        lines += [
            f"game frames:    {s['game_frame_count']} unique ({s['game_fps_avg']:.1f} game fps)",
            f"game skipped:   {s['game_frames_skipped']} (rendered but never displayed)",
        ]
    else:
        lines.append("game frames:    no marker found (add unity/FrameMarker.cs to your scene)")
    return "\n".join(lines)


def export_csv(metrics: dict, out_path: Path) -> None:
    fields = ["index", "t_ms", "delta_ms", "refreshes_held", "game_frame", "new_game_frame",
              "diff_mean", "pct_changed", "luma", "duplicate", "stall", "tear"]
    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(metrics["frames"])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("session", help="session directory (e.g. sessions/2026-07-03_120000)")
    p.add_argument("--csv", default=None, help="also export per-frame metrics to this CSV file")
    p.add_argument("--force", action="store_true", help="recompute even if cached")
    p.add_argument("--tears", action="store_true",
                   help="enable tear detection (off by default; only meaningful for a genuinely "
                        "tearing, non-vsync'd source, not DWM/editor capture)")
    args = p.parse_args()

    session_dir = Path(args.session)

    def progress(done, total):
        if done % 20 == 0 or done == total:
            print(f"\ranalyzing {done}/{total}", end="", flush=True)

    metrics = compute_metrics(session_dir, force=args.force, progress=progress,
                              detect_tears=args.tears)
    print()
    print(format_summary(metrics))

    if args.csv:
        export_csv(metrics, Path(args.csv))
        print(f"per-frame metrics written to {args.csv}")


if __name__ == "__main__":
    main()
