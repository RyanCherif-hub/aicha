"""
Skill: deeper memory.
The core keeps a journal (journal/2026-11-12.txt ...) of what was said. This skill lets her look
back: "what did I tell you yesterday", "what did we talk about last week", "when did I mention
the exam", "who is Ahmed". The journal never leaves the laptop; "forget today" erases a day.
"""
import datetime as dt
import glob
import os
import re

import aicha as core

KEEP_DAYS = 180
_STOP = set("the a an of to in on for and or is are was were i you me my we did do what when who about tell told "
            "say said talk talked mention mentioned remember last this that it".split())


def _files():
    return sorted(glob.glob(os.path.join(core.JOURNAL_DIR, "????-??-??.txt")))


def _day(path):
    try:
        return dt.date.fromisoformat(os.path.basename(path)[:10])
    except ValueError:
        return None


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return []


def span(t):
    """The dates a question is about -> (first, last, label) or None if it names no time."""
    today = dt.date.today()
    if re.search(r"\byesterday\b|\bhier\b|\bel bera7\b|البارح", t):
        d = today - dt.timedelta(days=1)
        return d, d, "yesterday"
    if re.search(r"\b(today|this morning|this afternoon|tonight|earlier|aujourd'hui|lyoum)\b", t):
        return today, today, "today"
    m = re.search(r"\b(\d+|two|three|four|five|six) days ago\b", t)
    if m:
        n = int(core.to_number(m.group(1)) or 2)
        d = today - dt.timedelta(days=n)
        return d, d, f"{n} days ago"
    if re.search(r"\blast week\b|la semaine derni[eè]re", t):
        start = today - dt.timedelta(days=today.weekday() + 7)
        return start, start + dt.timedelta(days=6), "last week"
    if re.search(r"\bthis week\b|cette semaine|\blately\b|\brecently\b", t):
        return today - dt.timedelta(days=7), today, "this week"
    if re.search(r"\blast month\b|le mois dernier", t):
        return today - dt.timedelta(days=45), today - dt.timedelta(days=14), "last month"
    m = re.search(r"\b(?:on|last) (monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", t)
    if m:
        want = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].index(m.group(1))
        d = today - dt.timedelta(days=(today.weekday() - want) % 7 or 7)
        return d, d, f"on {m.group(1).title()}"
    return None


def lines_between(first, last, mine_only=False, user=""):
    out = []
    for path in _files():
        day = _day(path)
        if day and first <= day <= last:
            for ln in _read(path):
                if not mine_only or f"] {user}:" in ln:
                    out.append((day, ln))
    return out


def search(words, limit=14):
    """Journal lines mentioning the most of these words, newest first."""
    words = [w for w in words if w not in _STOP and len(w) > 2]
    if not words:
        return []
    scored = []
    for path in reversed(_files()):
        day = _day(path)
        for ln in _read(path):
            low = ln.lower()
            score = sum(1 for w in words if w in low)
            if score:
                scored.append((score, day, ln))
    scored.sort(key=lambda x: (-x[0], -(x[1].toordinal() if x[1] else 0)))
    return [(day, ln) for _, day, ln in scored[:limit]]


def _block(pairs, size=2200):
    text, last = [], None
    for day, ln in pairs:
        if day != last:
            text.append(f"-- {day:%A %d %B %Y} --" if day else "--")
            last = day
        text.append(ln[:260])
    joined = "\n".join(text)
    return joined if len(joined) <= size else joined[-size:]


def prune():
    cutoff = dt.date.today() - dt.timedelta(days=KEEP_DAYS)
    for path in _files():
        day = _day(path)
        if day and day < cutoff:
            try:
                os.remove(path)
            except OSError:
                pass


def setup(aicha):
    prune()

    def rules(text, t):
        looking_back = re.search(r"\bwhat did (?:i|we|you)\b|\bwhat (?:have|had) (?:i|we)\b|\bwhen did i\b|\bdid i (?:tell|say|mention|ask)\b|"
                                 r"\bdo you remember (?:when|what|that|the)\b|\bwhat happened\b|\bwhat were we\b|"
                                 r"\bremind me what\b|\bqu'est-ce que (?:je t'ai|j'ai|on a)\b|\bde quoi on a parl[eé]\b", t)
        if looking_back and not re.search(r"\bwhat did i miss\b", t):
            when = span(t)
            words = re.findall(r"[^\W_]{3,}", t)
            if when:
                pairs = lines_between(when[0], when[1])
                if not pairs:
                    return f"I have nothing in my journal for {when[2]}."
                topic = [w for w in words if w not in _STOP and w not in when[2].lower()]
                focused = [p for p in pairs if any(w in p[1].lower() for w in topic)] if topic else []
                pairs = focused or pairs
            else:
                pairs = search(words)
                if not pairs:
                    return None                           # nothing written down: let the brain answer
            return core.AskBrain("Answer my question from your own journal of our past conversations below. Be specific "
                                 "and brief, in spoken sentences, and mention the day. If the journal doesn't say, tell "
                                 f"me you don't have it. Do not call any tool.\n\nQUESTION: {text.strip()}\n\nJOURNAL:\n"
                                 + _block(pairs))
        m = re.fullmatch(r"who(?:'s| is| was) ([^\W\d_][\w' -]{1,30})\??", t)
        if m and m.group(1) not in ("it", "that", "this", "he", "she", "there", "aicha", "you"):
            name = m.group(1).strip().lower()
            facts = [f for f in aicha._facts() if name in f.lower()]
            pairs = search([name], limit=8)
            if not facts and not pairs:
                return None                               # she doesn't know them: general knowledge / web
            return core.AskBrain(f"Tell me who {m.group(1)} is, using only what I told you before. Two sentences. "
                                 "Do not call any tool.\n\nFACTS I TOLD YOU:\n" + ("\n".join(facts) or "(none)")
                                 + "\n\nJOURNAL:\n" + _block(pairs, 1400))
        m = re.fullmatch(r"(?:forget|erase|delete|wipe) (today|yesterday|(?:my |the |your )?(?:whole |entire )?journal|everything we said)(?: from (?:my |your )?journal)?", t)
        if m:
            what = m.group(1)
            if what in ("today", "yesterday"):
                day = dt.date.today() - dt.timedelta(days=what == "yesterday")
                path = os.path.join(core.JOURNAL_DIR, f"{day.isoformat()}.txt")

                def run_one():
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                    return f"Done. {what.title()} is gone from my journal."
                return core.Pending(f"Erase everything from {what} in my journal?", run=run_one)

            def run_all():
                for path in _files():
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                return "My journal is empty."
            return core.Pending("Erase my whole journal of our conversations? This can't be undone.", run=run_all)
        if re.fullmatch(r"(how far back|how much) (do you|can you) remember|how long is your (journal|memory)", t):
            files = _files()
            return (f"My journal goes back to {_day(files[0]):%A %d %B}, {len(files)} days in all."
                    if files and _day(files[0]) else "My journal is empty so far.")
        return None

    aicha.rule(rules)
    aicha.help_lines.append("I keep a private journal, so you can ask what you told me yesterday or last week.")
