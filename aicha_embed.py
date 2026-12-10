"""
aicha_embed.py - meaning-based search for Aicha, fully local.

Uses a small Ollama embedding model (default embeddinggemma, multilingual, ~600 MB) to turn short texts
into vectors, so "ma copine" finds the note about his girlfriend. Vectors are cached on disk by text hash.
If the model is missing it is pulled once in the background; until then everything falls back to words.
"""
import hashlib
import json
import math
import os
import threading


class Embedder:
    def __init__(self, base, client, model="embeddinggemma", log=print):
        self.client, self.model, self.log = client, model, log
        self.path = os.path.join(base, "aicha_vectors.json")
        self.lock = threading.RLock()
        self.cache = {}
        self.ready = False
        self._dirty = 0
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("model") == model:
                self.cache = data.get("v", {})
        except (OSError, ValueError, AttributeError):
            pass
        if client is not None:
            threading.Thread(target=self._boot, daemon=True).start()

    def _boot(self):
        try:
            try:
                self.client.embed(model=self.model, input=["hello"])
            except Exception as e:  # noqa: BLE001
                if "not found" not in str(e).lower() and "pull" not in str(e).lower():
                    raise
                self.log(f"   (downloading my search model {self.model}, about 600 MB, once)")
                self.client.pull(self.model)
                self.client.embed(model=self.model, input=["hello"])
            self.ready = True
            self.log(f"   (meaning search ready: {self.model})")
        except Exception as e:  # noqa: BLE001
            self.log(f"   (meaning search off, using word search: {str(e)[:90]})")

    @staticmethod
    def _key(text):
        return hashlib.sha1(text.strip().lower().encode("utf-8")).hexdigest()[:16]

    def vectors(self, texts):
        """-> list of vectors (or None each when not available)."""
        texts = [str(t)[:800] for t in texts]
        if not self.ready:
            return [None] * len(texts)
        out, todo = [None] * len(texts), []
        with self.lock:
            for i, t in enumerate(texts):
                v = self.cache.get(self._key(t))
                if v is None:
                    todo.append(i)
                else:
                    out[i] = v
        for start in range(0, len(todo), 32):
            batch = todo[start:start + 32]
            try:
                r = self.client.embed(model=self.model, input=[texts[i] for i in batch], keep_alive="2h")
                embs = r["embeddings"] if isinstance(r, dict) else r.embeddings
            except Exception as e:  # noqa: BLE001
                self.log(f"   (search model snag: {str(e)[:80]})")
                return out
            with self.lock:
                for i, v in zip(batch, embs):
                    v = [round(float(x), 4) for x in v]
                    out[i] = v
                    self.cache[self._key(texts[i])] = v
                    self._dirty += 1
        if self._dirty >= 10:
            self.flush()
        return out

    def flush(self):
        with self.lock:
            if not self._dirty:
                return
            try:
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"model": self.model, "v": self.cache}, f)
                os.replace(tmp, self.path)
                self._dirty = 0
            except OSError:
                pass

    def forget_unused(self, keep_texts):
        keep = {self._key(t) for t in keep_texts}
        with self.lock:
            for k in [k for k in self.cache if k not in keep]:
                del self.cache[k]
            self._dirty += 1
        self.flush()

    @staticmethod
    def cosine(a, b):
        if not a or not b:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    def rank(self, query, texts, top=8):
        """-> [(score 0..1, index)] by meaning, best first ([] when unavailable)."""
        if not self.ready or not texts:
            return []
        vecs = self.vectors([query] + list(texts))
        q = vecs[0]
        if q is None:
            return []
        scored = [(self.cosine(q, v), i) for i, v in enumerate(vecs[1:]) if v is not None]
        scored.sort(reverse=True)
        return scored[:top]
