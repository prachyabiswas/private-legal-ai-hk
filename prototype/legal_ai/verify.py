"""Citation verifier: the model's word is never the source of truth. Code checks every claim (R4, R5).

A claim survives only if
  1. its quote is word for word in the text of the source it names (our own label does not count), and
  2. every amount, percentage, date, time limit and other number of the claim is inside that same quote, compared by
     value (values.py), and
  3. it does not call a paper binding that is neither signed nor confirmed by a lawyer, and
  4. every case, chapter, section and clause written in the claim is in the retrieved sources.
Rule 4 stops "In Re Ghost [2019] HKCFA 999 the court held ..." from riding on a real but unrelated quote.
A claim from the other side's paper gets "The other side says:" in front.
"""
import re

from .ingest import norm
from .values import missing

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
REPORT_RE = re.compile(r"\[(?:19|20)\d\d\]\s*(?:\d+\s*)?[A-Z][A-Za-z]{1,8}\s*\d+|\((?:19|20)\d\d\)\s*\d+\s*[A-Z][A-Za-z]{2,8}\s*\d+")
CASE_RE = re.compile(r"\b(?:Re|In re)\s+((?:[A-Z][\w'&-]+\s?){1,4})|\b([A-Z][\w'&-]+)\s+v\.?\s+([A-Z][\w'&-]+)")
CAP_RE = re.compile(r"\bCap\.?\s*(\d+[A-Z]{0,2})\b|第\s*(\d+[A-Z]{0,2})\s*章")
PLACE_RE = re.compile(r"\b(?:sections?|s\.|ss\.|clauses?|articles?|paragraphs?)\s*(\d+(?:\.\d+)*[A-Z]{0,3})|第\s*(\d+(?:\.\d+)*[A-Z]{0,3})\s*[條款]", re.I)
# Numbers that name a place or a paper, not a value. They are taken out before the values are compared.
_AFTER = r"(?!\d|,\d{3}|\.\d|\s*(?:%|per\s?cent|percent|hundred|thousand|million|billion|(?:business|working|calendar|clear)?\s*(?:days?|weeks?|months?|years?|hours?)\b))"
_N = rf"\d{{1,4}}(?:\.\d{{1,3}})*(?-i:[A-Z]{{0,3}})(?:\(\w{{1,5}}\))*{_AFTER}"
_ZN = r"(?:\d{1,4}(?:\.\d{1,3})*[A-Z]{0,3}|[一二三四五六七八九十百]{1,5})(?:\(\w{1,5}\))*"
NAMED_RE = re.compile(
    rf"\b(?P<word>sections?|sects?\.|ss?\.|clauses?|cl\.|articles?|arts?\.|paragraphs?|paras?\.|schedules?|sch\.|parts?|pt\.)\s*(?P<list>{_N}(?:\s*(?:,|&|and|or|to|及|和|或|至|、)\s*{_N})*)"
    rf"|第(?P<zh>{_ZN}(?:(?:、|及|和|或|至)第?{_ZN})*)(?P<unit>[條款段部])(?:\(\w{{1,5}}\))*|附表(?P<sch>{_ZN})", re.I)
DRAFT_RE = re.compile(r"\b(?:draft\s+version|version|draft|v\.?)\s*(\d{1,2}(?:\.\d{1,2})?)\b(?!\s*(?:%|per|days?|months?))|第(\d{1,2}(?:\.\d{1,2})?)[版稿]", re.I)


def without_names(text):
    for rx in (REPORT_RE, CAP_RE, NAMED_RE, DRAFT_RE):
        text = rx.sub(" | ", text)
    return text


def body(src):
    return norm(src["parent"][len(src.get("label", "")):])


def unsupported(claim_text, sources):
    """References in the claim that appear in none of the retrieved sources."""
    t = norm(claim_text)
    texts = " ".join(norm(s.get("label", "") + " " + body(s)) for s in sources)
    low = texts.lower()
    bad = [m.group(0) for m in REPORT_RE.finditer(t) if re.sub(r"\s", "", m.group(0)) not in re.sub(r"\s", "", texts)]
    for m in CASE_RE.finditer(t):
        names = m.group(1).split()[:1] if m.group(1) else [m.group(2), m.group(3)]
        bad += [n for n in names if n.lower() not in low]
    for m in CAP_RE.finditer(t):
        n = m.group(1) or m.group(2)
        if not re.search(rf"(?:Cap\.?\s*|第\s*){n}\b", texts):
            bad.append(f"Cap. {n}")
    for m in PLACE_RE.finditer(t):
        n = m.group(1) or m.group(2)
        if not re.search(rf"(?<![\d.]){re.escape(n)}(?!\d)", texts):
            bad.append(m.group(0))
    return bad


# ---- who wrote the paper, and does it bind? Code decides this from the version list, never the model --------------------
THEY_SAY_RE = re.compile(r"^(?:the other side says?(?: that)?|對方(?:稱|說|聲稱))\s*[:,]?\s*", re.I)
BINDING_RE = re.compile(r"(?<!not )(?<!not legally )(?<!non-)(?<!never )(?<!no longer )(?<!n't )\bbinding\b|(?<![不沒無具])(?:具有|具|有)(?:法律)?約束力", re.I)
STANDING = {"signed": "signed", "current draft": "latest draft, not signed", "old draft": "old draft, not current"}


def from_other_side(src):
    """An author that is not known counts as the other side."""
    return src["kind"] != "authority" and src.get("author") not in ("ours", "neither")


def binding(src):
    return src["kind"] != "authority" and not src.get("superseded") and not from_other_side(src) \
        and bool(src.get("status") == "signed" or src.get("confirmed"))


def standing(src):
    if src["kind"] == "authority":
        return ""
    if src.get("superseded"):
        return STANDING["old draft"]
    return "confirmed by a lawyer as in force" if src.get("confirmed") else STANDING.get(src.get("status"), "not known whether it is signed")


def they_say(text):
    """The mark in front of what the other side writes, in the language of the answer."""
    text = THEY_SAY_RE.sub("", text)
    chinese = len(CJK_RE.findall(text)) > len(re.findall(r"[A-Za-z]{2,}", text))
    return f"對方稱：{text}" if chinese else f"The other side says: {text}"


def verify(output, sources):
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
        elif len(q) < (4 if CJK_RE.search(q) else 8) or q not in body(src):
            why = "quote is not in the source"
        else:
            bad = unsupported(text, sources)
            why = f"not in any source: {', '.join(bad)}" if bad else None
            if not why and (bad := missing(without_names(norm(text)), without_names(q))):
                why = f"not in the quote: {', '.join(bad)}"
            if src["kind"] != "authority" and not binding(src) and BINDING_RE.search(norm(text)) and not BINDING_RE.search(q):
                why = "calls a paper binding that is neither signed nor confirmed"
        if why:
            dropped.append({"claim": c, "why": why})
        else:
            kept.append({"text": they_say(text) if from_other_side(src) else text, "source": c["source"], "chunk": src["id"], "doc": src["doc"], "quote": q,
                         "where": src.get("label", "").strip(" []"), "version": src.get("eff_from"),
                         "superseded": src.get("superseded", False), "standing": standing(src), "binding": binding(src),
                         "author": src.get("author"), "paper_version": src.get("paper_version")})
    return kept, dropped
