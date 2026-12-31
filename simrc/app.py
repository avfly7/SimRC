"""SimRC: the DJI RC to Liftoff window and tray icon around bridge.py.

    pythonw app.py --launch-liftoff     what the desktop shortcut runs
    python  app.py                      window only, does not start Liftoff
    add --record                        to save stick readings to data/flights (for bug reports)

Close the window and the app keeps running in the tray (by the clock).
Right-click the tray icon to quit. With --launch-liftoff the app closes by
itself when Liftoff closes.

Shapes are pre-drawn with Pillow (smooth edges); text and live parts are drawn on a
Tk canvas.
"""
import argparse
import copy
import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

from bridge import (BUTTONS, DEFAULT_CONFIG, LIFTOFF_ACTIONS, LIFTOFF_APPID, Bridge, liftoff_running,
                    load_config, log, save_config, setup_logging, single_instance)

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")
ICON_ICO = os.path.join(ASSETS, "icon.ico")
LOGO_PNG = os.path.join(ASSETS, "logo.png")
SHOW_EVENT = "Local\\RM330LiftoffShow"
APP_BRAND = "SimRC"
APP_NAME = f"{APP_BRAND} \u00b7 DJI RC \u2192 Liftoff"

C = {
    "bg": "#0d1012", "title": "#15181b", "card": "#191d20", "card_line": "#272c30", "sep": "#2a3034",
    "box": "#101416", "grid": "#1b2023", "grid_mid": "#283033", "bracket": "#9aa3a6",
    "track": "#343c3f", "field": "#1e2326", "field_line": "#353f41", "field_hover": "#56636a",
    "text": "#e8ecec", "label": "#c3cacc", "muted": "#8d989b", "dim": "#626c70",
    "mint": "#80efca", "mint_hover": "#a9f6dc", "game": "#20efa6", "raw": "#899a9c",
    "zone": "#17332b", "zone_line": "#2c5a4c", "on_mint": "#0f1f1a",
    "amber": "#f5b642", "amber_deep": "#3a2d17", "red": "#ff536c", "red_deep": "#3d1c22",
}
W, H = 976, 562          # client size at 100% Windows scaling
HINT = "Close this window to keep it running in the tray. Changes save automatically."

AXES = [("Throttle", "left_v"), ("Yaw", "left_h"), ("Pitch", "right_v"), ("Roll", "right_h")]
DIALS = [("Left dial", "\u2190", "left_dial_down"), ("Left dial", "\u2192", "left_dial_up"),
         ("Right dial", "\u2190", "right_dial_down"), ("Right dial", "\u2192", "right_dial_up")]
ACTION_NAMES = [name for name, _ in LIFTOFF_ACTIONS]
NAME_TO_BUTTON = dict(LIFTOFF_ACTIONS)
BUTTON_TO_NAME = {button: name for name, button in LIFTOFF_ACTIONS if button}

# layout (client pixels at 100% scaling)
LEFT_CARD = (18, 67, 521, 502)
RIGHT_CARD = (537, 67, 956, 502)
BOXES = {"left": (58, 132, 246, 320), "right": (294, 132, 482, 320)}
DIAL_Y = {"left": 380, "right": 438}
DIAL_X = (136, 501)
TAB_X = (555, 938)
DIVIDERS = (357, 628, 860)     # the first divider sits just after the brand name

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateEventW.restype = ctypes.c_void_p
k32.OpenEventW.restype = ctypes.c_void_p
k32.SetEvent.argtypes = [ctypes.c_void_p]
k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

u32 = ctypes.WinDLL("user32", use_last_error=True)
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
u32.EnumWindows.argtypes = [EnumWindowsProc, ctypes.c_void_p]
u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
u32.GetForegroundWindow.restype = ctypes.c_void_p
u32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
u32.GetWindow.restype = ctypes.c_void_p
for _name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
    getattr(u32, _name).argtypes = [ctypes.c_void_p]
u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]


def window_pid(hwnd):
    pid = ctypes.c_ulong()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def foreground_pid():
    hwnd = u32.GetForegroundWindow()
    return window_pid(hwnd) if hwnd else None


def focus_process(pid):
    """Bring a process's main window to the front. Works while SimRC is the foreground app."""
    found = []

    def each(hwnd, _):
        if u32.IsWindowVisible(hwnd) and not u32.GetWindow(hwnd, 4) and window_pid(hwnd) == pid:   # 4 = GW_OWNER
            found.append(hwnd)
            return False
        return True
    u32.EnumWindows(EnumWindowsProc(each), None)
    if not found:
        return False
    if u32.IsIconic(found[0]):
        u32.ShowWindow(found[0], 9)   # SW_RESTORE
    return bool(u32.SetForegroundWindow(found[0]))


def rgb(h, a=255):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)


def mix(a, b, f):
    ra, rb = rgb(a), rgb(b)
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * f) for x, y in zip(ra[:3], rb[:3]))


def signed(v):
    return f"{v:+.2f}".replace("-", "\u2212")


def tray_image(state):
    from PIL import Image
    path = os.path.join(ASSETS, f"tray_{state}.png")
    return Image.open(path if os.path.exists(path) else LOGO_PNG)


# --- drawing with Pillow ------------------------------------------------------
class Painter:
    """Draws at a higher resolution and scales down, so edges come out smooth."""
    SS = 3

    def __init__(self, scale):
        self.scale = scale
        self.cache = {}

    def canvas(self, w, h, fill=(0, 0, 0, 0)):
        from PIL import Image, ImageDraw
        k = self.scale * self.SS
        img = Image.new("RGBA", (max(1, round(w * k)), max(1, round(h * k))), fill)
        return img, ImageDraw.Draw(img), k

    def finish(self, img, w, h):
        from PIL import Image, ImageTk
        out = img.resize((max(1, round(w * self.scale)), max(1, round(h * self.scale))), Image.LANCZOS)
        return ImageTk.PhotoImage(out)

    def rr(self, w, h, r, fill, outline=None, width=1.0):
        key = ("rr", w, h, r, fill, outline, width)
        if key not in self.cache:
            img, d, k = self.canvas(w, h)
            d.rounded_rectangle([0, 0, w * k - 1, h * k - 1], radius=r * k, fill=rgb(fill),
                                outline=rgb(outline) if outline else None, width=max(1, round(width * k)))
            self.cache[key] = self.finish(img, w, h)
        return self.cache[key]

    def dot(self, r, fill, ring=None, ring_r=0, ring_w=1.5, halo=None, halo_r=0):
        key = ("dot", r, fill, ring, ring_r, ring_w, halo, halo_r)
        if key not in self.cache:
            size = 2 * max(r, ring_r + ring_w, halo_r) + 2
            img, d, k = self.canvas(size, size)
            c = size * k / 2
            if halo:
                d.ellipse([c - halo_r * k, c - halo_r * k, c + halo_r * k, c + halo_r * k], fill=rgb(halo))
            if ring:
                d.ellipse([c - ring_r * k, c - ring_r * k, c + ring_r * k, c + ring_r * k], outline=rgb(ring), width=round(ring_w * k))
            d.ellipse([c - r * k, c - r * k, c + r * k, c + r * k], fill=rgb(fill))
            self.cache[key] = self.finish(img, size, size)
        return self.cache[key]

    def toggle(self, on):
        key = ("toggle", on)
        if key not in self.cache:
            w, h = 30, 18
            img, d, k = self.canvas(w, h)
            d.rounded_rectangle([0, 0, w * k - 1, h * k - 1], radius=h * k / 2, fill=rgb(C["mint"] if on else C["track"]))
            cx = (w - 9) * k if on else 9 * k
            d.ellipse([cx - 6.5 * k, h * k / 2 - 6.5 * k, cx + 6.5 * k, h * k / 2 + 6.5 * k], fill=rgb(C["on_mint"] if on else C["text"]))
            self.cache[key] = self.finish(img, w, h)
        return self.cache[key]

    def radio(self, on):
        key = ("radio", on)
        if key not in self.cache:
            size = 20
            img, d, k = self.canvas(size, size)
            c = size * k / 2
            col = rgb(C["mint"] if on else C["muted"])
            d.ellipse([c - 8 * k, c - 8 * k, c + 8 * k, c + 8 * k], outline=col, width=round(1.6 * k))
            if on:
                d.ellipse([c - 4 * k, c - 4 * k, c + 4 * k, c + 4 * k], fill=col)
            self.cache[key] = self.finish(img, size, size)
        return self.cache[key]

    def background(self, threshold, dividers):
        img, d, k = self.canvas(W, H, rgb(C["bg"]))
        K = lambda *v: [x * k for x in v]

        def card(box):
            d.rounded_rectangle(K(*box), radius=10 * k, fill=rgb(C["card"]), outline=rgb(C["card_line"]), width=round(1 * k))

        for x in dividers:
            d.line(K(x, 21, x, 45), fill=rgb(C["sep"]), width=round(1 * k))
        card(LEFT_CARD)
        card(RIGHT_CARD)
        for y in (115, 360):
            d.line(K(39, y, 501, y), fill=rgb(C["sep"]), width=round(1 * k))
        # legend
        d.ellipse(K(337, 89, 345, 97), fill=rgb(C["raw"]))
        d.ellipse(K(394, 89, 402, 97), fill=rgb(C["game"]))
        d.rectangle(K(452, 89, 460, 97), fill=rgb(C["zone_line"]))
        # stick boxes
        for x0, y0, x1, y1 in BOXES.values():
            d.rectangle(K(x0, y0, x1, y1), fill=rgb(C["box"]))
            for i in range(1, 8):
                gx = x0 + (x1 - x0) * i / 8
                gy = y0 + (y1 - y0) * i / 8
                col = rgb(C["grid_mid"] if i == 4 else C["grid"])
                d.line(K(gx, y0, gx, y1), fill=col, width=round(1 * k))
                d.line(K(x0, gy, x1, gy), fill=col, width=round(1 * k))
            L = 12
            for cx, cy, sx, sy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
                d.line(K(cx, cy, cx + sx * L, cy), fill=rgb(C["bracket"]), width=round(1.6 * k))
                d.line(K(cx, cy, cx, cy + sy * L), fill=rgb(C["bracket"]), width=round(1.6 * k))
        # dial tracks and their thresholds
        x0, x1 = DIAL_X
        mid = (x0 + x1) / 2
        for y in DIAL_Y.values():
            d.rounded_rectangle(K(x0, y - 4, x1, y + 4), radius=4 * k, fill=rgb(C["track"]))
            for sign in (-1, 1):
                tx = mid + sign * threshold * (x1 - x0) / 2
                d.line(K(tx, y - 9, tx, y + 9), fill=rgb(C["bracket"]), width=round(1.5 * k))
        # tab base line
        d.line(K(TAB_X[0], 118, TAB_X[1], 118), fill=rgb(C["sep"]), width=round(1 * k))
        return self.finish(img, W, H)

    def overlay(self, kind):
        """The left card's 'no live input' picture: faint boxes and a round badge with an icon."""
        x0, y0, x1, y1 = LEFT_CARD
        w, h = x1 - x0 - 2, y1 - y0 - 2
        img, d, k = self.canvas(w, h, rgb(C["card"]))
        K = lambda *v: [x * k for x in v]
        ox, oy = x0 + 1, y0 + 1
        for bx0, by0, bx1, by1 in BOXES.values():
            bx0, by0, bx1, by1 = bx0 - ox, by0 - oy + 20, bx1 - ox, by1 - oy + 20
            d.rectangle(K(bx0, by0, bx1, by1), outline=rgb("#20262a"), width=round(1 * k))
            d.line(K((bx0 + bx1) / 2, by0, (bx0 + bx1) / 2, by1), fill=rgb("#1d2326"), width=round(1 * k))
            d.line(K(bx0, (by0 + by1) / 2, bx1, (by0 + by1) / 2), fill=rgb("#1d2326"), width=round(1 * k))
        cx, cy = 270 - ox, 228 - oy
        deep, col = (C["amber_deep"], C["amber"]) if kind == "waiting" else (C["red_deep"], C["red"])
        d.rectangle(K(cx - 70, cy - 42, cx + 70, cy + 42), fill=rgb(C["card"]))
        d.ellipse(K(cx - 32, cy - 32, cx + 32, cy + 32), fill=rgb(deep))
        lw = round(2.6 * k)
        if kind == "error":
            d.line(K(cx, cy - 14, cx, cy + 5), fill=rgb(col), width=round(3.2 * k))
            d.ellipse(K(cx - 2.2, cy + 10, cx + 2.2, cy + 14.4), fill=rgb(col))
        else:
            # a plug: two prongs, a rounded body and its cable
            for px_ in (cx - 6, cx + 6):
                d.line(K(px_, cy - 15, px_, cy - 7), fill=rgb(col), width=lw)
            d.rounded_rectangle(K(cx - 11, cy - 7, cx + 11, cy + 5), radius=5 * k, outline=rgb(col), width=lw)
            d.line(K(cx, cy + 5, cx, cy + 15), fill=rgb(col), width=lw)
            if kind == "lost":
                d.line(K(cx - 17, cy + 15, cx + 17, cy - 17), fill=rgb(deep), width=round(6 * k))
                d.line(K(cx - 17, cy + 15, cx + 17, cy - 17), fill=rgb(col), width=lw)
        return self.finish(img, w, h)


# --- controls drawn on the canvas ----------------------------------------------
class Control:
    count = 0

    def __init__(self, ui, page):
        Control.count += 1
        self.ui, self.cv, self.page = ui, ui.cv, page
        self.tag = f"ctl{Control.count}"
        self.tags = (self.tag, f"page_{page}") if page else (self.tag,)

    def bind(self, event, fn):
        self.cv.tag_bind(self.tag, event, fn)

    def hoverable(self):
        self.bind("<Enter>", lambda _e: (self.cv.configure(cursor="hand2"), self.hover(True)))
        self.bind("<Leave>", lambda _e: (self.cv.configure(cursor=""), self.hover(False)))

    def hover(self, on):
        pass


class Slider(Control):
    def __init__(self, ui, page, x0, x1, y, lo, hi, step, value, unit, on_change, value_x=933):
        super().__init__(ui, page)
        p, cv = ui.px, self.cv
        self.x0, self.x1, self.y = p(x0), p(x1), p(y)
        self.lo, self.hi, self.step, self.unit, self.on_change = lo, hi, step, unit, on_change
        cv.create_rectangle(self.x0 - p(8), self.y - p(10), self.x1 + p(8), self.y + p(10), fill=C["card"], outline="", tags=self.tags)
        cv.create_rectangle(self.x0, self.y - p(2), self.x1, self.y + p(2), fill=C["track"], outline="", tags=self.tags)
        self.fill = cv.create_rectangle(self.x0, self.y - p(2), self.x0, self.y + p(2), fill=C["mint"], outline="", tags=self.tags)
        self.knob = cv.create_image(self.x0, self.y, image=ui.paint.dot(6.5, C["mint"]), tags=self.tags)
        self.text = cv.create_text(p(value_x), self.y, text="", anchor="e", font=ui.f_body, fill=C["text"], tags=self.tags)
        self.bind("<Button-1>", self.drag)
        self.bind("<B1-Motion>", self.drag)
        self.hoverable()
        self.value = None
        self.set(value, False)

    def wheel(self, delta):
        self.set(self.value + (self.step if delta > 0 else -self.step), True)

    def hover(self, on):
        self.ui.hovered_slider = self if on else None
        img = self.ui.paint.dot(6.5, C["mint_hover"], halo="#25453b", halo_r=11) if on else self.ui.paint.dot(6.5, C["mint"])
        self.cv.itemconfigure(self.knob, image=img)

    def drag(self, event):
        f = (event.x - self.x0) / max(1, self.x1 - self.x0)
        self.set(self.lo + max(0.0, min(1.0, f)) * (self.hi - self.lo), True)

    def set(self, value, notify):
        value = max(self.lo, min(self.hi, round(value / self.step) * self.step))
        if isinstance(self.step, int):
            value = int(value)
        changed = value != self.value
        self.value = value
        x = self.x0 + (value - self.lo) / (self.hi - self.lo) * (self.x1 - self.x0)
        p = self.ui.px
        self.cv.coords(self.fill, self.x0, self.y - p(2), x, self.y + p(2))
        self.cv.coords(self.knob, x, self.y)
        self.cv.itemconfigure(self.text, text=f"{value}{self.unit}")
        if notify and changed:
            self.on_change(value)


class Toggle(Control):
    def __init__(self, ui, page, x, y, label, value, on_change):
        super().__init__(ui, page)
        p, cv = ui.px, self.cv
        self.on_change = on_change
        cv.create_text(p(x - 30), p(y), text=label, anchor="e", font=ui.f_small, fill=C["muted"], tags=self.tags)
        self.item = cv.create_image(p(x), p(y), image=ui.paint.toggle(False), tags=self.tags)
        self.bind("<Button-1>", lambda _e: self.set(not self.value, True))
        self.hoverable()
        self.value = None
        self.set(value, False)

    def set(self, value, notify):
        self.value = bool(value)
        self.cv.itemconfigure(self.item, image=self.ui.paint.toggle(self.value))
        if notify:
            self.on_change(self.value)


class Dropdown(Control):
    def __init__(self, ui, page, x0, x1, y, value, options, on_change):
        super().__init__(ui, page)
        p, cv = ui.px, self.cv
        self.w = x1 - x0
        self.x0, self.y0, self.y1 = p(x0), p(y - 17), p(y + 17)
        self.options, self.on_change = options, on_change
        self.box = cv.create_image(self.x0, self.y0, anchor="nw", image=self.image(False), tags=self.tags)
        self.text = cv.create_text(p(x0 + 9), p(y), text="", anchor="w", font=ui.f_field, fill=C["text"], tags=self.tags)
        cx = p(x1 - 15)
        cv.create_line(cx - p(4), p(y - 2), cx, p(y + 2), cx + p(4), p(y - 2), fill=C["muted"], width=p(1.5), tags=self.tags)
        self.room = p(self.w - 30)
        self.bind("<Button-1>", self.open)
        self.hoverable()
        self.set(value)

    def image(self, hover):
        return self.ui.paint.rr(self.w, 34, 6, C["field"], C["field_hover"] if hover else C["field_line"], 1)

    def hover(self, on):
        self.cv.itemconfigure(self.box, image=self.image(on))

    def set(self, value):
        self.value = value
        font, text = self.ui.f_field, value
        while font.measure(text) > self.room and len(text) > 3:
            text = text[:-2] + "\u2026"
        self.cv.itemconfigure(self.text, text=text, fill=C["muted"] if value == "Nothing" else C["text"])

    def open(self, _event):
        menu = tk.Menu(self.cv, tearoff=0, font=self.ui.f_body, bg=C["field"], fg=C["text"], bd=0,
                       activebackground=C["mint"], activeforeground=C["on_mint"], relief="flat")
        for name in self.options:
            menu.add_command(label=("\u2713  " if name == self.value else "     ") + name, command=lambda n=name: self.pick(n))
        menu.tk_popup(self.cv.winfo_rootx() + int(self.x0), self.cv.winfo_rooty() + int(self.y1) + 2)

    def pick(self, name):
        if name != self.value:
            self.set(name)
            self.on_change(name)


class RadioCard(Control):
    W, H = 383, 88

    def __init__(self, ui, page, x, y, title, note, group, value):
        super().__init__(ui, page)
        p, cv = ui.px, self.cv
        self.group, self.value, self.hovered = group, value, False
        self.box = cv.create_image(p(x), p(y), anchor="nw", image=self.image(), tags=self.tags)
        self.ring = cv.create_image(p(x + 24), p(y + 26), image=ui.paint.radio(False), tags=self.tags)
        cv.create_text(p(x + 44), p(y + 26), text=title, anchor="w", font=ui.f_head, fill=C["text"], tags=self.tags)
        cv.create_text(p(x + 44), p(y + 42), text=note, anchor="nw", font=ui.f_small, fill=C["muted"],
                       width=p(self.W - 64), tags=self.tags)
        self.bind("<Button-1>", lambda _e: group.select(self))
        self.hoverable()

    def image(self):
        selected = self.group.selected is self
        if selected:
            return self.ui.paint.rr(self.W, self.H, 10, "#1b2925", C["mint"], 1.5)
        return self.ui.paint.rr(self.W, self.H, 10, C["field"], C["field_hover"] if self.hovered else C["field_line"], 1)

    def hover(self, on):
        self.hovered = on
        self.refresh()

    def refresh(self):
        self.cv.itemconfigure(self.box, image=self.image())
        self.cv.itemconfigure(self.ring, image=self.ui.paint.radio(self.group.selected is self))


class RadioGroup:
    def __init__(self, on_change):
        self.cards, self.selected, self.on_change = [], None, on_change

    def select(self, card, notify=True):
        self.selected = card
        for c in self.cards:
            c.refresh()
        if notify:
            self.on_change(card.value)


class Button(Control):
    def __init__(self, ui, x0, y0, x1, y1, text, command):
        super().__init__(ui, None)
        p, cv = ui.px, self.cv
        self.w, self.h = x1 - x0, y1 - y0
        self.primary, self.hovered = False, False
        self.box = cv.create_image(p(x0), p(y0), anchor="nw", image=self.image(), tags=self.tags)
        self.label = cv.create_text(p((x0 + x1) / 2), p((y0 + y1) / 2), text=text, font=ui.f_button, fill=C["text"], tags=self.tags)
        self.bind("<Button-1>", lambda _e: command())
        self.hoverable()

    def image(self):
        paint = self.ui.paint
        if self.primary:
            return paint.rr(self.w, self.h, 7, C["mint_hover"] if self.hovered else C["mint"])
        return paint.rr(self.w, self.h, 7, C["card"], C["mint"] if self.hovered else C["field_line"], 1)

    def hover(self, on):
        self.hovered = on
        self.cv.itemconfigure(self.box, image=self.image())

    def set_primary(self, primary):
        if primary != self.primary:
            self.primary = primary
            self.cv.itemconfigure(self.box, image=self.image())
            self.cv.itemconfigure(self.label, fill=C["on_mint"] if primary else C["text"])


class Link(Control):
    def __init__(self, ui, page, x, y, text, command):
        super().__init__(ui, page)
        self.item = self.cv.create_text(ui.px(x), ui.px(y), text=text, anchor="e", font=ui.f_small, fill=C["muted"], tags=self.tags)
        self.bind("<Button-1>", lambda _e: command())
        self.hoverable()

    def hover(self, on):
        self.cv.itemconfigure(self.item, fill=C["mint"] if on else C["muted"])


# --- the app ------------------------------------------------------------------
class App:
    def __init__(self, args):
        self.args = args
        self.config = load_config()
        self.bridge = Bridge(copy.deepcopy(self.config), self.config.get("profile", "full"))
        self.bridge.quiet = True
        self.requests = queue.Queue()
        self.pad_error = None
        self.tray = None
        self.tray_state = None
        self.told_about_tray = False
        self.save_pending = None
        self.last_press = ("", 0.0)
        self.notice = ("", 0.0)
        self.handed_focus = False
        self.started = time.monotonic()
        self.quitting = False
        self.page = "Sticks"
        self.view = None
        self.controls = []

        self.root = tk.Tk()
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        self.root.title(APP_BRAND)
        self.root.configure(bg=C["bg"])
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(ICON_ICO)
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.paint = Painter(self.scale)
        self.fonts()
        self.cv = tk.Canvas(self.root, width=self.px(W), height=self.px(H), highlightthickness=0, bd=0, bg=C["bg"])
        self.cv.pack()
        self.hovered_slider = None
        self.cv.bind("<MouseWheel>", lambda e: self.hovered_slider and self.hovered_slider.wheel(e.delta))
        self.build()
        self.root.update_idletasks()
        self.style_title_bar()

    def px(self, value):
        return value * self.scale

    def fonts(self):
        fam = set(tkfont.families())
        pick = lambda *names: next((n for n in names if n in fam), "Segoe UI")
        display = pick("Segoe UI Variable Display", "Segoe UI")
        display_semi = pick("Segoe UI Variable Display Semib", "Segoe UI Semibold")
        text = pick("Segoe UI Variable Text", "Segoe UI")
        text_semi = pick("Segoe UI Variable Text Semibold", "Segoe UI Semibold")
        mono = pick("Cascadia Mono", "Consolas")
        F = lambda family, size, weight="normal": tkfont.Font(family=family, size=size, weight=weight)
        self.f_brand = F(display, 20, "bold")
        self.f_sub = F(text, 10)
        self.f_status = F(text_semi, 10)
        self.f_head = F(display_semi, 11)
        self.f_tab = F(text_semi, 11)
        self.f_body = F(text, 10)
        self.f_field = F(text, 9)
        self.f_small = F(text, 9)
        self.f_button = F(text_semi, 10)
        self.f_mono = F(mono, 9)
        self.f_mono_head = F(mono, 8)
        self.f_value = F(mono, 11)
        self.f_banner = F(display_semi, 16)

    def style_title_bar(self):
        """Dark title bar in the app's colours (Windows 11)."""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            dwm = ctypes.windll.dwmapi
            for attr, value in ((20, 1), (35, 0x001B1815), (36, 0x00ECECE8), (34, 0x00302C27)):
                v = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
        except Exception:  # noqa: BLE001
            pass

    # --- layout -----------------------------------------------------------
    def build(self):
        from PIL import Image, ImageTk
        cv, p = self.cv, self.px
        # the name in two colours: "Sim" in white, "RC" in the accent green
        brand_parts = ((APP_BRAND[:-2], C["text"]), (APP_BRAND[-2:], C["mint"]))
        brand_end = 79 + sum(self.f_brand.measure(text) for text, _ in brand_parts) / self.scale
        first = round(brand_end + 14)
        self.bg_image = self.paint.background(self.config.get("dial_threshold", 0.7), (first,) + DIVIDERS)
        cv.create_image(0, 0, image=self.bg_image, anchor="nw")
        logo = Image.open(LOGO_PNG).resize((round(p(48)), round(p(48))), Image.LANCZOS)
        self.logo_image = ImageTk.PhotoImage(logo)
        cv.create_image(p(20), p(33), image=self.logo_image, anchor="w")
        x = p(79)
        for text, colour in brand_parts:
            cv.create_text(x, p(33), text=text, anchor="w", font=self.f_brand, fill=colour)
            x += self.f_brand.measure(text)
        cv.create_text(p(first + 14), p(33), text="DJI RC \u2192 Liftoff", anchor="w", font=self.f_sub, fill=C["label"])
        self.bars = [cv.create_rectangle(p(371 + i * 5), p(39 - h), p(374 + i * 5), p(39), fill=C["dim"], outline="")
                     for i, h in enumerate((4, 6, 9, 12))]
        self.remote_text = cv.create_text(p(394), p(33), text="", anchor="w", font=self.f_status, fill=C["text"])
        self.liftoff_dot = cv.create_image(p(647), p(33), image=self.paint.dot(4, C["dim"]))
        self.liftoff_text = cv.create_text(p(659), p(33), text="", anchor="w", font=self.f_status, fill=C["text"])
        self.rec_text = cv.create_text(p(875), p(33), text="", anchor="w", font=self.f_mono, fill=C["red"])
        self.build_live()
        self.build_tabs()
        self.build_pages()
        self.hint_text = cv.create_text(p(19), p(532), text=HINT, anchor="w", font=self.f_small, fill=C["muted"])
        self.launch_button = Button(self, 731, 515, 874, 549, "Launch Liftoff", self.launch_liftoff)
        Button(self, 885, 515, 956, 549, "Quit", self.quit)

    def build_live(self):
        cv, p = self.cv, self.px
        live = ("live",)
        cv.create_text(p(39), p(93), text="Live inputs", anchor="w", font=self.f_head, fill=C["text"], tags=live)
        for x, text in ((351, "Raw"), (408, "Game"), (466, "Zone")):
            cv.create_text(p(x), p(93), text=text, anchor="w", font=self.f_small, fill=C["label"], tags=live)
        self.wells = {}
        for name, (x0, y0, x1, y1) in BOXES.items():
            band_x = cv.create_rectangle(0, 0, 0, 0, fill=C["zone"], outline="", tags=live)
            band_y = cv.create_rectangle(0, 0, 0, 0, fill=C["zone"], outline="", tags=live)
            line_x = cv.create_line(p((x0 + x1) / 2), p(y0), p((x0 + x1) / 2), p(y1), fill=C["zone_line"], tags=live)
            line_y = cv.create_line(p(x0), p((y0 + y1) / 2), p(x1), p((y0 + y1) / 2), fill=C["zone_line"], tags=live)
            raw = cv.create_image(0, 0, image=self.paint.dot(6, C["raw"]), tags=live)
            game = cv.create_image(0, 0, image=self.paint.dot(6, C["game"], ring=C["game"], ring_r=11, ring_w=1.3), tags=live)
            if name == "left":
                labels = (("THR", x0 + 14, "w"), ("YAW", x0 + 105, "w"))
                values = ((x0 + 42, "w"), (x1, "e"))
            else:
                labels = (("PITCH", x0, "w"), ("ROLL", x0 + 105, "w"))
                values = ((x0 + 42, "w"), (x1, "e"))
            for text, x, anchor in labels:
                cv.create_text(p(x), p(339), text=text, anchor=anchor, font=self.f_mono, fill=C["label"], tags=live)
            nums = [cv.create_text(p(x), p(339), text="", anchor=anchor, font=self.f_value, fill=C["game"], tags=live)
                    for x, anchor in values]
            self.wells[name] = dict(box=(p(x0), p(y0), p(x1), p(y1)), band_x=band_x, band_y=band_y,
                                    line_x=line_x, line_y=line_y, raw=raw, game=game, nums=nums)
        self.dial_items = {}
        x0, x1 = DIAL_X
        for name, title in (("left", "LEFT DIAL"), ("right", "RIGHT DIAL")):
            y = DIAL_Y[name]
            cv.create_text(p(39), p(y), text=title, anchor="w", font=self.f_mono, fill=C["label"], tags=live)
            fill = cv.create_rectangle(0, 0, 0, 0, fill=C["mint"], outline="", tags=live)
            marker = cv.create_rectangle(0, 0, 0, 0, fill=C["text"], outline="", tags=live)
            lab_l = cv.create_text(p(x0), p(y + 13), text="", anchor="nw", font=self.f_small, fill=C["label"], width=p(170), tags=live)
            lab_r = cv.create_text(p(x1), p(y + 13), text="", anchor="ne", font=self.f_small, fill=C["label"], width=p(170),
                                   justify="right", tags=live)
            self.dial_items[name] = dict(y=y, fill=fill, marker=marker, lab_l=lab_l, lab_r=lab_r)
        self.toast = cv.create_text(p((x0 + x1) / 2), p(490), text="", font=self.f_mono, fill=C["mint"], tags=live)
        self.overlays = {kind: self.paint.overlay(kind) for kind in ("waiting", "lost", "error")}
        self.overlay = cv.create_image(p(LEFT_CARD[0] + 1), p(LEFT_CARD[1] + 1), anchor="nw", image=self.overlays["waiting"], state="hidden")
        self.overlay_head = cv.create_text(p(270), p(266), text="", font=self.f_banner, fill=C["amber"], state="hidden")
        self.overlay_sub = cv.create_text(p(270), p(296), text="", font=self.f_body, fill=C["text"], state="hidden", width=p(440), justify="center")
        self.refresh_live_static()

    def build_tabs(self):
        cv, p = self.cv, self.px
        x0, x1 = TAB_X
        seg = (x1 - x0) / 3
        self.tabs = {}
        for i, name in enumerate(("Sticks", "Dials", "Throttle")):
            sx = x0 + i * seg
            tag = f"tab_{name}"
            cv.create_rectangle(p(sx), p(74), p(sx + seg), p(116), fill=C["card"], outline="", tags=(tag,))
            text = cv.create_text(p(sx + seg / 2), p(93), text=name, font=self.f_tab, fill=C["label"], tags=(tag,))
            line = cv.create_rectangle(p(sx), p(116), p(sx + seg), p(119), fill=C["mint"], outline="", state="hidden")
            cv.tag_bind(tag, "<Button-1>", lambda _e, n=name: self.show_page(n))
            cv.tag_bind(tag, "<Enter>", lambda _e, n=name: (cv.configure(cursor="hand2"), self.tab_hover(n, True)))
            cv.tag_bind(tag, "<Leave>", lambda _e, n=name: (cv.configure(cursor=""), self.tab_hover(n, False)))
            self.tabs[name] = (text, line)

    def tab_hover(self, name, on):
        if name != self.page:
            self.cv.itemconfigure(self.tabs[name][0], fill=C["text"] if on else C["label"])

    def show_page(self, name):
        self.page = name
        for n, (text, line) in self.tabs.items():
            active = n == name
            self.cv.itemconfigure(text, fill=C["mint"] if active else C["label"])
            self.cv.itemconfigure(line, state="normal" if active else "hidden")
            self.cv.itemconfigure(f"page_{n}", state="normal" if active else "hidden")

    def build_pages(self, only=None):
        self.controls = [c for c in self.controls if only and c.page != only]
        for name, builder in (("Sticks", self.page_sticks), ("Dials", self.page_dials), ("Throttle", self.page_throttle)):
            if only and name != only:
                continue
            self.cv.delete(f"page_{name}")
            builder(name)
        self.show_page(self.page)

    def add(self, control):
        self.controls.append(control)
        return control

    def page_sticks(self, page):
        cv, p = self.cv, self.px
        t = (f"page_{page}",)
        for i, (title, key) in enumerate(AXES):
            y = 142 + i * 92
            cfg = self.config["axes"][key]
            cv.create_text(p(559), p(y), text=title, anchor="w", font=self.f_head, fill=C["text"], tags=t)
            self.add(Toggle(self, page, 919, y, "Invert", cfg.get("invert", False), lambda v, k=key: self.set_axis(k, "invert", bool(v))))
            rows = (("Deadzone", "deadzone", 0, 15, 1, "%", round(cfg.get("deadzone", 0) * 100), lambda v: round(v / 100.0, 3)),
                    ("Smoothing", "smooth_ms", 0, 80, 5, " ms", int(cfg.get("smooth_ms", 0)), int))
            for j, (label, field, lo, hi, step, unit, val, conv) in enumerate(rows):
                ry = y + 26 + j * 24
                cv.create_text(p(559), p(ry), text=label, anchor="w", font=self.f_body, fill=C["label"], tags=t)
                self.add(Slider(self, page, 652, 862, ry, lo, hi, step, val, unit,
                                lambda v, k=key, f=field, c=conv: self.set_axis(k, f, c(v))))
            if i < 3:
                cv.create_line(p(555), p(y + 72), p(938), p(y + 72), fill=C["sep"], tags=t)
        self.add(Link(self, page, 938, 488, "Reset to recommended", lambda: self.reset_page("Sticks")))

    def page_dials(self, page):
        cv, p = self.cv, self.px
        t = (f"page_{page}",)
        thr = round(self.config.get("dial_threshold", 0.7) * 100)
        cv.create_text(p(559), p(146), text=f"Past {thr}%, release early to flick or stay past the line to hold.",
                       anchor="w", font=self.f_small, fill=C["label"], tags=t)
        cv.create_text(p(559), p(182), text="Hold after", anchor="w", font=self.f_head, fill=C["text"], tags=t)
        self.add(Slider(self, page, 652, 862, 182, 300, 1200, 50, int(self.config.get("hold_ms", 600)), " ms",
                        lambda v: self.set_top("hold_ms", int(v))))
        cv.create_line(p(555), p(210), p(938), p(210), fill=C["sep"], tags=t)
        for x, text in ((559, "DIRECTION"), (652, "FLICK ACTION"), (800, "HOLD ACTION")):
            cv.create_text(p(x), p(232), text=text, anchor="w", font=self.f_mono_head, fill=C["muted"], tags=t)
        gestures = self.current_gestures()
        for i, (title, arrow, key) in enumerate(DIALS):
            y = 268 + i * 47
            cv.create_text(p(559), p(y), text=title, anchor="w", font=self.f_body, fill=C["text"], tags=t)
            cv.create_text(p(559) + self.f_body.measure(title) + p(8), p(y), text=arrow, anchor="w", font=self.f_body, fill=C["mint"], tags=t)
            for x0, x1, part in ((643, 783, "flick"), (791, 938, "hold")):
                self.add(Dropdown(self, page, x0, x1, y, BUTTON_TO_NAME.get(gestures[key][part], "Nothing"), ACTION_NAMES,
                                  lambda name, k=key, pt=part: self.set_dial(k, pt, name)))
        cv.create_text(p(559), p(446), text="Matching actions start immediately and stay on while held.",
                       anchor="w", font=self.f_small, fill=C["muted"], tags=t)
        cv.create_text(p(559), p(466), text="Uses Liftoff\u2019s standard Xbox controller bindings.",
                       anchor="w", font=self.f_small, fill=C["muted"], tags=t)
        self.add(Link(self, page, 938, 490, "Reset to recommended", lambda: self.reset_page("Dials")))

    def page_throttle(self, page):
        cv, p = self.cv, self.px
        t = (f"page_{page}",)
        cv.create_text(p(559), p(146), text="How the left stick\u2019s up and down travel becomes throttle.",
                       anchor="w", font=self.f_small, fill=C["label"], tags=t)
        self.throttle_group = RadioGroup(self.set_profile)
        for i, (value, title, note) in enumerate((
                ("full", "Full travel", "Stick down is zero, middle is half, up is full. Hold the stick down before arming. Best for FPV."),
                ("centerzero", "Centre zero", "Stick at rest is zero, up is full. The lower half does nothing, so you get half the precision."))):
            card = self.add(RadioCard(self, page, 555, 172 + i * 102, title, note, self.throttle_group, value))
            self.throttle_group.cards.append(card)
        current = next((c for c in self.throttle_group.cards if c.value == self.config.get("profile", "full")), self.throttle_group.cards[0])
        self.throttle_group.select(current, notify=False)
        cv.create_text(p(559), p(396), text="\u26a0", anchor="nw", font=self.f_body, fill=C["amber"], tags=t)
        cv.create_text(p(581), p(396), text="Don\u2019t also change throttle settings in Liftoff, or the change is applied twice.",
                       anchor="nw", width=p(350), font=self.f_small, fill=C["amber"], tags=t)
        self.add(Link(self, page, 938, 488, "Reset to recommended", lambda: self.reset_page("Throttle")))

    # --- live view ----------------------------------------------------------
    def refresh_live_static(self):
        cv, p = self.cv, self.px
        axes = self.config["axes"]
        for name, (hx, vy) in (("left", ("left_h", "left_v")), ("right", ("right_h", "right_v"))):
            w = self.wells[name]
            X0, Y0, X1, Y1 = w["box"]
            cx, cy, half = (X0 + X1) / 2, (Y0 + Y1) / 2, (X1 - X0) / 2
            dx = axes[hx].get("deadzone", 0) * half
            dy = axes[vy].get("deadzone", 0) * half
            cv.coords(w["band_x"], cx - dx, Y0, cx + dx, Y1)
            cv.coords(w["band_y"], X0, cy - dy, X1, cy + dy)
            cv.itemconfigure(w["line_x"], state="normal" if dx > 0 else "hidden")
            cv.itemconfigure(w["line_y"], state="normal" if dy > 0 else "hidden")
        g = self.current_gestures()

        def label(key):
            flick, hold = BUTTON_TO_NAME.get(g[key]["flick"], ""), BUTTON_TO_NAME.get(g[key]["hold"], "")
            if flick == hold:
                return flick or "Nothing"
            return "\n".join(x for x in (flick and f"Flick {flick}", hold and f"Hold {hold}") if x)
        for name in ("left", "right"):
            d = self.dial_items[name]
            cv.itemconfigure(d["lab_l"], text=label(f"{name}_dial_down"))
            cv.itemconfigure(d["lab_r"], text=label(f"{name}_dial_up"))

    def set_view(self, view):
        """live, waiting, lost or error."""
        if view == self.view:
            return
        self.view = view
        cv = self.cv
        cv.itemconfigure("live", state="normal" if view == "live" else "hidden")
        if view == "live":
            for item in (self.overlay, self.overlay_head, self.overlay_sub):
                cv.itemconfigure(item, state="hidden")
            self.refresh_live_static()
            return
        head, sub, col = {
            "waiting": ("Waiting for the remote.", "Switch it on and plug its USB cable into the PC.", C["amber"]),
            "lost": ("Signal lost.", "Throttle is held at zero and the sticks are centred until it comes back.", C["red"]),
            "error": ("Virtual controller not available.", "Check that the ViGEm Bus Driver is installed, then reopen the app.", C["red"]),
        }[view]
        cv.itemconfigure(self.overlay, image=self.overlays[view], state="normal")
        cv.itemconfigure(self.overlay_head, text=head, fill=col, state="normal")
        cv.itemconfigure(self.overlay_sub, text=sub, state="normal")

    def update_live(self, now):
        br = self.bridge
        if self.pad_error:
            self.set_view("error")
        elif not br.connected:
            self.set_view("waiting")
        elif br.is_stale:
            self.set_view("lost")
        else:
            self.set_view("live")
        if self.view != "live":
            return
        cv, p = self.cv, self.px
        v = br.last_values
        clamp = lambda q: max(-1.0, min(1.0, q))
        for name, (x, y, rx, ry) in (("left", ("yaw", "throttle", "raw_yaw", "raw_throttle")),
                                     ("right", ("roll", "pitch", "raw_roll", "raw_pitch"))):
            w = self.wells[name]
            X0, Y0, X1, Y1 = w["box"]
            cx, cy, half = (X0 + X1) / 2, (Y0 + Y1) / 2, (X1 - X0) / 2 - p(4)
            ox = clamp(v.get(x, 0.0))
            oy = clamp(v.get(y, -1.0 if y == "throttle" else 0.0))
            rxv, ryv = clamp(v.get(rx, ox)), clamp(v.get(ry, oy))
            cv.coords(w["raw"], cx + rxv * half, cy - ryv * half)
            cv.coords(w["game"], cx + ox * half, cy - oy * half)
            if name == "left":
                thr = max(0.0, (v.get("throttle", -1.0) + 1) / 2) * 100
                texts = (f"{thr:.0f}%", signed(ox))
            else:
                texts = (signed(oy), signed(ox))
            for item, text in zip(w["nums"], texts):
                cv.itemconfigure(item, text=text)
        x0, x1 = p(DIAL_X[0]), p(DIAL_X[1])
        mid = (x0 + x1) / 2
        threshold = self.config.get("dial_threshold", 0.7)
        for name, key in (("left", "left_dial"), ("right", "right_dial")):
            d = self.dial_items[name]
            y = p(d["y"])
            val = clamp(v.get(key, 0.0))
            end = mid + val * (x1 - x0) / 2
            cv.coords(d["fill"], min(mid, end), y - p(4), max(mid, end), y + p(4))
            cv.coords(d["marker"], end - p(1.5), y - p(8), end + p(1.5), y + p(8))
            over = abs(val) > threshold
            cv.itemconfigure(d["lab_l"], fill=C["mint"] if (over and val < 0) else C["label"])
            cv.itemconfigure(d["lab_r"], fill=C["mint"] if (over and val > 0) else C["label"])
        buttons = v.get("buttons", 0)
        names = [BUTTON_TO_NAME[b] for b in BUTTON_TO_NAME if buttons & BUTTONS[b]]
        if names:
            self.last_press = (" + ".join(names), now)
        age = now - self.last_press[1]
        if self.last_press[0] and age < 1.4:
            col = C["mint"] if age < 0.9 else mix(C["mint"], C["card"], (age - 0.9) / 0.5)
            cv.itemconfigure(self.toast, text=self.last_press[0].upper(), fill=col)
        else:
            cv.itemconfigure(self.toast, text="")

    def update_header(self):
        br, cv = self.bridge, self.cv
        if self.pad_error:
            text, col, bars, tray = "Controller error", C["red"], 1, "lost"
        elif br.connected and not br.is_stale:
            text, col, bars, tray = f"Connected, {br.rate:.0f} readings a second", C["game"], 4, "connected"
        elif br.connected:
            text, col, bars, tray = "Signal lost", C["red"], 1, "lost"
        else:
            text, col, bars, tray = "Waiting for remote", C["amber"], 4, "waiting"
        cv.itemconfigure(self.remote_text, text=text, fill=col)
        for i, bar in enumerate(self.bars):
            cv.itemconfigure(bar, fill=col if i < bars else C["track"])
        lift_text, lift_col = {
            "idle": ("Liftoff not running", C["muted"]),
            "waiting_remote": ("Liftoff waiting for the remote", C["amber"]),
            "starting": ("Starting Liftoff", C["amber"]),
            "running": ("Liftoff running", C["game"]),
            "not_found": ("Liftoff not found", C["red"]),
            "closed": ("Liftoff closed", C["muted"]),
            "closed_early": ("Liftoff closed while starting", C["amber"]),
        }.get(br.liftoff_state, ("Liftoff not running", C["muted"]))
        background = (br.liftoff_state == "running" and br.liftoff_pid is not None
                      and foreground_pid() not in (br.liftoff_pid, None))
        if background:
            lift_text, lift_col = "Liftoff in the background", C["amber"]
        cv.itemconfigure(self.liftoff_text, text=lift_text, fill=lift_col)
        cv.itemconfigure(self.liftoff_dot, image=self.paint.dot(4, lift_col))
        if br.recorder is not None:
            cv.itemconfigure(self.rec_text, text="\u25cf REC ON", fill=C["red"])
        else:
            cv.itemconfigure(self.rec_text, text="\u25cb REC OFF", fill=C["muted"])
        self.launch_button.set_primary(br.liftoff_state not in ("running", "starting"))
        text, age = self.notice[0], time.monotonic() - self.notice[1]
        if br.liftoff_state == "closed_early":
            text, age = "Liftoff closed while starting. Click Launch Liftoff to try again.", 0
        elif background and not (text and age < 4):
            text, age = "Liftoff ignores the remote's buttons while it's in the background. Click Liftoff to fly.", 0
        if text and age < 4:
            warn = br.liftoff_state == "closed_early" or (background and age == 0)
            cv.itemconfigure(self.hint_text, text=text, fill=C["amber"] if warn else C["text"])
        else:
            cv.itemconfigure(self.hint_text, text=HINT, fill=C["muted"])
        if self.tray is not None and tray != self.tray_state:
            self.tray_state = tray
            try:
                self.tray.icon = tray_image(tray)
                self.tray.title = f"{APP_BRAND}: {text}"
            except Exception:  # noqa: BLE001
                pass

    # --- settings ---------------------------------------------------------
    def current_gestures(self):
        out = {}
        for _title, _arrow, key in DIALS:
            g = self.config.get("dial_gestures", {}).get(key)
            if g:
                out[key] = {"flick": g.get("flick", ""), "hold": g.get("hold", "")}
            else:
                name = self.config.get("dial_buttons", {}).get(key, "")
                out[key] = {"flick": name, "hold": name}
        return out

    def changed(self):
        self.bridge.apply_config(copy.deepcopy(self.config), self.config.get("profile", "full"))
        self.refresh_live_static()
        if self.save_pending:
            self.root.after_cancel(self.save_pending)
        self.save_pending = self.root.after(500, self.save_now)

    def save_now(self):
        self.save_pending = None
        try:
            save_config(self.config)
        except OSError as exc:
            log.info("Settings could not be saved: %s", exc)

    def set_axis(self, key, field, value):
        if self.config["axes"][key].get(field) != value:
            self.config["axes"][key][field] = value
            self.changed()

    def set_top(self, field, value):
        if self.config.get(field) != value:
            self.config[field] = value
            self.changed()

    def set_dial(self, key, part, action_name):
        gestures = self.current_gestures()
        gestures[key][part] = NAME_TO_BUTTON.get(action_name, "")
        self.config["dial_gestures"] = gestures
        self.changed()

    def set_profile(self, profile):
        if self.config.get("profile") != profile:
            self.config["profile"] = profile
            log.info("Throttle profile changed to %s", profile)
            self.changed()

    def reset_page(self, page):
        d = copy.deepcopy(DEFAULT_CONFIG)
        if page == "Sticks":
            self.config["axes"] = d["axes"]
        elif page == "Dials":
            self.config["dial_gestures"] = d["dial_gestures"]
            self.config["dial_buttons"] = d["dial_buttons"]
            self.config["hold_ms"] = d["hold_ms"]
        else:
            self.config["profile"] = d["profile"]
        log.info("%s settings reset to the recommended values", page)
        self.changed()
        self.build_pages(only=page)

    # --- tray and window ----------------------------------------------------
    def start_tray(self):
        try:
            import pystray
        except Exception as exc:  # noqa: BLE001
            log.info("Tray icon not available: %s", exc)
            return
        menu = pystray.Menu(
            pystray.MenuItem("Show window", lambda: self.requests.put("show"), default=True),
            pystray.MenuItem("Launch Liftoff", lambda: self.requests.put("launch")),
            pystray.MenuItem("Quit", lambda: self.requests.put("quit")))
        self.tray = pystray.Icon("DJIRCLiftoff", tray_image("waiting"), APP_BRAND, menu)
        self.tray.run_detached()

    def hide_to_tray(self):
        if self.tray is None:
            self.quit()
            return
        self.root.withdraw()
        if not self.told_about_tray:
            self.told_about_tray = True
            try:
                self.tray.notify("Still running in the tray. Right-click the icon to quit.", APP_BRAND)
            except Exception:  # noqa: BLE001
                pass

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def watch_show_requests(self):
        handle = k32.CreateEventW(None, False, False, SHOW_EVENT)
        while not self.bridge.stop.is_set():
            if k32.WaitForSingleObject(handle, 500) == 0:
                self.requests.put("show")

    def launch_liftoff(self):
        def go():
            if not self.bridge.request_launch("button"):
                self.requests.put("focus_liftoff")
        threading.Thread(target=go, daemon=True).start()

    def focus_liftoff(self, quiet=False):
        pid = self.bridge.liftoff_pid
        if pid is None:
            from bridge import liftoff_process
            proc = liftoff_process()
            pid = proc[0] if proc else None
        ok = pid is not None and focus_process(pid)
        if not quiet:
            self.notice = ("Liftoff is already open. Switched to it." if ok else
                           "Liftoff is already open. Click its window to fly.", time.monotonic())
        return ok

    # --- running ----------------------------------------------------------
    def tick(self):
        while True:
            try:
                req = self.requests.get_nowait()
            except queue.Empty:
                break
            if req == "show":
                self.show_window()
            elif req == "launch":
                self.launch_liftoff()
            elif req == "focus_liftoff":
                self.focus_liftoff()
            elif req == "quit":
                self.quit()
                return
        if self.bridge.liftoff_gone.is_set():
            self.quit()
            return
        now = time.monotonic()
        if (not self.handed_focus and self.bridge.liftoff_state == "running" and now - self.started < 15
                and foreground_pid() == os.getpid()):
            # Liftoff was already open when SimRC started: give it the focus back, because
            # Liftoff ignores controller buttons while it's in the background.
            self.handed_focus = True
            if self.focus_liftoff(quiet=True):
                log.info("Liftoff was already open: handed focus back to it")
        if self.root.state() != "withdrawn":
            self.update_live(time.monotonic())
        self.update_header()
        self.root.after(33, self.tick)

    def run(self):
        if self.args.record:
            self.bridge.start_recording()
        try:
            self.bridge.open_pad()
        except Exception as exc:  # noqa: BLE001
            self.pad_error = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
            log.info("Virtual controller could not be created: %s", exc)
        if not self.pad_error:
            self.bridge_thread = threading.Thread(target=self.bridge.run, daemon=True)
            self.bridge_thread.start()
            threading.Thread(target=self.bridge.watch_liftoff, args=(self.args.launch_liftoff,), daemon=True).start()
        threading.Thread(target=self.watch_show_requests, daemon=True).start()
        self.start_tray()
        self.root.after(33, self.tick)
        self.root.mainloop()

    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        if self.save_pending:
            self.root.after_cancel(self.save_pending)
            self.save_now()
        self.bridge.stop.set()
        thread = getattr(self, "bridge_thread", None)
        if thread is not None:
            thread.join(timeout=2.0)
        self.bridge.send_safe()
        if self.bridge.recorder is not None:
            self.bridge.record("stopped")
            self.bridge.recorder.close()
            self.bridge.recorder = None
        log.info("Bridge stopped")
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:  # noqa: BLE001
                pass
        self.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--launch-liftoff", action="store_true")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SimRC")
    except Exception:  # noqa: BLE001
        pass
    setup_logging()
    if not single_instance():
        # Already running: bring that window forward instead of starting a second copy.
        handle = k32.OpenEventW(0x0002, False, SHOW_EVENT)
        if handle:
            k32.SetEvent(handle)
        return 0
    log.info("App started, profile=%s", load_config().get("profile", "full"))
    try:
        App(args).run()
    except Exception:  # noqa: BLE001
        # pythonw has no console, so show the problem instead of closing silently.
        import traceback
        from bridge import LOG_DIR
        log.error("SimRC stopped because of an error:\n%s", traceback.format_exc())
        try:
            import tkinter.messagebox as mb
            root = tk.Tk()
            root.withdraw()
            mb.showerror("SimRC", "SimRC stopped because of an error.\n\n"
                         f"{traceback.format_exc(limit=1).strip().splitlines()[-1]}\n\n"
                         f"Details are in {os.path.join(LOG_DIR, 'bridge.log')}")
            root.destroy()
        except Exception:  # noqa: BLE001
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
