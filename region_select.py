"""Drag-to-select a screen rectangle to capture.

select_region() dims the screen and lets you drag a box over the area you want
(e.g. the Unity Game view). Returns (left, top, right, bottom) in monitor
pixels, or None if cancelled. Coordinates are relative to the primary monitor's
top-left, matching bettercam's region for monitor 0.
"""

import tkinter as tk

OUTLINE = "#3fa66a"
MIN_SIZE = 8  # ignore tiny accidental drags


def normalize_region(x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int, int]:
    """Order two drag corners into (left, top, right, bottom)."""
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def select_region(parent=None):
    created = False
    if parent is None:
        parent = tk._default_root
    if parent is None:
        parent = tk.Tk()
        parent.withdraw()
        created = True

    win = tk.Toplevel(parent)
    win.attributes("-fullscreen", True)
    win.attributes("-alpha", 0.35)
    win.attributes("-topmost", True)
    win.configure(bg="black", cursor="crosshair")

    canvas = tk.Canvas(win, bg="black", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill=tk.BOTH, expand=True)

    result = {"region": None}
    drag = {"x0": None, "y0": None, "rect": None, "dims": None}

    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    canvas.create_text(sw // 2, 40, fill="white", font=("Segoe UI", 16),
                       text="drag a box over the game window   ·   Esc to cancel")

    def on_press(e):
        drag["x0"], drag["y0"] = e.x, e.y

    def on_drag(e):
        if drag["x0"] is None:
            return
        for tag in ("rect", "dims"):
            if drag[tag]:
                canvas.delete(drag[tag])
        l, t, r, b = normalize_region(drag["x0"], drag["y0"], e.x, e.y)
        drag["rect"] = canvas.create_rectangle(l, t, r, b, outline=OUTLINE, width=2)
        drag["dims"] = canvas.create_text(
            (l + r) // 2, max(t - 12, 12), fill="white", font=("Consolas", 12),
            text=f"{r - l} x {b - t}")

    def on_release(e):
        if drag["x0"] is None:
            return
        l, t, r, b = normalize_region(drag["x0"], drag["y0"], e.x, e.y)
        if r - l >= MIN_SIZE and b - t >= MIN_SIZE:
            result["region"] = (l, t, r, b)
            win.destroy()

    def cancel(_=None):
        result["region"] = None
        win.destroy()

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    win.bind("<Escape>", cancel)
    win.focus_force()
    win.grab_set()
    win.wait_window()

    if created:
        parent.destroy()
    return result["region"]


if __name__ == "__main__":
    print(select_region())
