"""
Skill: useful nudges only.
She speaks up on her own for a few things that matter, once each, and never during quiet hours or
"do not disturb":  a Classroom deadline getting close (24 hours, then 3 hours), and a low battery.
(Class-starting-soon warnings come from the schedule skill; new mail from real people from the core.)
"""
import ctypes
import datetime as dt
import os

import aicha as core

FILE = os.path.join(core.BASE, "nudges.json")
_state = {"battery": 100, "warned_low": False, "warned_critical": False}


def battery():
    """(percent, plugged in) or None."""
    if not core.IS_WIN:
        return None

    class SPS(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("pct", ctypes.c_byte),
                    ("res", ctypes.c_byte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
    s = SPS()
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) and 0 <= s.pct <= 100:
        return int(s.pct), s.ac == 1
    return None


def battery_lines(reading):
    """What to say (if anything) for a battery reading. Warns at 20% and 10%, once per discharge."""
    if not reading:
        return []
    pct, plugged = reading
    if plugged or pct > 30:
        _state["warned_low"] = _state["warned_critical"] = False
        return []
    if pct <= 10 and not _state["warned_critical"]:
        _state["warned_critical"] = _state["warned_low"] = True
        return [f"Battery is down to {pct} percent. Plug me in now or we both go dark."]
    if pct <= 20 and not _state["warned_low"]:
        _state["warned_low"] = True
        return [f"Battery is at {pct} percent. Time to find the charger."]
    return []


def deadline_lines(due, now=None, seen=None):
    """due: [(when, title, course)]. One nudge when a deadline is within 24 hours, one within 3 hours."""
    now = now or dt.datetime.now()
    seen = seen if seen is not None else set(core.load_json(FILE, []))
    lines = []
    for when, title, course in due:
        hours = (when - now).total_seconds() / 3600
        if hours <= 0 or hours > 24:
            continue
        stage = "3h" if hours <= 3 else "24h"
        key = f"{stage}|{title}|{when:%Y-%m-%d %H:%M}"
        if key in seen:
            continue
        seen.add(key)
        if stage == "3h":
            seen.add(f"24h|{title}|{when:%Y-%m-%d %H:%M}")
            left = f"{max(1, round(hours * 60))} minutes" if hours < 1 else f"about {round(hours)} hours"
            lines.append(f"Heads up: {title} for {course} is due in {left}.")
        else:
            lines.append(f"{title} for {course} is due {'today' if when.date() == now.date() else 'tomorrow'} "
                         f"at {when:%H:%M}. Worth starting if you haven't.")
    if lines:
        try:
            core.save_json(FILE, sorted(seen)[-300:])
        except Exception:  # noqa: BLE001
            pass
    return lines


def setup(aicha):
    def check_battery():
        return battery_lines(battery())

    def check_deadlines():
        g = aicha.google if (aicha.google and aicha.google.connected()) else None
        if g is None and os.path.exists(os.path.join(core.BASE, "token.json")):
            g = aicha.g()
        if not g:
            return []
        try:
            return deadline_lines(g._snapshot(max_age=1500)["due"])
        except Exception:  # noqa: BLE001
            return []

    aicha.watch(check_battery, every=120)
    aicha.watch(check_deadlines, every=max(10, float(aicha.cfg.get("google_check_minutes", 10))) * 60 + 45)
