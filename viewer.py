"""Interactive frame-by-frame viewer for captured sessions.

Usage:
    python viewer.py sessions/<name>

Controls:
    Left/Right          step one frame
    Shift+Left/Right    jump 10 frames
    Home/End            first/last frame
    Space               play/pause (at recorded frame times)
    D                   cycle view mode (normal / diff heatmap / changed pixels)
    Click timeline      seek
    S                   save current frame as PNG
"""

import argparse
import sys
import bisect
import tkinter as tk
from collections import OrderedDict
from pathlib import Path
from tkinter import filedialog, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

import analysis

VIEW_MODES = ["normal", "diff heatmap", "changed pixels"]
CACHE_SIZE = 48

BAR_OK = "#3fa66a"
BAR_STALL = "#d64545"
BAR_DUP = "#8a8a8a"
BAR_DIM = "#33413a"
TEAR_TICK = "#d24bd2"
CURSOR = "#f0f0f0"


class FrameCache:
    def __init__(self, session_dir: Path):
        self.session_dir = session_dir
        self._cache: OrderedDict[int, np.ndarray] = OrderedDict()

    def get(self, index: int) -> np.ndarray:
        if index in self._cache:
            self._cache.move_to_end(index)
            return self._cache[index]
        frame = analysis.load_frame(self.session_dir, index)
        self._cache[index] = frame
        if len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        return frame


class Viewer:
    def __init__(self, root: tk.Tk, session_dir: Path, metrics: dict):
        self.root = root
        self.session_dir = session_dir
        self.metrics = metrics
        self.frames = metrics["frames"]
        self.n = len(self.frames)
        self.cache = FrameCache(session_dir)
        self.index = 0
        self.mode = 0
        self.playing = False
        self._photo = None  # keep a reference or Tk garbage-collects the image

        # game-frame filtering: indices of captures that show a *new* game frame
        self.marker_found = metrics["summary"].get("marker_found", False)
        self.game_indices = [f["index"] for f in self.frames if f.get("new_game_frame")]

        root.title(f"frame viewer - {session_dir.name}")
        root.geometry("1400x900")
        root.configure(bg="#1e1e1e")

        toolbar = tk.Frame(root, bg="#2a2a2a")
        toolbar.pack(side=tk.TOP, fill=tk.X)
        self._btn(toolbar, "|<", lambda: self.seek(0))
        self._btn(toolbar, "< prev", lambda: self.step(-1))
        self.play_btn = self._btn(toolbar, "play", self.toggle_play)
        self._btn(toolbar, "next >", lambda: self.step(1))
        self._btn(toolbar, ">|", lambda: self.seek(self.n - 1))
        tk.Label(toolbar, text="  view:", bg="#2a2a2a", fg="#ccc").pack(side=tk.LEFT)
        self.mode_var = tk.StringVar(value=VIEW_MODES[0])
        mode_box = ttk.Combobox(toolbar, textvariable=self.mode_var, values=VIEW_MODES,
                                state="readonly", width=16)
        mode_box.pack(side=tk.LEFT, padx=4)
        mode_box.bind("<<ComboboxSelected>>", lambda e: self.set_mode(VIEW_MODES.index(self.mode_var.get())))
        self._btn(toolbar, "save frame", self.save_frame)
        self._btn(toolbar, "export csv", self.export_csv)

        self.only_game = tk.BooleanVar(value=False)
        if self.marker_found:
            chk = tk.Checkbutton(
                toolbar, text="only game frames (g)", variable=self.only_game,
                command=self.on_filter_toggle, bg="#2a2a2a", fg="#ccc", selectcolor="#2a2a2a",
                activebackground="#2a2a2a", activeforeground="#fff", relief=tk.FLAT,
                highlightthickness=0,
            )
            chk.pack(side=tk.LEFT, padx=8)

        body = tk.Frame(root, bg="#1e1e1e")
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(body, bg="#111", highlightthickness=0)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", lambda e: self.render())

        right = tk.Frame(body, bg="#242424")
        right.pack(side=tk.RIGHT, fill=tk.Y)
        self._build_legend(right)  # pinned to the bottom of the right panel
        self.info = tk.Text(right, width=42, bg="#242424", fg="#ddd", relief=tk.FLAT,
                            font=("Consolas", 10), state=tk.DISABLED, padx=10, pady=10)
        self.info.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.timeline = tk.Canvas(root, height=90, bg="#161616", highlightthickness=0)
        self.timeline.pack(side=tk.BOTTOM, fill=tk.X)
        self.timeline.bind("<Button-1>", self.on_timeline_click)
        self.timeline.bind("<B1-Motion>", self.on_timeline_click)
        self.timeline.bind("<Configure>", lambda e: self.draw_timeline())

        root.bind("<Left>", lambda e: self.step(-1))
        root.bind("<Right>", lambda e: self.step(1))
        root.bind("<Shift-Left>", lambda e: self.step(-10))
        root.bind("<Shift-Right>", lambda e: self.step(10))
        root.bind("<Home>", lambda e: self.seek(0))
        root.bind("<End>", lambda e: self.seek(self.n - 1))
        root.bind("<space>", lambda e: self.toggle_play())
        root.bind("<d>", lambda e: self.set_mode((self.mode + 1) % len(VIEW_MODES)))
        root.bind("<s>", lambda e: self.save_frame())
        root.bind("<g>", lambda e: self.toggle_filter())

        self.render()
        self.draw_timeline()

    def _btn(self, parent, text, cmd):
        b = tk.Button(parent, text=text, command=cmd, bg="#3a3a3a", fg="#eee",
                      relief=tk.FLAT, padx=10, pady=4, activebackground="#4a4a4a",
                      activeforeground="#fff")
        b.pack(side=tk.LEFT, padx=3, pady=4)
        return b

    def _build_legend(self, parent):
        """A key for the timeline bar colors: a swatch of each colour next to
        what it means. Which entries apply depends on the session."""
        s = self.metrics["summary"]
        items = [(BAR_OK, "new game frame" if self.marker_found else "normal frame")]
        if self.marker_found:
            items.append((BAR_DIM, "repeat of same game frame"))
        items.append((BAR_STALL, "held frame (≥ 1.5 refresh)"))
        items.append((BAR_DUP, "identical repeat"))
        if s.get("tears_enabled"):
            items.append((TEAR_TICK, "tear (suspected)"))
        items.append((CURSOR, "current frame"))

        legend = tk.Frame(parent, bg="#242424", padx=10, pady=8)
        legend.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Label(legend, text="timeline key", bg="#242424", fg="#888",
                 font=("Consolas", 9, "bold")).pack(anchor=tk.W, pady=(0, 4))
        for color, meaning in items:
            row = tk.Frame(legend, bg="#242424")
            row.pack(anchor=tk.W, pady=1)
            swatch = tk.Frame(row, bg=color, width=13, height=13,
                              highlightthickness=1, highlightbackground="#555")
            swatch.pack(side=tk.LEFT)
            swatch.pack_propagate(False)
            tk.Label(row, text=meaning, bg="#242424", fg="#ccc",
                     font=("Consolas", 9)).pack(side=tk.LEFT, padx=(8, 0))

    # ---- navigation ----

    def _filtering(self) -> bool:
        return self.only_game.get() and bool(self.game_indices)

    def step(self, delta: int):
        if self._filtering():
            # move by |delta| positions within the new-game-frame list
            gi = self.game_indices
            pos = bisect.bisect_left(gi, self.index)
            if pos >= len(gi) or gi[pos] != self.index:
                # current frame isn't a game frame; land on the neighbour first
                pos = pos if delta > 0 else pos - 1
            else:
                pos += (1 if delta > 0 else -1) * max(1, abs(delta) // 10 or 1)
            pos = max(0, min(len(gi) - 1, pos))
            self.seek(gi[pos])
        else:
            self.seek(self.index + delta)

    def seek(self, index: int):
        self.index = max(0, min(self.n - 1, index))
        self.render()
        self.draw_timeline()

    def toggle_filter(self):
        if not self.marker_found:
            return
        self.only_game.set(not self.only_game.get())
        self.on_filter_toggle()

    def on_filter_toggle(self):
        # snap to the nearest new-game frame at or before the current index
        if self._filtering():
            gi = self.game_indices
            pos = bisect.bisect_right(gi, self.index) - 1
            self.index = gi[max(0, pos)]
        self.render()
        self.draw_timeline()

    def set_mode(self, mode: int):
        self.mode = mode
        self.mode_var.set(VIEW_MODES[mode])
        self.render()

    def toggle_play(self):
        self.playing = not self.playing
        self.play_btn.config(text="pause" if self.playing else "play")
        if self.playing:
            self._play_tick()

    def _play_tick(self):
        if not self.playing:
            return
        if self.index >= self.n - 1:
            self.playing = False
            self.play_btn.config(text="play")
            return
        if self._filtering():
            gi = self.game_indices
            pos = bisect.bisect_right(gi, self.index)
            if pos >= len(gi):
                self.playing = False
                self.play_btn.config(text="play")
                return
            self.seek(gi[pos])
        else:
            self.seek(self.index + 1)
        delta = self.frames[self.index]["delta_ms"] or 16.7
        self.root.after(max(1, int(delta)), self._play_tick)

    # ---- rendering ----

    def compose(self) -> np.ndarray:
        cur = self.cache.get(self.index)
        if self.mode == 0 or self.index == 0:
            return cur
        prev = self.cache.get(self.index - 1)
        diff = cv2.absdiff(cur, prev)
        if self.mode == 1:  # heatmap of change intensity over dimmed frame
            gray = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)
            heat = cv2.applyColorMap(cv2.convertScaleAbs(gray, alpha=4.0), cv2.COLORMAP_JET)
            base = (cur * 0.25).astype(np.uint8)
            return cv2.addWeighted(base, 1.0, heat, 0.75, 0)
        # changed-pixels mask: white where any channel moved past threshold
        mask = diff.max(axis=2) > analysis.PIXEL_CHANGE_THRESHOLD
        out = (cur * 0.25).astype(np.uint8)
        out[mask] = (255, 255, 255)
        return out

    def render(self):
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 10 or ch < 10:
            return
        img = self.compose()
        h, w = img.shape[:2]
        scale = min(cw / w, ch / h)
        disp = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                          interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._photo)
        self.update_info()

    def update_info(self):
        f = self.frames[self.index]
        s = self.metrics["summary"]

        def fmt(v, suffix="", nd=2):
            return f"{v:.{nd}f}{suffix}" if v is not None else "-"

        # rename flags for the panel: "stall" == a held/dropped frame
        label = {"duplicate": "repeat", "stall": "held frame", "tear": "tear"}
        flags = [label[name] for name in ("duplicate", "stall", "tear") if f.get(name)]
        hz = s.get("refresh_hz", 0.0)

        gf = f.get("game_frame")
        if self.marker_found:
            gf_txt = f"{gf}" + ("  (new)" if f.get("new_game_frame") else "  (repeat)") if gf is not None else "no marker"
        else:
            gf_txt = "-"

        lines = [
            f"frame     {f['index'] + 1} / {self.n}",
            f"game frame{'  ' + gf_txt}",
            f"time      {fmt(f['t_ms'], ' ms')}",
            f"delta     {fmt(f['delta_ms'], ' ms')}",
            f"held      {fmt(f.get('refreshes_held'), ' refreshes', 2)}",
            f"inst fps  {fmt(1000.0 / f['delta_ms'] if f['delta_ms'] else None, '', 1)}",
            f"diff      {fmt(f['diff_mean'])} mean abs",
            f"changed   {fmt(f['pct_changed'], ' %', 1)}",
            f"luma      {fmt(f['luma'], '', 1)}",
            f"flags     {', '.join(flags) if flags else 'none'}",
            "",
            "--- session ---",
            f"frames    {s['frame_count']} distinct",
            f"duration  {s['duration_s']:.2f} s",
            f"avg fps   {s['fps_avg']:.1f}",
            f"refresh   {f'{hz:.0f} Hz' if hz else 'unknown'}",
            f"median    {s['frame_ms_median']:.2f} ms",
            f"p95       {s['frame_ms_p95']:.2f} ms",
            f"max       {s['frame_ms_max']:.2f} ms",
            f"dropped   {s.get('dropped_frames', 0)}",
            f"held      {len(s['stalls'])}",
            f"repeats   {len(s['duplicates'])}",
        ]
        if s.get("tears_enabled"):
            lines.append(f"tears     {len(s['tears'])}")
        region = s.get("content_region")
        if region and not s.get("content_region_full"):
            lines.append(f"region    {region['w']}x{region['h']} @ {region['x']},{region['y']}")
        if self.marker_found:
            lines += [
                "",
                "--- game ---",
                f"game fr   {s.get('game_frame_count', 0)} unique",
                f"game fps  {s.get('game_fps_avg', 0.0):.1f}",
                f"skipped   {s.get('game_frames_skipped', 0)}",
                f"filter    {'ON (game only)' if self._filtering() else 'off'}",
            ]
        lines += [
            "",
            "--- keys ---",
            "arrows    step (+shift = x10)",
            "space     play/pause",
            "d         cycle view mode",
            "g         only game frames" if self.marker_found else "",
            "s         save frame",
        ]
        self.info.config(state=tk.NORMAL)
        self.info.delete("1.0", tk.END)
        self.info.insert("1.0", "\n".join(lines))
        self.info.config(state=tk.DISABLED)

    def draw_timeline(self):
        tl = self.timeline
        w = tl.winfo_width()
        h = tl.winfo_height()
        if w < 10:
            return
        tl.delete("all")

        deltas = [f["delta_ms"] or 0.0 for f in self.frames]
        max_delta = max(max(deltas), 1e-6)
        graph_top = 14
        graph_h = h - graph_top - 4
        bar_w = w / self.n

        # when the game marker is present, dim captures that are NOT a new game
        # frame so monitor-level repeats of the same game frame stand out
        dim_repeats = self.marker_found
        for i, f in enumerate(self.frames):
            x0 = i * bar_w
            x1 = max(x0 + bar_w - (1 if bar_w > 2 else 0), x0 + 1)
            bh = (deltas[i] / max_delta) * graph_h
            if dim_repeats and not f.get("new_game_frame"):
                color = BAR_DIM
            else:
                color = BAR_STALL if f["stall"] else (BAR_DUP if f["duplicate"] else BAR_OK)
            tl.create_rectangle(x0, h - 4 - bh, x1, h - 4, fill=color, width=0)
            if f["tear"]:
                tl.create_rectangle(x0, 2, x1, 10, fill=TEAR_TICK, width=0)

        cx = (self.index + 0.5) * bar_w
        tl.create_line(cx, 0, cx, h, fill=CURSOR, width=1)
        # bar colours are explained by the "timeline key" in the right panel
        tl.create_text(6, graph_top - 8, anchor=tk.W, fill="#888", font=("Consolas", 8),
                       text=f"frame time (max {max_delta:.1f} ms)")

    def on_timeline_click(self, event):
        idx = int(event.x / max(1, self.timeline.winfo_width()) * self.n)
        if self._filtering():  # snap to the nearest new-game frame
            gi = self.game_indices
            pos = bisect.bisect_left(gi, idx)
            cands = [gi[p] for p in (pos - 1, pos) if 0 <= p < len(gi)]
            if cands:
                idx = min(cands, key=lambda g: abs(g - idx))
        self.seek(idx)

    # ---- export ----

    def save_frame(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            initialfile=f"{self.session_dir.name}_frame{self.index:05d}.png",
            filetypes=[("PNG", "*.png")],
        )
        if path:
            cv2.imwrite(path, self.compose())

    def export_csv(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialfile=f"{self.session_dir.name}_metrics.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if path:
            analysis.export_csv(self.metrics, Path(path))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("session", help="session directory (e.g. sessions/2026-07-03_120000)")
    args = p.parse_args()

    session_dir = Path(args.session)
    if not (session_dir / "meta.json").exists():
        sys.exit(f"no session found at {session_dir}")

    def progress(done, total):
        if done % 20 == 0 or done == total:
            print(f"\ranalyzing {done}/{total}", end="", flush=True)

    metrics = analysis.compute_metrics(session_dir, progress=progress)
    print()

    root = tk.Tk()
    Viewer(root, session_dir, metrics)
    root.mainloop()


if __name__ == "__main__":
    main()
