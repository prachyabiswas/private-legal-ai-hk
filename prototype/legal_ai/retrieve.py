"""Hybrid retrieval: dense cosine + BM25 (English words, Chinese bigrams), fused with RRF, both kept in memory.
Hong Kong ordinance names and chapter numbers in a question narrow the law search to those chapters.
"""

import hashlib
import math
import re
import threading
import unicodedata
from collections import Counter, defaultdict

import numpy as np

from .ingest import CITE_RE, cite_key

# "Cap. 71", "Cap 71", "第71章", but not "a cap 15% of the price"
CAP_EXPLICIT_RE = re.compile(r"\b(?:Cap\.?|CAP\.?|cap\.)\s*(\d+[A-Za-z]{0,2})\b(?!\s*(?:%|per\s?cent))|第\s*(\d+[A-Z]{0,2})\s*章")
ORDINANCE_NAME_TO_CAP = {
    "control of exemption clauses": "71",
    "管制免責條款條例": "71",
    "sale of goods ordinance": "26",
    "售賣貨品條例": "26",
    "貨品售賣條例": "26",
    "winding up and miscellaneous provisions": "32",
    "清盤及雜項條文": "32",
    "employment ordinance": "57",
    "僱傭條例": "57",
    "arbitration ordinance": "609",
    "仲裁條例": "609",
    "rights of third parties": "623",
    "第三者權利": "623",
    "companies ordinance": "622",
    "公司條例": "622",
    "trade marks ordinance": "559",
    "商標條例": "559",
    "personal data (privacy)": "486",
    "個人資料(私隱)條例": "486",
}


def detect_chapters(question):
    q = unicodedata.normalize("NFKC", question)
    caps = {(m.group(1) or m.group(2)).upper() for m in CAP_EXPLICIT_RE.finditer(q)}
    return caps | {cap for name, cap in ORDINANCE_NAME_TO_CAP.items() if name in q.lower()}


def detect_authorities(question):
    """Chapters and neutral citations named in the question, as keys of the law index."""
    q = unicodedata.normalize("NFKC", question)
    return detect_chapters(question) | {cite_key(m) for m in CITE_RE.finditer(q)}


FILLER = set(
    "a an the of to for on in is be by or and can must when who what how that it its his her with against from does do not as at".split()
)


def stem(w):
    """One form for a word and its endings, such as notice and notices, party and parties, unfair and unfairly."""
    if len(w) < 4 or not w.isalpha():
        return w
    w = w[:6] if len(w) > 6 else re.sub(r"(?<!s)s$|(?<=[^e]e)d$", "", w)
    return re.sub("y$", "i", w).removesuffix("e") if len(w) > 3 else w


def tok(s):
    s = unicodedata.normalize("NFKC", s).lower()
    out = [stem(w) for w in re.findall(r"[a-z0-9]+", s) if w not in FILLER]
    for run in re.findall(r"[\u4e00-\u9fff]+", s):
        out += [run[i : i + 2] for i in range(len(run) - 1)] if len(run) > 1 else [run]
    return out


class BM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.N = len(docs)
        post, lens = defaultdict(lambda: ([], [])), np.zeros(self.N)
        for i, d in enumerate(docs):
            tf = Counter(tok(d))
            lens[i] = sum(tf.values())
            for t, n in tf.items():
                post[t][0].append(i)
                post[t][1].append(n)
        self.post = {t: (np.array(i), np.array(n, dtype=float)) for t, (i, n) in post.items()}
        self.k1, self.len_norm = k1, k1 * (1 - b + b * lens / max(lens.mean() if self.N else 1, 1e-9))

    def score(self, q):
        out = np.zeros(self.N)
        for t in tok(q):
            if t in self.post:
                i, tf = self.post[t]
                idf = math.log(1 + (self.N - len(i) + 0.5) / (len(i) + 0.5))
                out[i] += idf * tf * (self.k1 + 1) / (tf + self.len_norm[i])
        return out


class HashEmbedder:
    """Offline stand-in for tests. Never use it for reported numbers."""

    name = "hash (test stand-in)"

    def __init__(self, dim=256):
        self.dim = dim

    def encode(self, texts):
        vs = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for g in tok(t):
                vs[i, int(hashlib.md5(g.encode()).hexdigest(), 16) % self.dim] += 1
            n = np.linalg.norm(vs[i])
            vs[i] /= n if n else 1
        return vs


def batch_for(model):
    """On a processor, one text at a time is twice as fast: a batch fills short texts up to the longest one."""
    return 1 if str(model.device) == "cpu" else 32


class BGEEmbedder:
    """Real multilingual embedder. The lock is needed: Hugging Face fast tokenizers fail when threads share them."""

    # Law below this similarity is not about the question. In the benchmark, every law that a question needs has 0.65 or more, and
    # the winding-up rules that answered a question about a hearing officer have 0.56. Law questions of our own go down to 0.61.
    law_limits = {"BAAI/bge-m3": 0.6}

    def __init__(self, model_name="BAAI/bge-m3"):
        from sentence_transformers import SentenceTransformer

        self.law_limit = self.law_limits.get(model_name)  # another model has other numbers: measure it first
        self.name, self.model, self._lock = model_name, SentenceTransformer(model_name), threading.Lock()

    def encode(self, texts):
        with self._lock:
            return self.model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False, batch_size=batch_for(self.model))


class CrossEncoderReranker:
    def __init__(self, model_name="BAAI/bge-reranker-v2-m3"):
        from sentence_transformers import CrossEncoder

        self.model_name, self.model, self._lock = model_name, CrossEncoder(model_name), threading.Lock()

    def rerank(self, query, hits, top_k):
        if len(hits) <= 1:
            return hits[:top_k]
        with self._lock:
            scores = self.model.predict([(query, h["parent"]) for h in hits], show_progress_bar=False, batch_size=batch_for(self.model))
        order = sorted(range(len(hits)), key=lambda i: -float(scores[i]))
        return [hits[i] for i in order[:top_k]]


class CachedIndex:
    def __init__(self, chunks, vecs):
        self.chunks = chunks
        self.vecs = np.asarray(vecs, dtype=np.float32)
        self.bm25 = BM25([c["text"] for c in chunks])


def rrf(rank_lists, k=60):
    score = Counter()
    for ranks in rank_lists:
        for r, idx in enumerate(ranks):
            score[int(idx)] += 1 / (k + r + 1)
    return [i for i, _ in score.most_common()]


def fill(hits, least, room, most):
    """The first `least` passages, and more while their text fits in `room` characters. One clause can be very short."""
    out = hits[:least]
    used = sum(len(h["parent"]) for h in out)
    for h in hits[least:most]:
        used += len(h["parent"])
        if used > room:
            break
        out.append(h)
    return out


def search_cached(question, index, embedder, top=5, limit=None):
    """Best `top` DIFFERENT passages. Two hits in one passage would send the same text to the model twice.
    `limit`: only text that is at least this similar to the question."""
    if not index.chunks or top < 1:
        return []
    similar = index.vecs @ np.asarray(embedder.encode([question])[0])
    dense = np.argsort(-similar, kind="stable")
    sparse = np.argsort(-index.bm25.score(question), kind="stable")
    out, seen = [], set()
    for i in rrf([dense, sparse]):
        c = index.chunks[i]
        if c["pid"] not in seen and (limit is None or similar[i] >= limit):
            seen.add(c["pid"])
            out.append(c)
            if len(out) == top:
                break
    return out
