# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

_Work in progress on the develop branch._

## [0.1.0] - 2026-07-03

First documented release: capture every displayed frame of a monitor (or a
chosen region) and analyse it frame-by-frame for game-dev issues.

### Added

- **Event-driven capture** (`capture.py`) via the Windows Desktop Duplication
  API (bettercam): one stored frame per genuine present, each with a real
  timestamp. Auto-detects the monitor refresh rate as the analysis reference.
- **Per-frame analysis** (`analysis.py`): frame time, held/dropped frames,
  pixel diff, percent changed, luma; results cached to `metrics.json`.
- **Interactive viewer** (`viewer.py`): scrub frame-by-frame, play at recorded
  timing, diff heatmap / changed-pixels views, per-frame metrics, a frame-time
  timeline, CSV/frame export, and a timeline colour key.
- **App** (`app.py`): session browser with in-app capture, open, delete, and a
  desktop shortcut / launcher.
- **Unity game-frame tagging**: `unity/FrameMarker.cs` draws an on-screen
  frame-counter marker (auto-spawning, `DontDestroyOnLoad`); `gameframe.py`
  decodes it so each captured frame is tagged with its exact game frame, with a
  "only game frames" filter and unique-game-frame / skipped-frame stats. Toggle
  and configure it under Edit ▸ Preferences ▸ Analysis.
- **Region capture**: capture only a chosen rectangle (e.g. the Unity Game
  view) to save RAM, disk, and analysis time, with dedup of unchanged crops.
  Drag-to-select, `--region`/`--select` CLI flags, and auto-find from the Unity
  marker's corner marks ("find region"). The last region is remembered.

### Changed

- Tear detection is scoped to the auto-detected content region and is **off by
  default** (opt-in via `--tears`), since screen-captured tear detection is
  ambiguous and DWM/editor capture is vsync'd.

[Unreleased]: https://example.com/compare/v0.1.0...HEAD
[0.1.0]: https://example.com/releases/tag/v0.1.0
