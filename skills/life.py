"""
Skill: life hub - her memory for the things he must not forget.

Reminders, recurring habits (meds, water, routines), tasks and paperwork deadlines, all in plain words:
  "remind me to take my meds every day at 9am and 9pm"      "remind me about the scholarship form on Friday"
  "add task finish the report by Monday"                     "every weekday at 8 remind me to check my mail"
  "done" / "I took my meds" / "snooze 20 minutes"            "what's on my plate"      "cancel the water reminder"
Important things (meds, paperwork, appointments, or anything he calls important) are repeated gently every
10 minutes until he says it is done. Everything is stored on this laptop only (life.json).
"""
import datetime as dt
import os
import random
import re
import sys
import threading
import time

import aicha as core

FILE = os.path.join(core.BASE, "life.json")
LOCK = threading.RLock()
DAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
        "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
DAYNAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PARTS = {"morning": (9, 0), "noon": (12, 0), "midday": (12, 0), "afternoon": (15, 0), "evening": (19, 0),
         "tonight": (21, 0), "night": (21, 0), "bedtime": (22, 30), "lunch": (13, 0), "dinner": (20, 0)}
IMPORTANT = re.compile(r"\b(meds?|medic\w*|pills?|tablets?|prescription|insulin|paperwork|forms?|papers?|visa|deadline|"
                       r"appointment|rdv|doctor|dentist|exam|bank|rent|bill|invoice|scholarship|application|submit|"
                       r"passport|important|don'?t let me forget|keep reminding|urgent)\b", re.I)
UNITS = {"m": 1, "h": 60, "d": 1440, "w": 10080}
NAG_MIN, NAG_MAX = 10, 6

_state = {"items": [], "last_alert": None}


# ---------------------------------------------------------------------------------------------- storage
def load():
    with LOCK:
        _state["items"] = core.load_json(FILE, [])


def save():
    with LOCK:
        core.save_json(FILE, _state["items"])


def now():
    return dt.datetime.now().replace(microsecond=0)


def iso(d):
    return d.isoformat(timespec="minutes") if d else None


def parse_iso(s):
    try:
        return dt.datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------------- parsing
def _hour(h, mer, ctx_pm=False, ctx_am=False):
    h = int(h)
    if mer:
        mer = mer.replace(".", "").lower()
        if mer == "pm" and h < 12:
            h += 12
        if mer == "am" and h == 12:
            h = 0
        return h
    if h > 12:
        return h
    if ctx_pm and h < 12:
        return h + 12
    if ctx_am:
        return h % 12
    if 1 <= h <= 6:                  # "at 5" means the afternoon
        return h + 12
    return h


_T1 = re.compile(r"(?:\b(?:at|@|by|around|before|vers|[aà])\s*)?\b(\d{1,2})(?:[:h.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\d:])(?!\s*(?:st|nd|rd|th)\b)", re.I)


def extract_times(t):
    """-> ([(hour, minute)], text with the time words removed). Needs 'at', am/pm or a colon, so '2 pills' is not a time."""
    low = t.lower()
    ctx_pm = bool(re.search(r"\b(pm|evening|tonight|night|afternoon)\b", low))
    ctx_am = bool(re.search(r"\b(am|morning)\b", low))
    times, spans = [], []
    pos = 0
    while True:
        m = _T1.search(t, pos)
        if not m:
            break
        pos = m.end()
        lead = m.group(0).strip().lower()
        has_lead = bool(re.match(r"(at|@|by|around|before|vers|[aà])\b", lead)) or lead.startswith("@")
        if not (has_lead or m.group(3) or m.group(2)):
            continue
        after = t[m.end():m.end() + 14].lower()
        if re.match(r"\s*(minutes?|mins?|hours?|hrs?|days?|weeks?|pages?|times?|mg|ml|percent|%)", after):
            continue
        spans.append([m.start(), m.end()])
        times.append((_hour(m.group(1), m.group(3), ctx_pm, ctx_am), int(m.group(2) or 0)))
        # "9am and 9pm" / "9, 14 and 21": bare numbers right after a kept time are times too
        while True:
            c = re.compile(r"\s*(?:,|and|&|et|then)\s*(?:at\s*)?(\d{1,2})(?:[:h.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\d:])", re.I)
            mm = c.match(t, pos)
            if not mm or re.match(r"\s*(minutes?|mins?|hours?|days?|pages?|times?|mg)", t[mm.end():mm.end() + 10], re.I):
                break
            spans[-1][1] = mm.end()
            times.append((_hour(mm.group(1), mm.group(3), ctx_pm, ctx_am), int(mm.group(2) or 0)))
            pos = mm.end()
    for s, e in reversed(spans):
        t = t[:s] + " " + t[e:]
    times = sorted({(h % 24, mi) for h, mi in times})
    for word, (h, mi) in PARTS.items():
        if re.search(rf"\b(?:every |each |in the |this |at )?{word}\b", low) and word in ("noon", "midday", "bedtime", "lunch", "dinner") \
                and not times:
            times.append((h, mi))
    return times, t


def extract_repeat(t):
    """-> (repeat dict | None, text without the repeat words)"""
    low = t.lower()
    m = re.search(r"\bevery (\d+|other|two|three|four|five|six|eight|ten|twelve) ?(minutes?|mins?|hours?|hrs?|days?|weeks?)\b", low)
    if m:
        words = {"other": 2, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10, "twelve": 12}
        n = int(m.group(1)) if m.group(1).isdigit() else words[m.group(1)]
        unit = UNITS[m.group(2)[0]]
        return {"type": "interval", "minutes": n * unit}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\b(every hour|hourly)\b", low)
    if m:
        return {"type": "interval", "minutes": 60}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\bevery ?(?:single )?(day|morning|evening|night|afternoon)\b|\b(daily|everyday|each day|nightly)\b", low)
    if m:
        extra = {"morning": (9, 0), "evening": (19, 0), "night": (21, 0), "afternoon": (15, 0)}.get(m.group(1) or "", None)
        return {"type": "daily", "default": extra}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\bevery (?:week ?day|workday|weekday)s?\b|\bon weekdays\b|\bweekdays\b", low)
    if m:
        return {"type": "weekly", "days": [0, 1, 2, 3, 4]}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\bevery weekend\b|\bon weekends\b", low)
    if m:
        return {"type": "weekly", "days": [5, 6]}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\b(?:every|each|on) ((?:(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*(?:s)?(?:,? ?(?:and )?)?)+)", low)
    if m and re.search(r"\bevery\b|\bon (?:mon|tue|wed|thu|fri|sat|sun)[a-z]*s\b", low[max(0, m.start() - 6):m.end()]):
        days = sorted({DAYS[w] for w in re.findall(r"[a-z]+", m.group(1)) if w.rstrip("s") in DAYS or w in DAYS
                       for w in [w if w in DAYS else w.rstrip("s")]})
        if days:
            return {"type": "weekly", "days": days}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\bevery week\b|\bweekly\b", low)
    if m:
        return {"type": "weekly", "days": [now().weekday()]}, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\bevery month\b|\bmonthly\b", low)
    if m:
        return {"type": "monthly", "day": now().day}, t[:m.start()] + " " + t[m.end():]
    return None, t


def extract_date(t, ref=None):
    """-> (date | None, soonest datetime if 'in 20 minutes' style | None, text without the date words)"""
    ref = ref or now()
    low = t.lower()
    m = re.search(r"\bin (\d+|an?|one|two|three|four|five|ten|fifteen|twenty|thirty|forty five|half an) ?(minutes?|mins?|hours?|hrs?|days?|weeks?)\b", low)
    if m:
        w = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15,
             "twenty": 20, "thirty": 30, "forty five": 45, "half an": 0.5}
        n = int(m.group(1)) if m.group(1).isdigit() else w[m.group(1)]
        when = ref + dt.timedelta(minutes=n * UNITS[m.group(2)[0]])
        return None, when.replace(second=0), t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\b(day after tomorrow|tomorrow|tmrw|tonight|today|this evening|this afternoon|this morning)\b", low)
    if m:
        d = {"day after tomorrow": 2, "tomorrow": 1, "tmrw": 1}.get(m.group(1), 0)
        return (ref + dt.timedelta(days=d)).date(), None, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\b(?:on |by |next |this |before )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b(?!s\b)", low)
    if m:
        wd = DAYS[m.group(1)]
        add = (wd - ref.weekday()) % 7
        if add == 0 or (m.group(0).startswith("next") and add < 7 and False):
            add = 7 if add == 0 else add
        return (ref + dt.timedelta(days=add)).date(), None, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\bnext week\b", low)
    if m:
        return (ref + dt.timedelta(days=7)).date(), None, t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), None, t[:m.start()] + " " + t[m.end():]
        except ValueError:
            pass
    m = re.search(r"\b(?:on |by )?(?:the )?(\d{1,2})(?:st|nd|rd|th)(?: of)?(?: (january|february|march|april|may|june|july|august|september|october|november|december))?\b", low)
    if m:
        day = int(m.group(1))
        months = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
        month = months.index(m.group(2)) + 1 if m.group(2) else ref.month
        year = ref.year
        try:
            d = dt.date(year, month, day)
            if d < ref.date():
                d = dt.date(year + (1 if m.group(2) else 0), month + (0 if m.group(2) else 1) if month < 12 or m.group(2) else 1, day)
            return d, None, t[:m.start()] + " " + t[m.end():]
        except ValueError:
            pass
    return None, None, t


def clean_text(t):
    t = re.sub(r"\s+", " ", t).strip(" ,.;:!?-")
    t = re.sub(r"^(?:to|about|of|that|for|me to|me about|me of)\s+", "", t, flags=re.I)
    t = re.sub(r"\s+(?:at|on|by|every|in|and|then|before|around)$", "", t, flags=re.I)
    t = re.sub(r"\b(?:please|pls|thanks|thank you)\b", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.;:!?-")
    return t


def parse_item(sentence, ref=None):
    """'take my meds every day at 9am and 9pm' -> dict(text, repeat, times, date, soon, important)"""
    ref = ref or now()
    t = sentence
    important = bool(re.search(r"\bimportant|don'?t let me forget|keep reminding( me)?|until i say done|nag me\b", t, re.I))
    t = re.sub(r"\b(?:it'?s |this is )?important\b|\bdon'?t let me forget\b|\bkeep reminding( me)?\b|\buntil i say done\b|\bnag me\b", " ", t, flags=re.I)
    repeat, t = extract_repeat(t)
    date, soon, t = extract_date(t, ref)
    times, t = extract_times(t)
    text = clean_text(t)
    if IMPORTANT.search(text):
        important = True
    warn, low = None, sentence.lower()
    for word, ok in (("morning", lambda h: h < 13), ("afternoon", lambda h: 12 <= h < 19),
                     ("evening", lambda h: h >= 16), ("night", lambda h: h >= 18 or h < 5)):
        if times and re.search(rf"\b{word}\b", low) and not any(ok(h) for h, _ in times):
            warn = f"You said {word}, but {times[0][0]:02d}:{times[0][1]:02d} isn't in the {word}. I used {times[0][0]:02d}:{times[0][1]:02d}"
    return {"text": text, "repeat": repeat, "times": times, "date": date, "soon": soon, "important": important, "warn": warn}


# ---------------------------------------------------------------------------------------------- scheduling
def next_occurrence(rep, after, times=None):
    """The first fire time strictly after `after` for a repeat rule."""
    times = times or rep.get("times") or []
    if rep["type"] == "interval":
        base = parse_iso(rep.get("anchor")) or after
        step = dt.timedelta(minutes=rep["minutes"])
        n = int((after - base) / step) + 1 if after >= base else 0
        return base + step * max(n, 0) if base + step * max(n, 0) > after else base + step * (max(n, 0) + 1)
    if not times:
        times = [tuple(rep["default"])] if rep.get("default") else [(9, 0)]
    for add in range(0, 400):
        day = (after + dt.timedelta(days=add)).date()
        if rep["type"] == "weekly" and day.weekday() not in rep["days"]:
            continue
        if rep["type"] == "monthly" and day.day != rep["day"]:
            continue
        for h, mi in sorted(times):
            cand = dt.datetime.combine(day, dt.time(h, mi))
            if cand > after:
                return cand
    return None


def build_item(sentence, force_important=False):
    p = parse_item(sentence)
    if not p["text"]:
        return None, "What should I remind you about?"
    it = {"warn": p["warn"], "id": f"{int(time.time() * 1000) % 10**9}{random.randint(10, 99)}", "text": p["text"], "important": p["important"] or force_important,
          "repeat": None, "next": None, "fires": [], "due": None, "status": "open", "awaiting": None, "nags": 0,
          "last_alert": None, "snooze": None, "history": [], "created": iso(now()),
          "_times": [list(x) for x in p["times"]]}
    ref = now()
    if p["repeat"]:
        rep = dict(p["repeat"])
        rep["times"] = p["times"]
        if rep["type"] == "interval":
            rep["anchor"] = iso(p["soon"] or ref)
        it["repeat"] = rep
        if rep["type"] != "interval" and not rep["times"] and not rep.get("default"):
            it["needs_time"] = True                             # "every day take my meds": never guess the hour
            it["next"] = None
        else:
            first = next_occurrence(rep, ref)
            if p["date"] and p["times"]:                          # "every day from tomorrow at 9"
                first = max(first, dt.datetime.combine(p["date"], dt.time(*p["times"][0])))
            it["next"] = iso(first)
    elif p["soon"]:
        it["next"] = iso(p["soon"])
    elif p["date"] or p["times"]:
        d = p["date"] or ref.date()
        times = p["times"] or [PARTS["tonight"] if re.search(r"tonight", sentence, re.I) else (9, 0)]
        fires = []
        for h, mi in times:
            when = dt.datetime.combine(d, dt.time(h, mi))
            if when <= ref and not p["date"]:
                when += dt.timedelta(days=1)                 # "at 9" said at 10pm means tomorrow
            if when > ref:
                fires.append(when)
        if p["date"] and not p["times"]:
            it["due"] = iso(dt.datetime.combine(d, dt.time(23, 59)))
            if it["important"] and d > ref.date():
                eve = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(18, 0))
                if eve > ref:
                    fires.insert(0, eve)
            if not fires and d == ref.date():
                fires.append(ref + dt.timedelta(minutes=1))
        elif fires:
            it["due"] = iso(fires[-1])
        fires.sort()
        it["fires"] = [iso(f) for f in fires]
        it["next"] = it["fires"][0] if fires else None
        if not fires:
            return None, "That time has already passed. When should I remind you?"
    return it, None


def when_phrase(d):
    d = parse_iso(d) if isinstance(d, str) else d
    if not d:
        return ""
    n = now()
    if d.date() == n.date():
        day = "today"
    elif d.date() == (n + dt.timedelta(days=1)).date():
        day = "tomorrow"
    elif (d.date() - n.date()).days < 7:
        day = DAYNAMES[d.weekday()]
    else:
        day = f"{DAYNAMES[d.weekday()]} the {core.ordinal(d.day)}"
    clock = "" if (d.hour, d.minute) == (23, 59) else f" at {d:%H:%M}"
    return day + clock


def repeat_phrase(rep):
    if not rep:
        return ""
    times = rep.get("times") or ([tuple(rep["default"])] if rep.get("default") else [])
    at = (" at " + " and ".join(f"{h:02d}:{m:02d}" for h, m in times)) if times else ""
    if rep["type"] == "interval":
        m = rep["minutes"]
        return "every hour" if m == 60 else f"every {m // 60} hours" if m % 60 == 0 else f"every {m} minutes"
    if rep["type"] == "daily":
        return "every day" + at
    if rep["type"] == "weekly":
        d = rep["days"]
        if d == [0, 1, 2, 3, 4]:
            return "every weekday" + at
        if d == [5, 6]:
            return "every weekend" + at
        return "every " + " and ".join(DAYNAMES[i] for i in d) + at
    return "every month" + at


# ---------------------------------------------------------------------------------------------- the clock
VERBS = re.compile(r"^(take|call|pay|send|submit|buy|study|drink|check|go|finish|fill|print|bring|book|renew|email|text|write|read|clean|"
                   r"do|prepare|pick|pack|water|wash|charge|review|revise|upload|download|sign|visit|meet|pray|eat|sleep|stretch|walk|"
                   r"exercise|work out|apply|register|collect|return|cancel|confirm|ask|talk|message|leave|start|stop)\b", re.I)


def phrase(text, kind=0):
    """'take my meds' -> 'Time to take my meds.'; a noun like 'scholarship form' -> 'Reminder: scholarship form.'"""
    if VERBS.match(text):
        return ["Time to {t}.", "Hey, time to {t}.", "Don't forget to {t}."][kind % 3].format(t=text)
    return ["Reminder: {t}.", "Heads up: {t}.", "Don't forget: {t}."][kind % 3].format(t=text)


GENTLE = None
NAGS = ["Still here with a small nudge about {t}. Say done when it's done.",
        "Just checking in: {t}. No rush, but I don't want you to forget it.",
        "Hey, {t} is still waiting. Say done once it's handled, or snooze if you need a moment."]


def alert(text):
    core.events.put(("alert", text))
    _state["last_alert"] = now()


def tick():
    n = now()
    changed = False
    with LOCK:
        for it in _state["items"]:
            if it["status"] != "open":
                continue
            nxt = parse_iso(it["next"])
            if nxt and nxt <= n:
                late = (n - nxt).total_seconds() > 900
                first = (f"Earlier you wanted me to remind you: {it['text']}." if late
                         else phrase(it["text"], random.randint(0, 2)))
                alert(first)
                it["last_alert"] = iso(n)
                it["nags"] = 0
                it["snooze"] = None
                if it["important"]:
                    it["awaiting"] = iso(n)
                if it["repeat"]:
                    it["next"] = iso(next_occurrence(it["repeat"], max(n, nxt)))
                else:
                    if it["fires"]:
                        it["fires"].pop(0)
                    it["next"] = it["fires"][0] if it["fires"] else None
                    if not it["next"] and not it["important"]:
                        it["status"] = "done"
                        it["history"].append(iso(n))
                changed = True
                continue
            if it.get("awaiting") and it["important"]:
                last = parse_iso(it["last_alert"]) or n
                snz = parse_iso(it["snooze"])
                if snz and snz > n:
                    continue
                if (n - last).total_seconds() >= NAG_MIN * 60 and (snz or it["nags"] < NAG_MAX):
                    it["nags"] += 1
                    it["snooze"] = None
                    if it["nags"] >= NAG_MAX:
                        alert(f"I'll stop nudging you about {it['text']} now. It stays on your list whenever you're ready.")
                        it["awaiting"] = None
                        it["overdue"] = True
                    else:
                        alert(random.choice(NAGS).format(t=it["text"]))
                    it["last_alert"] = iso(n)
                    changed = True
        _state["items"] = [i for i in _state["items"] if not (i["status"] == "done" and
                           (n - (parse_iso(i["history"][-1]) if i["history"] else n)).days > 14)]
    if changed:
        save()


def evening_review():
    """Once a day around 21:30: what got done, what is still open, how tomorrow starts."""
    n = now()
    if not (n.hour == 21 and n.minute >= 30) or _state.get("reviewed") == n.date().isoformat():
        return
    _state["reviewed"] = n.date().isoformat()
    done = sorted({i["text"] for i in _state["items"] for h in i["history"] if (parse_iso(h) or n).date() == n.date()})
    still = [i["text"] for i in _state["items"] if i["status"] == "open" and (i.get("overdue") or i.get("awaiting"))]
    tom = plan(n.date() + dt.timedelta(days=1))
    if not (done or still or tom):
        return
    bits = ["Quick evening check-in."]
    if done:
        bits.append("Today you got done: " + ", ".join(done[:5]) + ". Nice.")
    if still:
        bits.append("Still open: " + ", ".join(still[:3]) + ". Want to move them to tomorrow?")
        _state["review_open"] = ([i["id"] for i in _state["items"] if i["text"] in still[:3]], iso(n))
    if tom:
        first = next((r for r in tom if r[0] != "--:--"), tom[0])
        bits.append(f"Tomorrow starts with {first[1]}" + (f" at {first[0]}" if first[0] != "--:--" else "") + ".")
    core.events.put(("nudge", " ".join(bits)))


def loop():
    time.sleep(12)
    while True:
        try:
            evening_review()
        except Exception as e:  # noqa: BLE001
            core.out(f"   (evening check-in snag: {e})")
        try:
            tick()
        except Exception as e:  # noqa: BLE001
            core.out(f"   (life hub snag: {e})")
        time.sleep(20)


# ---------------------------------------------------------------------------------------------- actions
def _words(s):
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", s.lower())} - {"the", "and", "for", "that", "this", "with", "take", "have", "get", "make"}


def find(query, only_open=True):
    q = _words(query)
    best = None
    for it in _state["items"]:
        if only_open and it["status"] != "open":
            continue
        cq, ci = canon(query), canon(it["text"])
        hit = len(cq & ci)
        if cq and hit * 2 < len(cq):
            continue                                              # "i called my mom about rent" is not "pay rent"
        score = len(q & _words(it["text"])) + hit
        if score and (best is None or score > best[0]):
            best = (score, it)
    return best[1] if best else None


_PAST = {"took": "take", "taken": "take", "paid": "pay", "sent": "send", "submitted": "submit", "called": "call",
         "bought": "buy", "did": "do", "done": "do", "finished": "finish", "completed": "complete", "cleaned": "clean",
         "studied": "study", "drank": "drink", "renewed": "renew", "printed": "print", "emailed": "email",
         "texted": "text", "booked": "book", "filled": "fill", "checked": "check"}


class _Match:
    def __init__(self, obj):
        self._o = obj

    def group(self, n=0):
        return self._o

    def groups(self):
        return (self._o,)


def _past_done(t):
    """'i took my meds' -> 'my meds' only if an open item is about TAKING meds;
    'i called mom about the rent' must not tick off 'pay rent'."""
    m = re.match(r"(?:i(?:'ve| have)? )?(?:just |already )?(" + "|".join(_PAST) + r") (.+)$", t)
    if not m:
        return None
    base, obj = _PAST[m.group(1)], m.group(2)
    it = find(obj)
    if not it:
        return None
    first = it["text"].split()[0].lower()
    if VERBS.match(first) and first != base and not (base == "do" or base == "complete" or base == "finish"):
        return None
    extra = canon(obj) - canon(it["text"])
    if len(extra) > 1:                                    # "my meds" fine; "mom about the rent" is about something else
        return None
    return _Match(obj)


def awaiting_item():
    n = now()
    def pending(i):
        la = parse_iso(i["last_alert"])
        done_since = bool(i["history"]) and la and parse_iso(i["history"][-1]) >= la
        if i["status"] != "open" or done_since:
            return False
        return bool(i.get("awaiting") or i.get("overdue") or (la and (n - la).total_seconds() < 3 * 3600))
    c = [i for i in _state["items"] if pending(i)]
    c.sort(key=lambda i: i["last_alert"] or "", reverse=True)
    return c[0] if c else None


def complete(query=None):
    with LOCK:
        it = find(query) if query and query.strip() else awaiting_item()
        if not it and query and query.strip():
            it = awaiting_item() if len(_words(query)) == 0 else None
        if not it:
            return None
        if it.get("repeat") and it["history"]:           # meds safety: don't log the same dose twice
            last = parse_iso(it["history"][-1])
            occ = [o for o in occurrences(it, now().date()) if o <= now() + dt.timedelta(hours=2)]
            since = (occ[-1] - dt.timedelta(hours=3)) if occ else now() - dt.timedelta(hours=3)
            if last and last >= since:
                return (f"You already ticked off {it['text']} at {last:%H:%M}. I didn't count it twice."
                        + (" If you took it again, check the dose." if re.search(r"\b(med|meds|pill|pills|medication|medicine|dose)\b", it["text"]) else ""))
        it["history"].append(iso(now()))
        it["awaiting"], it["nags"], it["snooze"], it["overdue"] = None, 0, None, False
        if not it["repeat"]:
            it["status"], it["next"], it["fires"] = "done", None, []
        save()
    praise = random.choice(["Done. Well done.", "Nice, that's off your mind.", "Good. One less thing to carry.", "Done and dusted."])
    return f"{praise} Checked off: {it['text']}." + (f" I'll remind you again {repeat_phrase(it['repeat'])}." if it["repeat"] else "")


def snooze(minutes=15, query=None):
    with LOCK:
        it = find(query) if query else awaiting_item()
        if not it:
            return None
        it["snooze"] = iso(now() + dt.timedelta(minutes=minutes))
        it["last_alert"] = iso(now() + dt.timedelta(minutes=minutes) - dt.timedelta(minutes=NAG_MIN))
        it["awaiting"] = it["awaiting"] or iso(now())
        if not it["important"]:
            it["next"] = iso(now() + dt.timedelta(minutes=minutes)) if not it["repeat"] else it["next"]
            if not it["repeat"]:
                it["fires"].insert(0, it["next"])
        save()
    return f"Okay, I'll come back to {it['text']} in {minutes} minutes."


def remove(query):
    with LOCK:
        it = find(query, only_open=False)
        if not it:
            return f"I don't have anything called {query} on your list."
        _state["items"].remove(it)
        save()
    return f"Removed {it['text']}."


def plate():
    n = now()
    items = [i for i in _state["items"] if i["status"] == "open"]
    if not items:
        return "Your list is empty. Nothing is waiting on you."
    over, today, later, loose = [], [], [], []
    for i in items:
        nxt = parse_iso(i["next"])
        due = parse_iso(i["due"])
        label = i["text"] + (f" ({repeat_phrase(i['repeat'])})" if i["repeat"] else "")
        if i.get("overdue") or (due and due < n and not i["repeat"]):
            over.append(i["text"])
        elif nxt and nxt.date() == n.date():
            today.append(f"{i['text']} at {nxt:%H:%M}")
        elif nxt or due:
            later.append(f"{i['text']} {when_phrase(nxt or due)}" if not i["repeat"] else label)
        else:
            loose.append(i["text"])
    bits = []
    if over:
        bits.append("Still waiting on you: " + "; ".join(over[:4]) + ".")
    if today:
        bits.append("Today: " + "; ".join(today[:5]) + ".")
    if later:
        bits.append("Coming up: " + "; ".join(later[:4]) + ".")
    if loose:
        bits.append("No date yet: " + "; ".join(loose[:4]) + ".")
    return " ".join(bits)


def briefing():
    """One short sentence for the boot summary, or None when there is nothing that needs him."""
    n = now()
    over, today = [], []
    for i in _state["items"]:
        if i["status"] != "open":
            continue
        nxt, due = parse_iso(i["next"]), parse_iso(i["due"])
        if i.get("overdue") or (due and due < n and not i["repeat"]):
            over.append(i["text"])
        elif nxt and nxt.date() == n.date():
            today.append(f"{i['text']} at {nxt:%H:%M}")
    bits = []
    if _state.get("tidy_note"):
        bits.append(_state.pop("tidy_note"))
    if over:
        bits.append("Still open: " + "; ".join(over[:3]) + ".")
    if today:
        bits.append("Today: " + "; ".join(today[:4]) + ".")
    return " ".join(bits) or None


# ---------------------------------------------------------------------------------------------- smarts
SYN = {"med": "meds", "meds": "meds", "medicine": "meds", "medicines": "meds", "medication": "meds", "medications": "meds",
       "pill": "meds", "pills": "meds", "tablet": "meds", "tablets": "meds", "drug": "meds", "drugs": "meds",
       "paper": "paperwork", "papers": "paperwork", "form": "paperwork", "forms": "paperwork", "document": "paperwork",
       "documents": "paperwork", "doc": "doctor", "docs": "paperwork", "rdv": "appointment"}
STOP = set("the and for that this with take have get make do my your me to a an of at on in i need must should remember remind "
           "dont don forget please also again every each day daily morning evening night afternoon today tomorrow tonight time "
           "times important about up out some it is are be".split())


def canon(text):
    out = set()
    for w in re.findall(r"[a-zà-ÿ]+", (text or "").lower()):
        w = SYN.get(w, w)
        if len(w) > 3 and w.endswith("s") and w not in SYN.values():
            w = w[:-1]
        if w not in STOP and len(w) > 1:
            out.add(w)
    return out


def similar(a, b):
    A, B = canon(a), canon(b)
    if not A or not B:
        return (a or "").strip().lower() == (b or "").strip().lower()
    inter = len(A & B)
    small = min(len(A), len(B))
    return bool(inter) and (inter / len(A | B) >= 0.6 or (A <= B or B <= A) and small >= 2)


def _tset(rep):
    return {tuple(t) for t in (rep.get("times") or [])}


def reconcile(new):
    """Is this item already on the list? -> (action, existing, note). Never makes two reminders for one task."""
    for e in _state["items"]:
        if e["status"] != "open" or e is new or not similar(e["text"], new["text"]):
            continue
        er, nr = e.get("repeat"), new.get("repeat")
        if er and not nr and er.get("type") != "interval":       # "a reminder for my meds at 9 and 21" = the meds habit
            nt = {tuple(x) for x in (new.get("_times") or [])}
            if not new.get("due") or not nt or nt <= _tset(er):
                return "same", e, ""
        if bool(er) != bool(nr):
            continue                                             # a habit and a one-off are different things
        if er and nr:
            if er["type"] == "interval" or nr["type"] == "interval":
                if er == nr or er.get("minutes") == nr.get("minutes"):
                    return "same", e, ""
                e["repeat"], e["next"] = nr, new["next"]
                return "moved", e, ""
            same_rule = er["type"] == nr["type"] and er.get("days") == nr.get("days") and er.get("day") == nr.get("day")
            et, nt = _tset(er), _tset(nr)
            if same_rule:
                if new.get("needs_time") or nt <= et:
                    return "same", e, ""
                if not et:
                    er["times"] = sorted(nt)
                    e.pop("needs_time", None)
                    note = ""
                else:
                    er["times"] = sorted(et | nt)
                    note = "I added it as another time. Say only that time if you meant to replace the old one."
                e["next"] = iso(next_occurrence(er, now()))
                return "merged", e, note
            e["repeat"] = nr
            e["next"] = new["next"]
            e.pop("needs_time", None)
            return "moved", e, ""
        if not new["next"]:
            return "same", e, ""                                  # nothing new in it: keep the one I have
        a, b = parse_iso(e["next"]), parse_iso(new["next"])
        if a and b and a == b:
            return "same", e, ""
        if (not a) or (a.date() == b.date()) or (a.date() < now().date()):
            e["fires"], e["next"], e["due"] = new["fires"], new["next"], new["due"]
            e["important"] = e["important"] or new["important"]
            return "moved", e, ""
        return "new", None, f"You also have it {when_phrase(a)}."     # another day: keep both, but say so
    return "new", None, ""


def _classes(day):
    sch = sys.modules.get("aicha_skill_schedule")
    try:
        return sch.classes_on(day) if sch else []
    except Exception:  # noqa: BLE001
        return []


def clash(it):
    """A reminder landing in the middle of a class: tell him, don't stay silent."""
    n = parse_iso(it.get("next"))
    if not n or (n.hour, n.minute) == (23, 59):
        return ""
    t = f"{n:%H:%M}"
    for c in _classes(n.date()):
        if c.get("start") and c.get("end") and c["start"] <= t < c["end"]:
            return f"Heads up, that's during {c.get('title', 'a class')} ({c['start']} to {c['end']})."
    return ""


def add_item(sentence, force_important=False):
    """-> (action, item, extra notes). action: new / same / merged / moved / error"""
    it, err = build_item(sentence, force_important)
    if err:
        return "error", None, err
    with LOCK:
        action, e, note = reconcile(it)
        it.pop("_times", None)
        if action == "new":
            _state["items"].append(it)
        target = it if action == "new" else e
    save()
    return action, target, note


def _speak_item(action, it, note=""):
    if action == "error":
        return note
    txt = it["text"]
    if action == "same":
        when = repeat_phrase(it["repeat"]) if it.get("repeat") else when_phrase(it["next"] or it["due"])
        say = f"You already have that: {txt}" + (f", {when}." if when else ".") + " I didn't add a second one."
    elif action == "merged":
        say = f"You already had {txt}. Now it's {repeat_phrase(it['repeat'])}. {note}".strip()
    elif action == "moved":
        when = repeat_phrase(it["repeat"]) if it.get("repeat") else when_phrase(it["next"] or it["due"])
        say = f"You already had {txt}, so I updated it instead of adding another. It's now {when}."
    elif it.get("needs_time"):
        say = f"Okay, {txt}. What time should I remind you? Say a time, or morning, evening, or both."
        _state.setdefault("ask", []).append({"id": it["id"], "at": iso(now())})
    elif it["repeat"]:
        say = f"Okay, I'll remind you to {txt} {repeat_phrase(it['repeat'])}."
    elif it["next"]:
        say = f"Okay, I'll remind you to {txt} {when_phrase(it['next'] if not it['important'] or len(it['fires']) < 2 else it['due'])}."
        if it["important"] and len(it["fires"]) > 1:
            say = f"Okay, {txt} is due {when_phrase(it['due'])}. I'll remind you the evening before too."
    else:
        say = f"Added to your list: {txt}."
    if action == "new" and not it.get("needs_time") and it["important"] and not it.get("_quiet"):
        say += " Since it matters, I'll keep reminding you until you say it's done."
    if it.get("warn") and action in ("new", "moved", "merged"):
        say += f" ({it['warn']}.)"
    c = clash(it) if action in ("new", "moved") else ""
    if c:
        say += " " + c
    if action == "new" and note:
        say += " " + note
    return say


def add(sentence, force_important=False):
    action, it, note = add_item(sentence, force_important)
    return _speak_item(action, it, note)


_WHEN = re.compile(r"\b(?:tomorrow|today|tonight|this (?:morning|afternoon|evening)|next (?:week|month|\w+day)|(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
                   r"at \d|by \d|by (?:mon|tues|wednes|thurs|fri|satur|sun)day|by tomorrow|in \d+ (?:min|minute|hour)|every )", re.I)


def add_several(sentence):
    """'remind me to call mom and to buy bread tomorrow' -> two reminders, both tomorrow."""
    alt = VERBS.pattern[VERBS.pattern.index("(") + 1:VERBS.pattern.rindex(")")]
    look = r"(?=(?:" + alt + r")\b)"
    parts = [p.strip(" ,.") for p in re.split(r"\s+and (?:also |then )?(?:to )?" + look + r"|,\s*(?:and\s+)?(?:to )?" + look, sentence)
             if p and p.strip(" ,.")]
    parts = [re.sub(r"^to ", "", p) for p in parts]
    if len(parts) < 2 or any(len(p.split()) < 2 for p in parts):
        return add(sentence)
    tail = _WHEN.search(parts[-1])
    when = parts[-1][tail.start():] if tail else ""
    out = []
    for n, p in enumerate(parts):
        if when and n < len(parts) - 1 and not _WHEN.search(p):
            p = f"{p} {when}"
        out.append(add(p))
    return " ".join(out)


# --- answering "what time?" ----------------------------------------------------------------------
def loose_times(t):
    """'9 and 21', '8am and 8pm', 'morning and evening', 'at night' -> [(h, m)] for a bare answer."""
    t = t.lower()
    out = []
    for word, (h, mi) in PARTS.items():
        if re.search(rf"\b{word}\b", t):
            out.append((h, mi))
    for m in re.finditer(r"\b(\d{1,2})(?:[:h.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\b", t):
        h = _hour(m.group(1), m.group(3), bool(re.search(r"\b(pm|evening|night)\b", t)), bool(re.search(r"\b(am|morning)\b", t)))
        if h < 24 and int(m.group(2) or 0) < 60:
            out.append((h, int(m.group(2) or 0)))
    return sorted(set(out))


def answer_time(t):
    asks = [a for a in _state.get("ask", []) if (now() - (parse_iso(a["at"]) or now())).total_seconds() < 900]
    _state["ask"] = asks
    if not asks:
        return None
    if re.fullmatch(r"(?:no|nope|cancel|never ?mind|forget it|skip|leave it)\W*", t):
        _state["ask"] = []
        return "Okay, I'll leave it without a time. Tell me when you want it."
    if len(t.split()) > 9 or "?" in t:
        return None
    rest = re.sub(r"\b(?:at|around|by|and|&|both|every|each|day|daily|in the|the|o'?clock|h|am|pm|a\.m\.|p\.m\.|morning|mornings|"
                  r"evening|evenings|night|nights|tonight|noon|midday|afternoon|lunch|bedtime|please|ok|okay|"
                  r"\d{1,2}(?:[:h.]\d{2})?(?:am|pm|h)?)\b|[,.:]", " ", t).strip()
    if rest:                                              # "move the bank call to friday at 3pm" is not an answer
        return None
    times = loose_times(t)
    if not times:
        return None
    a = asks.pop(0)
    it = next((i for i in _state["items"] if i["id"] == a["id"]), None)
    if not it:
        return None
    with LOCK:
        it["repeat"]["times"] = [list(x) for x in times]
        it.pop("needs_time", None)
        it["next"] = iso(next_occurrence(it["repeat"], now()))
    save()
    more = next((i for i in _state["items"] if asks and i["id"] == asks[0]["id"]), None)
    return (f"Got it: {it['text']} {repeat_phrase(it['repeat'])}."
            + (f" Next, what time for {more['text']}?" if more else ""))


# --- tidy, edit, status, plan ------------------------------------------------------------------------
def tidy_all():
    """Clean wording left over in old items and merge duplicates. -> number merged."""
    merged = 0
    with LOCK:
        for it in _state["items"]:
            if it["status"] == "open":
                p = parse_item(it["text"])
                if p["text"] and p["text"].lower() != it["text"].lower():
                    it["text"] = p["text"]
        keep = []
        for it in _state["items"]:
            if it["status"] != "open":
                keep.append(it)
                continue
            dup = None
            for k in keep:
                if k["status"] == "open" and similar(k["text"], it["text"]) and bool(k.get("repeat")) == bool(it.get("repeat")):
                    dup = k
                    break
            if not dup:
                keep.append(it)
                continue
            merged += 1
            if dup.get("repeat") and it.get("repeat") and dup["repeat"]["type"] == it["repeat"]["type"] != "interval":
                dup["repeat"]["times"] = sorted(_tset(dup["repeat"]) | _tset(it["repeat"]))
                dup["next"] = iso(next_occurrence(dup["repeat"], now()))
            dup["history"] = sorted(set(dup["history"]) | set(it["history"]))
            dup["important"] = dup["important"] or it["important"]
        _state["items"] = keep
    if merged:
        save()
    return merged


def reschedule(it, rest):
    p = parse_item(rest)
    if not (p["times"] or p["date"] or p["repeat"] or p["soon"]):
        return None
    with LOCK:
        if it.get("repeat") or p["repeat"]:
            rep = dict(p["repeat"] or it["repeat"])
            rep["times"] = [list(x) for x in (p["times"] or it["repeat"].get("times") or [])] if it.get("repeat") or p["times"] else []
            if p["repeat"] and not p["times"] and it.get("repeat"):
                rep["times"] = it["repeat"].get("times") or []
            if rep["type"] == "interval":
                rep["anchor"] = iso(p["soon"] or now())
            it["repeat"] = rep
            it.pop("needs_time", None)
            it["next"] = iso(next_occurrence(rep, now()))
        else:
            old = parse_iso(it["next"]) or parse_iso(it["due"]) or now()
            if p["soon"]:
                when = p["soon"]
            else:
                d = p["date"] or old.date()
                h, mi = (p["times"][0] if p["times"] else (old.hour, old.minute))
                when = dt.datetime.combine(d, dt.time(h, mi))
                if when <= now() and not p["date"]:
                    when += dt.timedelta(days=1)
            it["fires"], it["next"], it["due"] = [iso(when)], iso(when), iso(when)
        it["awaiting"], it["nags"], it["snooze"], it["overdue"] = None, 0, None, False
    save()
    when = repeat_phrase(it["repeat"]) if it.get("repeat") else when_phrase(it["next"])
    return f"Moved {it['text']}: {when}." + (" " + clash(it) if clash(it) else "")


def status_of(query):
    items = [i for i in _state["items"] if similar(i["text"], query) or (canon(query) & canon(i["text"]))]
    if not items:
        return f"I don't have anything like {query} on your list."
    it = max(items, key=lambda i: len(canon(query) & canon(i["text"])))
    today = now().date()
    done = [parse_iso(h) for h in it["history"] if parse_iso(h) and parse_iso(h).date() == today]
    due = []
    if it.get("repeat"):
        due = [o for o in occurrences(it, today)]
    left = [o for o in due if o > now()]
    if done:
        s = "Yes, you did it today at " + " and ".join(f"{d:%H:%M}" for d in done) + "."
        if left:
            s += f" Still ahead: {', '.join(f'{o:%H:%M}' for o in left)}."
        return s
    if due:
        past = [o for o in due if o <= now()]
        if past:
            return f"Not yet. {it['text']} was due at {past[-1]:%H:%M}. Say done when you've done it."
        return f"Not yet. It's due at {due[0]:%H:%M}."
    return f"I have no record of {it['text']} today."


def occurrences(it, day):
    out = []
    if it["status"] != "open":
        return out
    if it.get("repeat"):
        rep = it["repeat"]
        if rep["type"] == "interval" or (not rep.get("times") and not rep.get("default")):
            return out
        cur = next_occurrence(rep, dt.datetime.combine(day, dt.time(0, 0)) - dt.timedelta(minutes=1))
        while cur and cur.date() == day and len(out) < 12:
            out.append(cur)
            cur = next_occurrence(rep, cur)
        return out
    for f in it["fires"] or ([it["next"]] if it["next"] else []):
        d = parse_iso(f)
        if d and d.date() == day:
            out.append(d)
    due = parse_iso(it["due"])
    if not out and due and due.date() == day:
        out.append(due)
    return out


def plan(day):
    rows = []
    for c in _classes(day):
        rows.append((c["start"], f"{c.get('kind') + ' ' if c.get('kind') else ''}{c['title']}" + (f" in {c['place']}" if c.get("place") else ""), "class", c.get("end")))
    for it in _state["items"]:
        for o in occurrences(it, day):
            rows.append(("--:--" if (o.hour, o.minute) == (23, 59) else f"{o:%H:%M}", ("due: " if (o.hour, o.minute) == (23, 59) else "") + it["text"], "item", None))
    rows.sort(key=lambda r: (r[0] == "--:--", r[0]))
    return rows


def _free_gap(rows):
    spans = sorted((r[0], r[3]) for r in rows if r[2] == "class" and r[3])
    best, cur = None, "08:00"
    for s0, e0 in spans + [("20:00", "20:00")]:
        if s0 > cur:
            a = int(cur[:2]) * 60 + int(cur[3:])
            b = int(s0[:2]) * 60 + int(s0[3:])
            if b - a >= 90 and (not best or b - a > best[0]):
                best = (b - a, cur, s0)
        cur = max(cur, e0)
    return best


def plan_text(day):
    label = "Today" if day == now().date() else "Tomorrow" if day == now().date() + dt.timedelta(days=1) else DAYNAMES[day.weekday()]
    rows = plan(day)
    if day == now().date():
        rows = [r for r in rows if r[0] == "--:--" or r[0] >= f"{now():%H:%M}"]
        label = "The rest of today"
    if not rows:
        if not _classes(day) and not (sys.modules.get("aicha_skill_schedule") and sys.modules["aicha_skill_schedule"]._load()):
            return f"{label} is empty. I have no timetable and nothing on your list for it."
        return f"{label} is clear: no classes and nothing on your list."
    shown = rows[:9]
    s = f"{label}: " + "; ".join(f"{r[0]} {r[1]}" if r[0] != "--:--" else r[1] for r in shown) + "."
    if len(rows) > len(shown):
        s += f" And {len(rows) - len(shown)} more."
    g = _free_gap(rows) if any(r[2] == "class" for r in rows) else None
    if g:
        s += f" Your longest free stretch is {g[1]} to {g[2]}."
    return s


def week_text():
    start = now().date()
    parts = []
    for i in range(7):
        d = start + dt.timedelta(days=i)
        rows = plan(d)
        if rows:
            c = sum(1 for r in rows if r[2] == "class")
            parts.append(f"{'Today' if i == 0 else DAYNAMES[d.weekday()]}: " + ", ".join(
                x for x in (f"{c} class{'es' if c != 1 else ''}" if c else "",
                              f"{len(rows) - c} reminder{'s' if len(rows) - c != 1 else ''}" if len(rows) - c else "") if x))
    return ("The next seven days. " + "; ".join(parts) + ". Ask me to plan any day for details.") if parts else "The week ahead is empty."


# --- the brain dump ----------------------------------------------------------------------------------
CUES = re.compile(r"\b(remind|need to|have to|must|should|gotta|don'?t forget|tomorrow|today|tonight|monday|tuesday|wednesday|thursday|"
                  r"friday|saturday|sunday|next week|every|deadline|due|submit|pay|call|buy|send|finish|study|meds?|pills?|"
                  r"appointment|exam|form|bill|rent|visa|\d(?: ?am| ?pm)|at \d|by \d)\b", re.I)


def is_dump(text, t):
    if t.rstrip().endswith("?") or re.match(r"\s*(what|why|how|when|where|who|which|is|are|do|does|did|can|could)\b", t):
        return False
    if len(re.findall(r"\d{1,2}\s*h\s*\d{2}\s*[-–]\s*\d{1,2}\s*h\s*\d{2}", text)) >= 3:
        return False                                              # a pasted timetable has its own handler
    words = len(t.split())
    lines = [ln for ln in re.split(r"[\r\n]+", text.strip()) if ln.strip()]
    cues = len(CUES.findall(t))
    explicit = re.match(r"\s*(?:organi[sz]e|sort(?: out)?|brain ?dump|dump|here(?:'s| is) (?:everything|my list|what i have|all)|"
                        r"(?:i have|i've got) (?:a lot|so much|many things)|(?:i need|help me) (?:to )?(?:organi[sz]e|sort))\b", t)
    if explicit and words >= 6:
        return True
    if len(lines) >= 2 and cues >= 2:
        return True
    seps = t.count(",") + t.count(";") + t.count(" and ") + t.count(". ") + t.count(" then ") + t.count(" also ")
    return words >= 14 and seps >= 2 and cues >= 3


def split_chunks(text):
    text = re.sub(r"^\s*(?:organi[sz]e|sort(?: out)?|brain ?dump|dump)(?: this| these| all this| everything)?[:,\-]?\s*", "", text, flags=re.I)
    parts = []
    for ln in re.split(r"[\r\n]+|(?:^|\s)[•–*]\s|;|(?<=[.!?])\s+(?=[A-Z])|\s+(?:and then|then|also|plus)\s+", text):
        parts += [p for p in re.split(r"(?:,\s*(?:and\s+)?|\s+and\s+)(?=(?:i |to |remind|call|pay|buy|send|finish|submit|study|take|don'?t|"
                                      r"check|go|fill|print|book|clean|email|text|renew|prepare|review|revise|write|read|bring|pick)\b)", ln, flags=re.I)]
    out = []
    for p in parts:
        p = re.sub(r"^\W*(?:and |also |plus |oh and |i need to |i have to |i must |i should |i gotta |i got to |remind me to |remind me |don'?t let me forget to |don'?t forget to |todo:? )+", "", (p or "").strip(), flags=re.I)
        if len(p.split()) >= 2 or CUES.search(p):
            out.append(p.strip(" .,-"))
    return out


def llm_extract(aicha, text):
    """The local model splits a messy message into clean items. Always validated afterwards; may return []."""
    import json
    schema = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
        "title": {"type": "string"}, "when": {"type": "string"}, "repeat": {"type": "string"}, "important": {"type": "boolean"}},
        "required": ["title"]}}}, "required": ["items"]}
    today = now()
    sysmsg = ("You turn a messy message into a clean list of things to remember. Return JSON only. One item per distinct "
              "thing. title: short imperative phrase with NO time or day words, like 'take meds' or 'submit scholarship form'. "
              "when: when it happens, like 'tomorrow at 9am' or 'friday', empty if not said. repeat: like 'every day at 9am and "
              "9pm' or 'every weekday', empty if not recurring. important: true for medication, paperwork, appointments, "
              "deadlines, money. NEVER invent a time or day that was not said. Merge items that are the same task. Ignore chit-chat. "
              f"Today is {today:%A %Y-%m-%d}.")
    r = aicha.brain.client.chat(model=aicha.cfg.get("model", "qwen3.5:4b"), format=schema,
                                messages=[{"role": "system", "content": sysmsg}, {"role": "user", "content": text[:2500]}],
                                options={"temperature": 0, "num_predict": 600, "num_ctx": 4096, "num_thread": 4},
                                keep_alive=aicha.cfg.get("keep_alive", "2h"))
    raw = r["message"]["content"] if isinstance(r, dict) else r.message.content
    data = json.loads(raw)
    return [i for i in data.get("items", []) if isinstance(i, dict) and str(i.get("title", "")).strip()]


def organize(aicha, text):
    """Throw her anything: she splits it, dates it, removes duplicates and tells him what she did."""
    try:
        aicha.say("Give me a moment, I'm sorting that out.")
    except Exception:  # noqa: BLE001
        pass
    sentences = []
    try:
        for i in llm_extract(aicha, text):
            title = str(i["title"]).strip()
            sentences.append((f"{title} {i.get('repeat') or ''} {i.get('when') or ''}".strip(), bool(i.get("important"))))
    except Exception as e:  # noqa: BLE001
        core.out(f"   (organizer: model split failed, using rules: {str(e)[:80]})")
    if not sentences:
        sentences = [(c, False) for c in split_chunks(text)]
    if not sentences:
        return None
    new, same, merged, errors = [], [], [], []
    for sent, imp in sentences:
        action, it, note = add_item(sent, imp)
        if action == "error":
            errors.append(sent)
        elif action == "new":
            new.append(it)
        elif action == "same":
            same.append(it)
        else:
            merged.append(it)
    if not (new or same or merged):
        return None
    today, soon, later, habits, loose, ask = [], [], [], [], [], []
    for it in new:
        n = parse_iso(it["next"])
        if it.get("needs_time"):
            ask.append(it)
        elif it.get("repeat"):
            habits.append(f"{it['text']} {repeat_phrase(it['repeat'])}")
        elif n and n.date() == now().date():
            today.append(f"{it['text']} at {n:%H:%M}")
        elif n or it.get("due"):
            shown = it["due"] if (it["important"] and it.get("due")) else (it["next"] or it["due"])
            (soon if ((n or parse_iso(it["due"])).date() - now().date()).days < 7 else later).append(f"{it['text']} {when_phrase(shown)}")
        else:
            loose.append(it["text"])
    bits = [f"Sorted. I added {len(new)} thing{'s' if len(new) != 1 else ''}."] if new else ["Nothing new to add."]
    for label, lst in (("Today", today), ("This week", soon), ("Later", later), ("Recurring", habits), ("No date yet", loose)):
        if lst:
            bits.append(f"{label}: " + "; ".join(lst[:5]) + ".")
    if same or merged:
        bits.append(f"{len(same) + len(merged)} already on your list, so I didn't duplicate "
                    f"{'it' if len(same) + len(merged) == 1 else 'them'}.")
    clashes = [c for c in (clash(i) for i in new) if c]
    if clashes:
        bits.append(clashes[0])
    if ask:
        for it in ask:
            _state.setdefault("ask", []).append({"id": it["id"], "at": iso(now())})
        bits.append(f"What time for {ask[0]['text']}?")
    if errors:
        bits.append(f"I couldn't date: {'; '.join(errors[:2])}.")
    return " ".join(bits)


# ---------------------------------------------------------------------------------------------- wiring
def setup(aicha):
    load()
    try:
        n = tidy_all()
        if n:
            _state["tidy_note"] = f"I merged {n} duplicate reminder{'s' if n != 1 else ''} on your list."
    except Exception as e:  # noqa: BLE001
        core.out(f"   (life tidy snag: {e})")
    threading.Thread(target=loop, daemon=True).start()
    aicha.brief("life", briefing)

    def now_note():
        n = now()
        left = [r for r in plan(n.date()) if r[0] == "--:--" or r[0] >= f"{n:%H:%M}"]
        tom = plan(n.date() + dt.timedelta(days=1))
        over = [i["text"] for i in _state["items"] if i["status"] == "open" and (i.get("overdue") or i.get("awaiting"))]
        loose = [i["text"] for i in _state["items"] if i["status"] == "open" and not i["next"] and not i["due"] and not i.get("repeat")]
        s = []
        s.append("Rest of today: " + ("; ".join(f"{r[0]} {r[1]}" for r in left[:6]) if left else "nothing") + ".")
        if tom:
            s.append("Tomorrow: " + "; ".join(f"{r[0]} {r[1]}" for r in tom[:5]) + ".")
        if over:
            s.append("Waiting on him: " + "; ".join(over[:3]) + ".")
        if loose:
            s.append("Undated tasks: " + "; ".join(loose[:4]) + ".")
        return " ".join(s)

    core.SITUATION.append(now_note)

    LIST = re.compile(r"what(?:'s| is| do i have)? (?:still )?(?:on )?my (?:plate|list|to-?do|agenda|schedule today)|"
                      r"what do i (?:need|have) to do|what am i forgetting|anything i(?:'m| am) forgetting|"
                      r"^(?:show |read )?(?:me )?my (?:tasks|reminders|to-?do(?: list)?|list|habits)$|what'?s (?:left|pending|waiting)|"
                      r"what (?:reminders|tasks) do i have|list (?:my )?(?:reminders|tasks)")

    def rules(text, t):
        pc = sys.modules.get("aicha_skill_pc")
        if pc is not None and pc._state.get("dictating"):          # dictation types everything he says
            return None
        t = re.sub(r"^(?:hey |ok |okay |please |can you |could you |aicha,? )+", "", t).strip()
        r = answer_time(t)                                            # she asked "what time?" a moment ago
        if r:
            return r
        ro = _state.get("review_open")
        if ro and (now() - (parse_iso(ro[1]) or now())).total_seconds() < 1800 and \
                re.fullmatch(r"(?:yes|yeah|yep|sure|ok(?:ay)?|please|do it|oui)(?: please)?|move (?:them|it|everything|all of (?:them|it)) to tomorrow", t):
            _state["review_open"] = None
            moved = []
            for it in [i for i in _state["items"] if i["id"] in ro[0] and i["status"] == "open"]:
                if not it.get("repeat"):
                    reschedule(it, "tomorrow at 9am")
                    moved.append(it["text"])
                else:
                    it["awaiting"], it["overdue"], it["nags"] = None, False, 0
            save()
            return ("Moved to tomorrow morning: " + ", ".join(moved) + "." if moved else "Okay, I'll pick them up again next time.")
        if re.fullmatch(r"(?:clean ?up|tidy(?: up)?|organi[sz]e|sort out|fix|merge duplicates? in|dedupe)(?: all)?(?: my| the)? (?:reminders?|list|tasks|to-?dos?|plate)|(?:remove|merge) (?:the )?duplicates?", t):
            n = tidy_all()
            return (f"Done. I merged {n} duplicate{'s' if n != 1 else ''}. " if n else "Your list is already clean. ") + plate()
        m = re.fullmatch(r"(?:plan|organi[sz]e|map out|what(?:'?s| is)|how(?:'?s| is)) (?:my |the )?(day|week|today|tomorrow|week ahead|day like|week like)(?: like| looking)?", t) \
            or re.fullmatch(r"(?:plan|organi[sz]e) (?:my |the )?(\w+day)", t)
        if m or re.fullmatch(r"what should i do (?:today|now)|how(?:'s| is) my (?:day|week) looking|what(?:'s| is) my (?:day|week) like", t):
            w = (m.group(1) if m else "today").split()[0]
            if w.startswith("week"):
                return week_text()
            if w == "tomorrow":
                return plan_text(now().date() + dt.timedelta(days=1))
            if w in DAYS:
                add_days = (DAYS[w] - now().weekday()) % 7
                return plan_text(now().date() + dt.timedelta(days=add_days))
            return plan_text(now().date())
        m = re.fullmatch(r"(?:did|have) i (?:already )?(?:taken|take|done|did|paid|sent|submitted|called|finished|completed|had|drunk) (?:my |the |any )?(.+?)(?: (?:today|yet|already|this morning|tonight))*\??", t)
        if m:
            return status_of(m.group(1))
        m = re.match(r"(?:move|push|postpone|shift|delay)(?: all)? (?:of )?(?:today'?s|my today'?s|all my|everything|all)(?: of)?(?: my)?(?: reminders| tasks| stuff| things| for today)*(?: for today)? (?:to|until|till) (.+)$", t)
        if m:
            return aicha_move_all(m.group(1))
        m = re.match(r"(?:move|change|reschedule|postpone|push|shift|delay)\s+(?:the |my )?(.+?)(?: reminder| task| habit)?\s+(?:to|until|till|for|at)\s+(.+)$", t)
        if m:
            it = find(m.group(1))
            if it:
                r = reschedule(it, m.group(2))
                if r:
                    return r
        if is_dump(text, t):
            r = organize(aicha, text)
            if r:
                return r
        if LIST.search(t):
            return plate()
        m = re.match(r"(?:snooze|remind me again|ask me again|later)(?: (?:for|in))?(?: (\d+|an?|half an) ?(minutes?|mins?|hours?|hrs?))?", t)
        if t == "snooze" and not awaiting_item():
            return "There's nothing to snooze right now."
        if m and (m.group(1) or t.startswith("snooze")) and awaiting_item():
            n = 30 if (m.group(1) or "").startswith("half") else int(m.group(1)) if (m.group(1) or "").isdigit() else (60 if m.group(1) in ("a", "an") else 15)
            if m.group(2) and m.group(2).startswith("h") and (m.group(1) or "").isdigit():
                n *= 60
            elif m.group(2) and m.group(2).startswith("h") and m.group(1) in ("a", "an"):
                n = 60
            return snooze(n)
        # completion: "done", "done with the form", "i took my meds", "finished the report", "mark X as done"
        m = (re.match(r"(?:i(?:'ve| have)? )?(?:just )?(?:done|did it|did that|took (?:it|them|that)|finished|completed|handled it|sorted|all done|it'?s done|ok done|okay done)"
                      r"(?: with| the| my)?(?: (.+))?$", t)
             or _past_done(t)
             or re.match(r"(?:mark|tick off|cross off|check off) (.+?)(?: as)?(?: done| finished| complete[d]?)?$", t)
             or re.match(r"(?:set|mark) (.+?) (?:as|to) (?:done|finished|complete[d]?)$", t))
        if m and not re.search(r"\b(email|mail|message|screenshot|tab|window|file)\b", t):
            q = (m.group(1) or "").strip() if m.groups() else ""
            if re.match(r"(?:mark|tick off|cross off|check off)|set .+ (?:as|to) (?:done|finished|complete)", t) or q or awaiting_item():
                r = complete(q)
                if r:
                    return r
                if re.match(r"(?:mark|tick off|cross off|check off)", t):
                    return f"I don't have {q} on your list."
            if not q and re.fullmatch(r"(?:done|all done|it'?s done|ok done|okay done|finished|did it|sorted)", t):
                return "Nothing is waiting on you right now. Tell me what you finished and I'll tick it off."
            return None
        m = re.match(r"(?:forget|delete|remove|cancel|drop|clear) (?:the |my |that )?(.+?)(?: reminder| task| habit)?$", t)
        if m and (find(m.group(1), False)) and not re.search(r"\b(history|chat|memory|conversation|file|folder|email)\b", t):
            return remove(m.group(1))
        m = re.match(r"stop reminding me (?:about|to|of) (.+)", t)
        if m:
            return remove(m.group(1))
        # adding
        m = re.match(r"(?:remind me|remember to remind me|set (?:a )?reminder(?: for me)?|reminder)[ :,]*(.*)", t)
        if m:
            return add_several(m.group(1))
        m = re.match(r"(?:add|put|create|new) (?:a |an )?(?:task|to-?do|todo|reminder|habit)[: ,]+(.+)", t)
        if m:
            return add(m.group(1))
        m = re.match(r"(?:add|put) (.+?) (?:to|on|in) (?:my )?(?:to-?do|task|todo|list|plate)(?: list)?$", t)
        if m:
            return add(m.group(1))
        m = re.match(r"(?:i (?:need|have|got|must|gotta|should) to|i have to|don'?t let me forget (?:to )?)(.+)", t)
        if m and re.search(r"\b(tomorrow|today|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|at \d|by |every |next week)\b", t) \
                and not re.search(r"\b(is|are|was|were|how|what|why)\b", m.group(1).split()[0]):
            return add(m.group(1))
        m = re.match(r"every (.+?)(?: remind me| tell me| i need| i have)?(?: to)? (take|call|check|drink|pay|send|submit|go|study|text|email|do|clean|water|stretch|walk|read|pray|eat|sleep|exercise|workout|review)\b(.*)", t)
        if m:
            return add(f"{m.group(3) and m.group(2) + m.group(3) or m.group(2)} every {m.group(1)}")
        return None

    aicha.rule(rules, early=True)

    def life_add(text, when="", repeat="", important=False):
        if when or repeat:                                    # his explicit when/repeat win over words left in the title
            text = parse_item(text)["text"] or text
        s = f"{text} {repeat} {when}".strip()
        return add(s, force_important=bool(important))

    global aicha_move_all
    aicha_move_all = lambda when: life_move("", when)          # noqa: E731  (used by the instant rule above)

    def life_move(what="", when="tomorrow at 9am"):
        w = str(what or "").strip().lower()
        n = now()
        if w in ("", "all", "everything", "today", "today's", "today's reminders", "all of them", "them", "my day"):
            items = [i for i in _state["items"] if i["status"] == "open" and not i.get("repeat")
                     and ((parse_iso(i["next"]) or parse_iso(i["due"]) or n + dt.timedelta(days=9)).date() <= n.date()
                          or i.get("awaiting") or i.get("overdue"))]
        else:
            it = find(w)
            items = [it] if it else []
        if not items:
            return "There was nothing to move."
        for it in items:
            reschedule(it, str(when or "tomorrow at 9am"))
        return "Moved " + ", ".join(i["text"] for i in items) + f" to {when}."

    aicha.tool("life_move", "Move or postpone reminders/tasks (one by name, or all of today's when he is tired, sick or "
               "busy).", life_move, {"what": ("string", "which one, or empty for all of today's"),
                                     "when": ("string", "new time, e.g. tomorrow at 9am")}, required=[])

    def life_organize(text):
        return organize(aicha, str(text)) or "I couldn't find anything to add in that."

    aicha.tool("life_organize", "He sent several things at once (a brain dump, a list, a messy paragraph of tasks, meds, deadlines). "
               "Pass his WHOLE message; she splits, dates and de-duplicates everything.", life_organize,
               {"text": ("string", "his whole message, unchanged")})

    aicha.tool("life_add", "Remember something for him: a reminder, a task, a habit, a medication or a paperwork deadline. "
               "Use repeat for recurring ones.", life_add,
               {"text": ("string", "what to remind him of, e.g. take my meds"),
                "when": ("string", "e.g. tomorrow at 9am, Friday, in 2 hours"),
                "repeat": ("string", "e.g. every day at 9am and 9pm, every weekday at 8"),
                "important": ("boolean", "true to keep nudging until he says done")}, required=["text"])
    aicha.tool("life_list", "Tell him what is on his plate: reminders, tasks, deadlines.", lambda: plate())
    aicha.tool("life_done", "Mark a reminder or task as done.", lambda what="": complete(what) or "I couldn't find that one.",
               {"what": ("string", "which one")}, required=[])
    aicha.help_lines.append("I keep your reminders, habits, meds and paperwork: say remind me to take my meds every day at 9, "
                            "what's on my plate, or done.")
