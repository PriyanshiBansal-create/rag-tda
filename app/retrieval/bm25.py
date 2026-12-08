"""Dependency-free Okapi BM25 with a tokenizer tuned for technical course text.

Lexical search matters a lot for course material: exact terms like "TCP",
"Dijkstra", "B+ tree" or "eigenvalue" are often what a student types, and dense
embeddings alone frequently miss such rare tokens.
"""
from __future__ import annotations

import math
import re
from collections import Counter

STOPWORDS = frozenset(
    """a an the and or but if then else of to in on at by for with from as is are was were be been being
    this that these those it its into over under about above below between through during before after
    what which who whom whose why how when where can could should would may might must will shall do does
    did done has have had having not no nor so too very s t just than such only own same also there here
    i me my we our you your he him his she her they them their explain describe define discuss write short
    note notes give list state briefly detail details using use used""".split()
)

# Unicode-aware words; keeps "c++" / "c#" style tokens.
_TOKEN = re.compile(r"[^\W_]+(?:[+#][+#]?)?")


def _stem(tok: str) -> str:
    """Light, predictable stemmer (no NLTK). Maps word families to one stem:
    process/processes/processing, page/pages/paging/paged, cache/caches/caching, queue/queues."""
    if len(tok) <= 3 or not tok.isalpha():
        return tok
    if tok.endswith("sses"):
        tok = tok[:-2]
    elif tok.endswith("ies") and len(tok) > 4:
        tok = tok[:-3] + "y"
    elif tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        tok = tok[:-1]
    for suf in ("ing", "ed"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            tok = tok[: -len(suf)]
            break
    if tok.endswith("e") and len(tok) > 3:
        tok = tok[:-1]
    return tok


def tokenize(text: str) -> list[str]:
    toks = _TOKEN.findall(text.lower())
    return [_stem(t) for t in toks if t not in STOPWORDS and (len(t) > 1 or t.isdigit())]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.tf: list[Counter[str]] = [Counter(tokenize(d)) for d in docs]
        self.lengths = [sum(c.values()) for c in self.tf]
        self.avgdl = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        df: Counter[str] = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        q = tokenize(query)
        out = []
        for tf, dl in zip(self.tf, self.lengths):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if not f:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1))
                s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / denom
            out.append(s)
        return out
