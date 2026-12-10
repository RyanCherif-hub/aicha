"""Aicha's file finder: a background index of file and folder NAMES (never contents) under his usual places,
so "open the file named notes" works wherever it lives, even if he says it a little differently.
Everything stays on this laptop."""
import difflib
import os
import re
import threading
import time
import unicodedata

SKIP_DIRS = {"appdata", "node_modules", "__pycache__", "site-packages", "venv", ".venv", "$recycle.bin",
             "windows", "program files", "program files (x86)", "programdata", ".git", ".cache", ".ollama"}
KIND_EXT = {   # "open the PDF called ..." / "word file" -> which extensions count
    "pdf": {".pdf"}, "word": {".doc", ".docx"}, "excel": {".xls", ".xlsx", ".csv"},
    "powerpoint": {".ppt", ".pptx"}, "slides": {".ppt", ".pptx"}, "presentation": {".ppt", ".pptx"},
    "picture": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic"},
    "photo": {".png", ".jpg", ".jpeg", ".heic"}, "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm"}, "music": {".mp3", ".wav", ".flac", ".m4a"},
    "text": {".txt", ".md"}, "note": {".txt", ".md"},
    "document": {".doc", ".docx", ".pdf", ".txt", ".odt", ".rtf"},
}
_STOP = re.compile(r"\b(the|my|a|an|file|files|document|doc|docs|folder|directory|named|called|name|titled|"
                   r"please|pdf|word|excel|powerpoint|picture|photo|image|video|on|in|from|desktop)\b")


def norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def tidy_query(q):
    """'the file named notes' -> 'notes' (keeps the words that matter)."""
    words = _STOP.sub(" ", str(q).lower())
    return re.sub(r"\s+", " ", words).strip(" .,!?\"'")


class Finder:
    def __init__(self, home, extra_roots=(), refresh=600):
        self.home, self.refresh = home, refresh
        self.items = []                 # (stem, name, path, is_dir, mtime, depth)
        self.built = 0.0
        self.ready = threading.Event()
        self._lock = threading.Lock()
        roots = [os.path.join(home, d) for d in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")]
        try:
            roots += [os.path.join(home, d) for d in os.listdir(home) if d.lower().startswith("onedrive")]
        except OSError:
            pass
        roots += list(extra_roots)
        self.roots = [r for r in roots if os.path.isdir(r)]

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                self.build()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(self.refresh)

    def build(self, depth=7, cap=250000):
        items, seen = [], set()
        for root in self.roots:
            base = root.count(os.sep)
            for folder, dirs, files in os.walk(root):
                d = folder.count(os.sep) - base
                dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS and not x.startswith(".")] if d < depth else []
                for name, is_dir in [(x, True) for x in dirs] + [(x, False) for x in files]:
                    if name.startswith(("~$", ".")):
                        continue
                    p = os.path.join(folder, name)
                    if p in seen:
                        continue
                    seen.add(p)
                    stem = norm(name if is_dir else os.path.splitext(name)[0])
                    if not stem:
                        continue
                    try:
                        mt = os.path.getmtime(p)
                    except OSError:
                        mt = 0
                    items.append((stem, name, p, is_dir, mt, d))
                if len(items) > cap:
                    break
        with self._lock:
            self.items, self.built = items, time.time()
        self.ready.set()

    def search(self, query, want=None, ext=None, limit=6):
        """-> [(score, name, path, is_dir)] best first. want: 'file' | 'folder' | None. ext: set of extensions."""
        if not self.ready.is_set():
            self.ready.wait(20)
        q = norm(tidy_query(query) or query)
        if not q:
            return []
        with self._lock:
            items = self.items
        scored = []
        for stem, name, path, is_dir, mt, depth in items:
            if want == "file" and is_dir or want == "folder" and not is_dir:
                continue
            if ext and (is_dir or os.path.splitext(name)[1].lower() not in ext):
                continue
            if stem == q:
                s = 1.0
            elif stem.startswith(q):
                s = 0.9 - min(0.1, (len(stem) - len(q)) * 0.01)
            elif q in stem:
                s = 0.8 - min(0.1, (len(stem) - len(q)) * 0.005)
            elif len(stem) >= 4 and stem in q:
                s = 0.72
            else:
                continue
            scored.append((s, mt, -depth, name, path, is_dir))
        if not scored and len(q) >= 4:                         # typos / mis-heard words
            for stem, name, path, is_dir, mt, depth in items:
                if want == "file" and is_dir or want == "folder" and not is_dir:
                    continue
                if ext and (is_dir or os.path.splitext(name)[1].lower() not in ext):
                    continue
                if abs(len(stem) - len(q)) > max(3, len(q) // 2):
                    continue
                m = difflib.SequenceMatcher(None, q, stem)
                if m.real_quick_ratio() >= 0.7 and m.quick_ratio() >= 0.7:
                    r = m.ratio()
                    if r >= 0.78:
                        scored.append((r * 0.7, mt, -depth, name, path, is_dir))
        scored.sort(key=lambda x: (round(x[0], 2), x[1], x[2]), reverse=True)
        return [(s, n, p, d) for s, _, _, n, p, d in scored[:limit]]

    def rescan_soon(self):
        threading.Thread(target=self.build, daemon=True).start()
