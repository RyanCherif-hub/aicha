"""
Skill: calendar and timetable.
Your weekly class timetable lives on the laptop ("I have databases on Monday at 8:30 in room B2").
"What do I have tomorrow" merges it with Google Calendar (if connected), your reminders and
Classroom deadlines. She adds calendar events by voice and warns you before a class starts.
"""
import datetime as dt
import os
import re

import aicha as core

FILE = os.path.join(core.BASE, "timetable.json")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_WORDS = {
    0: "monday|mondays|lundi|lundis|ethnin|thnin|الاثنين|اثنين",
    1: "tuesday|tuesdays|mardi|mardis|thletha|tleta|الثلاثاء|ثلاثاء",
    2: "wednesday|wednesdays|mercredi|mercredis|erb3a|larb3a|الاربعاء|اربعاء",
    3: "thursday|thursdays|jeudi|jeudis|khmis|الخميس|خميس",
    4: "friday|fridays|vendredi|vendredis|jem3a|الجمعة|جمعة",
    5: "saturday|saturdays|samedi|samedis|sebt|السبت|سبت",
    6: "sunday|sundays|dimanche|dimanches|a7ad|الاحد|احد",
}
_DAY_RE = "|".join(f"(?P<d{i}>{w})" for i, w in DAY_WORDS.items())
_TIME = r"(\d{1,2})(?:\s?[:h.]\s?(\d{2})|\s?h)?\s*(am|pm)?"
_state = {"warned": set()}


META = os.path.join(core.BASE, "timetable_meta.json")
_RANGE = re.compile(r"(\d{1,2})\s*[h:]\s*(\d{2})\s*[-\u2013\u2014]\s*(\d{1,2})\s*[h:]\s*(\d{2})\s*:?\s*")
_DAYHEAD = re.compile(r"(?<![\w'])(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)
_DAYIDX = {"lundi": 0, "monday": 0, "mardi": 1, "tuesday": 1, "mercredi": 2, "wednesday": 2, "jeudi": 3, "thursday": 3,
           "vendredi": 4, "friday": 4, "samedi": 5, "saturday": 5, "dimanche": 6, "sunday": 6}


def _meta():
    m = core.load_json(META, {})
    return m if isinstance(m, dict) else {}


def week_label(day):
    """'SA' or 'SB' for a date, from the week he told me we are in. None if he never said."""
    m = _meta()
    if m.get("week") not in ("SA", "SB") or not m.get("ref"):
        return None
    try:
        ref = dt.date.fromisoformat(m["ref"])
    except ValueError:
        return None
    ref -= dt.timedelta(days=ref.weekday())
    mon = day - dt.timedelta(days=day.weekday())
    same = ((mon - ref).days // 7) % 2 == 0
    return m["week"] if same else ("SB" if m["week"] == "SA" else "SA")


def set_week(week):
    core.save_json(META, {"week": week, "ref": dt.date.today().isoformat()})


def parse_timetable(text):
    """A pasted weekly timetable (French or English) -> list of class dicts.
    Lines look like:  Mardi  •  08h15-09h45: TD Fondements de l'IA (Fki), C1 [SA]"""
    text = text.replace("\u2022", "\n").replace("\t", " ")
    out, day = [], None
    for seg in re.split(r"\n+", text):
        seg = seg.strip()
        if not seg:
            continue
        m = _RANGE.match(seg)
        if m and day is not None:
            body = re.split(r"\s{2,}|\s+(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s*$|\s+SA and SB|\s+SA et SB",
                            seg[m.end():], flags=re.I)[0].strip()
            week = None
            tag = re.search(r"\[\s*(SA|SB)\s*\]\s*$", body, re.I)
            if tag:
                week, body = tag.group(1).upper(), body[:tag.start()].strip()
            kind = ""
            km = re.match(r"(Cours|TD|TP|Examen|DS|Projet|Atelier)\b\s*", body, re.I)
            if km:
                kind, body = km.group(1).upper() if km.group(1).lower() in ("td", "tp", "ds") else km.group(1).title(), body[km.end():]
            place = teacher = None
            pm = re.match(r"(.+?)\s*\(([^)]*)\)\s*,?\s*(.*)$", body)
            if pm:
                title, teacher, place = pm.group(1), pm.group(2), pm.group(3)
            elif "," in body:
                title, place = [x.strip() for x in body.split(",", 1)]
            else:
                title = body
            out.append({"day": day, "start": _clock(m.group(1), m.group(2), None), "end": _clock(m.group(3), m.group(4), None),
                        "title": title.strip(), "kind": kind, "teacher": (teacher or "").strip() or None,
                        "place": (place or "").strip() or None, "week": week})
        for h in _DAYHEAD.finditer(seg):                    # a day heading, alone or at the end of a line
            if re.fullmatch(r"\W*" + re.escape(h.group(1)) + r"\W*", seg, re.I) or seg[h.end():].strip() == "" or not m:
                day = _DAYIDX[h.group(1).lower()]
    return [e for e in out if e["start"]]


def label(e):
    return f"{e['kind']} {e['title']}".strip() if e.get("kind") else e["title"]


def _load():
    return [e for e in core.load_json(FILE, []) if isinstance(e, dict) and "day" in e and "start" in e]


def _clock(hour, minute, ampm):
    hour, minute = int(hour), int(minute or 0)
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


def _day_of(text):
    m = re.search(rf"\b(?:{_DAY_RE})\b", core.ar_norm(text))
    return next((int(k[1:]) for k, v in m.groupdict().items() if v), None) if m else None


def which_day(t, default=0):
    """'tomorrow' / 'on friday' / 'demain' -> a date."""
    today = dt.date.today()
    t = core.ar_norm(t)
    if re.search(r"\b(day after tomorrow|apr[eè]s[- ]demain|ba3d ghodwa)\b", t):
        return today + dt.timedelta(days=2)
    if re.search(r"\b(tomorrow|demain|ghodwa|ghodwe)\b|غدوة|غدا", t):
        return today + dt.timedelta(days=1)
    if re.search(r"\b(today|tonight|aujourd'hui|ce soir|lyoum|el youm)\b|اليوم", t):
        return today
    d = _day_of(t)
    if d is not None:
        return today + dt.timedelta(days=(d - today.weekday()) % 7 or (7 if re.search(r"\bnext\b|prochain", t) else 0))
    return today + dt.timedelta(days=default)


def classes_on(day):
    wk = week_label(day)
    return sorted((e for e in _load() if e["day"] == day.weekday() and (not e.get("week") or wk is None or e["week"] == wk)),
                  key=lambda e: e["start"])


def day_text(aicha, day):
    """Everything on one day, as a sentence or two."""
    today = dt.date.today()
    bits = []
    lessons = classes_on(day)
    if lessons:
        bits.append("you have " + ", ".join(
            f"{label(e)} at {e['start']}" + (f" until {e['end']}" if e.get("end") else "") + (f" in {e['place']}" if e.get("place") else "")
            for e in lessons))
    g = aicha.g()
    if g and getattr(g, "calendar_ready", lambda: False)():
        try:
            events = g.events(day)
            if events:
                bits.append("on your calendar: " + ", ".join(f"{title} at {when}" if when else title
                                                             for when, title in events[:5]))
        except Exception:  # noqa: BLE001
            pass
    if g:
        try:
            due = [title for when, title, _course in g._snapshot()["due"] if when.date() == day]
            if due:
                bits.append(f"due that day: {', '.join(due[:4])}")
        except Exception:  # noqa: BLE001
            pass
    reminders = [i["message"][10:] for i in aicha.clock.upcoming()
                 if i["at"][:10] == day.isoformat() and i["message"].startswith("Reminder: ")]
    if reminders:
        bits.append("reminders: " + ", ".join(reminders[:4]))
    if not bits:
        if not _load():
            return ("I don't have your timetable yet, so I can't say what you have. Paste it to me, like "
                    "Lundi 08h15-09h45: TD Maths, room B2, and I'll save it.")
        if any(e.get("week") for e in _load()) and week_label(day) is None:
            return f"{label_day(day)} shows no fixed classes, but some are SA/SB. Tell me which week we are in so I can be exact."
        return f"{label_day(day)} you have no classes."
    wk = week_label(day)
    return f"{label_day(day)}{f' (week {wk})' if wk and any(e.get('week') for e in _load()) else ''} " + "; ".join(bits) + "."


def label_day(day):
    today = dt.date.today()
    return "Today" if day == today else "Tomorrow" if day == today + dt.timedelta(days=1) else day.strftime("%A")


def setup(aicha):
    def add_class(title, day, start, end=None, place=None):
        items = [e for e in _load() if not (e["day"] == day and e["start"] == start)]
        items.append({"day": day, "start": start, "end": end, "title": title.strip().title(),
                      "place": (place or "").strip() or None})
        core.save_json(FILE, items)
        return (f"Added {title.strip()} on {DAYS[day].title()}s at {start}"
                + (f" in {place.strip()}" if place else "") + ".")

    def rules(text, t):
        tn = core.ar_norm(t)
        # --- add a class to the weekly timetable
        m = re.match(rf"(?:i have|i've got|j'ai|3andi|عندي)\s+(?:an?\s+|une?\s+|a class of\s+|cours de\s+)?(.+?)\s+"
                     rf"(?:class\s+|lecture\s+|lesson\s+)?(?:on|every|each|le|chaque|kol|nhar|نهار|كل)\s+(?:{_DAY_RE})\s+"
                     rf"(?:at|from|[aà]|de|m|مع)\s*{_TIME}(?:\s*(?:to|until|till|-|[aà]|l)\s*{_TIME})?"
                     r"(?:\s+(?:in|at|en|salle|room|fi)\s+(.+))?$", tn)
        if m:
            day = next(int(k[1:]) for k, v in m.groupdict().items() if v)
            g = [x for x in m.groups()]
            nums = g[8:]                                  # after the 7 day groups: start(3), end(3), place
            start = _clock(*nums[0:3])
            end = _clock(*nums[3:6]) if nums[3] else None
            if start:
                return add_class(m.group(1), day, start, end, nums[6])
        m = re.match(r"(?:remove|delete|drop|supprime|enl[eè]ve)\s+(.+?)\s+from (?:my |the )?(?:timetable|schedule|emploi du temps)", t)
        if m:
            name = m.group(1).strip().lower()
            items = _load()
            kept = [e for e in items if name not in e["title"].lower()]
            core.save_json(FILE, kept)
            return f"Removed {name}." if len(kept) < len(items) else f"I don't have {name} on your timetable."
        if re.fullmatch(r"(clear|reset|wipe) (my |the )?(timetable|class schedule)", t):
            return core.Pending("Erase your whole weekly timetable?", run=lambda: (core.save_json(FILE, []), "Timetable cleared.")[1])
        if re.fullmatch(r"(what(?:'s| is)|show|read)(?: me)? (my |the )?(whole |weekly |full )?(timetable|emploi du temps)|my timetable|mon emploi du temps", t):
            items = sorted(_load(), key=lambda e: (e["day"], e["start"]))
            if not items:
                return ("Your timetable is empty. Tell me your classes, like: I have databases on Monday at 8:30 "
                        "in room B2.")
            return "Your week: " + ". ".join(f"{DAYS[e['day']].title()} {e['start']}, {e['title']}" for e in items) + "."
        # --- add to Google Calendar
        m = re.match(r"(?:add|put|schedule|create|ajoute|mets)\s+(?:an? |une? )?(?:event |meeting |appointment |[eé]v[eé]nement |rendez-vous )?(?:called |named |for )?"
                     r"(.+?)\s+(?:to|on|in|dans|[aà]|sur) (?:my |mon )?(?:google )?(?:calendar|calendrier|agenda)\s*(.*)$", t) \
            or re.match(r"(?:schedule|plan|planifie)\s+(?:an? |une? )?(.+?)\s+((?:tomorrow|today|demain|on \w+|at |[aà] \d).*)$", t)
        if m:
            title, when_text = m.group(1).strip(), (m.group(2) or "").strip()
            day = which_day(when_text or "today")
            tm = re.search(rf"(?:at|[aà]|@)\s*{_TIME}", when_text) or re.search(_TIME, when_text)
            start = _clock(*tm.groups()) if tm and (tm.group(2) or tm.group(3) or "at " in when_text or "à " in when_text) else None
            if not start:
                return "What time? Say it like: add dentist to my calendar tomorrow at 3 pm."
            at = dt.datetime.combine(day, dt.time.fromisoformat(start))
            g = aicha.g()
            if g and getattr(g, "calendar_ready", lambda: False)():
                try:
                    g.add_event(title.title(), at)
                    return f"Added {title} to your calendar, {core.nice_time(at)}."
                except Exception as e:  # noqa: BLE001
                    return g.explain(e)
            aicha.clock.add(at - dt.timedelta(minutes=15), f"Reminder: {title} in 15 minutes")
            return (f"Your Google Calendar isn't connected, so I set a reminder for {title} instead, 15 minutes "
                    "before. To use the calendar, say connect google and tick the Calendar box.")
        # --- what's on
        if re.search(r"what(?:'s| is| do i have)? (?:on )?(?:my )?(?:next|coming up)$|what(?:'s| is) next|what(?:'s| is) my next class|c'est quoi mon prochain cours", t):
            now = dt.datetime.now()
            for offset in range(0, 7):
                day = now.date() + dt.timedelta(days=offset)
                for e in classes_on(day):
                    if offset or e["start"] > now.strftime("%H:%M"):
                        when = "today" if offset == 0 else "tomorrow" if offset == 1 else day.strftime("on %A")
                        return f"Next is {e['title']} {when} at {e['start']}" + (f" in {e['place']}" if e.get("place") else "") + "."
            return "Nothing coming up on your timetable."
        if re.search(r"\b(what do i have|what have i got|do i have (?:class|classes|school|anything|a class)|what(?:'s| is) (?:on )?my (?:schedule|day|agenda|calendar|program)|"
                     r"my (?:schedule|agenda|calendar|classes)|am i (?:free|busy)|what classes|j'ai quoi|qu'est-ce que j'ai|mon agenda|mon programme|"
                     r"chnowa 3andi|chnoua 3andi)\b|شنوة عندي|شنوا عندي", tn) \
                and len(tn.split()) <= 12 and "\n" not in text \
                and not re.search(r"\b(due|assignments?|homework|devoirs?|e-?mails?|mail|open|running)\b", tn):
            return day_text(aicha, which_day(tn))
        return None

    def today_brief():
        day = dt.date.today()
        lessons = [e for e in classes_on(day) if e["start"] >= dt.datetime.now().strftime("%H:%M")]
        text = day_text(aicha, day) if (lessons or classes_on(day)) else ""
        tomorrow = classes_on(day + dt.timedelta(days=1))
        if dt.datetime.now().hour >= 17 and tomorrow:
            text += f" Tomorrow starts with {tomorrow[0]['title']} at {tomorrow[0]['start']}."
        return text.strip() or None

    def class_soon():
        now = dt.datetime.now()
        lines = []
        for e in classes_on(now.date()):
            try:
                start = dt.datetime.combine(now.date(), dt.time.fromisoformat(e["start"]))
            except ValueError:
                continue
            mins = (start - now).total_seconds() / 60
            key = f"{now.date()}:{e['title']}:{e['start']}"
            if 0 < mins <= 15 and key not in _state["warned"]:
                _state["warned"].add(key)
                lines.append(f"{e['title']} starts in {max(1, round(mins))} minutes"
                             + (f", in {e['place']}." if e.get("place") else "."))
        return lines

    def week_text():
        today = dt.date.today()
        mon = today - dt.timedelta(days=today.weekday())
        bits = []
        for i in range(7):
            day = mon + dt.timedelta(days=i)
            cl = classes_on(day)
            if cl:
                bits.append(f"{day.strftime('%A')}: " + ", ".join(f"{e['start']} {label(e)}" for e in cl))
        if not bits:
            return ("I don't have your timetable yet. Paste it to me, like Lundi 08h15-09h45: TD Maths, room B2, "
                    "and I'll save it.")
        wk = week_label(today)
        return (f"This week{f' ({wk})' if wk else ''}. " + ". ".join(bits) + ".")

    def asked(text, t):
        """'so to be sure you memorized my schedule, what do i have monday?' - the question inside the sentence."""
        if "\n" in text or len(t.split()) > 22 or re.search(r"\b(due|assignments?|homework|devoirs?|e-?mails?|mail|exam|test)\b", t):
            return None
        if re.search(r"\bwhere(?:'?s| is| are)? my (?:timetable|schedule|classes)\b|\b(?:show|read|give)(?: me)? my (?:whole |full |weekly )?(?:timetable|schedule)\b"
                     r"|\bmy (?:timetable|schedule) for (?:the|this) week\b|\bwhat(?:'s| is) my week\b", t):
            return week_text()
        if re.search(r"\bwhat (?:do|did|will) i have\b|\bwhat classes\b|\bany classes\b|\bdo i have (?:class|classes|school|uni|cours)\b"
                     r"|\bqu'?est[- ]ce que j'ai\b|\bj'ai quoi\b", t) and (_day_of(core.ar_norm(t)) is not None or
                                                                      re.search(r"\b(today|tomorrow|tonight|demain|aujourd)", t)):
            return day_text(aicha, which_day(t))
        return None

    aicha.rule(asked, early=True)

    def importer(text, t):
        ranges = _RANGE.findall(text)
        if len(ranges) >= 3 and _DAYHEAD.search(text):
            items = parse_timetable(text)
            if len(items) >= 3:
                core.save_json(FILE, items)
                wk = ""
                m = re.search(r"\b(?:we(?:'re| are| were)|currently|now|this week)\D{0,25}\b(SA|SB)\b", text, re.I)
                if m:
                    set_week(m.group(1).upper())
                    wk = f" Week {m.group(1).upper()} this week."
                elif any(e.get("week") for e in items) and not _meta().get("week"):
                    wk = " Some classes alternate between SA and SB weeks. Tell me which week we are in now."
                days = len({e["day"] for e in items})
                return f"Saved your timetable: {len(items)} classes over {days} days.{wk} Ask me what you have on any day."
        m = re.fullmatch(r"(?:we(?:'re| are| were)(?: currently| now)?(?: in)?|this week(?: is)?|current week(?: is)?|week)\s*(?:is\s*)?(?:in\s*)?(sa|sb)(?: week)?|(sa|sb) week", t.strip().lower())
        if m:
            wk = (m.group(1) or m.group(2)).upper()
            set_week(wk)
            return f"Got it, this week is {wk}."
        return None

    aicha.rule(importer, early=True)
    aicha.rule(rules)
    aicha.brief("today's schedule", today_brief)
    aicha.watch(class_soon, every=60)
    aicha.tool("schedule", "The user's classes, calendar events, deadlines and reminders for a day.",
               lambda day="today": day_text(aicha, which_day(str(day))),
               {"day": ("string", "today, tomorrow or a weekday name")}, required=[])
    aicha.help_lines.append("Tell me your class timetable and ask what you have tomorrow.")
