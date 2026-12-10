"""
Skill: zip files.
  "unzip peoplebook" / "extract the zip in downloads called peoplebook" -> unpacks it next to the zip, opens the folder
  "what's in the peoplebook zip"                                      -> lists what's inside
  "zip the folder Aicha" / "compress my project folder"                -> makes a .zip next to it
  "delete the people book zip" -> asks, then moves it to the Recycle Bin (never a hard delete)
Uses Python's own zip support (no 7-Zip needed). Nothing leaves the laptop.
"""
import os
import re
import shutil
import subprocess
import zipfile

import aicha as core

ZIP_EXT = {".zip"}


def find_thing(name, want=None, ext=None):
    """A file or folder by (part of) its name, anywhere the finder looks. -> path or None"""
    name = re.sub(r"\b(?:in|on|from) (?:my |the )?(?:downloads?|desktop|documents|pictures)(?: folder)?\b", "", name).strip(" .\"'")
    if os.path.exists(os.path.expanduser(name)):
        return os.path.expanduser(name)
    f = core.get_finder()
    for q in (name, name.replace(" ", "")):
        hits = f.search(q, want, ext)
        if hits:
            return hits[0][2]
    f.rescan_soon()
    return None


def _open_folder(path):
    if core.IS_WIN:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError:
            subprocess.Popen(["explorer", path])


def unzip(name, open_after=True):
    path = find_thing(name, "file", ZIP_EXT)
    if not path:
        return f"I couldn't find a zip called {name}."
    dest = os.path.splitext(path)[0]
    if os.path.isdir(dest) and os.listdir(dest) and os.path.getmtime(dest) >= os.path.getmtime(path):
        if open_after:
            _open_folder(dest)
        return f"{os.path.basename(path)} is already unzipped in {os.path.basename(dest)}. I opened it."
    if os.path.exists(dest) and os.listdir(dest):
        n = 2
        while os.path.exists(f"{dest} ({n})"):
            n += 1
        dest = f"{dest} ({n})"
    try:
        with zipfile.ZipFile(path) as z:
            root = os.path.realpath(dest)
            for member in z.infolist():               # refuse paths that would escape the folder
                target = os.path.realpath(os.path.join(dest, member.filename))
                if not (target == root or target.startswith(root + os.sep)):
                    return f"{os.path.basename(path)} has unsafe paths inside, so I didn't unpack it."
            z.extractall(dest)
            count = len([m for m in z.infolist() if not m.is_dir()])
    except zipfile.BadZipFile:
        return f"{os.path.basename(path)} looks damaged or isn't a real zip."
    except RuntimeError:
        return f"{os.path.basename(path)} is password protected. Open it in Windows and type the password."
    except OSError as e:
        return f"I couldn't unpack it: {str(e)[:80]}"
    if open_after:
        _open_folder(dest)
    return f"Unzipped {os.path.basename(path)}: {count} files, in {os.path.basename(dest)} next to it. I opened the folder."


def peek(name):
    path = find_thing(name, "file", ZIP_EXT)
    if not path:
        return f"I couldn't find a zip called {name}."
    try:
        with zipfile.ZipFile(path) as z:
            files = [m for m in z.infolist() if not m.is_dir()]
    except zipfile.BadZipFile:
        return f"{os.path.basename(path)} looks damaged."
    size = sum(m.file_size for m in files)
    tops = sorted({m.filename.split("/")[0] for m in files})
    return (f"{os.path.basename(path)} holds {len(files)} files, {size / 1e6:.1f} MB unpacked. Top level: "
            + ", ".join(tops[:8]) + ("..." if len(tops) > 8 else "") + ".")


def make_zip(name):
    path = find_thing(name)
    if not path:
        return None, f"I couldn't find {name}."
    if os.path.isfile(path) and os.path.splitext(path)[1].lower() == ".zip":
        return path, f"{os.path.basename(path)} is already a zip."
    base = os.path.splitext(path)[0] if os.path.isfile(path) else path.rstrip("\\/")
    try:
        if os.path.isdir(path):
            out = shutil.make_archive(base, "zip", root_dir=os.path.dirname(base), base_dir=os.path.basename(base))
        else:
            out = base + ".zip"
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(path, os.path.basename(path))
    except OSError as e:
        return None, f"I couldn't zip it: {str(e)[:80]}"
    return out, f"Zipped it: {os.path.basename(out)}, {os.path.getsize(out) / 1e6:.1f} MB, next to the original."


def recycle(path):
    """Move a file or folder to the Recycle Bin (it can be restored from there), never a hard delete."""
    if not core.IS_WIN:
        return "I can only do that on Windows."
    kind = "Directory" if os.path.isdir(path) else "File"
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; "
          f"[Microsoft.VisualBasic.FileIO.FileSystem]::Delete{kind}('{path.replace(chr(39), chr(39) * 2)}', "
          "'OnlyErrorDialogs', 'SendToRecycleBin')")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                       creationflags=getattr(core, "NO_WINDOW", 0))
    if os.path.exists(path):
        return f"I couldn't move {os.path.basename(path)} to the Recycle Bin. {(r.stderr or '').strip()[:80]}"
    return f"Moved {os.path.basename(path)} to the Recycle Bin. You can restore it from there."


def setup(aicha):
    def rules(text, t):
        t = re.sub(r"^(?:can you |could you |please |pls )+", "", t)
        if len(t.split()) > 12 or "\n" in text or re.search(r"\b(?:send|e-?mail|mail)\b", t):
            return None
        m = re.match(r"(?:unzip|extract|decompress|unpack|d[eé]compresse|open)(?: me)? (?:the |my |this |that )?"
                     r"(?:(?:zip|archive|rar)(?: file)?(?: called| named)? )?(.+?)(?: zip| archive)?(?: file)?(?: for me)?$", t)
        if m and (t.startswith(("unzip", "extract", "decompress", "unpack", "d")) or re.search(r"\b(zip|archive)\b", t)):
            name = m.group(1).strip()
            if re.search(r"\.rar\b|\brar\b", t):
                return "I can open zip files myself. For .rar, install 7-Zip and open it from there."
            return unzip(name)
        m = re.match(r"(?:delete|remove|trash|bin|throw away|get rid of) (?:the |my |this |that )?(?:file |folder |zip )?(?:called |named )?(.+?)"
                     r"(?: file| folder| zip)?(?: from (?:my |the )?(?:desktop|downloads|documents))?$", t)
        if m and re.search(r"\b(file|folder|zip|pdf|document|desktop|downloads|documents)\b|\.\w{2,4}\b", t) \
                and not re.search(r"\b(reminder|task|habit|note|memory|email|timer|alarm|event)\b", t):
            name = m.group(1)
            path = find_thing(name if not re.search(r"\bzip\b", t) else name, None,
                              ZIP_EXT if re.search(r"\bzip\b", t) else None)
            if not path:
                return f"I couldn't find {name}."
            home = os.path.expanduser("~")
            if os.path.normpath(path) in (os.path.normpath(home),) or len(os.path.normpath(path)) <= 3 \
                    or os.path.normpath(path) == os.path.normpath(core.BASE):
                return "I won't delete that one."
            return core.Pending(f"Move {os.path.basename(path)} to the Recycle Bin?", run=lambda p=path: recycle(p))
        m = re.match(r"what(?:'s| is) in(?:side)? (?:the |my |this |that )?(?:zip(?: file)?(?: called| named)? )?(.+?)(?: zip)?(?: file)?$", t)
        if m and re.search(r"\bzip\b", t):
            return peek(m.group(1))
        m = re.match(r"(?:zip|compress|archive|compresse)(?: up)? (?:the |my |this |that )?(?:folder |file )?(?:called |named )?(.+?)"
                     r"(?: folder| file)?$", t)
        if m:
            return make_zip(m.group(1))[1]
        return None

    aicha.rule(rules, early=True)          # before 'open X' grabs 'open the peoplebook zip'
    aicha.tool("unzip", "Unzip / extract / open a .zip file on his laptop (by name) and open the folder.",
               unzip, {"name": ("string", "the zip's name, e.g. peoplebook")})
    aicha.help_lines.append("Say unzip peoplebook, what's in the zip X, or zip the folder X.")
