"""Splits an ordinance file from real/authority into its sections, schedule paragraphs and headings."""

import re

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


def split_law(lines):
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
