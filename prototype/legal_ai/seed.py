"""Loads the dataset folder into an App. Used by demo.py and by the dataset's smoke test and benchmark."""

import csv
import hashlib
import io
import json
import os
from functools import lru_cache
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

import numpy as np

from .gate import Withdrawn
from .ingest import listed, make_authority_chunks, make_chunks, make_judgment_chunks


class Read(NamedTuple):
    text: str  # what a reader can see. Pages of a PDF are separated by a form feed
    how: str
    hidden: str = ""  # what a reader cannot see: set aside, never sent to the model
    unread: str = ""  # what could not be read, for the lawyer: "NOT READ: ..." or "page 2 of 3 NOT READ: ..."
    scan: tuple = ()  # (line, score) of each line that came from a scan
    boxes: tuple = ()  # (page, was it made straight, its lines with their places) of each scanned page, for the page beside a quote


def visible(ch):
    """False for tiny or white type. Colour can be grey (one number), RGB (three) or CMYK (four)."""
    if ch.get("object_type") != "char":
        return True
    color = ch.get("non_stroking_color")
    color = color if isinstance(color, (tuple, list)) else (color,)
    if any(not isinstance(c, (int, float)) for c in color):
        color = ()
    white = len(color) in (1, 3) and min(color) > 0.95 or len(color) == 4 and max(color) < 0.05
    return ch["size"] > 2 and not white


SCAN = 200  # dots per inch of a scanned page of a PDF, for the OCR


def _read_pdf(data):
    """Quarantine for PDFs: visible text and invisible text apart. A page without any visible text is a scan and goes to OCR."""
    import pdfplumber

    text, hidden, how, scan, boxes, unread = [], [], set(), (), (), {}
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for n, page in enumerate(pdf.pages, 1):
            seen = page.filter(visible).extract_text()
            hidden.append(page.filter(lambda ch: ch.get("object_type") == "char" and not visible(ch)).extract_text())
            if seen.strip():
                how.add("pdf text")
            else:  # the picture of the page stays in memory: a file could be recovered after a withdrawal
                r = _ocr(page.to_image(resolution=SCAN).original)
                seen, scan, boxes = r.text, scan + r.scan, boxes + tuple((n, *b[1:]) for b in r.boxes)
                how.add(r.how)
                if r.unread:
                    unread[n] = r.unread
            text.append(seen)
        some = (
            f"page{'s' * (len(unread) > 1)} {', '.join(map(str, unread))} of {len(pdf.pages)} "
            if unread and len(unread) < len(pdf.pages)
            else ""
        )
    return Read(
        "\n\f".join(text),
        ", ".join(sorted(how)),
        "\n".join(h for h in hidden if h.strip()),
        some + next(iter(unread.values()), ""),
        scan,
        boxes,
    )


def _straighten(image):
    """Remove specks and tilt. Only for a page on which the OCR finds nothing: it reads our other scans better as they are."""
    from PIL import Image, ImageFilter

    image = image.convert("L").filter(ImageFilter.MedianFilter(3))
    small = np.asarray(image.resize((max(image.width // 4, 1), max(image.height // 4, 1))), dtype=np.float32)
    ink = Image.fromarray(((small < small.mean() - 35) * 255).astype(np.uint8))

    def contrast(angle):  # lines of text and gaps between them stand out most when the page is level
        rows = np.asarray(ink.rotate(angle), dtype=np.float32).sum(axis=1)
        return float((np.diff(rows) ** 2).sum())

    angle = max((a / 4 for a in range(-20, 21)), key=lambda a: (contrast(a), -abs(a)))
    return image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=243) if angle else image


WEAK = 0.5  # a line with a lower score is noise. It is left out, and the paper is then marked as uncertain


def _lines(image):
    """[(line, score, (left, top, right, bottom))] of a picture. It goes to the OCR in memory, and nothing about it is logged."""
    from rapidocr import RapidOCR

    r = RapidOCR(params={"Global.log_level": "critical", "Global.text_score": 0.0})(np.asarray(image.convert("RGB")))
    boxes = r.boxes if r.boxes is not None else ()
    return [
        (t, float(s), (*map(float, np.min(b, axis=0)), *map(float, np.max(b, axis=0))))
        for t, s, b in zip(r.txts or (), r.scores or (), boxes, strict=False)
        if any(c.isalnum() for c in t)
    ]


def _ocr(image):
    try:
        found, straight = _lines(image), False
        if not any(s >= WEAK for _, s, *_ in found):
            found, straight = _lines(_straighten(image)), True
        lines = [(t, s) for t, s, *_ in found]
    except ImportError:
        return Read("", "not read", unread="NOT READ: install rapidocr and onnxruntime")
    text = "\n".join(t for t, s in lines if s >= WEAK)
    return Read(
        text,
        "rapidocr",
        unread="" if text else "NOT READ: the OCR found no text",
        scan=tuple(lines) if text else (),
        boxes=((1, straight, found),) if text else (),
    )


def read_doc(path):
    """A .txt, .pdf or image file as a Read. Needs no network."""
    return read_bytes(Path(path).read_bytes(), Path(path).suffix.lower())


def read_bytes(data, suffix):
    if suffix == ".txt":
        text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        return Read(text, "text", unread="" if text.strip() else "NOT READ: the file is empty")
    if suffix == ".pdf":
        return _read_pdf(data)
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        return _ocr(image)


def read_or_report(path):
    """Like read_doc, but a file that does not open is reported and does not stop the others."""
    try:
        return read_doc(path)
    except Exception as e:  # a broken PDF can raise anything. The message could hold text of the paper
        return Read("", "not read", unread=f"NOT READ: the file does not open ({type(e).__name__})")


@lru_cache
def reader_version():
    """Changes with our reading code and with the PDF and OCR tools. Another reader can give slightly different text."""
    code = b"".join((Path(__file__).parent / f).read_bytes().replace(b"\r\n", b"\n") for f in ("ingest.py", "seed.py", "events.py"))
    tools = []
    for tool in ("pdfplumber", "pdfminer.six", "rapidocr", "onnxruntime"):
        try:
            tools.append(f"{tool} {metadata.version(tool)}")
        except metadata.PackageNotFoundError:
            pass
    return ", ".join([hashlib.sha256(code).hexdigest()[:12], *tools])


class DiskCache:
    """Remembers the embeddings of the public law between runs. The vectors of client files and of questions are never kept."""

    def __init__(self, embedder, folder):
        self.inner, self.name, self.folder, self._law = embedder, embedder.name, Path(folder), set()
        self.law_limit = getattr(embedder, "law_limit", None)
        self.path = self.folder / f"embeddings-{hashlib.sha256(self.name.encode()).hexdigest()[:10]}.npz"
        self.mem = dict(np.load(self.path)) if self.path.exists() else {}
        self._saved = len(self.mem)

    @staticmethod
    def _keys(texts):
        return [hashlib.sha256(t.encode()).hexdigest() for t in texts]

    def encode(self, texts):
        return self.inner.encode(texts)

    def encode_law(self, texts):
        keys = self._keys(texts)
        self._law.update(keys)
        todo = [(k, t) for k, t in dict(zip(keys, texts, strict=False)).items() if k not in self.mem]
        for i in range(0, len(todo), 500):  # in parts, so that a stop during a long law loses little
            part = dict(todo[i : i + 500])
            self.mem.update(zip(part, np.asarray(self.inner.encode(list(part.values())), dtype=np.float32), strict=False))
            if len(todo) > 500:
                self.save()
        return np.array([self.mem[k] for k in keys], dtype=np.float32)

    def only_law(self):
        """Once all the law is loaded: drop everything else that an older version of this program kept."""
        self.mem = {k: v for k, v in self.mem.items() if k in self._law}

    def forget(self, texts):
        """A withdrawn matter leaves nothing in memory or on disk, also not in a cache from an older version."""
        for k in set(self._keys(texts)) - self._law:
            self.mem.pop(k, None)
        self.save()
        self.path.with_suffix(".part.npz").unlink(missing_ok=True)

    def save(self):
        if len(self.mem) == self._saved:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part.npz")
        np.savez(part, **self.mem)
        os.replace(part, self.path)  # a run stopped while saving keeps the older file
        self._saved = len(self.mem)


def _made_from(app, rows, files):
    """Stands for the files, their rows in the version list, the reader and the embedding model. The same value: nothing to do again."""
    what = [rows, [hashlib.sha256(p.read_bytes()).hexdigest() for p in files], reader_version(), getattr(app.embedder, "name", "?")]
    return hashlib.sha256(json.dumps(what, ensure_ascii=False).encode()).hexdigest()


def closed_reader(syn):
    """The closed matters of the dataset stand for the files of the firm. They are read when they are needed and never kept."""
    file = syn / "closed_matters.json"
    listed = {c["matter"]: c for c in json.loads(file.read_text(encoding="utf-8"))} if file.exists() else {}

    def read(matter):
        c = listed[matter]
        return c["parties"], [read_doc(syn / "closed" / matter / n["file"]).text for n in c["notes"]]

    return listed, read


def load_core(app, dataset, say=lambda *_: None):
    """Law, judgments, the synthetic matters, house style, lawyers and conflicts. Returns what OCR and quarantine did.
    A matter that is in the run folder already is not read again. A withdrawn one is refused, and its files are not opened."""
    root, syn = Path(dataset), Path(dataset) / "synthetic"
    for f in sorted((root / "real" / "authority").glob("cap*.txt")):
        app.add_authority(make_authority_chunks(f.stem, read_doc(f).text))
        say(f"  law: {f.stem}")
    for f in sorted((syn / "judgments").glob("*.pdf")):
        app.add_authority(make_judgment_chunks(f.stem, read_doc(f).text))
        say(f"  case: {f.stem}")
    cfg = json.loads((syn / "users.json").read_text(encoding="utf-8"))
    rows = list(csv.DictReader((syn / "manifest.csv").open(encoding="utf-8")))
    scans, files = [], {(r["matter"], r["file"].replace(".", "_")): syn / "matters" / r["matter"] / r["file"] for r in rows}
    app.file_of = lambda matter, doc: files.get((matter, doc))
    for matter, team in cfg["matters"].items():
        chunks, unread, known, mine = [], [], {}, [r for r in rows if r["matter"] == matter]
        try:
            app.intake(matter)
        except Withdrawn as e:
            say(f"  REFUSED: {e}")
            continue
        made = _made_from(app, mine, [syn / "matters" / matter / r["file"] for r in mine])
        if app.holds(matter, made):
            say(f"  matter: {matter}, from the run folder")
            continue
        for r in mine:
            p = syn / "matters" / matter / r["file"]
            doc, name, old = read_or_report(p), p.name.replace(".", "_"), r["superseded"] == "true"
            known[name] = {"hash": hashlib.sha256(p.read_bytes()).hexdigest(), "boxes": doc.boxes}
            if doc.unread:
                unread.append({"doc": name, "unread": doc.unread, "superseded": old, **listed(r)})
            if doc.how not in ("text", "pdf text") or doc.hidden or doc.unread:
                scans.append(
                    {
                        "file": p.name,
                        "read_with": doc.unread or doc.how,
                        "characters": len(doc.text.strip()),
                        "invisible_characters_set_aside": len(doc.hidden),
                    }
                )
            chunks += make_chunks(
                matter, name, doc.text, superseded=old, doc_title=p.stem, flagged=bool(doc.hidden), paper=r, scan=doc.scan
            )
        app.add_matter(matter, team, chunks, made, unread, known)
        say(f"  matter: {matter}")
    styles, conflicts = syn / "closed_matter_styles.json", list(cfg["conflicts"])
    closed, app.read_closed = closed_reader(syn)
    for matter, c in closed.items():
        try:
            app.add_closed(matter, c["team"])
            conflicts += [[matter, other] for other in c["conflicts_with"]]
        except Withdrawn as e:
            say(f"  REFUSED: {e}")
        except ValueError as e:  # the other matters still open. The next start tries it again
            say(f"  NOT READ: {matter}: {e}")
    for s in json.loads(styles.read_text(encoding="utf-8")) if styles.exists() else []:
        conflicts += [[s["matter"], other] for other in s.get("conflicts_with", [])]
        made = _made_from(app, [s], [])
        try:
            if not app.holds(s["matter"], made, "style"):
                app.add_style(s["matter"], s["team"], s["note"], s["approved_by"], made)
        except Withdrawn as e:
            if s["matter"] not in closed:  # or it was said above
                say(f"  REFUSED: {e}")
    app.seed_access("core", cfg["users"], conflicts)
    app.approve_first_packs()
    return scans


def load_scale(app, dataset, say=lambda *_: None):
    """40 filler matters made of 200 real CUAD contracts, and 60 lawyers."""
    root, sc = Path(dataset), Path(dataset) / "synthetic" / "scale"
    users, files = json.loads((sc / "scale_users.json").read_text(encoding="utf-8")), {}
    for r in csv.DictReader((sc / "scale_matters.csv").open(encoding="utf-8")):
        files.setdefault(r["matter"], []).append(r["cuad_file"])
    for matter, team in users["matters"].items():
        app.add_matter(
            matter,
            team,
            [
                c
                for f in files[matter]
                for c in make_chunks(
                    matter,
                    Path(f).stem,
                    read_doc(root / "real" / "cuad_contracts" / f).text,
                    doc_title=Path(f).stem,
                    paper={"author": "neither"},
                )
            ],
        )
        say(f"  scale matter: {matter}")
    app.seed_access("scale", users["users"])
