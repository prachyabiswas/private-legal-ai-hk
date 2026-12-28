"""Citation verifier: the model's word is never the source of truth. Code checks every claim (R4, R5).

A claim survives only if
  1. its quote is word for word in the text of the source it names (our own label does not count; capital letters and
     the form of quotation marks may differ), and
  2. every amount, percentage, date, time limit and other number of the claim is inside that same quote, compared by
     value (values.py), and
  3. it does not call a paper binding that is neither signed nor confirmed by a lawyer, and
  4. every law, case, section, clause and draft that the claim names belongs to the quoted source (names.py).
Rule 4 stops "In Re Ghost [2019] HKCFA 999 the court held ..." from riding on a real but unrelated quote.
A claim from the other side's paper gets "The other side says:" in front.
"""

import difflib
import re

from .ingest import norm
from .names import foreign, without_names
from .values import missing, read

CJK_RE = re.compile(r"[\u4e00-\u9fff]")


MARKS = {m: f"[{marks}]" for marks in ("'’‘", '"“”') for m in marks}


def _same_words(quote):
    """The pattern of a quote. The official law prints ’ and “ ”, and a model writes ' and "."""
    return "".join(MARKS.get(x) or re.escape(x) for x in quote)


def body(src):
    return norm(src["parent"][len(src.get("label", "")) :])


# ---- who wrote the paper, and does it bind? Code decides this from the version list, never the model --------------------
THEY_SAY_RE = re.compile(r"^(?:the other side says?(?: that)?|對方(?:稱|說|聲稱))\s*[:,]?\s*", re.I)
BINDING_RE = re.compile(
    r"(?<!not )(?<!not legally )(?<!non-)(?<!never )(?<!no longer )(?<!n't )\bbinding\b|(?<![不沒無具])(?:具有|具|有)(?:法律)?約束力", re.I
)
STANDING = {"signed": "signed", "current draft": "latest draft, not signed", "old draft": "old draft, not current"}


def from_other_side(src):
    """An author that is not known counts as the other side."""
    return src["kind"] != "authority" and src.get("author") not in ("ours", "neither")


def binding(src):
    return (
        src["kind"] != "authority"
        and not src.get("superseded")
        and not from_other_side(src)
        and bool(src.get("status") == "signed" or src.get("confirmed"))
    )


def standing(src):
    if src["kind"] == "authority":
        return ""
    if src.get("superseded"):
        return STANDING["old draft"]
    return (
        "confirmed by a lawyer as in force" if src.get("confirmed") else STANDING.get(src.get("status"), "not known whether it is signed")
    )


def they_say(text):
    """The mark in front of what the other side writes, in the language of the answer."""
    text = THEY_SAY_RE.sub("", text)
    chinese = len(CJK_RE.findall(text)) > len(re.findall(r"[A-Za-z]{2,}", text))
    return f"對方稱：{text}" if chinese else f"The other side says: {text}"


FOREIGN, ABSENT = "does not belong to the quoted source: ", "not in the quote: "
WRONG_LANGUAGE = "not in the language of the question"
_SMALL_WORDS = set("of and the for to in by at on or an per from with within about up least most not than more less vs".split())


def wrong_language(text, lang):
    """True if the words of an answer are in the other language. `lang` is that of the question, "en" or "zh". A name or an
    amount alone is never the wrong language, and a Chinese sentence may hold a defined term in English."""
    text = norm(text)
    for v in read(text):
        text = text.replace(v.raw, " ")
    text = without_names(text).replace("有限公司", "")
    chinese = len(CJK_RE.findall(text))
    words = [w for w in re.findall(r"(?<![A-Za-z])[a-z]{2,}(?![A-Za-z])", text) if w not in _SMALL_WORDS]
    if lang == "zh":
        return len(words) >= 2 and chinese < len(words)
    return chinese > 2 * len(re.findall(r"[A-Za-z]{2,}", text)) and (
        chinese > 12 or bool(re.search("[的是了不須在於及將由應可有為向，。；]", text))
    )


def to_repair(kept, dropped, lang):
    """What the model is asked to correct: every claim that was removed, and every one in the wrong language. `kept` marks the latter,
    because it is right and is shown if the repair does not help."""
    return dropped + [
        {"claim": {k: c[k] for k in ("text", "source", "quote", "part", "row") if k in c}, "why": WRONG_LANGUAGE, "kept": c}
        for c in kept
        if wrong_language(THEY_SAY_RE.sub("", c["text"]), lang)
    ]


def _alike(a, b):
    def same(x):
        return difflib.SequenceMatcher(None, str(a.get(x, ""))[:400].lower(), str(b.get(x, ""))[:400].lower()).ratio()

    return same("text") + same("quote") + (a.get("source") == b.get("source")) / 2


def merge(kept, failed, new, lang):
    """The answer after the repair, and the claims that stay removed. `new` passed the same check. Each corrects one claim that
    failed. One that repeats a claim that passed, or that is left over, is not taken."""
    out, open_ = list(kept), list(failed)
    for n in new:
        if any(n["chunk"] == k["chunk"] and difflib.SequenceMatcher(None, n["text"], k["text"]).ratio() > 0.9 for k in out) or not open_:
            continue
        best = max(open_, key=lambda f: _alike(f["claim"] if isinstance(f["claim"], dict) else {}, n))
        if "row" in n:  # a line of a list of issues stays with its issue
            n = {**n, "row": best["claim"]["row"]}
        if "kept" not in best:
            out.append(n)
        elif wrong_language(THEY_SAY_RE.sub("", n["text"]), lang):
            continue
        else:
            out[next(i for i, k in enumerate(out) if k is best["kept"])] = n
        open_ = [f for f in open_ if f is not best]
    return out, [f for f in open_ if "kept" not in f]


def verify(output, sources, laws=()):
    """`laws` are the chapters and neutral citations that we hold."""
    by_id = {f"S{i}": s for i, s in enumerate(sources, 1)}
    kept, dropped = [], []
    claims = output.get("claims") if isinstance(output, dict) else None
    for c in claims if isinstance(claims, list) else []:
        if not isinstance(c, dict):
            dropped.append({"claim": c, "why": "malformed"})
            continue
        src, q, text = by_id.get(str(c.get("source"))), norm(str(c.get("quote", ""))), str(c.get("text", ""))
        if not src:
            why = "names a source that was not retrieved"
        elif len(q) < (4 if CJK_RE.search(q) else 8) or not (found := re.search(_same_words(q), body(src), re.I)):
            why = "quote is not in the source"
        else:
            q = found.group(0)  # the words of the source, also where the model wrote another capital letter or another quotation mark
            bad = foreign(norm(text), q, src, laws)
            absent = missing(without_names(norm(text)), without_names(q))
            why = "; ".join(f"{start}{', '.join(x)}" for start, x in ((FOREIGN, bad), (ABSENT, absent)) if x) or None
            if src["kind"] != "authority" and not binding(src) and BINDING_RE.search(norm(text)) and not BINDING_RE.search(q):
                why = "calls a paper binding that is neither signed nor confirmed"
        if why:
            dropped.append({"claim": c, "why": why})
        else:
            kept.append(
                {
                    "text": they_say(text) if from_other_side(src) else text,
                    "source": c["source"],
                    "chunk": src["id"],
                    "doc": src["doc"],
                    "quote": q,
                    "where": src.get("label", "").strip(" []"),
                    "version": src.get("eff_from"),
                    "superseded": src.get("superseded", False),
                    "standing": standing(src),
                    "binding": binding(src),
                    "scan": src.get("scan"),
                    "author": src.get("author"),
                    "paper_version": src.get("paper_version"),
                }
            )
    return kept, dropped
