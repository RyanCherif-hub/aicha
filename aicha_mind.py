"""
aicha_mind.py - Aicha's living memory of her user. Local only (aicha_mind.json).

- Learns by itself: after a conversation, the local model pulls out lasting facts and updates old ones
  when something changes ("I moved to Lyon" replaces "lives in Paris"). No file to edit by hand.
- Wide but light: hundreds of short, compressed facts, sorted by topic. Only a small core (who he is,
  how to talk to him) sits in every prompt; the facts that matter for the current message are looked
  up and added for that message only.
- Keeps itself clean: duplicates merged, stale low-value facts dropped when it gets big.
"""
import datetime as dt
import json
import os
import re
import threading
import time

TOPICS = ("who", "study", "goals", "work", "people", "likes", "prefs", "health", "projects", "places", "routine",
          "money", "tech", "other")
CORE = ("who", "study", "goals", "prefs", "people", "health")       # always in the prompt, in short form
CAP, SOFT = 500, 350

_ABBR = [(r"\band\b", "&"), (r"\bwith\b", "w/"), (r"\bwithout\b", "w/o"), (r"\babout\b", "abt"),
         (r"\buniversity\b", "uni"), (r"\bstudent\b", "stud."), (r"\byears?\b", "yr"), (r"\bmonths?\b", "mo"),
         (r"\bbecause\b", "bc"), (r"\bfavou?rite\b", "fav"), (r"\binformation\b", "info"), (r"\bapproximately\b", "~"),
         (r"\baround\b", "~"), (r"\bbefore\b", "prev."), (r"\bsomething\b", "sth"), (r"\bsomeone\b", "sb"),
         (r"\bdoesn't\b|\bdoes not\b", "doesn't"), (r"\bdo not\b", "don't"), (r"\bthrough\b", "thru"),
         (r"\bnumber\b", "no."), (r"\bplease\b", ""), (r"\breally\b", ""), (r"\bvery\b", ""), (r"\bjust\b", ""),
         (r"\bactually\b", ""), (r"\bbasically\b", "")]
_LEAD = re.compile(r"^(?:the user|user|he|she)\s+(?:is|has|was|'s)?\s*|^(?:his|her)\s+", re.I)
_STOP = set("the a an of to in on at for and or is are was were be been he his him she her it its they them their "
            "with w/ & by from as that this has have had not no do does did user wants likes".split())
_SYN = {"meds": "med", "medication": "med", "medicine": "med", "pills": "med", "uni": "university", "school": "university",
        "gf": "girlfriend", "bf": "boyfriend", "mom": "mother", "mum": "mother", "dad": "father"}


_SECRET = [(re.compile(r"\b(pass(?:word)?|pwd|mot de passe|pin|code|otp|token|api[ _-]?key|secret)\b(\s*(?:is|=|:|est)?\s*)\S+", re.I), r"\1\2[hidden]"),
           (re.compile(r"\b(?:\d[ -]?){12,19}\b"), "[number hidden]"),
           (re.compile(r"\b(?:sk|pk|ghp|xox[bp])[-_][A-Za-z0-9_-]{12,}\b"), "[key hidden]"),
           (re.compile(r"[?&](?:t|token|key)=[A-Za-z0-9_-]{8,}"), "?[hidden]")]


def redact(text):
    """Passwords, codes, card numbers and keys never go into memory."""
    s = str(text)
    for pat, rep in _SECRET:
        s = pat.sub(rep, s)
    return s


def compress(text):
    """Telegraphic, still readable: 'He is a first-year student at the university and wants...' -> 'first-yr stud. at the uni & wants...'"""
    s = " ".join(redact(text).split()).strip(" .;")
    s = _LEAD.sub("", s)
    s = re.sub(r"^my ([\w' -]{2,30}?) (?:is|are|was|=) (.+)$", lambda m: f"{m.group(1)}: {m.group(2)}", s, flags=re.I)
    s = re.sub(r"^(?:i am|i'm|im|i)\s+", "", s, flags=re.I)
    s = re.sub(r"\b(?:my)\b", "his", s, flags=re.I)
    for pat, rep in _ABBR:
        s = re.sub(pat, rep, s, flags=re.I)
    s = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s{2,}", " ", s)).strip(" ,;")
    return s[:1].upper() + s[1:] if s else s


def words(text):
    out = set()
    for w in re.findall(r"[a-z0-9À-ɏ']+", str(text).lower()):
        w = _SYN.get(w, w)
        if len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        if w not in _STOP and len(w) > 1:
            out.add(w)
    return out


_TOPIC_PATS = (("health", r"\b(meds?|medication|pills?|depress\w*|anxiety|doctor|therapy|sleep\w*|allerg\w*|sick)\b"),
               ("study", r"\b(stud(?:y|ies|ying|ent)|university|uni|classes|course|exams?|semester|major|bac|school|faculty)\b"),
               ("goals", r"\b(plans?|goals?|dreams?|wants? to|aims?|future|move to|career|someday|one day|long-term)\b"),
               ("prefs", r"\b(talk to him|speak to him|tone|concise|don't bring|do not bring|call him|prefers|honest|no fake)\b"),
               ("people", r"\b(friends?|mother|father|mom|dad|brother|sister|girlfriend|boyfriend|ex|cousin|teacher|prof|uncle|aunt)\b"),
               ("projects", r"\b(projects?|apps?|startup|club|repo|aicha)\b"),
               ("tech", r"\b(laptop|pc|ram|ssd|phone|iphone|macbook|gpu|windows)\b"),
               ("money", r"\b(money|salary|budget|rent|savings?|income|price|dinars?|tnd)\b"),
               ("places", r"\b(lives?|moved|city|town|apartment|home|from)\b"),
               ("likes", r"\b(loves?|likes?|enjoys?|fan of|plays|favou?rite|fav|hobb\w+|games?)\b"),
               ("routine", r"\b(every|usually|mornings?|nights?|wakes?|gym|routine)\b"),
               ("who", r"\b(name|tunisian|born|age|years old|birthday|nationality)\b"))


def guess_topic(text):
    low = text.lower()
    best, top = "other", 0
    for topic, pat in _TOPIC_PATS:
        n = len(re.findall(pat, low))
        if n > top:
            best, top = topic, n
    return best


def atoms(text):
    """Break a long paragraph into small facts, so one change never wipes out a whole block.
    'How to talk to him: honest; no theory' -> two notes that both keep 'How to talk to him:'."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z])", " ".join(str(text).split())):
        parts = [p.strip(" .") for p in sent.split(";") if p.strip(" .")]
        if not parts:
            continue
        hm = re.match(r"([^:]{3,30}):\s", parts[0])
        head = hm.group(1) + ": " if hm else ""
        out.append(parts[0])
        out += [p if (not head or p.lower().startswith(head.lower())) else head + p[:1].lower() + p[1:] for p in parts[1:]]
    return [o for o in out if len(o.split()) >= 2]


class Mind:
    def __init__(self, base, log=print):
        self.base, self.log = base, log
        self.path = os.path.join(base, "aicha_mind.json")
        self.lock = threading.RLock()
        self.items = []
        self._busy = False
        self.emb = None                                   # aicha_embed.Embedder, attached by the core
        self.logpath = os.path.join(base, "aicha_mind_log.jsonl")
        self.load()
        self._import_old()
        self.consolidate()

    # -- storage ---------------------------------------------------------------------------------
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.items = [i for i in data if isinstance(i, dict) and i.get("t")]
        except (OSError, ValueError):
            self.items = []

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.items, f, ensure_ascii=False, indent=0)
            os.replace(tmp, self.path)

    def _log(self, op, old=None, new=None, why=""):
        """Every change is written down, so a wrong one can be undone ('undo that memory')."""
        try:
            with open(self.logpath, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": dt.datetime.now().isoformat(timespec="seconds"), "op": op,
                                    "old": old, "new": new, "why": why}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def undo(self):
        """Reverse the newest change. -> description or None"""
        try:
            with open(self.logpath, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            return None
        while lines:
            e = json.loads(lines.pop())
            if e.get("op") == "undo":
                continue
            with self.lock:
                if e["op"] == "add" and e.get("new"):
                    self.items = [i for i in self.items if i["t"] != e["new"]["t"]]
                    msg = f"Removed the note: {e['new']['t']}."
                elif e["op"] == "update" and e.get("old") and e.get("new"):
                    for i in self.items:
                        if i["t"] == e["new"]["t"]:
                            i.update(e["old"])
                    msg = f"Put back: {e['old']['t']}."
                elif e["op"] == "delete" and e.get("old"):
                    self.items.append(e["old"])
                    msg = f"Restored: {e['old']['t']}."
                else:
                    continue
            with open(self.logpath, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + ("\n" if lines else ""))
            self.save()
            return msg
        return None

    def recent_changes(self, n=5):
        try:
            with open(self.logpath, encoding="utf-8") as f:
                lines = f.read().splitlines()[-n:]
        except OSError:
            return []
        out = []
        for ln in lines:
            e = json.loads(ln)
            t = (e.get("new") or e.get("old") or {}).get("t", "")
            out.append(f"{e['op']}: {t}")
        return out

    def _import_old(self):
        """One-time: take in the old fixed files (about text, old fact list), then retire them."""
        changed = False
        about = os.path.join(self.base, "aicha_about.txt")
        if os.path.isfile(about):
            try:
                with open(about, encoding="utf-8") as f:
                    text = " ".join(f.read().split())
                for sent in atoms(text):
                    if len(sent.split()) >= 2:
                        self.upsert(sent, save=False)
                os.replace(about, about.replace(".txt", ".imported.txt"))
                changed = True
                self.log("   (memory: took in aicha_about.txt; it is no longer needed)")
            except OSError:
                pass
        old = os.path.join(self.base, "aicha_memory.json")
        try:
            with open(old, encoding="utf-8") as f:
                facts = [x for x in json.load(f) if isinstance(x, str) and x.strip()]
        except (OSError, ValueError):
            facts = []
        if facts:
            for x in facts:
                self.upsert(x, save=False)
            with open(old, "w", encoding="utf-8") as f:
                f.write("[]")
            changed = True
        if changed:
            self.save()

    # -- core operations ------------------------------------------------------------------------
    def _similar(self, a, b, topic_a=None, topic_b=None):
        A, B = words(a), words(b)
        if not A or not B:
            return False
        j = len(A & B) / len(A | B)
        return j >= 0.55 or (j >= 0.34 and topic_a == topic_b and (A <= B or B <= A))

    def upsert(self, text, topic=None, replaces=None, save=True):
        """Add a fact, or update the one it supersedes. -> 'added' | 'updated' | 'same'"""
        t = compress(text)
        if len(t) < 4:
            return "same"
        topic = topic if topic in TOPICS else guess_topic(text)
        now = dt.datetime.now().isoformat(timespec="minutes")
        with self.lock:
            target = None
            if replaces:
                target = self.find(replaces)
                if target is not None and len(target["t"].split()) > 2 * max(6, len(t.split())):
                    target = None                         # never squash a long note into a short one
            if target is None:
                target = next((i for i in self.items if self._similar(i["t"], t, i["k"], topic)), None)
            sm = re.match(r"(lives?|works?|studies|study|drives?|weighs?|moved|dating|single|age|aged)\b(?: (?:in|at|to|as|for))?", t, re.I)
            if target is None and sm and len(t.split()) <= 8:   # 'Live in Paris' -> 'Live in Lyon now'
                stem = sm.group(0).lower().rstrip("s")
                target = next((i for i in self.items if len(i["t"].split()) <= 8 and
                               re.match(re.escape(stem) + r"s?\b", i["t"].lower()) and
                               i["t"].lower().split()[:len(stem.split())][1:] == t.lower().split()[1:len(stem.split())]), None)
            if target is None:                                   # 'Fav food: couscous' -> 'Fav food: lablabi'
                km = re.match(r"([^:]{2,30}):\s*(.+)$", t)
                if km and len(km.group(2).split()) <= 5:
                    key = words(km.group(1))
                    for i in self.items:
                        im = re.match(r"([^:]{2,30}):\s*(.+)$", i["t"])
                        if im and len(im.group(2).split()) <= 5 and key and words(im.group(1)) == key:
                            target = i
                            break
            if target is not None:
                if target["t"].lower() == t.lower():
                    target["u"] = now
                    status = "same"
                else:
                    old = dict(target)
                    target.update(t=t, k=topic, u=now)
                    self._log("update", old, dict(target))
                    status = "updated"
            else:
                new = {"t": t, "k": topic, "c": now, "u": now, "n": 0}
                self.items.append(new)
                self._log("add", None, dict(new))
                status = "added"
        if save:
            self.save()
        return status

    def find(self, query):
        q = words(query)
        best = None
        for i in self.items:
            hit = len(q & words(i["t"]))
            if q and hit * 2 >= len(q) and (best is None or hit > best[0]):
                best = (hit, i)
        return best[1] if best else None

    def forget(self, what):
        what = str(what).strip().lower().rstrip(".")
        with self.lock:
            if what in ("everything", "everything about me", "all of it", "it all", "all"):
                n = len(self.items)
                self.items = []
                self.save()
                return n
            q, qc = words(what), words(compress(what))           # "favorite food" must also find "Fav food"
            keep = [i for i in self.items if not (what in i["t"].lower() or (q and q <= words(i["t"]))
                                                  or (qc and qc <= words(i["t"])))]
            for i in self.items:
                if i not in keep:
                    self._log("delete", dict(i), None, "asked")
            n = len(self.items) - len(keep)
            self.items = keep
        if n:
            self.save()
        return n

    def texts(self):
        return [i["t"] for i in self.items]

    # -- what goes into the prompt -----------------------------------------------------------
    def core(self, budget=1100):
        """Short profile for the system prompt: who he is, his plans, how to talk to him."""
        with self.lock:
            picked = [i for i in self.items if i["k"] in CORE]
            picked.sort(key=lambda i: (CORE.index(i["k"]), i["c"]))
        out, size = [], 0
        for i in picked:
            if size + len(i["t"]) + 2 > budget:
                continue
            out.append(i["t"])
            size += len(i["t"]) + 2
        return "; ".join(out)

    def search(self, query, k=8, skip_core=False, min_sim=0.5):
        """Best notes for a query: meaning (when the search model is ready) + shared words + freshness."""
        q = words(query)
        with self.lock:
            pool = [i for i in self.items if not (skip_core and i["k"] in CORE)]
        if not pool:
            return []
        sims = {}
        if self.emb is not None and self.emb.ready:
            for score, idx in self.emb.rank(query, [i["t"] for i in pool], top=k * 2):
                sims[idx] = score
        now = time.time()
        scored = []
        for idx, i in enumerate(pool):
            hit = len(q & words(i["t"]))
            sim = sims.get(idx, 0.0)
            if not hit and sim < min_sim:
                continue
            try:
                age = (now - dt.datetime.fromisoformat(i["u"]).timestamp()) / 86400
            except (KeyError, ValueError):
                age = 60
            scored.append((hit * 2 + sim * 6 + min(i.get("n", 0), 5) * 0.2 - min(age, 90) / 90, i))
        scored.sort(key=lambda x: -x[0])
        return [i for _, i in scored[:k]]

    def relevant(self, query, budget=520, skip_core=True):
        """Facts that matter for this message (people, projects, likes...), best first."""
        if self.emb is not None and self.emb.ready:
            out, size = [], 0
            for i in self.search(query, k=10, skip_core=skip_core):
                if size + len(i["t"]) > budget:
                    break
                out.append(i["t"])
                i["n"] = i.get("n", 0) + 1
                size += len(i["t"]) + 2
            return "; ".join(out)
        q = words(query)
        if not q:
            return ""
        now = time.time()
        scored = []
        with self.lock:
            for i in self.items:
                if skip_core and i["k"] in CORE:
                    continue
                hit = len(q & words(i["t"]))
                if not hit:
                    continue
                try:
                    age = (now - dt.datetime.fromisoformat(i["u"]).timestamp()) / 86400
                except (KeyError, ValueError):
                    age = 60
                scored.append((hit * 3 + min(i.get("n", 0), 5) * 0.3 - min(age, 90) / 60, i))
            scored.sort(key=lambda x: -x[0])
            out, size = [], 0
            for _, i in scored:
                if size + len(i["t"]) > budget:
                    break
                out.append(i["t"])
                i["n"] = i.get("n", 0) + 1
                size += len(i["t"]) + 2
        return "; ".join(out)

    def summary(self, limit=14):
        with self.lock:
            items = sorted(self.items, key=lambda i: (TOPICS.index(i["k"]) if i["k"] in TOPICS else 99, i["c"]))
        return [i["t"] for i in items][:limit], len(items)

    # -- keeping it tidy --------------------------------------------------------------------------
    def consolidate(self):
        with self.lock:
            kept = []
            for i in sorted(self.items, key=lambda x: x.get("u", ""), reverse=True):   # newest wins
                if any(self._similar(i["t"], k["t"], i["k"], k["k"]) for k in kept):
                    continue
                kept.append(i)
            if len(kept) > CAP:
                core = [i for i in kept if i["k"] in CORE]
                rest = [i for i in kept if i["k"] not in CORE]
                rest.sort(key=lambda i: (i.get("n", 0), i.get("u", "")), reverse=True)
                kept = core + rest[:max(0, SOFT - len(core))]
            changed = len(kept) != len(self.items)
            self.items = sorted(kept, key=lambda i: i.get("c", ""))
        if changed:
            self.save()

    # -- learning by itself -------------------------------------------------------------------------
    _WORTH = re.compile(r"\b(i|i'm|im|i've|my|me|mine|je|j'|mon|ma|mes|moi|ena|3andi|we|our)\b", re.I)

    def learn_async(self, client, model, user_text, reply, keep_alive="2h", busy=lambda: False):
        """Queue what he said; learn from it later, in one go, while he's not talking to her
        (a learning call right after each message would slow down his next answer)."""
        text = str(user_text).strip()
        if len(text.split()) < 4 or not self._WORTH.search(text) or text.endswith("?"):
            return
        if re.match(r"\s*(?:open|play|set|turn|volume|brightness|close|search|read|check|what|how|why|when|where|who|"
                    r"can you|could you|tell me|show)\b", text, re.I):
            return
        with self.lock:
            self._queue = getattr(self, "_queue", [])
            self._queue.append(text)
            del self._queue[:-8]
        if not self._busy:
            self._busy = True
            threading.Thread(target=self._drain, args=(client, model, keep_alive, busy), daemon=True).start()

    def _drain(self, client, model, keep_alive, busy):
        try:
            while True:
                time.sleep(5)
                if busy():
                    continue
                with self.lock:
                    batch, self._queue = self._queue[:4], self._queue[4:]
                if not batch:
                    return
                self._learn(client, model, "\n".join(batch), "", keep_alive, lambda: False, wait=False)
        finally:
            self._busy = False

    def _learn(self, client, model, text, reply, keep_alive, busy, wait=True):
        """Mem0-style: show the model the closest notes (with numbers) and let it decide, per fact,
        ADD / UPDATE n / DELETE n / nothing. Everything it does is logged and can be undone."""
        try:
            if wait:
                time.sleep(2.5)
            if busy():
                return
            near = self.search(text, k=8, min_sim=0.45)
            known = "\n".join(f"[{n}] {i['t']}" for n, i in enumerate(near, 1)) or "(no related notes yet)"
            schema = {"type": "object", "properties": {"ops": {"type": "array", "items": {"type": "object", "properties": {
                "op": {"type": "string", "enum": ["add", "update", "delete"]},
                "id": {"type": "integer"},
                "topic": {"type": "string", "enum": list(TOPICS)},
                "fact": {"type": "string"}}, "required": ["op"]}}}, "required": ["ops"]}
            sysmsg = ("You maintain a compact long-term memory about the user. Read his message and decide what "
                      "to change in his notes. Only LASTING facts about him or people in his life count: identity, "
                      "studies, plans, people, likes, habits, health, how he wants to be talked to, projects, places, "
                      "money. Skip small talk, one-off requests, today's mood, questions, and anything about the "
                      "assistant. Operations: add = a new fact; update = a numbered note is now different or more "
                      "complete (give its id and the full new text); delete = a numbered note is now false (give its id). "
                      "If a note already says it, do nothing. Facts are short telegraphic English phrases without his "
                      "name, max 15 words, e.g. 'girlfriend: Sarah, studies medicine in Sousse'. Never store passwords, "
                      "codes or card numbers. If nothing lasting, return an empty ops list. JSON only.")
            r = client.chat(model=model, format=schema, keep_alive=keep_alive,
                            options={"temperature": 0, "num_predict": 260, "num_ctx": 4096, "num_thread": 4},
                            messages=[{"role": "system", "content": sysmsg},
                                      {"role": "user", "content": f"NOTES:\n{known}\n\nHIS MESSAGES: {redact(text)[:1800]}"}])
            raw = r["message"]["content"] if isinstance(r, dict) else r.message.content
            ops = json.loads(raw).get("ops") or []
            done = []
            now = dt.datetime.now().isoformat(timespec="minutes")
            for o in ops[:6]:
                op, fact = o.get("op"), str(o.get("fact") or "").strip()
                tgt = near[o["id"] - 1] if isinstance(o.get("id"), int) and 1 <= o["id"] <= len(near) else None
                with self.lock:
                    if op == "delete" and tgt is not None and tgt in self.items:
                        self.items.remove(tgt)
                        self._log("delete", dict(tgt), None, "contradicted")
                        done.append(f"dropped '{tgt['t']}'")
                    elif op == "update" and tgt is not None and 2 <= len(fact.split()) <= 25:
                        old = dict(tgt)
                        tgt.update(t=compress(fact), u=now)
                        if o.get("topic") in TOPICS:
                            tgt["k"] = o["topic"]
                        self._log("update", old, dict(tgt))
                        done.append(f"updated '{tgt['t']}'")
                    elif op == "add" and 2 <= len(fact.split()) <= 25:
                        st = self.upsert(fact, o.get("topic"), save=False)
                        if st != "same":
                            done.append(f"{st} '{compress(fact)}'")
            if done:
                self.save()
                self.log("   (memory: " + "; ".join(done) + ")")
                if len(self.items) > SOFT:
                    self.consolidate()
        except Exception as e:  # noqa: BLE001
            self.log(f"   (memory: couldn't learn from that: {str(e)[:80]})")


BACKUP_FILES = ("aicha_mind.json", "aicha_mind_log.jsonl", "life.json", "timetable.json", "timetable_meta.json",
                "aicha_notes.txt", "aicha_history.json", "reminders.json", "aicha_about.txt", "aicha_about.imported.txt",
                "aicha_memory.json")


def backup(base, keep=7, log=print):
    """Copy everything she remembers into memory_backup/<date>/ at start; keep the last `keep` copies."""
    import shutil
    root = os.path.join(base, "memory_backup")
    dest = os.path.join(root, dt.datetime.now().strftime("%Y-%m-%d_%H%M"))
    try:
        os.makedirs(dest, exist_ok=True)
        n = 0
        for name in BACKUP_FILES:
            src = os.path.join(base, name)
            if os.path.isfile(src):
                shutil.copy2(src, dest)
                n += 1
        jdir = os.path.join(base, "journal")
        if os.path.isdir(jdir):
            shutil.copytree(jdir, os.path.join(dest, "journal"), dirs_exist_ok=True)
        old = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
        for d in old[:-keep]:
            shutil.rmtree(os.path.join(root, d), ignore_errors=True)
        return n
    except OSError as e:
        log(f"   (backup snag: {e})")
        return 0
