"""
aicha_google.py - Gmail + Google Classroom + Google Calendar for Aicha.

Needs (install.bat does this):
    pip install google-api-python-client google-auth-oauthlib google-auth-httplib2
and a credentials.json from your own Google Cloud project (see GOOGLE_SETUP.txt).

Files it keeps next to itself:
    token.json            your Google sign-in (mail + classroom)
    token_classroom.json  optional second sign-in if Classroom is on a school account
    google_state.json     which mails / posts were already announced
"""

import base64
import datetime as dt
import os
# Google often returns Classroom scopes in a slightly different form than requested
# (coursework.me.readonly <-> student-submissions.me.readonly). Relax the exact-match
# check so a benign scope swap doesn't abort an otherwise successful sign-in. Must be
# set before google-auth / oauthlib are imported, so it lives at module top.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
os.environ.setdefault("OAUTHLIB_IGNORE_SCOPE_CHANGE", "1")
import html
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.mime.text import MIMEText
from email.utils import parseaddr

# Google hands back "student-submissions.me.readonly" in place of "coursework.me.readonly" (two names
# for the same permission). google-auth then warns "Not all requested scopes were granted" on every
# token refresh. It is harmless, so keep it off the screen; real errors still show.
logging.getLogger("google.oauth2.credentials").setLevel(logging.ERROR)

SCOPES_MAIL = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
SCOPES_CLASS = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.me.readonly",
    "https://www.googleapis.com/auth/classroom.student-submissions.me.readonly",
    "https://www.googleapis.com/auth/classroom.courseworkmaterials.readonly",
]


SCOPES_CAL = [
    "https://www.googleapis.com/auth/calendar.events",
]


_META = ["From", "Subject", "Date", "Reply-To", "Message-ID", "References",
         "List-Unsubscribe", "List-Id", "Precedence", "Auto-Submitted"]


def _header(msg, name):
    for h in msg.get("payload", {}).get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _body_text(payload):
    """Prefer text/plain; fall back to stripped HTML."""
    plain, rich = [], []

    def walk(part):
        mime, data = part.get("mimeType", ""), part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            rich.append(_decode(data))
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    text = "\n".join(plain)
    if not text.strip() and rich:
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(rich))
        text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    text = re.sub(r"(?m)^>.*$", "", text)                 # drop quoted replies
    text = re.sub(r"https?://\S+", "(link)", text)
    return re.sub(r"\s+", " ", text).strip()


class GoogleHub:
    def __init__(self, base):
        self.base = base
        self.cred_file = os.path.join(base, "credentials.json")
        self.token = os.path.join(base, "token.json")
        self.token_class = os.path.join(base, "token_classroom.json")
        self.state_file = os.path.join(base, "google_state.json")
        self._svc = {}
        self._lock = threading.RLock()
        self._courses_cache = (0.0, [])
        self._snap = (0.0, None)                 # last Classroom sweep
        self._snap_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._cred_lock = threading.Lock()

    # -- setup ---------------------------------------------------------------
    def libs_ok(self):
        try:
            import google.oauth2.credentials  # noqa: F401
            import google_auth_oauthlib.flow  # noqa: F401
            import googleapiclient.discovery  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def has_credentials(self):
        return os.path.exists(self.cred_file)

    def connected(self):
        return os.path.exists(self.token) or os.path.exists(self.token_class)

    def connect(self, kind="all"):
        """Opens the browser for Google sign-in. kind: 'all' or 'classroom' (second account)."""
        from google_auth_oauthlib.flow import InstalledAppFlow
        scopes = SCOPES_CLASS if kind == "classroom" else SCOPES_MAIL + SCOPES_CLASS + SCOPES_CAL
        flow = InstalledAppFlow.from_client_secrets_file(self.cred_file, scopes)
        try:
            creds = flow.run_local_server(
                port=0, prompt="consent", authorization_prompt_message="",
                success_message="Aicha is connected. You can close this tab and go back to Aicha.")
        except Exception:  # noqa: BLE001   a changed/partial scope set still gives usable creds
            creds = None
            try:
                if flow.oauth2session.token:
                    creds = flow.credentials
            except Exception:  # noqa: BLE001
                creds = None
            if creds is None:
                raise
        path = self.token_class if kind == "classroom" else self.token
        granted = None
        try:
            granted = (flow.oauth2session.token or {}).get("scope")
        except Exception:  # noqa: BLE001
            pass
        self._save_token(creds, path, granted)
        with self._lock:
            self._svc.clear()
            self._me = None
            self._courses_cache = (0.0, [])
            self._snap = (0.0, None)
        if kind == "classroom":
            return "your Classroom account"
        try:
            return self._service("gmail").users().getProfile(userId="me").execute().get("emailAddress")
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _save_token(creds, path, granted=None):
        """Save the sign-in, recording the scopes Google actually granted rather than the ones we
        asked for, so later refreshes ask for exactly what we have (no mismatch, no warning)."""
        data = json.loads(creds.to_json())
        granted = granted or getattr(creds, "granted_scopes", None)
        if isinstance(granted, str):
            granted = granted.split()
        if granted:
            data["scopes"] = sorted(set(granted))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def granted_scopes(self):
        scopes = set()
        for p in (self.token, self.token_class):
            try:
                with open(p, encoding="utf-8") as f:
                    scopes |= set(json.load(f).get("scopes") or [])
            except Exception:  # noqa: BLE001
                pass
        return scopes

    def classroom_ready(self):
        """True if the saved token can list coursework (needed for due dates and new posts)."""
        s = self.granted_scopes()
        return any("classroom.coursework.me" in x or "classroom.coursework.students" in x
                   or "classroom.student-submissions.me" in x for x in s)

    def calendar_ready(self):
        """True once he has signed in with the Calendar box ticked."""
        return any("auth/calendar" in x for x in self.granted_scopes())

    def events(self, day):
        """Calendar events on one date -> [(HH:MM or '' for all-day, title)]."""
        start = dt.datetime.combine(day, dt.time.min).astimezone()
        end = start + dt.timedelta(days=1)
        with self._lock:
            res = self._service("calendar").events().list(
                calendarId="primary", timeMin=start.isoformat(), timeMax=end.isoformat(),
                singleEvents=True, orderBy="startTime", maxResults=20).execute()
        found = []
        for ev in res.get("items", []):
            when = ev.get("start", {}).get("dateTime")
            clock = ""
            if when:
                try:
                    clock = dt.datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
                except ValueError:
                    clock = ""
            found.append((clock, ev.get("summary") or "an event"))
        return found

    def add_event(self, title, start, minutes=60):
        begin = start.astimezone()
        body = {"summary": title, "start": {"dateTime": begin.isoformat()},
                "end": {"dateTime": (begin + dt.timedelta(minutes=minutes)).isoformat()}}
        with self._lock:
            self._service("calendar").events().insert(calendarId="primary", body=body).execute()

    def _creds(self, api):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        path = self.token_class if (api == "classroom" and os.path.exists(self.token_class)) else self.token
        if not os.path.exists(path):
            raise RuntimeError("not connected")
        with self._cred_lock:                        # one refresh at a time, not one per thread
            creds = Credentials.from_authorized_user_file(path)
            if not creds.valid and creds.refresh_token:
                creds.refresh(Request())
                self._save_token(creds, path)
        return creds

    def _service(self, api):
        with self._lock:
            if api not in self._svc:
                from googleapiclient.discovery import build
                self._svc[api] = build(api, "v3" if api == "calendar" else "v1",
                                       credentials=self._creds(api), cache_discovery=False)
            return self._svc[api]

    def _parallel(self, api, requests):
        """Run prepared API requests side by side instead of one after another (several times
        faster with many classes). Returns results in order; a failed one is its Exception.
        Each worker thread gets its own connection, because the shared one isn't thread-safe."""
        def plain(req):
            try:
                with self._lock:
                    return req.execute()
            except Exception as e:  # noqa: BLE001
                return e

        if len(requests) < 2:
            return [plain(r) for r in requests]
        try:
            import google_auth_httplib2
            import httplib2
            self._creds(api)                         # refresh the sign-in once, before fanning out
        except Exception:  # noqa: BLE001
            return [plain(r) for r in requests]
        local = threading.local()

        def run(req):
            try:
                if not hasattr(local, "http"):
                    local.http = google_auth_httplib2.AuthorizedHttp(self._creds(api), http=httplib2.Http(timeout=25))
                return req.execute(http=local.http)
            except Exception as e:  # noqa: BLE001
                return e

        with ThreadPoolExecutor(max_workers=min(6, len(requests))) as pool:
            return list(pool.map(run, requests))

    def explain(self, e):
        """Turn an exception into something Aicha can say."""
        s = str(e)
        low = s.lower()
        with self._lock:
            self._svc.clear()
        if "invalid_grant" in low or "expired or revoked" in low or type(e).__name__ == "RefreshError":
            return "My Google sign-in expired. Say connect google to sign in again."
        if "not connected" in low:
            return "Google isn't connected yet. Say connect google."
        if "has not been used" in low or "accessnotconfigured" in low or "is disabled" in low:
            api = "Classroom" if "classroom" in low else "Calendar" if "calendar" in low else "Gmail"
            return f"The {api} API isn't switched on in your Google project yet. That's step 2 of the setup guide."
        if "insufficient" in low or "permission" in low or " 403" in low:
            return ("Google refused that. Either a permission box wasn't ticked when signing in, or the "
                    "account's administrator blocks it. Say connect google to try again.")
        if "unable to find the server" in low or "timed out" in low or "connection" in low or "getaddrinfo" in low:
            return "I can't reach Google right now. Are we online?"
        return f"Google gave me an error: {s[:140]}"

    def safe(self, fn, ok):
        try:
            fn()
            return ok
        except Exception as e:  # noqa: BLE001
            return self.explain(e)

    # -- state -----------------------------------------------------------------
    def _state(self):
        st = {}
        try:
            with open(self.state_file, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:  # noqa: BLE001
            pass
        if not isinstance(st, dict):
            st = {}
        for key, default in (("mail", []), ("class", []), ("mail_seeded", False), ("class_seeded", False)):
            st.setdefault(key, default)
        return st

    def mark_mail_seen(self, ids):
        """These mails were already mentioned (in a briefing): don't announce them again later."""
        with self._state_lock:
            st = self._state()
            st["mail"] += [i for i in ids if i not in set(st["mail"])]
            self._save_state(st)

    def _save_state(self, st):
        st["mail"], st["class"] = st["mail"][-400:], st["class"][-800:]
        with open(self.state_file, "w", encoding="utf-8") as f:
            json.dump(st, f)

    # -- gmail -----------------------------------------------------------------
    def unread(self, limit=6, query=None):
        q = query if query else "is:unread in:inbox"
        with self._lock:
            g = self._service("gmail").users().messages()
            ids = [m["id"] for m in g.list(userId="me", q=q, maxResults=limit).execute().get("messages", [])]
            reqs = [g.get(userId="me", id=mid, format="metadata", metadataHeaders=_META) for mid in ids]
        results = self._parallel("gmail", reqs)          # all the headers at once
        failed = [r for r in results if isinstance(r, Exception)]
        if failed and len(failed) == len(results):
            raise failed[0]
        mails = []
        for mid, msg in zip(ids, results):
            if isinstance(msg, Exception):
                continue
            name, addr = parseaddr(_header(msg, "From"))
            labels = set(msg.get("labelIds", []))
            automated = bool(
                labels & {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES", "CATEGORY_FORUMS", "SPAM"}
                or _header(msg, "List-Unsubscribe") or _header(msg, "List-Id")
                or _header(msg, "Precedence").lower() in ("bulk", "list", "junk")
                or (_header(msg, "Auto-Submitted") or "no").lower() != "no"
                or re.search(r"no-?reply|do-?not-?reply|mailer-daemon|notification|newsletter|postmaster|bounce",
                             addr.lower()))
            mails.append({"id": mid, "from_name": name or addr.split("@")[0], "from_email": addr,
                          "subject": _header(msg, "Subject") or "(no subject)",
                          "snippet": html.unescape(msg.get("snippet", "")),
                          "thread": msg.get("threadId"), "automated": automated,
                          "reply_to": parseaddr(_header(msg, "Reply-To"))[1] or addr,
                          "message_id": _header(msg, "Message-ID"),
                          "references": _header(msg, "References")})
        return mails

    def body(self, mail_id):
        with self._lock:
            msg = self._service("gmail").users().messages().get(userId="me", id=mail_id, format="full").execute()
        return _body_text(msg.get("payload", {})) or html.unescape(msg.get("snippet", "")) or "(the email is empty)"

    MAX_ATTACH = 24 * 1024 * 1024                         # Gmail's limit is 25 MB per email

    def _raw(self, to, subject, body, files=None):
        files = [f for f in (files or []) if f and os.path.isfile(f)]
        if not files:
            msg = MIMEText(body, "plain", "utf-8")
        else:
            import mimetypes
            from email.mime.base import MIMEBase
            from email.mime.multipart import MIMEMultipart
            from email import encoders
            msg = MIMEMultipart()
            msg.attach(MIMEText(body, "plain", "utf-8"))
            for path in files:
                ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
                main, sub = ctype.split("/", 1)
                part = MIMEBase(main, sub)
                with open(path, "rb") as fh:
                    part.set_payload(fh.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", "attachment", filename=os.path.basename(path))
                msg.attach(part)
        msg["To"], msg["Subject"] = to, subject
        return {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")}

    def send(self, to, subject, body, files=None):
        with self._lock:
            self._service("gmail").users().messages().send(userId="me", body=self._raw(to, subject, body, files)).execute()

    def draft(self, to, subject, body, files=None):
        with self._lock:
            self._service("gmail").users().drafts().create(
                userId="me", body={"message": self._raw(to, subject, body, files)}).execute()

    def reply(self, mail, body):
        """Answer inside the same Gmail thread (mail = an entry from unread())."""
        subject = mail["subject"] if mail["subject"].lower().startswith("re:") else "Re: " + mail["subject"]
        msg = MIMEText(body, "plain", "utf-8")
        msg["To"], msg["Subject"] = mail.get("reply_to") or mail["from_email"], subject
        if mail.get("message_id"):
            msg["In-Reply-To"] = mail["message_id"]
            msg["References"] = (mail.get("references", "") + " " + mail["message_id"]).strip()
        payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")}
        if mail.get("thread"):
            payload["threadId"] = mail["thread"]
        with self._lock:
            self._service("gmail").users().messages().send(userId="me", body=payload).execute()

    def me(self):
        if not getattr(self, "_me", None):
            try:
                with self._lock:
                    self._me = self._service("gmail").users().getProfile(userId="me").execute().get("emailAddress")
            except Exception:  # noqa: BLE001
                self._me = None
        return self._me

    def find_address(self, name):
        """Look through past mail for someone's address. None if not confident."""
        tokens = [t for t in re.findall(r"\w+", name.lower()) if len(t) > 2]
        if not tokens:
            return None
        with self._lock:
            g = self._service("gmail").users().messages()
            for q, header in ((f"from:({name})", "From"), (f"to:({name}) in:sent", "To")):
                for m in g.list(userId="me", q=q, maxResults=3).execute().get("messages", []):
                    msg = g.get(userId="me", id=m["id"], format="metadata", metadataHeaders=[header]).execute()
                    for part in _header(msg, header).split(","):
                        if any(t in part.lower() for t in tokens):
                            addr = parseaddr(part)[1]
                            if "@" in addr:
                                return addr
        return None

    # -- classroom ---------------------------------------------------------------
    def _courses(self):
        with self._lock:
            stamp, cached = self._courses_cache
            if cached and time.time() - stamp < 600:
                return cached
            res = self._service("classroom").courses().list(
                studentId="me", courseStates=["ACTIVE"], pageSize=40).execute()
            courses = [{"id": c["id"], "name": c.get("name", "a class")} for c in res.get("courses", [])]
            self._courses_cache = (time.time(), courses)
            return courses

    def course_names(self):
        return [c["name"] for c in self._courses()]

    def _snapshot(self, max_age=90):
        """One sweep over every class - announcements, assignments, materials and what is already
        handed in - with all requests running side by side. Kept for a short while, so asking for
        new posts and for due dates back to back costs a single sweep."""
        with self._snap_lock:
            stamp, snap = self._snap
            if snap is not None and time.time() - stamp < max_age:
                return snap
            courses = self._courses()
            fields = {"announcement": ("announcements", "text"), "assignment": ("courseWork", "title"),
                      "material": ("courseWorkMaterial", "title")}
            jobs = []
            with self._lock:
                c = self._service("classroom").courses()
                for course in courses:
                    cid = course["id"]
                    jobs += [
                        (course, "announcement",
                         c.announcements().list(courseId=cid, pageSize=5, orderBy="updateTime desc")),
                        (course, "assignment",
                         c.courseWork().list(courseId=cid, pageSize=40, orderBy="updateTime desc")),
                        (course, "material",
                         c.courseWorkMaterials().list(courseId=cid, pageSize=5, orderBy="updateTime desc")),
                        (course, "done",
                         c.courseWork().studentSubmissions().list(courseId=cid, courseWorkId="-", userId="me")),
                    ]
            results = self._parallel("classroom", [job[2] for job in jobs])
            items, errors, ok, work, done = [], [], 0, [], set()
            for (course, kind, _), res in zip(jobs, results):
                if kind == "done":
                    if not isinstance(res, Exception):
                        done |= {s.get("courseWorkId") for s in res.get("studentSubmissions", [])
                                 if s.get("state") in ("TURNED_IN", "RETURNED")}
                    continue
                if isinstance(res, Exception):
                    errors.append(res)
                    continue
                ok += 1
                key, field = fields[kind]
                rows = res.get(key, [])
                if kind == "assignment":
                    work += [(w, course["name"]) for w in rows]
                for it in rows[:5]:                      # the newest five per kind count as "recent"
                    title = re.sub(r"\s+", " ", it.get(field, "") or "").strip()
                    items.append({"key": f"{kind}:{it['id']}", "kind": kind, "course": course["name"],
                                  "title": title[:160], "time": it.get("updateTime", ""),
                                  "due": self._due(it)})
            if errors and not ok:
                raise errors[0]
            items.sort(key=lambda i: i["time"], reverse=True)
            due = [(self._due(w), w.get("title", "an assignment"), name) for w, name in work
                   if w.get("id") not in done]
            snap = {"items": items, "due": sorted((d for d in due if d[0]), key=lambda d: d[0])}
            self._snap = (time.time(), snap)
            return snap

    def _recent_items(self):
        """Latest announcements, assignments and materials across all classes."""
        return self._snapshot()["items"]

    @staticmethod
    def _due(item):
        d = item.get("dueDate")
        if not d:
            return None
        t = item.get("dueTime") or {}
        try:
            when = dt.datetime(d["year"], d["month"], d["day"], t.get("hours", 23), t.get("minutes", 59),
                               tzinfo=dt.timezone.utc)
            return when.astimezone().replace(tzinfo=None)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _when(d):
        today = dt.date.today()
        day = "today" if d.date() == today else "tomorrow" if d.date() == today + dt.timedelta(days=1) \
            else d.strftime("%A %d %B")
        return f"{day} at {d:%H:%M}"

    def _describe(self, it):
        what = {"announcement": "an announcement", "assignment": "a new assignment",
                "material": "new material"}[it["kind"]]
        due = f", due {self._when(it['due'])}" if it.get("due") else ""
        return f"In {it['course']}, {what}: {it['title']}{due}."

    def updates_text(self, mark=True):
        items = self._recent_items()
        with self._state_lock:
            st = self._state()
            seen = set(st["class"])
            new = [i for i in items if i["key"] not in seen]
            first_time = not st.get("class_seeded")
            if mark:
                st["class"] += [i["key"] for i in new]
                st["class_seeded"] = True
                self._save_state(st)
        if not items:
            n = len(self._courses())
            return "Nothing has been posted in your classes yet." if n else "I don't see any active classes on this account."
        if first_time:
            return (f"You're in {len(self._courses())} classes. The latest posts: "
                    + " ".join(self._describe(i) for i in items[:3]) + " I'll tell you when something new shows up.")
        if not new:
            return "Nothing new on Classroom."
        return (f"{len(new)} new thing{'s' if len(new) != 1 else ''} on Classroom. "
                + " ".join(self._describe(i) for i in new[:4]))

    def due_text(self, days=7):
        now = dt.datetime.now()
        horizon = now + dt.timedelta(days=days)
        due = [d for d in self._snapshot()["due"] if now <= d[0] <= horizon]
        if not due:
            return f"Nothing due in the next {days} days."
        return (f"You have {len(due)} thing{'s' if len(due) != 1 else ''} due soon. "
                + " ".join(f"{title} for {course}, due {self._when(d)}." for d, title, course in due[:5]))

    # -- background watcher --------------------------------------------------------
    def poll(self):
        """Called every few minutes. Returns (lines to announce, new mails since the last check)."""
        lines, fresh = [], []
        mails = items = None
        if os.path.exists(self.token):                   # fetch first, touch the saved state after
            try:
                mails = self.unread(8)
            except Exception:  # noqa: BLE001
                pass
        try:
            items = self._recent_items()
        except Exception:  # noqa: BLE001
            pass
        with self._state_lock:
            st = self._state()
            if mails is not None:
                seen = set(st["mail"])
                new = [m for m in mails if m["id"] not in seen]
                st["mail"] += [m["id"] for m in new]
                if st.get("mail_seeded"):
                    fresh = new
                    people = [m for m in new if not m.get("automated")]   # newsletters and robots stay silent
                    if len(people) > 2:
                        lines.append(f"You have {len(people)} new emails from people. The latest is from "
                                     f"{people[0]['from_name']}, about {people[0]['subject']}.")
                    else:
                        lines += [f"New email from {m['from_name']}: {m['subject']}." for m in people]
                st["mail_seeded"] = True
            if items is not None:
                seen = set(st["class"])
                new = [i for i in items if i["key"] not in seen]
                st["class"] += [i["key"] for i in new]
                if st.get("class_seeded") and new:
                    lines.append("New on Classroom. " + " ".join(self._describe(i) for i in new[:3]))
                st["class_seeded"] = True
            self._save_state(st)
        return lines, fresh
