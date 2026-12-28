"""Chunking (parent-child, section-aware statutes), language tag, body date, injection flags.
Document text is ALWAYS untrusted data, never instructions (R5).

Every chunk has a `label` such as "[Cap. 71, s. 7] ". The label is ours, not the document's, so the
citation verifier never accepts it as a quote (see verify.py).
"""

import re
import unicodedata
from collections import Counter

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

MONTHS = {
    m: i
    for i, m in enumerate(
        ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], 1
    )
}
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
_UNITS = [
    "First",
    "Second",
    "Third",
    "Fourth",
    "Fifth",
    "Sixth",
    "Seventh",
    "Eighth",
    "Ninth",
    "Tenth",
    "Eleventh",
    "Twelfth",
    "Thirteenth",
    "Fourteenth",
    "Fifteenth",
    "Sixteenth",
    "Seventeenth",
    "Eighteenth",
    "Nineteenth",
    "Twentieth",
]
ORDINALS = {w: str(i) for i, w in enumerate(_UNITS, 1)} | {f"Twenty-{w.lower()}": str(20 + i) for i, w in enumerate(_UNITS[:9], 1)}
SCHED_HEAD_RE = re.compile(rf"^(?:Schedule\s*(\d*[A-Z]*)|({'|'.join(ORDINALS)}) Schedule|附表\s*(\d+[A-Z]*))(?=\s|\[|\(|$)")
PART_HEAD_RE = re.compile(r"^(?:Part\s+([0-9IVXLC]+[A-Z]*)|第\s*([0-9IVXLC]+[A-Z]*)\s*部)(?=\s|$)")
DIV_HEAD_RE = re.compile(r"^(?:(?:Sub)?[Dd]ivision\s+\w+|第\s*\w+\s*(?:次)?分部)(?=\s|$)")


ZERO_WIDTH_RE = re.compile("[\u200b-\u200d\u2060\ufeff\u00ad]")  # characters nobody can see on the page
CJK_RE = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
_CJK = "\u3000-\u303f\u4e00-\u9fff\uff00-\uffef"
CJK_GAP_RE = re.compile(rf"(?<=[{_CJK}])\s+|\s+(?=[{_CJK}])")  # a line break inside a Chinese sentence is not a space


def norm(s):
    s = CJK_GAP_RE.sub("", ZERO_WIDTH_RE.sub("", s))
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


def lang_of(text):
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return "zh" if cjk > 0.2 * max(len(text), 1) else "en"


def question_language(question):
    """The language of a question. Names in Latin letters do not count: "Nanyuen Foods 的買賣價款是多少？" is Chinese."""
    return lang_of(re.sub(r"[A-Z][\w.&'’-]*|\d+|[\[\]\s]", "", unicodedata.normalize("NFKC", question)))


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
        out.append(text[i : i + size])
        if i + size >= len(text):
            break
        i += size - overlap
    return out


def _chunk(cid, pid, matter, doc_id, kind, label, child, parent, eff, superseded, flagged=None, **extra):
    return {
        "id": cid,
        "pid": pid,
        "matter": matter,
        "doc": doc_id,
        "kind": kind,
        "label": label,
        "text": label + child,
        "parent": label + parent,
        "lang": lang_of(child),
        "eff_from": eff,
        "superseded": superseded,
        "flagged": injection_flag(parent) if flagged is None else flagged,
        **extra,
    }


DIGIT_VALUE = {
    c: i for i, cs in enumerate(("〇零", "一壹", "二兩两貳", "三叁", "四肆", "五伍", "六陸", "七柒", "八捌", "九玖")) for c in cs
}
SMALL_UNIT = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}


def chinese_int(s):
    """十九 -> 19, 二百一十四 -> 214, 二〇二五 -> 2025. Below 10,000 only. None if it cannot be read."""
    if not any(c in SMALL_UNIT for c in s):
        return int("".join(str(DIGIT_VALUE[c]) for c in s)) if s and all(c in DIGIT_VALUE for c in s) else None
    total, digit, last = 0, None, 10**4
    for c in s:
        if c in DIGIT_VALUE:
            if digit:
                return None  # two digits in a row
            digit = DIGIT_VALUE[c]
        elif c in SMALL_UNIT and SMALL_UNIT[c] < last:
            last = SMALL_UNIT[c]
            total, digit = total + (1 if digit is None else digit) * last, None
        else:
            return None
    if digit and last >= 100 and s[-2] not in "〇零":
        return None  # 八千八 is 8,800 in speech and 8,008 on paper
    return total + (digit or 0)


_NUM = r"\d{1,3}(?:\.\d{1,3})*"
CLAUSE_HEAD_RE = re.compile(
    rf"^(?:(?:Clause|Section|Article|CLAUSE|SECTION|ARTICLE)\s+)?(?P<n>\d{{1,3}}(?:\.\d{{1,3}})+\.?|\d{{1,3}}\.)\s*(?!(?:{_MON})\b)(?=[A-Z\"'“‘(\[「\u4e00-\u9fff])"
    rf"|^第\s*(?P<zh>{_NUM}|[{''.join(DIGIT_VALUE)}{''.join(SMALL_UNIT)}]+)\s*條(?=[\s.:。、]|$)"
)
AFTER_BREAK_RE = re.compile(r"(?:\b(?:[Cc]lauses?|[Ss]ections?|[Aa]rticles?|[Pp]aragraphs?|[Nn]os?\.|and|or|to|of|under|in)|[,、第])$")
SIGN_RE = re.compile(
    r"^(?:Signed (?:for|by|on|and)\b|SIGNED\b|Executed (?:by|as)\b|IN WITNESS WHEREOF|In witness whereof|Yours (?:faithfully|sincerely|truly)|_{5,}|簽署人|簽署:|此致)"
)
SCHEDULE_RE = re.compile(r"^(?:SCHEDULE|Schedule|EXHIBIT|Exhibit|APPENDIX|Appendix|ANNEX|Annex|附表|附件)(?:\s*[A-Z0-9]{1,4})?$")


def _without_running_lines(text):
    """(text, lines) without the header and footer that a PDF repeats on its pages. They would cut a clause in two."""
    pages = [[s for s in p.splitlines() if s.strip()] for p in text.split("\f")]
    if len(pages) < 2:
        return text, []
    same, found = (lambda s: re.sub(r"\d+\s*$", "#", s.strip())), []
    for at in (0, -1):
        seen = Counter(same(p[at]) for p in pages if len(p) > 1)
        for p in pages:
            if len(p) > 1 and seen[same(p[at])] > 1:
                line = p.pop(at)
                if same(line) not in map(same, found):
                    found.append(line)
    return "\n".join("\n".join(p) for p in pages), found


INSIDE_RE = re.compile(rf"(?:(?<=[.;:]\s)|(?<=\s\s))(?P<n>{_NUM})\.?\s+(?=[A-Z\"“])")


def _next_inside(line, number):
    """(place, number) of a clause that starts inside a line. Only the next number counts: after 9.2 that is 9.3, 9.2.1 or 10."""
    parts = number.rpartition(" ")[2].split(".")
    follows = {".".join([*parts[:i], str(int(parts[i]) + 1)]) for i in range(len(parts))}
    follows |= {f"{n}.1" for n in follows} | {f"{'.'.join(parts)}.1"}
    for m in INSIDE_RE.finditer(line):
        if m["n"] in follows and not AFTER_BREAK_RE.search(line[max(0, m.start() - 20) : m.start()].rstrip()):
            return m.start(), number[: len(number) - len(number.rpartition(" ")[2])] + m["n"]
    return None


def clauses(text):
    """[(number or None, text)] of a contract, or of a letter with numbered points. The part before the first clause and
    the signatures have no number. A heading such as "9. LIMITS" goes with clause 9.1. The Chinese text of a clause goes
    with the English one. Returns None if the paper has no clause numbers."""
    text, running = _without_running_lines(text)
    out, before, schedule = [[None, [*running]]], "", ""
    for raw in text.splitlines():
        line = unicodedata.normalize("NFKC", ZERO_WIDTH_RE.sub("", raw)).strip()
        if not line:
            continue
        m = None if AFTER_BREAK_RE.search(before) else CLAUSE_HEAD_RE.match(line)
        before = line
        if m:
            n = m["n"].rstrip(".") if m["n"] else m["zh"] if m["zh"][0].isdigit() else chinese_int(m["zh"])
            out.append([f"{schedule}{n}", []])
        elif SCHEDULE_RE.match(line):
            schedule = f"{line.split()[0].capitalize()}{line[len(line.split()[0]) :]}, para. "
            out.append([None, []])
        elif SIGN_RE.match(line) and out[-1][0]:
            out.append([None, []])
        while out[-1][0] and (cut := _next_inside(raw, out[-1][0])):  # some files hold a whole contract in one line
            out[-1][1].append(raw[: cut[0]])
            out.append([cut[1], []])
            raw = raw[cut[0] :]
        out[-1][1].append(raw)
    if not any(n for n, _ in out):
        return None
    done, heading = [], []
    for i, (n, lines) in enumerate(out):
        whole = "\n".join(lines)
        after = out[i + 1][0] if i + 1 < len(out) else None
        if (
            n
            and after
            and after.startswith(f"{n}.")
            and len(whole) < 120
            and not re.search(r"[.。:;]\s*\S", re.sub(r"^\D{0,9}[\d.]+", "", whole))
        ):
            heading.append(whole)  # only a title: the first sub-clause takes it
            continue
        whole, heading = "\n".join([*heading, whole]), []
        twin = next((d for d in reversed(done) if n and d[0] == n), None)
        if twin and lang_of(twin[1]) != lang_of(whole) and not twin[2]:
            twin[1], twin[2] = f"{twin[1]}\n{whole}", True
        elif whole.strip():
            done.append([n, whole, False])
    return [(n, t) for n, t, _ in done]


def split_words(text, size, overlap):
    """Like `split`, but no part starts or ends inside a word or a number."""
    if size <= overlap:
        raise ValueError("size must be greater than overlap")

    def edge(i, low):
        for j in range(i, low, -1):
            if text[j - 1].isspace() or text[j].isspace() or CJK_RE.match(text[j - 1]) and CJK_RE.match(text[j]):
                return j
        return i  # one endless word

    out, i = [], 0
    while len(text) - i > size:
        end = edge(i + size, i + size // 2)
        out.append(text[i:end].strip())
        i = edge(end - overlap, i)
    return out + [text[i:].strip()]


UNCERTAIN = 0.85  # the score of the OCR for a line. Below it, words or digits can be wrong


def _scan_marks(parents, scan):
    """What the lawyer is told about each passage: None, or that it was read from a scan. A line that is in no passage, because it
    was too weak to use, counts for all of them."""
    lines = [(norm(t), s) for t, s in scan]
    lost = [s for t, s in lines if not any(t in p for p in parents)]
    scores = [[s for t, s in lines if t in p] + lost for p in parents]
    return [None if not s else "read from a scan" + ", UNCERTAIN" * (min(s) < UNCERTAIN) for s in scores]


def listed(paper):
    """What the version list says about a paper, from its row."""
    return {
        "author": paper.get("author", "other side"),
        "status": paper.get("status", "not known"),
        "confirmed": str(paper.get("confirmed", "")).lower() == "true",
        "paper_version": int(paper.get("version", 1)),
    }


def make_chunks(matter, doc_id, text, superseded=False, kind="matter", doc_title=None, flagged=False, paper=None, scan=()):
    """One passage for each clause, or for each 1,500 characters of a paper without clause numbers.
    `flagged` marks every passage of a file that needs a warning, for example because it held invisible text.
    `paper` is its row in the version list. Without one the author is not known, and that counts as the other side.
    `scan` is each line that came from a scan, with its score."""
    whole, about = norm(text), listed(paper or {})
    if not whole:
        return []
    eff, flagged, chunks, passages = body_date(whole), flagged or injection_flag(whole), [], []
    for clause, block in clauses(text) or [(None, whole)]:
        where = clause and (clause if "para." in clause else f"clause {clause}")
        bits = [b for b in (doc_title and f"Document: {doc_title}", where) if b]
        label = f"[{', '.join(bits)}] " if bits else ""
        passages += [(clause, label, parent) for parent in split_words(norm(block), 1500, 150)]
    for pi, ((clause, label, parent), mark) in enumerate(zip(passages, _scan_marks([p for *_, p in passages], scan), strict=False)):
        pid = f"{matter}-{doc_id}-p{pi}"
        for ci, child in enumerate(split_words(parent, 400, 80)):
            chunks.append(
                _chunk(
                    f"{pid}c{ci}",
                    pid,
                    matter,
                    doc_id,
                    kind,
                    label,
                    child,
                    parent,
                    eff,
                    superseded,
                    flagged,
                    clause=clause,
                    scan=mark,
                    **about,
                )
            )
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
        head = i == 0 or not lines[i - 1].strip()  # headings always follow a blank line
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
            label = where(
                f"art. {art.group(1) or art.group(2)}" if art else f"para. {sec.group(1)}" if sched is not None else f"s. {sec.group(1)}"
            )
            buf, pending = pending + [line], []
            continue
        if head and alone and (DIV_HEAD_RE.match(line) or (len(line) < 120 and line[-1] not in ".;:。；：)）")):
            close()  # a heading that belongs to what follows
            pending.append(line)
            continue
        if pending and not buf:  # text straight after a heading, with no number of its own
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
        heading = (
            next((m.group(2) for line in block.splitlines() if (m := SEC_HEAD_RE.match(line.strip()))), "")
            if where.startswith("s. ")
            else ""
        )
        for pi, parent in enumerate(split(norm(block), 3000, 300)):
            pid = f"PUBLIC-{doc_id}-s{si}p{pi}"
            for ci, child in enumerate(split(parent, 500, 100)):
                chunks.append(
                    _chunk(
                        f"{pid}c{ci}",
                        pid,
                        "PUBLIC",
                        doc_id,
                        "authority",
                        label,
                        child,
                        parent,
                        version,
                        False,
                        cap=cap,
                        section=where,
                        heading=norm(heading),
                    )
                )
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
                chunks.append(
                    _chunk(f"{pid}c{ci}", pid, "PUBLIC", doc_id, "authority", label, child, parent, version, False, cap=cite, section=where)
                )
    return chunks
