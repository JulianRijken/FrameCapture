"""Capture every frame presented on a monitor into a session folder.

Uses the Windows Desktop Duplication API (via bettercam), which delivers a
frame only when the screen actually updates - so each captured frame is a
unique composition the monitor displayed, timestamped with perf_counter_ns.

Usage:
    python capture.py                     # 5s capture of monitor 0 after 3s countdown
    python capture.py --seconds 10 --delay 5 --name my_bug
    python capture.py --list              # list monitors
"""

import argparse
import datetime
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bettercam
import cv2
import numpy as np

from version import __version__

DEFAULT_RAM_GB = 4.0  # cap on raw frame buffer held in RAM during capture


def monitor_refresh_hz(monitor: int = 0) -> float | None:
    """Current refresh rate of a monitor via GDI. GDI display order matches
    DXGI output order in the common case (primary first); good enough for
    picking a pacing rate."""
    import ctypes

    class DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", ctypes.c_wchar * 32),
            ("dmSpecVersion", ctypes.c_ushort),
            ("dmDriverVersion", ctypes.c_ushort),
            ("dmSize", ctypes.c_ushort),
            ("dmDriverExtra", ctypes.c_ushort),
            ("dmFields", ctypes.c_ulong),
            ("dmOrientation", ctypes.c_short),
            ("dmPaperSize", ctypes.c_short),
            ("dmPaperLength", ctypes.c_short),
            ("dmPaperWidth", ctypes.c_short),
            ("dmScale", ctypes.c_short),
            ("dmCopies", ctypes.c_short),
            ("dmDefaultSource", ctypes.c_short),
            ("dmPrintQuality", ctypes.c_short),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", ctypes.c_wchar * 32),
            ("dmLogPixels", ctypes.c_ushort),
            ("dmBitsPerPel", ctypes.c_ulong),
            ("dmPelsWidth", ctypes.c_ulong),
            ("dmPelsHeight", ctypes.c_ulong),
            ("dmDisplayFlags", ctypes.c_ulong),
            ("dmDisplayFrequency", ctypes.c_ulong),
            ("dmICMMethod", ctypes.c_ulong),
            ("dmICMIntent", ctypes.c_ulong),
            ("dmMediaType", ctypes.c_ulong),
            ("dmDitherType", ctypes.c_ulong),
            ("dmReserved1", ctypes.c_ulong),
            ("dmReserved2", ctypes.c_ulong),
            ("dmPanningWidth", ctypes.c_ulong),
            ("dmPanningHeight", ctypes.c_ulong),
        ]

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("DeviceName", ctypes.c_wchar * 32),
            ("DeviceString", ctypes.c_wchar * 128),
            ("StateFlags", ctypes.c_ulong),
            ("DeviceID", ctypes.c_wchar * 128),
            ("DeviceKey", ctypes.c_wchar * 128),
        ]

    ATTACHED_TO_DESKTOP = 0x1
    ENUM_CURRENT_SETTINGS = -1
    user32 = ctypes.windll.user32

    attached = []
    i = 0
    dd = DISPLAY_DEVICEW()
    dd.cb = ctypes.sizeof(dd)
    while user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
        if dd.StateFlags & ATTACHED_TO_DESKTOP:
            attached.append(dd.DeviceName)
        i += 1
        dd = DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)

    if monitor >= len(attached):
        return None
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if not user32.EnumDisplaySettingsW(attached[monitor], ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
        return None
    return float(dm.dmDisplayFrequency) or None


def list_monitors() -> None:
    import ctypes

    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    from bettercam.util.io import enum_dxgi_adapters

    for a_idx, adapter in enumerate(enum_dxgi_adapters()):
        i = 0
        while True:
            from ctypes import POINTER, byref
            from bettercam._libs.dxgi import IDXGIOutput1

            try:
                output = POINTER(IDXGIOutput1)()
                adapter.EnumOutputs(i, byref(output))
            except Exception:
                break
            desc = output.GetDesc()
            r = desc.DesktopCoordinates
            print(
                f"monitor {i} (adapter {a_idx}): {desc.DeviceName} "
                f"{r.right - r.left}x{r.bottom - r.top} at ({r.left},{r.top})"
            )
            i += 1


def countdown(seconds: float) -> None:
    remaining = seconds
    while remaining > 0:
        print(f"\rcapturing in {remaining:.0f}s... (switch to your game) ", end="", flush=True)
        time.sleep(min(1.0, remaining))
        remaining -= 1.0
    print("\rcapturing NOW" + " " * 40)


def grab_frame(monitor: int = 0, region: tuple[int, int, int, int] | None = None,
               timeout: float = 0.6) -> np.ndarray | None:
    """Grab a single frame (used for region auto-find). Retries briefly since
    the duplicator returns None until the screen next changes."""
    cam = bettercam.create(output_idx=monitor, output_color="BGR")
    end = time.perf_counter() + timeout
    frame = cam.grab(region=region) if region else cam.grab()
    while frame is None and time.perf_counter() < end:
        frame = cam.grab(region=region) if region else cam.grab()
    return frame.copy() if frame is not None else None


def capture(
    monitor: int,
    seconds: float,
    max_frames: int = 0,
    ram_gb: float = DEFAULT_RAM_GB,
    region: tuple[int, int, int, int] | None = None,
    on_progress=None,
) -> tuple[list[np.ndarray], list[int]]:
    """Event-driven capture: record every distinct frame the Desktop
    Duplication API presents, each with a real perf_counter timestamp.

    We deliberately do NOT poll on a fixed timer. Polling at the refresh
    rate is not phase-locked to the monitor's vblank, so it aliases - some
    polls land before the next present is ready and re-record the previous
    image, manufacturing pixel-identical "duplicate" frames that never
    happened on screen. A tight grab loop instead returns each new frame
    exactly once (grab() yields None until the composited image changes),
    so every stored frame is a genuine, unique present. How long each frame
    stayed on screen (and thus dropped/held frames) is recovered later from
    the timestamp gaps - see analysis.py.

    `region` (left, top, right, bottom, in monitor pixels) captures only that
    rectangle - e.g. just the Unity Game view - which cuts RAM, disk, and
    analysis time. Because the duplicator signals on any desktop change, a
    change *outside* the region yields an identical crop; those are dropped so
    only frames where the region actually changed are stored.

    max_frames <= 0 means auto-cap from the RAM budget once the first
    frame's size is known."""
    # bettercam's factory caches the camera per output; keep reusing it so
    # repeated captures in one process (the GUI) work reliably.
    cam = bettercam.create(output_idx=monitor, output_color="BGR")
    frames: list[np.ndarray] = []
    stamps: list[int] = []
    last: np.ndarray | None = None

    # Prime the duplicator so the first real grab is fast.
    cam.grab(region=region) if region else cam.grab()

    cap = max_frames
    t_start = time.perf_counter_ns()
    t_end = t_start + int(seconds * 1e9)
    while time.perf_counter_ns() < t_end:
        frame = cam.grab(region=region) if region else cam.grab()
        if frame is None:  # no new screen update since last grab
            continue
        if region is not None and last is not None and np.array_equal(frame, last):
            continue  # region unchanged (the change was elsewhere on the desktop)
        stamps.append(time.perf_counter_ns())
        stored = frame.copy()
        frames.append(stored)
        last = stored
        if cap <= 0:
            cap = max(1, int(ram_gb * 1e9 / frame.nbytes))
        if len(frames) >= cap:
            break
        if on_progress and len(frames) % 30 == 0:
            on_progress(len(frames), (stamps[-1] - t_start) / 1e9)

    return frames, stamps


def save_session(
    session_dir: Path,
    frames: list[np.ndarray],
    stamps: list[int],
    monitor: int,
    refresh_hz: float = 0.0,
    region: tuple[int, int, int, int] | None = None,
    on_progress=None,
) -> None:
    frames_dir = session_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    def write(i: int) -> None:
        cv2.imwrite(
            str(frames_dir / f"{i:05d}.png"),
            frames[i],
            [cv2.IMWRITE_PNG_COMPRESSION, 1],  # fast, lossless
        )

    done = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in pool.map(write, range(len(frames))):
            done += 1
            if on_progress and (done % 20 == 0 or done == len(frames)):
                on_progress(done, len(frames))

    h, w = frames[0].shape[:2]
    meta = {
        "captured_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "monitor": monitor,
        "width": w,
        "height": h,
        "frame_count": len(frames),
        "mode": "event",
        "refresh_hz": refresh_hz,  # display refresh rate, used as the analysis reference
        "region": list(region) if region else None,  # captured rectangle, or null = full monitor
        "timestamps_ns": stamps,
    }
    (session_dir / "meta.json").write_text(json.dumps(meta))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"frame-capture {__version__}")
    p.add_argument("--seconds", type=float, default=5.0, help="capture duration (default 5)")
    p.add_argument("--delay", type=float, default=3.0, help="countdown before capture starts (default 3)")
    p.add_argument("--monitor", type=int, default=0, help="monitor index (default 0)")
    p.add_argument("--name", default=None, help="session name (default: timestamp)")
    p.add_argument("--out-dir", default="sessions", help="where sessions are stored")
    p.add_argument("--max-frames", type=int, default=0, help="frame cap; 0 = auto from 4 GB RAM budget")
    p.add_argument("--refresh", default="auto",
                   help="display refresh rate (Hz) used as the analysis reference for "
                        "held/dropped frames; 'auto' = detect from the monitor (default), "
                        "or a number to override")
    p.add_argument("--region", default=None,
                   help="capture only this rectangle 'left,top,right,bottom' (monitor pixels) "
                        "instead of the whole monitor")
    p.add_argument("--select", action="store_true",
                   help="drag-select the capture region on screen before the countdown")
    p.add_argument("--list", action="store_true", help="list monitors and exit")
    args = p.parse_args()

    if args.list:
        list_monitors()
        return

    region = None
    if args.select:
        import region_select
        region = region_select.select_region()
        if region is None:
            sys.exit("region selection cancelled")
    elif args.region:
        try:
            region = tuple(int(v) for v in args.region.split(","))
            if len(region) != 4:
                raise ValueError
        except ValueError:
            sys.exit("--region must be 'left,top,right,bottom'")
    if region:
        print(f"capturing region {region[2] - region[0]}x{region[3] - region[1]} at ({region[0]},{region[1]})")

    if args.refresh == "auto":
        refresh_hz = monitor_refresh_hz(args.monitor) or 0.0
        if refresh_hz:
            print(f"analysis reference: {refresh_hz:.0f} Hz (detected)")
        else:
            print("could not detect refresh rate; will infer it from frame timings")
    else:
        try:
            refresh_hz = float(args.refresh)
        except ValueError:
            sys.exit("--refresh must be a number or 'auto'")

    name = args.name or datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    session_dir = Path(args.out_dir) / name
    if session_dir.exists():
        sys.exit(f"session '{session_dir}' already exists, pick another --name")

    if args.delay > 0:
        countdown(args.delay)

    frames, stamps = capture(
        args.monitor,
        args.seconds,
        args.max_frames,
        region=region,
        on_progress=lambda n, t: print(f"\r{n} frames, {t:.1f}s elapsed", end="", flush=True),
    )
    print()
    if not frames:
        sys.exit("no frames captured - was the screen static the whole time?")

    duration = (stamps[-1] - stamps[0]) / 1e9 if len(stamps) > 1 else 0.0
    fps = (len(frames) - 1) / duration if duration > 0 else 0.0
    print(f"captured {len(frames)} distinct frames over {duration:.2f}s (~{fps:.1f} fps)")

    save_session(
        session_dir,
        frames,
        stamps,
        args.monitor,
        refresh_hz=refresh_hz,
        region=region,
        on_progress=lambda d, t: print(f"\rsaving frames {d}/{t}", end="", flush=True),
    )
    print()
    print(f"session saved to {session_dir}")
    print(f"next: python viewer.py {session_dir}")


if __name__ == "__main__":
    main()
