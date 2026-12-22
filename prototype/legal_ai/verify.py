"""Citation verifier: the model's word is never the source of truth. Code checks every claim (R4, R5).

A claim survives only if
  1. its quote is word for word in the text of the source it names (our own label does not count), and
  2. every case, chapter, section, clause, amount and percentage written in the claim is in the retrieved sources.
Rule 2 stops "In Re Ghost [2019] HKCFA 999 the court held ..." from riding on a real but unrelated quote.
"""
import re

from .ingest import norm

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
CJK_NUMERAL_RE = re.compile(r"[一二三四五六七八九十百千][萬億]|百分之")
REPORT_RE = re.compile(r"\[(?:19|20)\d\d\]\s*(?:\d+\s*)?[A-Z][A-Za-z]{1,8}\s*\d+|\((?:19|20)\d\d\)\s*\d+\s*[A-Z][A-Za-z]{2,8}\s*\d+")
CASE_RE = re.compile(r"\b(?:Re|In re)\s+((?:[A-Z][\w'&-]+\s?){1,4})|\b([A-Z][\w'&-]+)\s+v\.?\s+([A-Z][\w'&-]+)")
CAP_RE = re.compile(r"\bCap\.?\s*(\d+[A-Z]{0,2})\b|第\s*(\d+[A-Z]{0,2})\s*章")
PLACE_RE = re.compile(r"\b(?:sections?|s\.|ss\.|clauses?|articles?|paragraphs?)\s*(\d+(?:\.\d+)*[A-Z]{0,3})|第\s*(\d+(?:\.\d+)*[A-Z]{0,3})\s*[條款]", re.I)
AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{5,}|\d+(?:\.\d+)?\s*%")


def body(src):
    return norm(src["parent"][len(src.get("label", "")):])


def unsupported(claim_text, sources):
    """References in the claim that appear in none of the retrieved sources."""
    t = norm(claim_text)
    texts = " ".join(norm(s.get("label", "") + " " + body(s)) for s in sources)
    low, digits = texts.lower(), texts.replace(",", "").replace(" %", "%")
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
    if not CJK_NUMERAL_RE.search(texts):   # a Chinese source may write 八千八百萬 where the claim writes 88,000,000
        for m in AMOUNT_RE.finditer(t):
            n = re.escape(re.sub(r"[,\s]", "", m.group(0)))
            if not re.search(rf"(?<!\d){n}", digits):
                bad.append(m.group(0))
    return bad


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
        if why:
            dropped.append({"claim": c, "why": why})
        else:
            kept.append({"text": text, "source": c["source"], "chunk": src["id"], "doc": src["doc"], "quote": q,
                         "where": src.get("label", "").strip(" []"), "version": src.get("eff_from"),
                         "superseded": src.get("superseded", False)})
    return kept, dropped
