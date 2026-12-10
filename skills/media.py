"""
Skill: messages and music.
"Play <song>" starts the first matching video on YouTube (or opens the search in Spotify).
"Send a WhatsApp to mom saying ..." opens WhatsApp with the message ready and, after you say yes,
sends it. Phone numbers are kept in config.json ("mom's number is +33 ...").
"""
import re
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

import aicha as core

_state = {}


def first_video(query):
    """The id of the first YouTube result for a search, or None."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/126.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.8", "Cookie": "CONSENT=YES+1; SOCS=CAI"})
    with urllib.request.urlopen(req, timeout=8) as r:  # noqa: S310
        page = r.read(600_000).decode("utf-8", errors="replace")
    m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', page) or re.search(r'"videoId":"([\w-]{11})"', page)
    return m.group(1) if m else None


def play(query, where=""):
    query = re.sub(r"^(?:the song|the video|some|me|a song called|la chanson|une chanson)\s+", "", query.strip(" .!?\"'"))
    if not query:
        return "Play what?"
    if "spotify" in where:
        if core.safe_start("spotify:search:" + urllib.parse.quote(query)):
            return f"Here's {query} in Spotify. Spotify only lets me open the search, so pick the song there."
        webbrowser.open("https://open.spotify.com/search/" + urllib.parse.quote(query))
        return f"I opened {query} on Spotify's website."
    try:
        vid = first_video(query)
    except Exception:  # noqa: BLE001
        vid = None
    if vid:
        base = "https://music.youtube.com/watch?v=" if "music" in where else "https://www.youtube.com/watch?v="
        webbrowser.open(base + vid)
        return f"Playing {query}."
    webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query))
    return f"I couldn't pick a video myself, so here are the results for {query}."


def _phone(aicha, name):
    name = name.strip().lower()
    phones = {str(k).lower(): str(v) for k, v in (aicha.cfg.get("phones") or {}).items()}
    if name in phones:
        return name, phones[name]
    for k, v in phones.items():
        if name in k or k in name:
            return k, v
    return name, None


def _press_enter_when_ready(who):
    """WhatsApp opens the chat with the message typed. Once its window is in front, press Enter."""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        deadline = time.time() + 20
        while time.time() < deadline:
            time.sleep(0.7)
            buf = ctypes.create_unicode_buffer(200)
            u.GetWindowTextW(u.GetForegroundWindow(), buf, 200)
            if "whatsapp" in buf.value.lower():
                time.sleep(2.5)                          # let the chat and the text load
                u.keybd_event(0x0D, 0, 0, 0)
                u.keybd_event(0x0D, 0, 2, 0)
                return
        core.events.put(("alert", f"WhatsApp didn't come to the front, so the message to {who} is typed but "
                                  "not sent. Press Enter in WhatsApp to send it."))
    except Exception:  # noqa: BLE001
        pass


def whatsapp(aicha, to, message):
    """Returns a Pending (asks first), or a sentence explaining what is missing."""
    who, number = _phone(aicha, to)
    message = message.strip().strip("\"'")
    if not message:
        return f"What should I tell {who}?"
    if not number:
        return (f"I don't have a WhatsApp number for {who}. Tell me once, like: {who}'s number is "
                "plus 216 then the digits.")
    digits = re.sub(r"\D", "", number)
    message = message[:1].upper() + message[1:]

    def send():
        if not core.IS_WIN:
            return "WhatsApp sending only works on Windows."
        try:
            core.startfile(f"whatsapp://send?phone={digits}&text={urllib.parse.quote(message)}")
        except Exception:  # noqa: BLE001      no desktop app: the website can only prepare the message
            webbrowser.open(f"https://wa.me/{digits}?text={urllib.parse.quote(message)}")
            return f"WhatsApp isn't installed as an app, so I opened the chat with {who} in your browser. Press send there."
        threading.Thread(target=_press_enter_when_ready, args=(who,), daemon=True).start()
        return f"Sending it to {who}."

    return core.Pending(f"To {who} on WhatsApp: {message}. Send it?", run=send)


def setup(aicha):
    _state["aicha"] = aicha

    def early(text, t):
        # --- music (before the built-in rules, which only know "play ... on youtube")
        if not re.fullmatch(r"(play|pause|resume)( (the |some )?(music|song|video|track|it))?|play (the )?(next|previous|last) .*", t):
            m = re.match(r"(?:play|put on|mets|mets[- ]moi|joue|lance la chanson|7ot|7otli|khaddem|حط|حطلي|شغل)\s+(.+?)"
                         r"(?:\s+(?:on|in|sur|fi|fil|في)\s+(youtube music|youtube|spotify|يوتيوب))?$", text.strip(" .!?"), re.I)
            if m and not re.search(r"\b(game|jeu)\b", t):
                found = None if m.group(2) else aicha.laptop.resolve(m.group(1))
                if found and found[0] == "app" and found[3] >= core.STRONG:
                    return aicha.laptop.launch(*found[:3])        # "play roblox" means the game
                return play(m.group(1), (m.group(2) or "").lower())
        # --- phone book
        m = re.match(r"(?:save |remember |note )?(?:that )?(.+?)(?:'s| s)? (?:whatsapp |phone |mobile )?(?:number|num[eé]ro) (?:is|est|:)\s*(\+?[\d ().-]{8,20})$", t)
        if m:
            who = re.sub(r"^(my|mon|ma)\s+", "", m.group(1).strip())
            phones = dict(aicha.cfg.get("phones") or {})
            phones[who] = "+" + re.sub(r"\D", "", m.group(2))
            core.set_config(aicha.cfg, "phones", phones)
            return f"Saved {who}'s number."
        # --- whatsapp
        raw = text.strip()
        m = (re.match(r"(?:send|write|envoie|ab3ath|ابعث)\s+(?:an?\s+|un\s+)?(?:whatsapp|whats app|wp)(?:\s+message)?\s+(?:to|[aà]|l|ل)\s+"
                      r"(?:my |mon |ma )?(.+?)\s*(?:saying|that says|telling (?:him|her|them)|to say|disant|pour dire|[:,])\s*(.+)$", raw, re.I)
             or re.match(r"(?:tell|dis [aà]|9oul l)\s+(?:my |mon |ma )?(.+?)\s+(?:on|sur|fi)\s+(?:whatsapp|whats app)\s+(?:that\s+|to\s+|que\s+)?(.+)$", raw, re.I)
             or re.match(r"(?:whatsapp|text|message)\s+(?:my |mon |ma )?(.+?)\s*(?:saying|that|[:,])\s*(.+)$", raw, re.I))
        if m:
            who = m.group(1).strip().lower()
            explicit = "whatsapp" in t or "whats app" in t
            if explicit or _phone(aicha, who)[1]:
                return whatsapp(aicha, who, m.group(2))
        return None

    aicha.rule(early, early=True)
    aicha.tool("play_music", "Play a song, artist or video on YouTube.", lambda query: play(query),
               {"query": ("string", "song, artist or video to play")})
    aicha.tool("send_whatsapp", "Send a WhatsApp message to a saved contact. The user confirms first.", None,
               {"to": ("string", "contact name"), "message": ("string", "the message text")},
               confirm=lambda to, message: whatsapp(aicha, to, message))
    aicha.help_lines.append("I can play any song on YouTube and send WhatsApp messages for you.")
