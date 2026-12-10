"""
aicha_remote.py - lets Aicha on your iPhone talk to Aicha on this laptop.

The laptop runs a tiny private web server. Your phone opens it as an app (Safari > Share > Add to Home
Screen). It shows the same conversation as the laptop window, you can type or talk to her from anywhere,
and everything you say runs on the laptop exactly as if you had typed it there, so "close chrome",
"volume 40", "brief me" and the rest all work remotely.

Safe by default:
  * it only listens on this laptop (127.0.0.1); Tailscale ("tailscale serve") is what lets your phone in,
    through an encrypted private network that only your own devices are on
  * every request needs your secret access code (config.json -> remote_token)
  * nothing goes to any cloud: phone <-> your laptop, directly

No extra libraries: only what ships with Python.
"""
import hmac
import json
import os
import queue
import re
import secrets
import socket
import sys
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "remote_app")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_SIGN = re.compile(r"\s*[-\u2014\u2013~]\s*Aicha\.?\s*")
_FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/sw.js": ("sw.js", "application/javascript"), "/icon-180.png": ("icon-180.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png")}


class Hub:
    """Collects everything Aicha prints into messages, and tells every connected phone about it."""

    def __init__(self, aicha, events, out, user):
        self.a, self.events, self.out, self.user = aicha, events, out, user
        self.msgs = deque(maxlen=150)
        self.cur = None
        self.seq = 0
        self.lock = threading.Lock()
        self.clients = []
        self.state = "ready"

    # -- what she prints -> messages ------------------------------------------------
    def _classify(self, st):
        if st.startswith("Aicha:"):
            return "aicha", st[6:].lstrip()
        if st.startswith(f"{self.user} (voice):"):
            return "user", st.split(":", 1)[1].lstrip()
        if st.startswith(f"{self.user}:"):
            return "user", st.split(":", 1)[1].lstrip()
        if st.startswith(("(", "=", "-", "[")) or st.startswith("  "):
            return "sys", st.strip()
        return "plain", st

    def sink(self, text):
        events = []
        with self.lock:
            for part in text.replace("\r", "").splitlines(keepends=True):
                nl = part.endswith("\n")
                body = (part[:-1] if nl else part).replace("You> ", "")
                if body.strip():
                    if self.cur is None:
                        if _SIGN.fullmatch(body):
                            continue                          # the model signs its replies: skip that
                        role, body = self._classify(body.lstrip())
                        self.seq += 1
                        self.cur = {"id": self.seq, "role": role, "text": "", "done": False, "t": time.time()}
                        self.msgs.append(self.cur)
                    self.cur["text"] += body
                    events.append(dict(self.cur))
                if nl and self.cur is not None:
                    self.cur["done"] = True
                    events.append(dict(self.cur))
                    self.cur = None
        for m in events:
            self.broadcast("msg", m)

    # -- clients ---------------------------------------------------------------------
    def broadcast(self, kind, data):
        payload = f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        for q in list(self.clients):
            try:
                q.put_nowait(payload)
            except queue.Full:
                pass

    def hello(self):
        with self.lock:
            msgs = [dict(m) for m in self.msgs]
        return {"msgs": msgs, "state": self.state, "name": self.user}

    def compute_state(self):
        a = self.a
        try:
            if a.ears.listening:
                return "listening"
            if a.mouth.busy():
                return "speaking"
            if a.worker is not None and a.worker.is_alive():
                return "thinking"
            if a.brain.status.startswith("offline"):
                return "offline"
        except Exception:  # noqa: BLE001
            pass
        return "ready"

    def watch(self):
        while True:
            time.sleep(0.6)
            st = self.compute_state()
            if st != self.state:
                self.state = st
                self.broadcast("state", {"state": st})

    # -- what the phone says -> Aicha --------------------------------------------------
    def say(self, text):
        text = text.strip()[:1000]
        if not text:
            return False
        self.out(f"\n{self.user}: {text}")                     # shows on the laptop window and on every phone
        self.events.put(("text", text))
        return True


class Push:
    """Lock-screen notifications on the iPhone (Web Push). The message is encrypted on this laptop for your phone;
    it travels through Apple's push relay (the only way iOS allows background notifications), which cannot read it.
    Needs the iPhone app added to the Home Screen (iOS 16.4+)."""

    def __init__(self, base, out):
        self.out = out
        self.file = os.path.join(base, "push_subs.json")
        self.pem = os.path.join(base, "remote_vapid.pem")
        self.public = None
        self.lock = threading.Lock()
        try:
            with open(self.file, encoding="utf-8") as f:
                self.subs = json.load(f)
        except (OSError, ValueError):
            self.subs = []
        threading.Thread(target=self._init, daemon=True).start()

    def _init(self):
        try:
            try:
                import pywebpush  # noqa: F401
            except ImportError:
                self.out("   (installing the phone notification library, one moment...)")
                subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "pywebpush"], timeout=240,
                               creationflags=NO_WINDOW)
                import pywebpush  # noqa: F401
            import base64
            from cryptography.hazmat.primitives import serialization
            from py_vapid import Vapid
            v = Vapid.from_file(self.pem) if os.path.exists(self.pem) else None
            if v is None:
                v = Vapid()
                v.generate_keys()
                v.save_key(self.pem)
            raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            self.public = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        except Exception as e:  # noqa: BLE001
            self.out(f"   (phone notifications unavailable: {str(e)[:90]})")

    def subscribe(self, sub):
        if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://") or "keys" not in sub:
            return False
        with self.lock:
            self.subs = [x for x in self.subs if x.get("endpoint") != sub["endpoint"]] + [sub]
            self._save()
        return True

    def _save(self):
        try:
            with open(self.file, "w", encoding="utf-8") as f:
                json.dump(self.subs, f)
        except OSError:
            pass

    def send(self, title, body, tag="aicha"):
        if not self.public or not self.subs:
            return 0
        threading.Thread(target=self._send, args=(title, body, tag), daemon=True).start()
        return len(self.subs)

    def _send(self, title, body, tag):
        from pywebpush import WebPushException, webpush
        payload = json.dumps({"title": title, "body": body[:240], "tag": tag}, ensure_ascii=False)
        for sub in list(self.subs):
            try:
                webpush(subscription_info=sub, data=payload, vapid_private_key=self.pem,
                        vapid_claims={"sub": "mailto:aicha@example.com"}, ttl=6 * 3600,
                        headers={"Urgency": "high"})
            except WebPushException as e:
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code in (404, 410):                          # the phone removed the subscription
                    with self.lock:
                        self.subs = [x for x in self.subs if x.get("endpoint") != sub.get("endpoint")]
                        self._save()
                else:
                    self.out(f"   (phone notification failed: {str(e)[:100]})")
            except Exception as e:  # noqa: BLE001
                self.out(f"   (phone notification failed: {str(e)[:100]})")


HUB = None


def notify(text, title="Aicha"):
    """Called by Aicha for every alert she speaks, so the phone gets it even when the app is closed."""
    hub = HUB
    if hub is not None and getattr(hub, "push", None) is not None:
        t = re.sub(r"\s+", " ", str(text)).strip()
        if t:
            hub.push.send(title, t, tag="aicha-alert")


class Handler(BaseHTTPRequestHandler):
    hub = None
    token = ""
    fails = {}                                               # ip -> (count, blocked_until)
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):                               # keep the console quiet
        pass

    # -- helpers -----------------------------------------------------------------------
    def _send(self, code, body=b"", ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _authed(self):
        ip = self.client_address[0]
        count, until = Handler.fails.get(ip, (0, 0.0))
        if time.time() < until:
            return False
        q = parse_qs(urlparse(self.path).query)
        given = (self.headers.get("X-Token") or (q.get("t") or [""])[0]).strip()
        ok = bool(given) and hmac.compare_digest(given.encode(), Handler.token.encode())
        if not ok:
            count += 1
            Handler.fails[ip] = (count, time.time() + 60 if count >= 8 else 0.0)   # 8 wrong tries = locked out for a minute
        else:
            Handler.fails.pop(ip, None)
        return ok

    # -- routes ------------------------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path in _FILES:
            name, ctype = _FILES[path]
            try:
                with open(os.path.join(APP, name), "rb") as f:
                    return self._send(200, f.read(), ctype)
            except OSError:
                return self._send(404, b"missing app file")
        if path == "/manifest.json":
            m = {"name": "Aicha", "short_name": "Aicha", "start_url": "/", "display": "standalone",
                 "background_color": "#0a0f16", "theme_color": "#0a0f16",
                 "icons": [{"src": "/icon-180.png", "sizes": "180x180", "type": "image/png"},
                           {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}
            return self._send(200, json.dumps(m).encode(), "application/manifest+json")
        if path == "/api/ping":
            return self._send(200 if self._authed() else 401, b'{"ok":true}')
        if path == "/api/push/key":
            if not self._authed():
                return self._send(401, b'{"error":"access code"}')
            key = Handler.hub.push.public if getattr(Handler.hub, "push", None) else None
            return self._send(200 if key else 503, json.dumps({"key": key}).encode())
        if path == "/api/events":
            if not self._authed():
                return self._send(401, b'{"error":"access code"}')
            return self._stream()
        self._send(404, b"not found")

    def do_POST(self):
        path = urlparse(self.path).path
        if not self._authed():
            return self._send(401, b'{"error":"access code"}')
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 4096)
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return self._send(400, b'{"error":"bad request"}')
        if path == "/api/say":
            ok = Handler.hub.say(str(data.get("text", "")))
            return self._send(200 if ok else 400, json.dumps({"ok": ok}).encode())
        if path == "/api/push/subscribe":
            ok = bool(getattr(Handler.hub, "push", None)) and Handler.hub.push.subscribe(data.get("subscription"))
            return self._send(200 if ok else 400, json.dumps({"ok": ok}).encode())
        if path == "/api/push/test":
            n = Handler.hub.push.send("Aicha", "Notifications work. I'll nudge you here when it matters.", "aicha-test") \
                if getattr(Handler.hub, "push", None) else 0
            return self._send(200, json.dumps({"ok": bool(n), "sent": n}).encode())
        if path == "/api/stop":
            Handler.hub.events.put(("text", "stop"))
            return self._send(200, b'{"ok":true}')
        self._send(404, b"not found")

    def _stream(self):
        hub = Handler.hub
        q = queue.Queue(maxsize=400)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(f"event: hello\ndata: {json.dumps(hub.hello(), ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
            hub.clients.append(q)
            while True:
                try:
                    chunk = q.get(timeout=15)
                except queue.Empty:
                    chunk = ": keep-alive\n\n"
                self.wfile.write(chunk.encode())
                self.wfile.flush()
        except Exception:  # noqa: BLE001      phone went away
            pass
        finally:
            if q in hub.clients:
                hub.clients.remove(q)


def _tailscale_host():
    """This laptop's private Tailscale name, if Tailscale is installed (best effort)."""
    for exe in ("tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        try:
            r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5,
                               creationflags=NO_WINDOW)
            if r.returncode == 0:
                return json.loads(r.stdout)["Self"]["DNSName"].rstrip(".")
        except Exception:  # noqa: BLE001
            continue
    return ""


def start(aicha, cfg, events, sinks, out, save):
    """Start the private phone link. Returns the Hub (or None if it could not start)."""
    token = cfg.get("remote_token")
    if not token:
        token = secrets.token_urlsafe(24)
        save("remote_token", token)
    port = int(cfg.get("remote_port", 8765))
    bind = str(cfg.get("remote_bind", "127.0.0.1"))
    hub = Hub(aicha, events, out, cfg.get("user_name", "friend"))
    global HUB
    HUB = hub
    hub.push = Push(HERE, out) if cfg.get("remote_push", True) else None
    Handler.hub, Handler.token = hub, token
    try:
        server = ThreadingHTTPServer((bind, port), Handler)
    except OSError as e:
        out(f"   (phone link couldn't start on port {port}: {e})")
        return None
    server.daemon_threads = True
    sinks.append(hub.sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=hub.watch, daemon=True).start()

    def announce():
        host = _tailscale_host()
        link = (f"https://{host}/?t={token}" if host else
                f"http://<laptop-address>:{port}/?t={token}")
        try:
            with open(os.path.join(HERE, "PHONE_LINK.txt"), "w", encoding="utf-8") as f:
                f.write("Open this on your iPhone (Safari), then Share > Add to Home Screen.\n"
                        "Keep it private: anyone with this link can control Aicha.\n\n"
                        f"{link}\n\nAccess code only (if the app asks): {token}\n")
        except OSError:
            pass
        out(f"  Phone : private link saved in PHONE_LINK.txt" + ("" if host else " (finish the Tailscale step first)"))

    threading.Thread(target=announce, daemon=True).start()
    return hub
