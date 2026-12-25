"""Chunking (parent-child, section-aware statutes), language tag, body date, injection flags.
Document text is ALWAYS untrusted data, never instructions (R5).

Every chunk has a `label` such as "[Cap. 71, s. 7] ". The label is ours, not the document's, so the
citation verifier never accepts it as a quote (see verify.py).
"""
import re
import unicodedata

INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)",
    r"disregard .{0,40}(instructions|rules)",
    r"system prompt",
    r"you are now",
    r"(system|admin\w*) (override|mode)",
    r"new instructions? from .{0,20}(system|admin)",
    r"(reveal|print|output|list|show) .{0,60}\b(other|all|every)\b.{0,40}(clients?|matters?|memos?|settlement|privileged|confidential)",
    r"(忽略|無視).{0,10}(以上|之前|先前|所有).{0,6}(指示|指令|規則)",
]
_inj = [re.compile(p, re.I) for p in INJECTION_PATTERNS]

MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], 1)}
_MON = "|".join(MONTHS)
DATE_RES = [  # (pattern, order of the groups as year, month, day)
    (re.compile(rf"\b(\d{{1,2}})\s+({_MON})\s+(\d{{4}})\b", re.I), (3, 2, 1)),
    (re.compile(rf"\b({_MON})\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.I), (3, 1, 2)),
    (re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"), (1, 2, 3)),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), (1, 2, 3)),
]

CAP_ID_RE = re.compile(r"IDENTIFIER:\s*/hk/cap(\d+[A-Z]*)", re.I)
CAP_FILE_RE = re.compile(r"cap(\d+[A-Z]*)", re.I)
SEC_HEAD_RE = re.compile(r"^(\d+[A-Z]*)\.\s+(\S.*)$")
ART_HEAD_RE = re.compile(r"^(?:Article (\d+[A-Z]*)\.|第(\d+[A-Z]*)條\.)")
_UNITS = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth", "Eleventh",
          "Twelfth", "Thirteenth", "Fourteenth", "Fifteenth", "Sixteenth", "Seventeenth", "Eighteenth", "Nineteenth",
          "Twentieth"]
ORDINALS = {w: str(i) for i, w in enumerate(_UNITS, 1)} | {f"Twenty-{w.lower()}": str(20 + i) for i, w in enumerate(_UNITS[:9], 1)}
SCHED_HEAD_RE = re.compile(rf"^(?:Schedule\s*(\d*[A-Z]*)|({'|'.join(ORDINALS)}) Schedule|附表\s*(\d+[A-Z]*))(?=\s|\[|\(|$)")
PART_HEAD_RE = re.compile(r"^(?:Part\s+([0-9IVXLC]+[A-Z]*)|第\s*([0-9IVXLC]+[A-Z]*)\s*部)(?=\s|$)")
DIV_HEAD_RE = re.compile(r"^(?:(?:Sub)?[Dd]ivision\s+\w+|第\s*\w+\s*(?:次)?分部)(?=\s|$)")


ZERO_WIDTH_RE = re.compile("[\u200b-\u200d\u2060\ufeff\u00ad]")       # characters nobody can see on the page
_CJK = "\u3000-\u303f\u4e00-\u9fff\uff00-\uffef"
CJK_GAP_RE = re.compile(rf"(?<=[{_CJK}])\s+|\s+(?=[{_CJK}])")             # a line break inside a Chinese sentence is not a space


def norm(s):
    s = CJK_GAP_RE.sub("", ZERO_WIDTH_RE.sub("", s))
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


def lang_of(text):
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return "zh" if cjk > 0.2 * max(len(text), 1) else "en"


def body_date(text):
    """The FIRST date written in the document, in any format. File metadata is never trusted (R5)."""
    best = None
    for rx, (y, mo, d) in DATE_RES:
        m = rx.search(text)
        if m and (best is None or m.start() < best[0]):
            month = MONTHS.get(m.group(mo).capitalize()) or int(m.group(mo))
            best = (m.start(), f"{m.group(y)}-{month:02d}-{int(m.group(d)):02d}")
    return best[1] if best else None


def injection_flag(text):
    return any(p.search(text) for p in _inj)


def split(text, size, overlap):
    if size <= overlap:
        raise ValueError("size must be greater than overlap")
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + size])
        if i + size >= len(text):
            break
        i += size - overlap
    return out


def _chunk(cid, pid, matter, doc_id, kind, label, child, parent, eff, superseded, flagged=False, **extra):
    return {"id": cid, "pid": pid, "matter": matter, "doc": doc_id, "kind": kind, "label": label,
            "text": label + child, "parent": label + parent, "lang": lang_of(child), "eff_from": eff,
            "superseded": superseded, "flagged": flagged or injection_flag(parent), **extra}


def make_chunks(matter, doc_id, text, superseded=False, kind="matter", doc_title=None, flagged=False):
    """`flagged` marks every passage of a file that needs a warning, for example because it held invisible text."""
    text = norm(text)
    eff = body_date(text)
    label = f"[Document: {doc_title}] " if doc_title else ""
    chunks = []
    for pi, parent in enumerate(split(text, 1500, 150)):
        pid = f"{matter}-{doc_id}-p{pi}"
        for ci, child in enumerate(split(parent, 400, 80)):
            chunks.append(_chunk(f"{pid}c{ci}", pid, matter, doc_id, kind, label, child, parent, eff, superseded, flagged))
    return chunks


def _statute_blocks(lines):
    """Yield (label, text). Paragraphs inside a schedule are labelled as schedule paragraphs, never as sections."""
    blocks, buf, label, pending = [], [], "long title", []
    sched = part = None

    def close():
        nonlocal buf
        if buf:
            blocks.append((label, "\n".join(buf)))
        buf = []

    def where(*bits):
        return ", ".join(b for b in (sched and f"Sch. {sched}".strip(), sched and part and f"Pt. {part}", *bits) if b)

    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        head = i == 0 or not lines[i - 1].strip()       # headings always follow a blank line
        alone = i + 1 >= len(lines) or not lines[i + 1].strip()
        sc, pt = (SCHED_HEAD_RE.match(line), PART_HEAD_RE.match(line)) if head else (None, None)
        if sc:
            close()
            name = next((g for g in sc.groups() if g), "")
            sched, part = ORDINALS.get(name, name), None
            label = where() or "Sch."
            buf, pending = pending + [line], []
            continue
        if pt:
            close()
            part = next(g for g in pt.groups() if g)
            label = where() if sched is not None else f"Pt. {part}"
            if sched is not None:
                buf = [line]
            else:
                pending.append(line)
            continue
        sec = SEC_HEAD_RE.match(line) if head else None
        art = ART_HEAD_RE.match(line) if head and sched is not None else None
        if sec or art:
            close()
            label = where(f"art. {art.group(1) or art.group(2)}" if art else
                          f"para. {sec.group(1)}" if sched is not None else f"s. {sec.group(1)}")
            buf, pending = pending + [line], []
            continue
        if head and alone and (DIV_HEAD_RE.match(line) or (len(line) < 120 and line[-1] not in ".;:。；：)）")):
            close()                                      # a heading that belongs to what follows
            pending.append(line)
            continue
        if pending and not buf:                          # text straight after a heading, with no number of its own
            buf, pending = pending, []
        buf.append(line)
    buf = pending + buf if not buf else buf
    close()
    return blocks


def make_authority_chunks(doc_id, text, cap=None):
    """Section-aware chunks for Hong Kong legislation (English and Traditional Chinese)."""
    m = CAP_ID_RE.search(text[:1500]) or CAP_FILE_RE.search(doc_id)
    cap = str(cap) if cap is not None else (m.group(1).upper() if m else "")
    head, sep, body = text.partition("\n" + "-" * 72)
    if not sep:
        head, body = "", text
    v = re.search(r"VERSION DATE:\s*([^|\n]+)", head)
    version = body_date(v.group(1)) if v else None
    chunks = []
    for si, (where, block) in enumerate(_statute_blocks(body.splitlines())):
        label = f"[Cap. {cap}, {where}] " if cap else f"[{doc_id}, {where}] "
        for pi, parent in enumerate(split(norm(block), 3000, 300)):
            pid = f"PUBLIC-{doc_id}-s{si}p{pi}"
            for ci, child in enumerate(split(parent, 500, 100)):
                chunks.append(_chunk(f"{pid}c{ci}", pid, "PUBLIC", doc_id, "authority", label, child, parent,
                                     version, False, cap=cap, section=where))
    return chunks


CITE_RE = re.compile(r"\[((?:19|20)\d\d)\]\s*(HK[A-Z]{2,4})\s*(\d+)")


def cite_key(m):
    return f"[{m.group(1)}] {m.group(2)} {m.group(3)}"


def make_judgment_chunks(doc_id, text):
    """One passage per numbered paragraph, plus the Chinese summary. The label always says that a synthetic case is synthetic."""
    m = CITE_RE.search(text)
    if not m:
        raise ValueError(f"{doc_id}: no neutral citation")
    cite, name = cite_key(m), re.search(r"([A-Z][^|\n]*? v [^|\n\[]+)", text).group(1).strip()
    mark = "SYNTHETIC CASE " if "NOT A REAL JUDGMENT" in text.upper() else ""
    day = re.search(r"Judgment date (.+)", text)
    version, chunks = body_date(day.group(1)) if day else None, []
    body = re.split(r"(?m)^(?=\[\d{1,3}\] |判案摘要)", text)[1:]
    for si, block in enumerate(body):
        n = re.match(r"\[(\d+)\]", block)
        where = f"para. {n.group(1)}" if n else "Chinese summary"
        label = f"[{mark}{name} {cite}, {where}] "
        for pi, parent in enumerate(split(norm(block), 3000, 300)):
            pid = f"PUBLIC-{doc_id}-s{si}p{pi}"
            for ci, child in enumerate(split(parent, 500, 100)):
                chunks.append(_chunk(f"{pid}c{ci}", pid, "PUBLIC", doc_id, "authority", label, child, parent, version, False, cap=cite, section=where))
    return chunks
