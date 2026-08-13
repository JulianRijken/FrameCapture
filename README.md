# frame-capture

Capture every frame your monitor presents and analyse them one-by-one for
game-dev issues: stutter, dropped/held frames, frame-time spikes, and tearing.

See [CHANGELOG.md](CHANGELOG.md) for release notes and [CONTRIBUTING.md](CONTRIBUTING.md)
for the versioning, commit convention (Conventional Commits), and branching model.

Capture uses the Windows Desktop Duplication API (via `bettercam`), which
delivers a frame only when the screen actually updates — so what you record is
exactly the sequence of unique images the monitor displayed, each with a
nanosecond timestamp. Frames are stored losslessly (PNG), so pixel-level
analysis is exact.

## Setup (already done in this folder)

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

## The app

Launch with the **Frame Capture** desktop shortcut or `FrameCapture.bat`
(both run `app.py` without a console window).

The main window lists all captured sessions (date, frames, avg fps, duration,
resolution, disk size). From there:

- **● new capture** — set duration, countdown, monitor, and refresh rate.
  The refresh field is prefilled with the monitor's detected rate (e.g. 144)
  and is used purely as the *analysis reference* for held/dropped frames —
  see capture model below — not as a capture rate. Under **capture area**,
  hit **select region…** to drag a box over just your game window (remembered
  for next time) or **full monitor** to capture everything — see capturing a
  region below. The app minimizes itself so it stays out of your frames; beeps
  mark each countdown second, a high beep marks capture start, a double beep
  marks the end. The session is saved, analysed, and opened in the viewer
  automatically.
- **open** (or double-click / Enter) — open a session in the frame viewer.
- **open folder** — show the session's PNGs in Explorer.
- **delete** (or Del key) — remove a session from disk, with confirmation.

Everything below also works from the command line if you prefer scripts.

## Capture model

Capture is **event-driven**: the Desktop Duplication API hands over a frame
only when the composited image actually changes, and we record each one with
a real timestamp. So every stored frame is a genuine, distinct present — on a
144 Hz display showing continuous motion you get ~144 unique frames per second
with no repeats.

> Why not lock the capture to a fixed 144 fps? Polling on a fixed timer isn't
> phase-locked to the monitor's vblank, so it aliases — some polls fire before
> the next frame is ready and re-record the previous image, manufacturing
> pixel-identical "duplicate" frames that never actually happened on screen.
> Event capture avoids this entirely.

Because frames are event-driven, **stutter is measured from timing, not pixel
identity**. Using the refresh rate as a reference, analysis computes how many
refreshes each frame stayed on screen:

- **held / dropped frame** — a frame that stayed up for ≥ 2 refreshes means
  the app failed to present new content in time. `dropped_frames` counts the
  total refreshes lost this way. This is the real "missed frame" signal.
- **repeat** — the app genuinely presented a pixel-identical image (rare;
  e.g. a paused frame). Distinct from the false duplicates paced polling used
  to produce.

## Capturing a region

Capturing only your game window instead of the whole monitor makes frames much
smaller — less RAM during capture, less disk, and faster analysis — and keeps
editor chrome out of the diffs. In the app's **capture area** row:

- **find region** — auto-detects the Unity Game view. With the game in Play
  mode and the [marker](#tagging-game-frames-unity) enabled, the app grabs the
  screen and reads the marker's two corner marks to derive the exact rectangle.
- **select region…** — drag a box over any area manually.
- **full monitor** — capture everything.

Your choice is remembered between captures. From the CLI:

```
.venv\Scripts\python capture.py --select                 # drag-select the area
.venv\Scripts\python capture.py --region 60,40,1260,715  # left,top,right,bottom
```

Because the Desktop Duplication API signals on *any* desktop change, a change
outside your region would otherwise yield an identical crop; those are dropped
automatically, so you only store frames where the game area actually changed.
The region is recorded in the session and everything else (game-frame marker,
metrics, viewer) works the same. Region coordinates are relative to the primary
monitor; for a non-primary monitor pass `--region` explicitly.

## Tagging game frames (Unity)

When you capture the monitor you record what the *display* showed, which may
repeat the same game frame several times (game slower than the monitor) or miss
game frames entirely (game faster than the monitor). To know exactly which game
frame each capture shows, have Unity stamp its frame number on screen and let
the analyzer read it back from the pixels — no clock-sync needed.

1. Copy the [`unity/`](unity/) contents into your project's `Assets/` folder,
   keeping the `Editor/` subfolder — i.e. `Assets/…/FrameMarker.cs` and
   `Assets/…/Editor/AnalysisPreferences.cs`.
2. Open **Edit ▸ Preferences ▸ Analysis** and tick **Enable frame marker**
   (on by default). The same pane sets the marker's size and position.
3. Enter Play mode and capture as usual. For cleanest decoding, run the Game
   view at 1:1 scale or **Maximize On Play** so the marker isn't interpolated.

You don't add anything to your scenes: the marker **spawns itself** when play
starts and uses `DontDestroyOnLoad`, so it persists across every scene. (If you
added the `FrameMarker` component manually with an earlier version, remove it —
the auto-spawned instance replaces it.) Toggling the preference while playing
takes effect immediately. In a player build the marker only appears in
**development builds**, so it can't leak into a release.

The component draws a tiny RGB-anchored binary counter (`Time.frameCount`) in
the top-left of the Game view. Analysis finds it automatically, so every
captured frame gets:

- **game frame** — the decoded Unity frame number (or none if the marker isn't
  visible in that capture).
- **new game frame** — true when the number changed from the previous capture,
  i.e. this is a genuinely new game frame rather than a monitor repeat.

The report then adds **unique game frames**, **game fps**, and **skipped**
(game frames that were rendered but never displayed). In the viewer, toggle
**only game frames** (checkbox or the `g` key) to step through one image per
game frame; the timeline dims the monitor repeats so you can see the cadence.

The marker sits in the top-left corner — if it covers something you need, move
it with the **Origin X / Origin Y** fields in Preferences ▸ Analysis; analysis
locates it wherever it is. A small matching mark is also drawn in the
bottom-right corner; together they let the app's **find region** button
auto-detect the Game-view rectangle (note: auto-find assumes the top-left
marker is at the default origin 0,0).

## CLI workflow

**1. Capture** — start the capture, alt-tab to your game during the countdown:

```
.venv\Scripts\python capture.py --seconds 5 --delay 3
.venv\Scripts\python capture.py --select                         # drag-select capture area
.venv\Scripts\python capture.py --region 60,40,1260,715          # capture only this rectangle
.venv\Scripts\python capture.py --refresh auto                   # detect refresh (default)
.venv\Scripts\python capture.py --refresh 144                    # override analysis reference
.venv\Scripts\python capture.py --name jitter_bug --seconds 10   # named session
.venv\Scripts\python capture.py --list                           # list monitors
.venv\Scripts\python capture.py --monitor 1                      # second monitor
```

Frames are held in RAM during capture (capped at ~4 GB, override with
`--max-frames`) and written to `sessions/<name>/` afterwards. Expect roughly
120 MB per 350 frames at 1080p.

**2. View** — scrub frame-by-frame with metrics and diff overlays:

```
.venv\Scripts\python viewer.py sessions\<name>
```

| Key | Action |
| --- | --- |
| ← / → | step one frame (Shift = 10) |
| Home / End | first / last frame |
| Space | play at recorded frame times |
| D | cycle view: normal / diff heatmap / changed pixels |
| G | toggle "only game frames" (needs the Unity marker) |
| S | save current frame (saves the active view, incl. overlays) |
| click timeline | seek |

The bottom timeline shows per-frame time as bars: **green** normal,
**red** held frame (≥ 2 refreshes), **gray** repeat (pixel-identical). The
right panel shows per-frame metrics (delta ms, refreshes held, instantaneous
fps, % pixels changed, luma) and session stats. (Tear ticks appear only if the
session was analysed with tear detection on — see below.)

**3. Report / CSV** — headless analysis for sharing or plotting:

```
.venv\Scripts\python analysis.py sessions\<name> --csv metrics.csv
.venv\Scripts\python analysis.py sessions\<name> --tears   # opt-in tear detection
```

Prints frame count, avg fps, the refresh reference, median/p95/max frame time,
dropped-frame count, the detected content region, and the indices of every held
frame and repeat.

## What the flags mean

- **held frame** (`stall`) — the frame stayed on screen for ≥ 2 refresh
  intervals, so the app missed one or more presents. This is the primary
  stutter signal, and it's a hitch visible to the player even if the game's
  internal fps counter looks fine. `dropped_frames` totals the refreshes lost.
- **repeat** (`duplicate`) — the app presented an image pixel-identical to the
  previous distinct frame. Rare in event capture; a genuine re-present (e.g. a
  paused or fully static frame), not a capture artifact.
- **tear** — **off by default** (enable with `analysis.py --tears`). When on,
  analysis first finds the **content region** (the rectangle where motion
  actually happens, e.g. your Unity Game view on an otherwise static desktop)
  and looks only there for a tear: a single changed band anchored to one edge
  of the region. Off by default because it is inherently unreliable from a
  screen capture — a partial update near a region edge is pixel-identical to a
  real tear — and because DWM/editor capture is vsync'd and *cannot tear*, so
  in the normal Unity-Editor workflow every "tear" would be a false positive.
  Only enable it when capturing a genuinely tearing, non-vsync'd source
  (fullscreen exclusive, or a capture card), and still treat it as a pointer to
  inspect, not proof.

## Notes & limits

- Capture rate is bounded by the desktop compositor (your monitor's refresh
  rate). It records what was *displayed*, not what the game *rendered* — for
  internal render timing, pair this with PresentMon or your engine profiler.
- Windowed/borderless games go through DWM, which is vsync'd, so true tearing
  usually can't appear in captures of those.
- The **content region** (where motion is) is auto-detected per session and
  shown in the report/viewer; it's used to scope tear detection. Full-frame if
  motion covers the whole capture.
- Thresholds (`STALL_REFRESHES`, duplicate sensitivity, tear params) are
  constants at the top of `analysis.py` — tune them per game. After changing
  them, rerun with `--force` to refresh the cached `metrics.json`.
- Sessions captured before the event-driven switch (mode `paced`) have real
  repeated frames baked into their PNGs; re-capture them to get clean data.
