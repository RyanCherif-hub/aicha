"""
Skill: full PC control.
Close and switch apps, arrange windows, brightness, exact volume, Wi-Fi / Bluetooth settings,
keyboard shortcuts by voice, typing what you say into any app (dictation), emptying the bin.
"""
import base64
import ctypes
import os
import re
import subprocess
import threading
import time

import aicha as core

IS_WIN = core.IS_WIN
_state = {"target": None, "dictating": False}

# names people say -> the program's process name
PROC = {"vs code": "code", "visual studio code": "code", "vscode": "code", "word": "winword",
        "powerpoint": "powerpnt", "edge": "msedge", "file explorer": "explorer", "files": "explorer",
        "task manager": "taskmgr", "calculator": "calculator", "notepad": "notepad", "opera": "opera",
        "opera gx": "opera", "whatsapp": "whatsapp", "spotify": "spotify", "discord": "discord",
        "steam": "steam", "roblox": "roblox", "settings": "systemsettings", "paint": "mspaint"}

VK = {"enter": 0x0D, "escape": 0x1B, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08,
      "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
      "page up": 0x21, "page down": 0x22, "f5": 0x74, "f11": 0x7A}
CTRL, ALT, SHIFT, WIN = 0x11, 0x12, 0x10, 0x5B
SHORTCUTS = [   # (what he says, keys to press)
    (r"select all|s[eé]lectionne tout", [CTRL, ord("A")]), (r"copy(?: (?:that|this|it))?|copie", [CTRL, ord("C")]),
    (r"paste(?: (?:that|this|it))?|colle", [CTRL, ord("V")]), (r"cut(?: (?:that|this|it))?", [CTRL, ord("X")]),
    (r"undo(?: that)?|annule [cç]a", [CTRL, ord("Z")]), (r"redo(?: that)?", [CTRL, ord("Y")]),
    (r"save(?: (?:this|that|it|the file))?|enregistre", [CTRL, ord("S")]),
    (r"(?:open (?:a )?)?new tab|nouvel onglet", [CTRL, ord("T")]), (r"close (?:the |this )?tab|ferme l'onglet", [CTRL, ord("W")]),
    (r"reopen (?:the |that )?(?:closed )?tab", [CTRL, SHIFT, ord("T")]),
    (r"next tab|onglet suivant", [CTRL, 0x09]), (r"previous tab|last tab|onglet pr[eé]c[eé]dent", [CTRL, SHIFT, 0x09]),
    (r"refresh|reload(?: the page)?|actualise", [0x74]), (r"go back|page pr[eé]c[eé]dente", [ALT, 0x25]),
    (r"go forward", [ALT, 0x27]), (r"zoom in", [CTRL, 0xBB]), (r"zoom out", [CTRL, 0xBD]),
    (r"full ?screen|plein [eé]cran", [0x7A]), (r"find(?: on (?:the )?page)?", [CTRL, ord("F")]),
    (r"scroll down|descends", [0x22]), (r"scroll up|remonte", [0x21]),
    (r"scroll to (?:the )?top", [CTRL, 0x24]), (r"scroll to (?:the )?bottom", [CTRL, 0x23]),
    (r"new window", [CTRL, ord("N")]), (r"print(?: this| that)?", [CTRL, ord("P")]),
    (r"switch window|alt tab|other window", [ALT, 0x09]),
    (r"minimi[sz]e(?: (?:this|that|the window|it))?|r[eé]duis", [WIN, 0x28, 0x28]),
    (r"maximi[sz]e(?: (?:this|that|the window|it))?|agrandis", [WIN, 0x26]),
    (r"snap (?:it |this |that |the window )?(?:to the )?left|window (?:to the )?left", [WIN, 0x25]),
    (r"snap (?:it |this |that |the window )?(?:to the )?right|window (?:to the )?right", [WIN, 0x27]),
    (r"show (?:the |my )?desktop|minimi[sz]e (?:everything|all)(?: windows)?|hide everything", [WIN, ord("D")]),
    (r"(?:close|quit) (?:this|that|it|the window|this window|that window|this app)|ferme (?:[cç]a|la fen[eê]tre)", [ALT, 0x73]),
]
SHORTCUTS = [(re.compile(p), keys) for p, keys in SHORTCUTS]


# -- low level ---------------------------------------------------------------------
def _user32():
    return ctypes.windll.user32


def press(keys):
    """Press a key or a combination: modifiers are held, the last key is tapped."""
    if not IS_WIN:
        return
    u = _user32()
    *mods, last = keys
    if len(keys) == 3 and keys[1] == keys[2]:           # same key twice (e.g. Win+Down, Down)
        mods, last = [keys[0]], keys[1]
        for vk in mods:
            u.keybd_event(vk, 0, 0, 0)
        for _ in range(2):
            u.keybd_event(last, 0, 0, 0)
            u.keybd_event(last, 0, 2, 0)
            time.sleep(0.12)
    else:
        for vk in mods:
            u.keybd_event(vk, 0, 0, 0)
        u.keybd_event(last, 0, 0, 0)
        u.keybd_event(last, 0, 2, 0)
    for vk in reversed(mods):
        u.keybd_event(vk, 0, 2, 0)


def _own_window(hwnd):
    """Is this one of Aicha's own windows (her HUD or her console)?"""
    try:
        from ctypes import wintypes
        u = _user32()
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value == os.getpid():
            return True
        buf = ctypes.create_unicode_buffer(128)
        u.GetWindowTextW(wintypes.HWND(hwnd), buf, 128)
        return buf.value.strip().lower() in ("aicha", "a.i.c.h.a")
    except Exception:  # noqa: BLE001
        return False


def _track_foreground():
    """Remember the last window that was in front and isn't hers: that is where typing and shortcuts go."""
    from ctypes import wintypes
    u = _user32()
    u.GetForegroundWindow.restype = wintypes.HWND
    while True:
        try:
            hwnd = u.GetForegroundWindow()
            if hwnd and not _own_window(hwnd):
                _state["target"] = hwnd
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.4)


def focus_target():
    """Put his app back in front before sending keys (when he typed the command into her window)."""
    if not IS_WIN:
        return True
    try:
        from ctypes import wintypes
        u = _user32()
        u.GetForegroundWindow.restype = wintypes.HWND
        front = u.GetForegroundWindow()
        if front and not _own_window(front):
            return True
        if _state["target"] and u.IsWindow(wintypes.HWND(_state["target"])):
            u.SetForegroundWindow(wintypes.HWND(_state["target"]))
            time.sleep(0.25)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def type_text(text):
    """Type text into whatever app is in front, any language, without touching the clipboard."""
    if not IS_WIN:
        return False
    from ctypes import wintypes
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def key(vk, scan, flags):
        i = INPUT()
        i.type = 1
        i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

    units = text.encode("utf-16-le")
    events = []
    for n in range(0, len(units), 2):
        unit = units[n] | (units[n + 1] << 8)
        if unit == 10:                                   # new line -> Enter
            events += [key(0x0D, 0, 0), key(0x0D, 0, 2)]
        elif unit != 13:
            events += [key(0, unit, 4), key(0, unit, 4 | 2)]      # KEYEVENTF_UNICODE (+ KEYUP)
    u = _user32()
    for n in range(0, len(events), 40):                  # in small bursts so slow apps keep up
        chunk = events[n:n + 40]
        arr = (INPUT * len(chunk))(*chunk)
        if u.SendInput(len(chunk), arr, ctypes.sizeof(INPUT)) != len(chunk):
            return False
        time.sleep(0.01)
    return True


def ps(script, timeout=15):
    r = encoded = base64.b64encode(("$ProgressPreference='SilentlyContinue';" + script).encode("utf-16-le")).decode("ascii")
    r = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", encoded], capture_output=True, timeout=timeout,
                       encoding="utf-8", errors="replace", creationflags=core.NO_WINDOW)
    return (r.stdout or "").strip()


def _safe(name):
    return re.sub(r"[^\w .+#-]", "", name)[:40].strip()


# -- actions -------------------------------------------------------------------------
def close_app(name):
    """Ask an app to close properly (it can still ask to save your work)."""
    raw = core.clean_target(name)
    raw = str((core_cfg().get("aliases") or {}).get(raw, raw)).lower()
    names = list(dict.fromkeys(x for x in (PROC.get(raw), _safe(raw), _safe(raw).replace(" ", ""),
                                           _safe(raw).split(" ")[0] if len(raw.split()) > 1 else None) if x))
    if not names or not IS_WIN:
        return f"I couldn't find {name} running."
    cond = " -or ".join(f"$_.ProcessName -like '*{n}*' -or $_.MainWindowTitle -like '*{n}*'" for n in names)
    script = ("$p = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and (" + cond + ") -and "
              f"$_.Id -ne {os.getpid()} -and $_.ProcessName -notmatch '^(python|pythonw|py|cmd|conhost|"
              "powershell|WindowsTerminal|ApplicationFrameHost|TextInputHost)$' -and $_.MainWindowTitle -notmatch '^(Aicha|A\\.I\\.C\\.H\\.A)' }; "
              "$p | ForEach-Object { $_.CloseMainWindow() | Out-Null }; ($p | Select-Object -ExpandProperty ProcessName -Unique) -join ','")
    try:
        closed = ps(script)
    except Exception as e:  # noqa: BLE001
        return f"I couldn't close {name}: {str(e)[:80]}"
    if not closed:
        return f"I don't see {raw} open."
    return f"Closing {raw}."


def switch_to(name):
    raw = core.clean_target(name)
    n = _safe(PROC.get(raw, raw))
    if not n or not IS_WIN:
        return None
    script = ("$p = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and ($_.ProcessName -like '*" + n + "*' -or "
              "$_.MainWindowTitle -like '*" + n + "*') } | Select-Object -First 1; "
              "if ($p) { (New-Object -ComObject WScript.Shell).AppActivate($p.Id) | Out-Null; $p.ProcessName }")
    try:
        return f"Switching to {raw}." if ps(script) else None
    except Exception:  # noqa: BLE001
        return None


def running():
    try:
        names = ps("(Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle } | "
                   "Select-Object -ExpandProperty ProcessName -Unique) -join ', '")
    except Exception:  # noqa: BLE001
        names = ""
    names = ", ".join(n for n in names.split(", ") if n.lower() not in
                      ("python", "pythonw", "cmd", "conhost", "textinputhost", "applicationframehost", "systemsettings"))
    return f"You have these open: {names}." if names else "I couldn't see what's open."


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
          "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def parse_level(t, low=15):
    """0-100 from however it was said: '70', '70%', 'seventy five percent', 'full', 'max', 'half', 'low', 'lowest'.
    None if there is no level in the sentence."""
    t = t.lower().replace("-", " ")
    m = re.search(r"(\d{1,3})\s*(?:%|percent|pour ?cent|per cent)?", t)
    if m:
        return max(0, min(100, int(m.group(1))))
    words = re.findall(r"[a-z]+", t)
    for i, w in enumerate(words):
        if w in _TENS:
            nxt = _UNITS.get(words[i + 1], 0) if i + 1 < len(words) and 0 < _UNITS.get(words[i + 1], 0) < 10 else 0
            return _TENS[w] + nxt
        if w == "hundred":
            return 100
        if w in _UNITS and w not in ("one", "two") or (w in ("one", "two") and re.search(r"\b%s (?:percent|%%)" % w, t)):
            return _UNITS[w]
    if re.search(r"\b(full|fully|max|maxed|maximum|highest|brightest|loudest|top|all the way up|"
                 r"as (?:high|bright|loud) as (?:it )?(?:can|goes|possible)|every ?thing|100)\b", t):
        return 100
    if re.search(r"\b(half|halfway|middle|medium|mid|moderate|normal)\b", t):
        return 50
    if re.search(r"\b(quarter)\b", t):
        return 25
    if re.search(r"\b(min|minimum|lowest|darkest|quietest|all the way down|as (?:low|dark|quiet) as (?:it )?(?:can|goes|possible))\b", t):
        return 5
    if re.search(r"\b(low|dim|dark|soft|quiet|gentle|night|bit lower)\b", t):
        return low
    if re.search(r"\b(high|bright|loud)\b", t):
        return 80
    return None


def _amount(t):
    """How big a nudge: 'a bit' -> 10, 'a lot' -> 35, otherwise 20."""
    if re.search(r"\b(a bit|a little|slightly|tiny|touch|notch|un peu)\b", t):
        return 10
    if re.search(r"\b(a lot|much|way|way more|beaucoup|loads)\b", t):
        return 35
    return 20


def brightness(value=None, step=0):
    try:
        cur = int(ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness") or -1)
        if value is None and not step:
            return f"Brightness is at {cur} percent." if cur >= 0 else "I can't read the brightness on this screen."
        target = max(0, min(100, int(value) if value is not None else (cur if cur >= 0 else 50) + step))
        ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
           f"Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={target}}}) | Out-Null")
        return f"Brightness at {target} percent."
    except Exception:  # noqa: BLE001
        return "I couldn't change the brightness on this screen."


def set_volume(percent):
    percent = max(0, min(100, int(percent)))
    if IS_WIN:
        u = _user32()
        for _ in range(50):                              # all the way down, then up in 2% steps
            u.keybd_event(0xAE, 0, 0, 0)
            u.keybd_event(0xAE, 0, 2, 0)
        for _ in range(percent // 2):
            u.keybd_event(0xAF, 0, 0, 0)
            u.keybd_event(0xAF, 0, 2, 0)
    return f"Volume at {percent - percent % 2} percent."


def wifi(on):
    try:
        r = subprocess.run(["netsh", "interface", "set", "interface", "Wi-Fi", "enable" if on else "disable"],
                           capture_output=True, timeout=10, text=True, creationflags=core.NO_WINDOW)
        if r.returncode == 0:
            return f"Wi-Fi is {'on' if on else 'off'}."
    except Exception:  # noqa: BLE001
        pass
    core.safe_start("ms-settings:network-wifi")
    return "Windows only lets an administrator switch Wi-Fi from here, so I opened the Wi-Fi settings for you."


def core_cfg():
    return _state["aicha"].cfg


def do_type(text):
    if not text.strip():
        return "Type what?"
    if not focus_target():
        return "Click into the app you want me to type in first."
    return "" if type_text(text) else "I couldn't type that."


# -- wiring ---------------------------------------------------------------------------
def setup(aicha):
    _state["aicha"] = aicha
    if IS_WIN:
        threading.Thread(target=_track_foreground, daemon=True).start()

    def early(text, t):
        if _state["dictating"]:                           # everything he says is typed, until he stops it
            if re.fullmatch(r"(stop|end|exit) (dictation|dictating|typing)|dictation (mode )?off|stop writing", t):
                _state["dictating"] = False
                return "Dictation off."
            if t in ("new line", "next line", "nouvelle ligne"):
                do_type("\n")
                return ""
            return do_type(text.strip() + " ")
        if re.fullmatch(r"(start |begin )?dictation( mode)?( on)?|dictate|take dictation|mode dict[eé]e", t):
            _state["dictating"] = True
            return ("Dictation on. Click where you want the text, and I'll type everything you say. "
                    "Say stop dictation when you're done.")
        return None

    def rules(text, t):
        m = re.match(r"(?:type|write here|tape|[eé]cris|ekteb|اكتب)[: ]+(.+)", text.strip(), re.I)
        if m and not re.match(r"\S+ (?:here )?(?:me )?(?:an? |une? |the |le |la )?(?:e-?mail|mail|message|note|lettre|reply|file)\b", t):
            return do_type(m.group(1))
        m = re.fullmatch(r"press (?:the )?(.+?)(?: key| button)?", t)
        if m and m.group(1) in VK:
            focus_target()
            press([VK[m.group(1)]])
            return ""
        for pattern, keys in SHORTCUTS:
            if pattern.fullmatch(t):
                focus_target()
                press(keys)
                return "Done."
        m = re.match(r"(?:close|quit|kill|shut|ferme|fermer|sakker|sakkar|سكر)\s+(?:down\s+)?(.+)", t)
        if m and not re.search(r"\b(yourself|aicha|laptop|pc|computer|ordinateur)\b", m.group(1)):
            return close_app(m.group(1))
        m = re.match(r"(?:switch to|focus on|go back to|bascule sur)\s+(.+)", t)
        if m:
            return switch_to(m.group(1))                  # None -> core tries to open it instead
        if re.search(r"what(?:'s| is| apps are| programs are) (?:running|open)|which apps are open|what do i have open", t):
            return running()
        bright = re.search(r"brightness|luminosit[eé]|سطوع|screen (?:light|brighter|darker|dimmer|too (?:bright|dark))|"
                           r"(?:dim|brighten|darken) (?:the |my )?(?:screen|display)|(?:screen|display) (?:is )?(?:too )?(?:bright|dark|dim)|"
                           r"too (?:bright|dark|dim)|can'?t see (?:the )?screen|hurts? my eyes|how (?:bright|dark)|"
                           r"^(?:a bit |a little |a lot )?(?:brighter|darker|dimmer)$", t)
        if bright:
            lvl = parse_level(t, low=20)
            up = re.search(r"\b(up|increase|raise|more|brighter|higher|brighten|augmente|monte|too dark|too dim|can'?t see)\b", t)
            down = re.search(r"\b(down|decrease|lower|less|darker|dimmer|dim|darken|baisse|diminue|too bright)\b|hurts? my eyes", t)
            asking = re.search(r"\b(what|how|check|current|which|tell me)\b", t) and not re.search(r"\b(set|make|put|turn|change|mets)\b", t)
            if asking:
                return brightness()
            if lvl is not None and re.search(r"\b(to|at)\b|\d", t):
                return brightness(lvl)
            if up and not down:
                return brightness(step=_amount(t))
            if down and not up:
                return brightness(step=-_amount(t))
            if lvl is not None:
                return brightness(lvl)
            return brightness()
        if re.search(r"\b(volume|sound level|le son)\b", t) and not re.search(r"\bmute\b", t):
            lvl = parse_level(t, low=20)
            if lvl is not None and not re.search(r"\b(up|down|louder|quieter|lower|higher)\b(?! than)", t) \
                    or lvl is not None and re.search(r"\bto\b|\bat\b", t):
                return set_volume(lvl)
        m = re.search(r"\b(?:wi-?fi|wireless)\b", t)
        if m and re.search(r"\b(on|off|enable|disable|activate|deactivate|allume|coupe|[eé]teins)\b", t):
            return wifi(bool(re.search(r"\b(on|enable|activate|allume)\b", t)))
        if re.search(r"\bbluetooth\b", t) and re.search(r"\b(on|off|enable|disable|settings|open|allume|coupe)\b", t):
            core.safe_start("ms-settings:bluetooth")
            return "Windows doesn't let me flip Bluetooth directly, so I opened the Bluetooth settings."
        if re.search(r"(empty|clear|vide) (the |my |la )?(recycle bin|bin|trash|corbeille)", t):
            return core.Pending("Empty the recycle bin for good?",
                                run=lambda: (ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue"), "The bin is empty.")[1])
        return None

    aicha.rule(early, early=True)
    aicha.rule(rules)
    aicha.tool("close_app", "Close a running app or program by name.", close_app, {"name": ("string", "app name")})
    aicha.help_lines.append("I can close and switch apps, arrange windows, set brightness and volume, "
                            "press shortcuts, and type what you dictate.")
