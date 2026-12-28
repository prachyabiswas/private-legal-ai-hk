"""One answer or note as a Word file, in the form that is on the screen. It is made in memory, and nothing is written to the disk."""

import io
import time
from typing import Any

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

KIND = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OURS, THEIRS = ("Calibri", "Microsoft JhengHei"), ("Cambria", "PMingLiU")  # our words, and the words of a source: (Latin, Chinese)
SOFT = RGBColor(0x4A, 0x60, 0x76)


def _font(run: Any, names: tuple[str, str], size: float | None = None, soft: bool = False) -> Any:
    """Word takes the font for Chinese from a field of its own. Without it, Traditional Chinese can show in a Japanese font."""
    run.font.name = names[0]
    fonts = run._element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), names[1])
    fonts.set(qn("w:hAnsi"), names[0])
    if size:
        run.font.size = Pt(size)
    if soft:
        run.font.color.rgb = SOFT
    return run


def day(date: str | None) -> str:
    return "unknown" if not date else time.strftime("%d %B %Y", time.strptime(date, "%Y-%m-%d")).lstrip("0")


def _field(paragraph: Any, code: str) -> None:
    """A field that Word fills in, such as the page number."""
    for kind, text in (("begin", None), (None, code), ("separate", None), (None, "1"), ("end", None)):
        run = _font(paragraph.add_run(), OURS, 8.5, soft=True)
        if kind:
            x = OxmlElement("w:fldChar")
            x.set(qn("w:fldCharType"), kind)
        else:
            x = OxmlElement("w:instrText" if text == code else "w:t")
            x.text = text
        run._element.append(x)


def _table(doc: Any, widths: list[float], head: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(head), style="Table Grid")
    table.alignment, table.autofit = WD_TABLE_ALIGNMENT.CENTER, False
    for column, width in zip(table.columns, widths, strict=True):
        column.width = Cm(width)
    for cells, bold in ((head, True), *((r, False) for r in rows)):
        row = table.rows[0] if bold else table.add_row()
        for cell, text, width in zip(row.cells, cells, widths, strict=True):
            cell.width = Cm(width)
            run = _font(cell.paragraphs[0].add_run(text), OURS, 9.5)
            run.bold = bold
            cell.paragraphs[0].paragraph_format.space_after = Pt(2)
    again = OxmlElement("w:tblHeader")  # the first row comes again on every page
    table.rows[0]._tr.get_or_add_trPr().append(again)


def document(matter: str, user: str, told: dict[str, Any]) -> bytes:
    """`told` is what the page shows, see web.answer."""
    doc, note, claims = Document(), told["note"], told["claims"]
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2.3)
    page.top_margin = page.bottom_margin = Cm(2.2)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = OURS[0], Pt(11)
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), OURS[1])
    normal.paragraph_format.space_after = Pt(6)
    props = doc.core_properties
    props.author, props.title, props.comments = user, note["title"] if note else "Answer", ""

    def line(text: str, size: float = 11, bold: bool = False, soft: bool = False, after: float = 6, names: tuple[str, str] = OURS) -> Any:
        p = doc.add_paragraph()
        _font(p.add_run(text), names, size, soft).bold = bold
        p.paragraph_format.space_after = Pt(after)
        return p

    line(note["title"] if note else "ANSWER", 17, bold=True, after=2)
    if told["asked"]:
        line(told["asked"], 12, after=2)
    line(f"Matter {matter}. Prepared by {user} on {time.strftime('%d %B %Y').lstrip('0')}.", 10, soft=True, after=0 if note else 12)
    if note:
        line(f"{note['whose']}.", 10, soft=True, after=12)

    def with_quote(n: int, c: dict[str, Any]) -> None:
        line(f"{c['text']} [{n}]", after=3)
        p = line(f"“{c['quote']}”", 10.5, after=9, names=THEIRS)
        p.paragraph_format.left_indent = Cm(0.8)

    if note and note["job"] == "chronology":
        names = dict(note["parts"])
        rows = [[c["date"], c["text"], c["source"]] for c in claims]
        _table(doc, [3.0, 8.0, 5.4], [names.get("date", "Date"), names["event"], names.get("paper", "Paper")], rows)
    elif note:
        for row in sorted({c["row"] for c in claims}) or [0]:
            for key, heading in note["parts"]:
                number = f"{row + 1}. " if note["job"] == "issues" and key == note["parts"][0][0] else ""
                p = line(f"{number}{heading}", 12.5, bold=True, after=3)
                p.paragraph_format.keep_with_next = True
                if key in note["decide"]:
                    _font(p.add_run(f"  ({note['words']['decide']})"), OURS, 10, soft=True)
                here = [(n, c) for n, c in enumerate(claims, 1) if (c["row"], c["part"]) == (row, key)]
                for n, c in here:
                    with_quote(n, c)
                if not here:
                    line(note["absent"].get(key) or note["words"]["empty"], 10.5, soft=True, after=9)
    else:
        for n, c in enumerate(claims, 1):
            with_quote(n, c)
    if not (note and note["job"] == "chronology"):
        line("Sources", 12.5, bold=True, after=4).paragraph_format.keep_with_next = True
        rows = [[str(n), c["source"], day(c["dated"]), ", ".join(words for words, _ in c["badges"])] for n, c in enumerate(claims, 1)]
        _table(doc, [1.0, 8.0, 2.6, 4.8], ["", "Paper or law", "Dated", "Status"], rows)
    undated = [f"No full date in: {', '.join(note['undated'])}"] if note and note["undated"] else []
    if notes := [*undated, *told["warnings"], *told["checks"]]:  # what the page says must not get lost in the file
        heading = line("Please note", 12.5, bold=True, after=4).paragraph_format
        heading.space_before, heading.keep_with_next = Pt(14), True
        for words in notes:
            line(f"{words}.", 10.5, after=4)
    foot = page.footer.paragraphs[0]
    said = f"Draft for a lawyer to check. Code compared each quote with its source, word for word. Audit record {told['code']}. Page "
    _font(foot.add_run(said), OURS, 8.5, soft=True)
    _field(foot, "PAGE")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
