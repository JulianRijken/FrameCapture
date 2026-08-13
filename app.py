"""Frame Capture - main application.

Browse captured sessions, start new captures, open them in the frame viewer,
and delete old ones. Launch with FrameCapture.bat or the desktop shortcut.

During a capture the app minimizes itself so it doesn't pollute your frames.
Audio cues: short beep each countdown second, high beep = capture started,
double beep = capture finished.
"""

import datetime
import json
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import winsound

import analysis
import capture as capture_mod
from version import __version__
from viewer import Viewer

ROOT_DIR = Path(__file__).resolve().parent
SESSIONS_DIR = ROOT_DIR / "sessions"
ICON_PATH = ROOT_DIR / "app.ico"
CONFIG_PATH = ROOT_DIR / "config.json"

BG = "#1e1e1e"
PANEL = "#2a2a2a"
FG = "#ddd"


def dir_size_mb(path: Path) -> float:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1e6


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg))
    except OSError:
        pass


def set_icon(window) -> None:
    try:
        window.iconbitmap(str(ICON_PATH))
    except tk.TclError:
        pass


class CaptureDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, on_start):
        super().__init__(parent)
        self.on_start = on_start
        self.title("new capture")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        set_icon(self)

        body = tk.Frame(self, bg=BG, padx=16, pady=14)
        body.pack(fill=tk.BOTH, expand=True)

        detected = capture_mod.monitor_refresh_hz(0)

        self.name_var = tk.StringVar()
        self.seconds_var = tk.StringVar(value="5")
        self.delay_var = tk.StringVar(value="3")
        self.monitor_var = tk.StringVar(value="0")
        self.refresh_var = tk.StringVar(value=f"{detected:.0f}" if detected else "auto")

        rows = [
            ("name (optional)", self.name_var),
            ("duration (s)", self.seconds_var),
            ("countdown (s)", self.delay_var),
            ("monitor index", self.monitor_var),
            ("refresh rate (Hz)", self.refresh_var),
        ]
        for r, (label, var) in enumerate(rows):
            tk.Label(body, text=label, bg=BG, fg=FG).grid(row=r, column=0, sticky=tk.W, pady=3)
            entry = tk.Entry(body, textvariable=var, bg="#333", fg="#eee",
                             insertbackground="#eee", relief=tk.FLAT, width=20)
            entry.grid(row=r, column=1, padx=(12, 0), pady=3)
            if r == 0:
                entry.focus_set()

        # capture-area (region) controls, remembered between captures
        saved = load_config().get("region")
        self.region = tuple(saved) if saved else None
        self.region_var = tk.StringVar()
        self._update_region_label()
        rrow = len(rows)
        tk.Label(body, text="capture area", bg=BG, fg=FG).grid(row=rrow, column=0, sticky=tk.W, pady=(8, 0))
        tk.Label(body, textvariable=self.region_var, bg=BG, fg="#8fbf9f").grid(
            row=rrow, column=1, sticky=tk.W, padx=(12, 0), pady=(8, 0))
        rbtns = tk.Frame(body, bg=BG)
        rbtns.grid(row=rrow + 1, column=1, sticky=tk.W, padx=(12, 0))
        tk.Button(rbtns, text="find region", command=self._find_region, bg="#39506b",
                  fg="#eee", relief=tk.FLAT, padx=8, pady=2).pack(side=tk.LEFT)
        tk.Button(rbtns, text="select region…", command=self._select_region, bg="#3a3a3a",
                  fg="#eee", relief=tk.FLAT, padx=8, pady=2).pack(side=tk.LEFT, padx=(6, 0))
        tk.Button(rbtns, text="full monitor", command=self._clear_region, bg="#3a3a3a",
                  fg="#eee", relief=tk.FLAT, padx=8, pady=2).pack(side=tk.LEFT, padx=(6, 0))

        tk.Label(
            body,
            text=("capturing only the game window saves space and analysis\n"
                  "time. refresh rate is the reference for held/dropped frames.\n\n"
                  "the app minimizes while capturing -\n"
                  "switch to your game during the countdown.\n"
                  "beeps: each countdown second, high = start,\n"
                  "double = done (window comes back)"),
            bg=BG, fg="#888", justify=tk.LEFT,
        ).grid(row=rrow + 2, column=0, columnspan=2, sticky=tk.W, pady=(10, 4))

        btns = tk.Frame(body, bg=BG)
        btns.grid(row=rrow + 3, column=0, columnspan=2, sticky=tk.E, pady=(8, 0))
        tk.Button(btns, text="cancel", command=self.destroy, bg="#3a3a3a", fg="#eee",
                  relief=tk.FLAT, padx=12, pady=4).pack(side=tk.RIGHT, padx=(6, 0))
        tk.Button(btns, text="start capture", command=self._start, bg="#2f6b45", fg="#fff",
                  relief=tk.FLAT, padx=12, pady=4).pack(side=tk.RIGHT)

        self.bind("<Return>", lambda e: self._start())
        self.bind("<Escape>", lambda e: self.destroy())

    def _update_region_label(self):
        if self.region:
            l, t, r, b = self.region
            self.region_var.set(f"{r - l} x {b - t}  @ {l},{t}")
        else:
            self.region_var.set("full monitor")

    def _set_region(self, region):
        self.region = region
        self._update_region_label()
        save_config({**load_config(), "region": list(region) if region else None})

    def _select_region(self):
        import region_select
        # hide the app + dialog so only the game/desktop shows under the overlay
        self.withdraw()
        self.master.withdraw()
        self.update()
        try:
            reg = region_select.select_region(self.master)
        finally:
            self.master.deiconify()
            self.deiconify()
            self.lift()
            self.grab_set()
        if reg:
            self._set_region(reg)

    def _find_region(self):
        import gameframe
        try:
            monitor = int(self.monitor_var.get())
        except ValueError:
            monitor = 0
        # hide our windows so the grab sees the game, not the app
        self.withdraw()
        self.master.withdraw()
        self.update()
        time.sleep(0.35)  # let the compositor repaint without our windows
        try:
            frame = capture_mod.grab_frame(monitor)
        finally:
            self.master.deiconify()
            self.deiconify()
            self.lift()
            self.grab_set()
        if frame is None:
            messagebox.showerror("find region", "Couldn't grab the screen.", parent=self)
            return
        region = gameframe.find_game_region(frame)
        if region is None:
            messagebox.showwarning(
                "find region",
                "Couldn't find the game marker on screen.\n\n"
                "Make sure the Unity game is in Play mode with the frame marker enabled "
                "(Edit ▸ Preferences ▸ Analysis) and the Game view fully visible, then try again.",
                parent=self)
            return
        self._set_region(region)

    def _clear_region(self):
        self._set_region(None)

    def _start(self):
        try:
            seconds = float(self.seconds_var.get())
            delay = float(self.delay_var.get())
            monitor = int(self.monitor_var.get())
            refresh_raw = self.refresh_var.get().strip().lower()
            refresh = 0.0 if refresh_raw in ("auto", "") else float(refresh_raw)
            if seconds <= 0 or delay < 0 or monitor < 0 or refresh < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("invalid input", "duration/countdown must be positive, monitor a\nnon-negative integer, refresh a number or 'auto'", parent=self)
            return
        if refresh == 0.0:
            refresh = capture_mod.monitor_refresh_hz(monitor) or 0.0
        name = self.name_var.get().strip() or datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        if (SESSIONS_DIR / name).exists():
            messagebox.showerror("name taken", f"session '{name}' already exists", parent=self)
            return
        save_config({**load_config(), "region": list(self.region) if self.region else None})
        self.destroy()
        self.on_start(name, seconds, delay, monitor, refresh, self.region)


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.item_paths: dict[str, Path] = {}

        root.title(f"Frame Capture {__version__}")
        root.geometry("1000x560")
        root.configure(bg=BG)
        set_icon(root)

        toolbar = tk.Frame(root, bg=PANEL)
        toolbar.pack(side=tk.TOP, fill=tk.X)
        self.buttons = [
            self._btn(toolbar, "● new capture", self.new_capture, bg="#2f6b45"),
            self._btn(toolbar, "open", self.open_selected),
            self._btn(toolbar, "open folder", self.open_folder),
            self._btn(toolbar, "delete", self.delete_selected, bg="#6b2f2f"),
            self._btn(toolbar, "refresh", self.refresh),
        ]

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview", background="#242424", fieldbackground="#242424",
                        foreground=FG, rowheight=26, borderwidth=0)
        style.configure("Treeview.Heading", background=PANEL, foreground=FG, relief="flat")
        style.map("Treeview", background=[("selected", "#3d5a46")])
        style.configure("TProgressbar", troughcolor=PANEL, background="#3fa66a")

        columns = ("captured", "frames", "fps", "duration", "resolution", "size")
        self.tree = ttk.Treeview(root, columns=columns, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="session")
        self.tree.column("#0", width=240, anchor=tk.W)
        for col, label, width in [
            ("captured", "captured at", 150),
            ("frames", "frames", 80),
            ("fps", "avg fps", 80),
            ("duration", "duration", 90),
            ("resolution", "resolution", 110),
            ("size", "size", 90),
        ]:
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, anchor=tk.CENTER)
        self.tree.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.tree.bind("<Double-1>", lambda e: self.open_selected())
        self.tree.bind("<Return>", lambda e: self.open_selected())
        self.tree.bind("<Delete>", lambda e: self.delete_selected())

        status_row = tk.Frame(root, bg=PANEL)
        status_row.pack(side=tk.BOTTOM, fill=tk.X)
        self.status = tk.Label(status_row, text="ready", bg=PANEL, fg="#aaa", anchor=tk.W, padx=10)
        self.status.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=4)
        self.bar = ttk.Progressbar(status_row, length=220, mode="determinate")
        self.bar.pack(side=tk.RIGHT, padx=10, pady=6)

        self.refresh()
        self.root.after(100, self._poll)

    def _btn(self, parent, text, cmd, bg="#3a3a3a"):
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg="#eee", relief=tk.FLAT,
                      padx=12, pady=5, activebackground="#4a4a4a", activeforeground="#fff")
        b.pack(side=tk.LEFT, padx=4, pady=6)
        return b

    # ---- session list ----

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.item_paths.clear()
        SESSIONS_DIR.mkdir(exist_ok=True)

        entries = []
        for d in SESSIONS_DIR.iterdir():
            meta_path = d / "meta.json"
            if not d.is_dir() or not meta_path.exists():
                continue
            try:
                meta = json.loads(meta_path.read_text())
            except json.JSONDecodeError:
                continue
            entries.append((d, meta))
        entries.sort(key=lambda e: e[1].get("captured_at", ""), reverse=True)

        for d, meta in entries:
            stamps = meta["timestamps_ns"]
            duration = (stamps[-1] - stamps[0]) / 1e9 if len(stamps) > 1 else 0.0
            fps = (meta["frame_count"] - 1) / duration if duration > 0 else 0.0
            fps_txt = f"{fps:.1f}"
            item = self.tree.insert(
                "", tk.END, text=d.name,
                values=(
                    meta.get("captured_at", "?").replace("T", " "),
                    meta["frame_count"],
                    fps_txt,
                    f"{duration:.2f} s",
                    f"{meta['width']}x{meta['height']}",
                    f"{dir_size_mb(d):.0f} MB",
                ),
            )
            self.item_paths[item] = d

        n = len(entries)
        if not self.busy:
            self._status(f"{n} session{'s' if n != 1 else ''}")

    def _selected(self) -> Path | None:
        sel = self.tree.selection()
        return self.item_paths.get(sel[0]) if sel else None

    # ---- actions ----

    def open_selected(self):
        path = self._selected()
        if path is None or self.busy:
            return
        self._set_busy(True)
        self._status(f"loading {path.name}...")

        def worker():
            try:
                metrics = analysis.compute_metrics(
                    path, progress=lambda d, t: self.q.put(("progress", "analyzing", d, t))
                )
                self.q.put(("open", path, metrics))
            except Exception as exc:  # surface in UI; pythonw has no console
                self.q.put(("error", f"failed to open session:\n{exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def open_folder(self):
        path = self._selected()
        if path:
            subprocess.Popen(["explorer", str(path)])

    def delete_selected(self):
        path = self._selected()
        if path is None or self.busy:
            return
        if not messagebox.askyesno(
            "delete session",
            f"Delete session '{path.name}' ({dir_size_mb(path):.0f} MB)?\nThis cannot be undone.",
            icon=messagebox.WARNING,
        ):
            return
        try:
            shutil.rmtree(path)
        except OSError as exc:
            messagebox.showerror("delete failed", str(exc))
        self.refresh()

    def new_capture(self):
        if self.busy:
            return
        CaptureDialog(self.root, self._start_capture)

    # ---- capture flow ----

    def _start_capture(self, name: str, seconds: float, delay: float, monitor: int,
                       refresh: float = 0.0, region=None):
        self._set_busy(True)
        self.root.withdraw()  # keep the app out of the captured frames
        session_dir = SESSIONS_DIR / name
        threading.Thread(
            target=self._capture_worker, args=(session_dir, seconds, delay, monitor, refresh, region),
            daemon=True,
        ).start()

    def _capture_worker(self, session_dir: Path, seconds: float, delay: float, monitor: int,
                        refresh: float, region):
        try:
            remaining = delay
            while remaining > 0:
                self.q.put(("status", f"capture starts in {remaining:.0f}s..."))
                winsound.Beep(700, 100)
                time.sleep(min(1.0, remaining))
                remaining -= 1.0

            winsound.Beep(1200, 150)
            self.q.put(("status", "capturing..."))
            frames, stamps = capture_mod.capture(
                monitor, seconds, region=region,
                on_progress=lambda n, t: self.q.put(("status", f"capturing... {n} frames, {t:.1f}s")),
            )
            winsound.Beep(1200, 110)
            winsound.Beep(1600, 110)
            if not frames:
                raise RuntimeError("no frames captured - was the screen static the whole time?")

            self.q.put(("restore",))  # capture is over, safe to show the window again
            capture_mod.save_session(
                session_dir, frames, stamps, monitor, refresh_hz=refresh, region=region,
                on_progress=lambda d, t: self.q.put(("progress", "saving", d, t)),
            )
            del frames  # release the RAM buffer before the analysis pass
            metrics = analysis.compute_metrics(
                session_dir, progress=lambda d, t: self.q.put(("progress", "analyzing", d, t))
            )
            self.q.put(("captured", session_dir, metrics))
        except Exception as exc:
            self.q.put(("error", f"capture failed:\n{exc}"))

    # ---- ui plumbing ----

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "status":
                    self._status(msg[1])
                elif kind == "progress":
                    _, verb, done, total = msg
                    self._status(f"{verb} {done}/{total}")
                    self.bar["maximum"] = total
                    self.bar["value"] = done
                elif kind == "restore":
                    self.root.deiconify()
                    self.root.lift()
                elif kind == "captured":
                    _, path, metrics = msg
                    self._finish(f"captured {metrics['summary']['frame_count']} frames")
                    self.refresh()
                    self._open_viewer(path, metrics)
                elif kind == "open":
                    _, path, metrics = msg
                    self._finish("ready")
                    self._open_viewer(path, metrics)
                elif kind == "error":
                    self._finish("ready")
                    self.root.deiconify()
                    messagebox.showerror("error", msg[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _open_viewer(self, session_dir: Path, metrics: dict):
        win = tk.Toplevel(self.root)
        set_icon(win)
        Viewer(win, session_dir, metrics)

    def _finish(self, text: str):
        self._set_busy(False)
        self.bar["value"] = 0
        self._status(text)

    def _status(self, text: str):
        self.status.config(text=text)

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for b in self.buttons:
            b.config(state=state)


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
