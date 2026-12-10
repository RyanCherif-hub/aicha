"""
aicha_hud.py - Aicha's face, V4 "Dusk".

A quiet window: a twilight sky over still water, and Aicha as a small light that drifts, plays and
reflects in the water. She breathes slowly (about six breaths a minute, the calm rhythm), "blinks" by
shrinking and swelling, wanders around, hops, loops and comes closer when your mouse is near. When you
talk she comes to the middle and swells with your voice; when she thinks she circles; when she speaks
she bobs. Her colour follows the feeling of what she says.

  * "Breathe" chip: one minute of guided breathing with the orb (in 4 s, hold 2 s, out 6 s)
  * closing the window hides her next to the clock; she keeps running for your reminders
  * "hud_motion": false in config.json keeps the orb still (for reduced motion)

Needs tkinter and Pillow (pip install pillow). Tray icon: pip install pystray.
"""
import ctypes
import math
import platform
import queue
import random
import re
import threading
import time
import tkinter as tk
from collections import OrderedDict

if platform.system() == "Windows":                        # crisp text on scaled screens
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass
try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk  # type: ignore
    HAVE_PIL = True
except Exception:  # noqa: BLE001
    HAVE_PIL = False

S = 1.0                                                   # screen scale (1.0 = 96 dpi); set when the window opens


def P(v):
    """Logical pixels -> real pixels on this screen."""
    return int(round(v * S))


def _rgb(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


IS_WIN = platform.system() == "Windows"

# -- palette: dusk over water ------------------------------------------------------------------------
SKY_TOP, SKY_LOW = "#141831", "#2b2d5c"          # deep indigo fading into violet dusk
WATER_TOP, WATER_LOW = "#1d2148", "#121530"
BG = "#171a35"                                    # window + conversation background
PANEL = "#1f2346"                                 # input pill
INK = "#ece7f6"                                   # her words: moon-paper
DIM = "#8d8bb8"                                   # quiet labels
LINE = "#2f3363"
USERTXT = "#b9b0ea"                               # his words: lilac
CYAN = "#7fd6c9"                                  # calm lagoon
GREEN, AMBER, RED, BLUE = "#9fe6a8", "#f3c48b", "#ff8f8f", "#a9c8ff"
STATES = {"ready": (CYAN, "here with you"), "listening": (GREEN, "listening"), "thinking": (AMBER, "thinking it over"),
          "speaking": (BLUE, "talking"), "offline": (RED, "waking up my brain")}
MOODS = {"calm": CYAN, "happy": "#9ce6bd", "tender": "#f6aecb", "sorry": "#f3c48b", "surprise": "#c6b1ff",
         "sleepy": "#6f7fb8"}
W, H, SKY = 430, 740, 300                         # window, and the height of the sky + water area
HORIZON = 0.74                                    # where the water starts, as a share of SKY
TAGS = ("aicha", "user", "sys", "plain")
FONT = "Segoe UI"
SERIF = "Georgia"                                 # her voice on screen: a warm serif


def mix(c1, c2, t):
    a, b = _rgb(c1), _rgb(c2)
    return _hex([x + (y - x) * t for x, y in zip(a, b)])


def round_rect(c, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, **kw)


# her colour follows the feeling of what she is saying
_FEEL = [
    ("tender", r"\b(take care|proud of you|here for you|i've got you|don't worry|rest|sleep well|you deserve|"
               r"be kind to yourself|i missed you|good to (?:see|have) you|welcome (?:back|home)|sweet|you'll be fine|breathe)\b"),
    ("sorry", r"\b(sorry|unfortunately|sadly|couldn't|can't|could not|cannot|didn't work|failed|bad news|overdue|"
              r"careful|worr(?:y|ied)|deadline|due (?:today|tomorrow|in)|low battery|plug me in|i haven't)\b"),
    ("surprise", r"\b(wow|whoa|oh!|really\?|no way|wait,|guess what|surprise|incredible|unbelievable)\b"),
    ("happy", r"\b(great|nice|awesome|congrat\w*|well done|good news|love|glad|happy|haha|perfect|yay|brilliant|"
              r"all clear|nothing due|inbox is clear|done\b|enjoy|fun)\b|!"),
]
_FEEL = [(mood, re.compile(pattern, re.I)) for mood, pattern in _FEEL]


def mood_of(text):
    """The feeling of a sentence she is saying, from its words. 'calm' when nothing stands out."""
    tail = text[-220:]
    for mood, pattern in _FEEL:
        if pattern.search(tail):
            return mood
    return "calm"



class Stats:
    """CPU, memory and battery straight from Windows (no extra libraries)."""

    def __init__(self):
        self._last = None

    def cpu(self):
        if not IS_WIN:
            return 0
        try:
            class FT(ctypes.Structure):
                _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]
            idle, kernel, user = FT(), FT(), FT()
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
            now = tuple((f.hi << 32) | f.lo for f in (idle, kernel, user))
            last, self._last = self._last, now
            if not last:
                return 0
            d_idle, d_total = now[0] - last[0], (now[1] - last[1]) + (now[2] - last[2])
            return max(0, min(100, round(100 * (d_total - d_idle) / d_total))) if d_total > 0 else 0
        except Exception:  # noqa: BLE001
            return 0

    def ram(self):
        if not IS_WIN:
            return 0
        try:
            class MEM(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "aev")]
            m = MEM()
            m.len = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.load)
        except Exception:  # noqa: BLE001
            return 0

    def battery(self):
        if not IS_WIN:
            return 100, True
        try:
            class SPS(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("pct", ctypes.c_byte),
                            ("res", ctypes.c_byte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
            s = SPS()
            ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
            return (int(s.pct) if 0 <= s.pct <= 100 else 100), s.ac == 1
        except Exception:  # noqa: BLE001
            return 100, True



class Art:
    """Soft, anti-aliased pictures with real transparency, drawn once and cached."""

    SS = 4

    def __init__(self):
        self.orbs = OrderedDict()
        self.small = {}
        self._ramp = Image.radial_gradient("L")           # 256x256: 0 in the middle, rising outwards

    def _disc(self, d):
        d = max(2, int(d))
        m = Image.new("L", (d * self.SS, d * self.SS), 0)
        ImageDraw.Draw(m).ellipse((0, 0, d * self.SS - 1, d * self.SS - 1), fill=255)
        return m.resize((d, d), Image.LANCZOS)

    def _orb_img(self, color, r):
        """RGBA: a glowing pearl of light, radius r (real px), in a soft halo."""
        n = int(r * 4.2) | 1
        rgb = _rgb(color)
        halo = self._ramp.resize((n, n), Image.BILINEAR).point(
            lambda v: int(max(0.0, 1.0 - v / 200.0) ** 2.0 * 150))
        img = Image.new("RGBA", (n, n), rgb + (0,))
        img.putalpha(halo)
        core = self._disc(2 * r)
        light = tuple(int(c + (255 - c) * 0.45) for c in rgb)            # a brighter heart, up and to the left
        body = Image.new("RGBA", core.size, rgb + (255,))
        heart = self._ramp.resize((int(r * 1.6), int(r * 1.6)), Image.BILINEAR).point(
            lambda v: int(max(0.0, 1.0 - v / 150.0) ** 1.6 * 255))
        hl = Image.new("L", core.size, 0)
        hl.paste(heart, (int(r * 0.12), int(r * 0.05)))
        body = Image.composite(Image.new("RGBA", core.size, light + (255,)), body, hl)
        body.putalpha(core)
        img.alpha_composite(body, (n // 2 - r, n // 2 - r))
        return img

    def orb(self, color, r):
        """-> (PhotoImage of the orb, PhotoImage of its reflection in the water)."""
        key = (color, r)
        got = self.orbs.get(key)
        if got is not None:
            self.orbs.move_to_end(key)
            return got
        img = self._orb_img(color, max(3, r))
        ref = img.transpose(Image.FLIP_TOP_BOTTOM).resize((img.size[0], max(2, int(img.size[1] * 0.55))), Image.BILINEAR)
        ref.putalpha(ref.getchannel("A").point(lambda v: int(v * 0.26)))
        ref = ref.filter(ImageFilter.GaussianBlur(max(1, r // 6)))
        got = (ImageTk.PhotoImage(img), ImageTk.PhotoImage(ref))
        self.orbs[key] = got
        while len(self.orbs) > 220:
            self.orbs.popitem(last=False)
        return got

    def spark(self, color, r, alpha):
        key = ("spark", color, r, alpha)
        if key not in self.small:
            n = max(4, r * 3)
            a = self._ramp.resize((n, n), Image.BILINEAR).point(lambda v: int(max(0.0, 1.0 - v / 160.0) ** 2 * alpha))
            im = Image.new("RGBA", (n, n), _rgb(color) + (0,))
            im.putalpha(a)
            self.small[key] = ImageTk.PhotoImage(im)
        return self.small[key]

    def scene(self, w, h):
        """The sky, a little mist, the horizon and the water, as one picture."""
        horizon = int(h * HORIZON)
        img = Image.new("RGB", (w, h))
        d = ImageDraw.Draw(img)
        for y in range(h):
            if y < horizon:
                d.line([(0, y), (w, y)], fill=_rgb(mix(SKY_TOP, SKY_LOW, (y / max(1, horizon)) ** 1.4)))
            else:
                d.line([(0, y), (w, y)], fill=_rgb(mix(WATER_TOP, WATER_LOW, (y - horizon) / max(1, h - horizon))))
        mist = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        md = ImageDraw.Draw(mist)
        md.ellipse((-w * 0.2, horizon - h * 0.30, w * 0.65, horizon + h * 0.06), fill=(127, 214, 201, 26))
        md.ellipse((w * 0.40, horizon - h * 0.42, w * 1.25, horizon + h * 0.02), fill=(185, 167, 242, 30))
        mist = mist.filter(ImageFilter.GaussianBlur(max(8, h // 7)))
        img = Image.alpha_composite(img.convert("RGBA"), mist)
        d = ImageDraw.Draw(img)
        d.line([(0, horizon), (w, horizon)], fill=_rgb(mix(SKY_LOW, "#c9c2f0", 0.14)), width=1)
        rnd = random.Random(7)
        for i in range(9):                                  # faint ripples on the water
            y = horizon + int((h - horizon) * (0.18 + i * 0.09))
            x0 = rnd.randint(0, w // 2)
            d.line([(x0, y), (x0 + rnd.randint(w // 8, w // 3), y)], fill=_rgb(mix(WATER_TOP, "#8d8bb8", 0.09)), width=1)
        return ImageTk.PhotoImage(img.convert("RGB"))

    def _rounded(self, w, h, fill, outline, width=1):
        ss = self.SS
        im = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
        ImageDraw.Draw(im).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), radius=h * ss // 2, fill=fill,
                                             outline=outline, width=max(1, int(width * ss)))
        return im.resize((w, h), Image.LANCZOS)

    def pill(self, w):
        key = ("pill", w)
        if key not in self.small:
            self.small[key] = ImageTk.PhotoImage(self._rounded(w, P(46), _rgb(PANEL) + (255,), _rgb(LINE) + (255,), S))
        return self.small[key]

    def chip(self, w, hover):
        key = ("chip", w, hover)
        if key not in self.small:
            self.small[key] = ImageTk.PhotoImage(self._rounded(
                w, P(28), _rgb(mix(BG, PANEL, 0.6 if hover else 0.0)) + (255,), (_rgb(USERTXT) if hover else _rgb(LINE)) + (255,), S))
        return self.small[key]

    def mic(self, color):
        key = ("mic", color)
        if key not in self.small:
            n = P(34)
            im = Image.new("RGBA", (n, n), _rgb(PANEL) + (255,))
            im.paste(Image.new("RGBA", (n, n), _rgb(color) + (255,)), (0, 0), self._disc(n))
            dot = self._disc(n * 0.34)
            im.paste(Image.new("RGBA", dot.size, _rgb(PANEL) + (255,)), (n // 2 - dot.size[0] // 2, n // 2 - dot.size[1] // 2), dot)
            self.small[key] = ImageTk.PhotoImage(im)
        return self.small[key]


class Hud:
    def __init__(self, aicha, cfg, events, sinks):
        self.a, self.cfg, self.events = aicha, cfg, events
        self.inbox = queue.Queue()        # text from any thread -> shown by the window's own thread
        self.cmds = queue.Queue()         # things other threads ask the window to do
        self.stats = Stats()
        self.line = ""
        self.blank = True
        self.mood, self.mood_until = "calm", 0.0
        self.said = []
        self.tray = None
        self.console_hidden = False
        self.motion = cfg.get("hud_motion", True)
        # the orb's little body: position / velocity in logical px, where it is heading, what it is up to
        self.x, self.y, self.vx, self.vy = W / 2, SKY * 0.42, 0.0, 0.0
        self.tx, self.ty, self.retarget = self.x, self.y, 0.0
        self.play, self.play_until, self.next_play = None, 0.0, time.time() + random.uniform(8, 16)
        self.color = list(_rgb(CYAN))
        self.trail = []
        self.blink_at, self.blink_t = time.time() + 3.0, -1.0
        self.mouse = None
        self.breathe_until = 0.0
        self.t0 = time.time()
        self._frame = 0

        global S
        root = self.root = tk.Tk()
        root.title("Aicha")
        root.configure(bg=BG)
        try:
            S = float(cfg.get("hud_scale") or max(1.0, root.winfo_fpixels("1i") / 96.0))
        except Exception:  # noqa: BLE001
            S = 1.0
        if not HAVE_PIL:
            root.destroy()
            raise RuntimeError("the new window needs Pillow: pip install pillow")
        self.art = Art()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        ww, hh = P(W), max(P(560), min(P(H), sh - P(110)))
        root.geometry(f"{ww}x{hh}+{max(0, sw - ww - P(28))}+{max(0, sh - hh - P(60))}")
        root.minsize(P(360), P(500))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if cfg.get("hud_on_top"):
            root.attributes("-topmost", True)
        try:
            self._build_top()
            self._build_entry()
            self._build_log()
        except Exception:
            root.destroy()
            raise
        self._dark_title()
        sinks.append(self.inbox.put)
        self._start_tray()
        self._hide_console()
        root.after(60, self._pump)
        root.after(40, self._animate)
        root.after(400, self._refresh_stats)

    # -- the sky -------------------------------------------------------------------------------------
    def _build_top(self):
        c = self.canvas = tk.Canvas(self.root, width=P(W), height=P(SKY), bg=SKY_TOP, highlightthickness=0)
        c.pack(fill="x")
        self.sw = P(W)
        self.bgimg = c.create_image(0, 0, anchor="nw")
        self._scene = None
        rnd = random.Random(3)
        self.stars = []
        for _ in range(26):
            sx, sy = rnd.uniform(0.03, 0.97), rnd.uniform(0.04, HORIZON - 0.12) ** 1.3
            sz = rnd.choice((1, 1, 1, 2))
            it = c.create_oval(0, 0, 0, 0, fill=mix(SKY_TOP, INK, rnd.uniform(0.25, 0.6)), outline="")
            self.stars.append([it, sx, sy, sz])
        self.trail_items = [c.create_image(0, 0) for _ in range(4)]
        self.refl = c.create_image(0, 0)
        self.orbimg = c.create_image(0, 0)
        self._orbkey = None
        self.name = c.create_text(P(20), P(22), text="Aicha", fill=INK, anchor="w", font=(SERIF, 13))
        self.state_text = c.create_text(P(20), P(42), text="waking up", fill=DIM, anchor="w", font=(SERIF, 9, "italic"))
        self.clock = c.create_text(P(W - 20), P(22), text="", fill=DIM, anchor="e", font=(FONT, 9))
        self.mode = c.create_text(P(W - 20), P(40), text="", fill=mix(DIM, SKY_TOP, 0.35), anchor="e", font=(FONT, 8))
        self.statline = c.create_text(P(20), P(SKY - 14), text="", fill=mix(DIM, WATER_LOW, 0.3), anchor="w", font=(FONT, 8))
        self.guide = c.create_text(P(W) // 2, P(SKY * HORIZON + 26), text="", fill=INK, font=(SERIF, 12, "italic"))
        self._label = None
        c.bind("<Configure>", self._resize)
        c.bind("<Motion>", lambda e: setattr(self, "mouse", (e.x / S, e.y / S, time.time())))
        c.bind("<Leave>", lambda e: setattr(self, "mouse", None))
        c.bind("<Button-1>", self._clicked)

    def _resize(self, event=None):
        w = max(P(200), self.canvas.winfo_width())
        if self._scene and self._scene[0] == w:
            return
        self.sw = w
        img = self.art.scene(w, P(SKY))
        self._scene = (w, img)
        self.canvas.itemconfigure(self.bgimg, image=img)
        self.canvas.coords(self.clock, w - P(20), P(22))
        self.canvas.coords(self.mode, w - P(20), P(40))
        self.canvas.coords(self.guide, w // 2, P(SKY * HORIZON + 26))
        for it, sx, sy, sz in self.stars:
            x, y = sx * w, sy * P(SKY)
            self.canvas.coords(it, x, y, x + P(sz), y + P(sz))

    def _clicked(self, e):
        """Click the light: a happy little hop, then she listens."""
        if abs(e.x / S - self.x) < 50 and abs(e.y / S - self.y) < 50:
            self.vy -= 7
            self.mood, self.mood_until = "happy", time.time() + 2.5
        self.events.put(("text", ""))

    def _build_log(self):
        frame = tk.Frame(self.root, bg=BG, highlightthickness=0)
        frame.pack(fill="both", expand=True, padx=P(10))
        t = self.log = tk.Text(frame, wrap="word", bg=BG, fg=INK, insertbackground=INK, relief="flat",
                               font=(SERIF, 11), padx=P(14), pady=P(12), spacing1=3, spacing3=6,
                               highlightthickness=0, borderwidth=0, cursor="arrow")
        t.pack(fill="both", expand=True)
        t.tag_configure("aicha", foreground=INK, font=(SERIF, 11), lmargin1=P(2), lmargin2=P(2), rmargin=P(40), spacing1=10)
        t.tag_configure("user", foreground=USERTXT, font=(FONT, 10), justify="right", lmargin1=P(48), lmargin2=P(48),
                        rmargin=P(2), spacing1=12)
        t.tag_configure("sys", foreground=mix(DIM, BG, 0.35), font=(FONT, 8), justify="center", spacing1=4)
        t.tag_configure("plain", foreground=DIM, font=(FONT, 10))
        t.mark_set("ls", "end-1c")
        t.mark_gravity("ls", "left")
        t.configure(state="disabled")

    CHIPS = (("Plan my day", "plan my day"), ("Breathe", "@breathe"), ("Scan an image", "@scan"),
             ("Brief me", "brief me"))

    def _build_entry(self):
        bar = self.bar = tk.Canvas(self.root, height=P(104), bg=BG, highlightthickness=0)
        bar.pack(side="bottom", fill="x", padx=P(14))
        e = self.entry = tk.Entry(bar, bg=PANEL, fg=INK, insertbackground=USERTXT, relief="flat",
                                  font=(FONT, 11), highlightthickness=0, borderwidth=0)
        self._bar_items, self.micdot, self._miccolor = [], None, None
        bar.bind("<Configure>", self._draw_bar)
        e.bind("<Return>", self._send)
        e.bind("<Escape>", lambda ev: self.events.put(("text", "stop")))
        e.bind("<Up>", self._recall)
        e.bind("<FocusOut>", lambda ev: self._hint(True))
        e.bind("<Key>", lambda ev: self._hint(False), add="+")
        self.hinting = False
        self._hint(True)
        e.focus_set()
        e.icursor(0)

    def _draw_bar(self, _event=None):
        from tkinter import font as tkfont
        bar = self.bar
        w = max(P(200), bar.winfo_width())
        for item in self._bar_items:
            bar.delete(item)
        items, x = [], 0
        fnt = tkfont.Font(family=FONT, size=9)
        for label, words in self.CHIPS:
            cw = fnt.measure(label) + P(24)
            if x + cw > w:
                break
            im = bar.create_image(x, P(18), anchor="w", image=self.art.chip(cw, False))
            tx = bar.create_text(x + cw // 2, P(18), text=label, fill=DIM, font=(FONT, 9))
            for it in (im, tx):
                bar.tag_bind(it, "<Button-1>", lambda ev, q=words: self._quick(q))
                bar.tag_bind(it, "<Enter>", lambda ev, i=im, c=cw, t=tx: self._chip_hover(i, c, True, t))
                bar.tag_bind(it, "<Leave>", lambda ev, i=im, c=cw, t=tx: self._chip_hover(i, c, False, t))
            items += [im, tx]
            x += cw + P(8)
        py = P(50)
        items.append(bar.create_image(0, py, anchor="nw", image=self.art.pill(w)))
        self.micdot = bar.create_image(w - P(25), py + P(23), image=self.art.mic(self._miccolor or CYAN))
        items.append(self.micdot)
        bar.tag_bind(self.micdot, "<Button-1>", lambda ev: self.events.put(("text", "")))
        items.append(bar.create_window(P(20), py + P(23), window=self.entry, anchor="w",
                                       width=max(P(80), w - P(80)), height=P(28)))
        self._bar_items = items

    def _chip_hover(self, item, width, on, text=None):
        try:
            self.bar.itemconfigure(item, image=self.art.chip(width, on))
            if text is not None:
                self.bar.itemconfigure(text, fill=INK if on else DIM)
            self.bar.configure(cursor="hand2" if on else "")
        except Exception:  # noqa: BLE001
            pass

    def _pick_image(self):
        """The Scan an image chip: choose a picture from anywhere on the laptop and she reads it."""
        from tkinter import filedialog
        import os
        start = os.path.join(os.path.expanduser("~"), "Pictures")
        path = filedialog.askopenfilename(
            title="Pick a picture for Aicha", initialdir=start if os.path.isdir(start) else os.path.expanduser("~"),
            filetypes=[("Pictures", "*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff"), ("All files", "*.*")])
        if path:
            self._quick(f'scan image {os.path.normpath(path)}')

    def _quick(self, words):
        if words == "@scan":
            return self._pick_image()
        if words == "@breathe":
            self.breathe_until = 0.0 if self.breathe_until > time.time() else time.time() + 62
            self.t_breathe = time.time()
            return None
        self.said.append(words)
        self.inbox.put(f"\n{self.a.user}: {words}\n")
        self.events.put(("text", words))

    HINT = "Write to Aicha, or press Enter to talk"

    def _hint(self, show):
        """Grey helper text in the empty box, so it is obvious he can simply type."""
        e = self.entry
        if show and not e.get():
            e.insert(0, self.HINT)
            e.configure(fg=DIM)
            self.hinting = True
        elif not show and self.hinting:
            e.delete(0, "end")
            e.configure(fg=INK)
            self.hinting = False

    def _recall(self, _event=None):
        """Up arrow: bring back the last thing he typed or she heard, ready to correct and send again."""
        if self.said:
            self._hint(False)
            self.entry.delete(0, "end")
            self.entry.insert(0, self.said[-1])
        return "break"

    def _dark_title(self):
        if not IS_WIN:
            return
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            value = ctypes.c_int(1)
            for attr in (20, 19):                         # dark title bar (Windows 10 2004+, then older builds)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), 4) == 0:
                    break
        except Exception:  # noqa: BLE001
            pass

    # -- the console window behind her -------------------------------------------
    def _console(self, show):
        if not IS_WIN:
            return
        try:
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 5 if show else 0)
                self.console_hidden = not show
        except Exception:  # noqa: BLE001
            pass

    def _hide_console(self):
        self._console(False)

    # -- tray ----------------------------------------------------------------------
    def _start_tray(self):
        try:
            import pystray  # type: ignore
            from PIL import Image, ImageDraw  # type: ignore
        except Exception:  # noqa: BLE001
            return                                        # no tray: closing the window minimises instead
        try:
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.ellipse((8, 8, 56, 56), fill=(127, 214, 201, 255))
            d.ellipse((18, 14, 34, 30), fill=(214, 244, 239, 255))
            ask = lambda what: (lambda icon=None, item=None: self.cmds.put(what))  # noqa: E731
            say = lambda words: (lambda icon=None, item=None: self.events.put(("text", words)))  # noqa: E731
            menu = pystray.Menu(
                pystray.MenuItem("Show Aicha", ask("show"), default=True),
                pystray.MenuItem("Talk to her", say("")),
                pystray.MenuItem("Brief me", say("brief me")),
                pystray.MenuItem("Hands-free on / off", ask("handsfree")),
                pystray.MenuItem("Do not disturb on / off", ask("dnd")),
                pystray.MenuItem("Show / hide console", ask("console")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", ask("quit")))
            self.tray = pystray.Icon("Aicha", img, "Aicha", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception:  # noqa: BLE001
            self.tray = None

    def on_close(self):
        if self.tray is not None:
            self.root.withdraw()                          # she keeps running next to the clock
        else:
            self.root.iconify()

    def _do(self, what):
        if what == "show":
            self.root.deiconify()
            self.root.lift()
            self.entry.focus_set()
        elif what == "handsfree":
            self.events.put(("text", "hands free off" if self.cfg.get("hands_free") else "hands free on"))
        elif what == "dnd":
            self.events.put(("text", "do not disturb off" if self.cfg.get("do_not_disturb") else "do not disturb on"))
        elif what == "console":
            self._console(self.console_hidden)
        elif what == "quit":
            self.events.put(("text", "quit completely"))

    # -- text ------------------------------------------------------------------------
    def _send(self, _event=None):
        line = "" if self.hinting else self.entry.get().strip()
        self._hint(False)
        self.entry.delete(0, "end")
        if line:
            self.said.append(line)
            self.inbox.put(f"\n{self.a.user}: {line}\n")
        self.events.put(("text", line))

    def _tag_for(self, line):
        s = line.lstrip()
        if s.startswith("Aicha:"):
            return "aicha"
        if s.startswith(f"{self.a.user}:") or s.startswith(f"{self.a.user} (voice):"):
            return "user"
        if s.startswith(("(", "=", "-", "[")) or line.startswith("  "):
            return "sys"
        return "plain"

    _BACKSTAGE = re.compile(r"^\s*\((?:memory:|meaning search|held back|context snag|downloading my search|search model|"
                            r"life tidy|backup snag|evening check-in snag)", re.M)

    def _show(self, chunk):
        chunk = chunk.replace("You> ", "").replace("\r", "")
        if self._BACKSTAGE.search(chunk):                 # her housekeeping stays in the log file, not in your chat
            chunk = "".join(ln for ln in chunk.splitlines(keepends=True) if not self._BACKSTAGE.match(ln))
        if not chunk:
            return
        t = self.log
        t.configure(state="normal")
        for part in chunk.splitlines(keepends=True):
            body, newline = (part[:-1], True) if part.endswith("\n") else (part, False)
            if not self.line and re.fullmatch(r"\s*[-\u2014\u2013~]\s*Aicha\.?\s*", body):
                continue                                  # the model signs its replies: don't show that
            if body:
                if not self.line:                         # a new line: who is speaking? drop the "Aicha:" / "<name>:" label
                    st, self._voice = body.lstrip(), False
                    if st.startswith("Aicha:"):
                        self._role, body = "aicha", st[6:].lstrip()
                    elif st.startswith(f"{self.a.user} (voice):"):
                        self._role, self._voice, body = "user", True, st.split(":", 1)[1].lstrip()
                    elif st.startswith(f"{self.a.user}:"):
                        self._role, body = "user", st.split(":", 1)[1].lstrip()
                    else:
                        self._role = self._tag_for(body)
                t.insert("end-1c", body)
                self.line += body
                self.blank = False
                tag = getattr(self, "_role", "plain")
                if tag == "aicha":                        # her eye follows the feeling of her words, live
                    self.mood, self.mood_until = mood_of(self.line), time.time() + 6
                elif tag == "user" and getattr(self, "_voice", False):
                    heard = self.line.strip()
                    if heard and (not self.said or self.said[-1] != heard):
                        self.said.append(heard)
                        del self.said[:-20]
                for other in TAGS:
                    t.tag_remove(other, "ls", "end-1c")
                t.tag_add(tag, "ls", "end-1c")
            if newline:
                if not self.line:
                    continue                              # no empty lines: the spacing between messages does that job
                self.blank = False
                t.insert("end-1c", "\n")
                t.mark_set("ls", "end-1c")
                self.line = ""
        if int(t.index("end-1c").split(".")[0]) > 700:
            t.delete("1.0", "200.0")
        t.configure(state="disabled")
        t.see("end")

    def _pump(self):
        try:
            for _ in range(200):
                self._show(self.inbox.get_nowait())
        except queue.Empty:
            pass
        try:
            while True:
                self._do(self.cmds.get_nowait())
        except queue.Empty:
            pass
        self.root.after(60, self._pump)

    def state(self):
        a = self.a
        if a.ears.listening:
            return "listening"
        if a.mouth.busy():
            return "speaking"
        if a.worker is not None and a.worker.is_alive():
            return "thinking"
        if a.brain.status.startswith("offline"):
            return "offline"
        return "ready"


    # -- her light -------------------------------------------------------------------------------------
    def _targets(self, state, now, wl, top, bottom, r):
        """Where she wants to be, how strongly she is pulled there, and her top speed."""
        cx, cy = wl / 2, top + (bottom - top) * 0.45
        if now < self.breathe_until:
            return cx, cy, 0.05, 6
        if not self.motion:
            return cx, cy, 0.08, 4
        t = now - self.t0
        if state == "listening":
            return cx, cy, 0.07, 10
        if state == "thinking":
            return cx + 30 * math.cos(t * 2.4), cy + 18 * math.sin(t * 2.4), 0.09, 9
        if state == "speaking":
            return cx, cy - 8 + 7 * math.sin(t * 5.0), 0.06, 8
        if state == "offline":
            return cx, bottom - r * 0.4, 0.02, 2
        sleepy = self.a.quiet() or time.localtime().tm_hour >= 23 or time.localtime().tm_hour < 6
        if self.play and now < self.play_until:               # a little game she is playing
            kind, ox, oy = self.play
            if kind == "loop":
                a = (now - (self.play_until - 2.8)) * 4.2
                return ox + 36 * math.cos(a), oy + 26 * math.sin(a), 0.12, 11
            if kind in ("dash", "peek"):
                return ox, oy, 0.035 if kind == "dash" else 0.02, 12 if kind == "dash" else 5
        self.play = None
        if self.mouse and now - self.mouse[2] < 3.0 and not sleepy:     # curious: comes closer to the pointer
            mx, my = self.mouse[0], self.mouse[1]
            dx, dy = self.x - mx, self.y - my
            d = math.hypot(dx, dy) or 1.0
            return mx + dx / d * (r + 30), my + dy / d * (r + 30), 0.025, 6
        if now > self.next_play and not sleepy:
            self.next_play = now + random.uniform(10, 24)
            kind = random.choice(("hop", "loop", "dash", "peek", "hop"))
            if kind == "hop":
                self.vy -= random.uniform(5, 8)
                self.vx += random.uniform(-2, 2)
            elif kind == "loop":
                self.play, self.play_until = ("loop", self.x, self.y), now + 2.8
            elif kind == "dash":
                self.play, self.play_until = ("dash", r + 16 if self.x > wl / 2 else wl - r - 16,
                                              random.uniform(top + r, bottom - r)), now + 2.2
            else:
                self.play, self.play_until = ("peek", random.choice((r * 0.6, wl - r * 0.6)), top + r), now + 3.0
        if now > self.retarget or math.hypot(self.tx - self.x, self.ty - self.y) < 8:
            lo = top + (bottom - top) * (0.45 if sleepy else 0.0)
            self.tx, self.ty = random.uniform(r + 14, wl - r - 14), random.uniform(lo + r, bottom - r)
            self.retarget = now + random.uniform(3.5, 7.0) * (2 if sleepy else 1)
        return self.tx, self.ty, 0.006 if sleepy else 0.012, 1.8 if sleepy else 4.5

    def _size(self, state, now, base):
        t = now - self.t0
        s = 1.0 + 0.05 * math.sin(2 * math.pi * t / 10.0)    # ~6 breaths a minute: the calm rhythm
        if now < self.breathe_until:                       # guided: in 4 s, hold 2 s, out 6 s
            p = (now - getattr(self, "t_breathe", now)) % 12.0
            if p < 4:
                s, word = 0.8 + 0.5 * (0.5 - 0.5 * math.cos(math.pi * p / 4)), "breathe in"
            elif p < 6:
                s, word = 1.3, "hold"
            else:
                s, word = 1.3 - 0.5 * (0.5 - 0.5 * math.cos(math.pi * (p - 6) / 6)), "breathe out"
            self.canvas.itemconfigure(self.guide, text=word)
            return base * 1.35 * s
        if self.canvas.itemcget(self.guide, "text"):
            self.canvas.itemconfigure(self.guide, text="")
        if self.blink_t < 0 and now >= self.blink_at:
            self.blink_t = now
        if self.blink_t >= 0:                              # her blink: a quick shrink and swell
            u = (now - self.blink_t) / 0.26
            if u >= 1.0:
                self.blink_t = -1.0
                self.blink_at = now + (0.32 if random.random() < 0.15 else random.uniform(2.5, 6.5))
            else:
                s *= 1.0 - 0.30 * math.sin(math.pi * u)
        if state == "listening":
            s *= 1.0 + min(0.45, self.a.ears.level / 900.0)
        elif state == "speaking":
            s *= 1.0 + 0.07 * abs(math.sin(t * 8.5))
        elif state == "thinking":
            s *= 1.0 + 0.06 * math.sin(t * 6.0)
        return base * s

    def _animate(self):
        now = time.time()
        try:
            hidden = self.root.state() in ("iconic", "withdrawn")
        except Exception:  # noqa: BLE001
            hidden = False
        try:
            if not hidden:
                self._step(now)
        except Exception:  # noqa: BLE001
            pass
        self.root.after(400 if hidden else 33, self._animate)

    def _step(self, now):
        c = self.canvas
        state = self.state()
        wl = self.sw / S
        horizon = SKY * HORIZON
        top, bottom = 58.0, horizon - 10.0
        sleepy = state == "ready" and (self.a.quiet() or time.localtime().tm_hour >= 23 or time.localtime().tm_hour < 6)
        mood = self.mood if (state == "speaking" or now < self.mood_until) else ("sleepy" if sleepy else "calm")
        target_col = {"listening": GREEN, "thinking": AMBER, "offline": RED}.get(state, MOODS.get(mood, CYAN))
        tc = _rgb(target_col)
        self.color = [a + (b - a) * 0.09 for a, b in zip(self.color, tc)]
        col = _hex([round(v / 6) * 6 for v in self.color])

        base = 21.0 if sleepy else 26.0
        r = self._size(state, now, base)
        tx, ty, k, vmax = self._targets(state, now, wl, top, bottom, base)
        self.vx = (self.vx + (tx - self.x) * k) * 0.90
        self.vy = (self.vy + (ty - self.y) * k) * 0.90
        sp = math.hypot(self.vx, self.vy)
        if sp > vmax:
            self.vx, self.vy = self.vx * vmax / sp, self.vy * vmax / sp
        self.x += self.vx
        self.y += self.vy
        lo_x, hi_x, lo_y, hi_y = r * 0.6, wl - r * 0.6, top + r * 0.3, bottom - r * 0.2
        if self.x < lo_x or self.x > hi_x:                 # soft bounce off the edges
            self.x, self.vx = min(max(self.x, lo_x), hi_x), -self.vx * 0.5
        if self.y < lo_y or self.y > hi_y:
            self.y, self.vy = min(max(self.y, lo_y), hi_y), -self.vy * 0.5

        rp = max(4, P(r))
        key = (col, rp)
        if key != self._orbkey:
            self._orbkey = key
            img, ref = self.art.orb(col, rp)
            c.itemconfigure(self.orbimg, image=img)
            c.itemconfigure(self.refl, image=ref)
        X, Y = self.x * S, self.y * S
        c.coords(self.orbimg, X, Y)
        hz = horizon * S
        c.coords(self.refl, X, hz + (hz - Y) * 0.55)

        self._frame += 1
        if self._frame % 2 == 0:
            self.trail.append((X, Y))
            del self.trail[:-9]
        moving = math.hypot(self.vx, self.vy) > 1.2
        for n, item in enumerate(self.trail_items):
            idx = -2 - 2 * n
            if moving and len(self.trail) >= -idx:
                px, py = self.trail[idx]
                c.itemconfigure(item, image=self.art.spark(col, max(3, int(rp * 0.30)), (70, 48, 30, 16)[n]))
                c.coords(item, px, py)
            else:
                c.coords(item, -100, -100)

        if self._frame % 3 == 0 and self.stars:             # one star at a time twinkles
            it = random.choice(self.stars)[0]
            c.itemconfigure(it, fill=mix(SKY_TOP, INK, random.uniform(0.2, 0.75)))

        color, label = STATES[state]
        if state == "ready" and sleepy:
            label = "resting, still here"
        if now < self.breathe_until:
            label = "breathing with you"
        if label != self._label:
            self._label = label
            c.itemconfigure(self.state_text, text=label)
        if color != self._miccolor and self.micdot is not None:
            self._miccolor = color
            self.bar.itemconfigure(self.micdot, image=self.art.mic(color))

    def _refresh_stats(self):
        try:
            c = self.canvas
            pct, plugged = self.stats.battery()
            cpu, ram = self.stats.cpu(), self.stats.ram()
            bits = [f"cpu {cpu}%", f"memory {ram}%", f"battery {pct}%" + (" charging" if plugged else "")]
            warn = cpu >= 90 or ram >= 90 or (pct <= 20 and not plugged)
            c.itemconfigure(self.statline, text="     ".join(bits),
                            fill=AMBER if warn else mix(DIM, WATER_LOW, 0.3))
            modes = []
            if self.cfg.get("hands_free"):
                modes.append("hands-free")
            if self.cfg.get("do_not_disturb"):
                modes.append("do not disturb")
            if not self.cfg.get("private_mode", True):
                modes.append("online voice")
            c.itemconfigure(self.mode, text=", ".join(modes))
            c.itemconfigure(self.clock, text=time.strftime("%H:%M  %A"))
        except Exception:  # noqa: BLE001
            pass
        self.root.after(2000, self._refresh_stats)

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self._console(True)
            if self.tray is not None:
                try:
                    self.tray.stop()
                except Exception:  # noqa: BLE001
                    pass
