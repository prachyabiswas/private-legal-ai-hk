"""Loads the dataset folder into an App. Used by demo.py and by the dataset's smoke test and benchmark."""
import csv
import hashlib
import json
import os
import tempfile
from functools import lru_cache
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

import numpy as np

from .gate import Withdrawn
from .ingest import make_authority_chunks, make_chunks, make_judgment_chunks


class Read(NamedTuple):
    text: str           # what a reader can see. Pages of a PDF are separated by a form feed
    how: str
    hidden: str = ""    # what a reader cannot see: set aside, never sent to the model


def _visible(ch):
    """False for tiny or white type. Colour can be grey (one number), RGB (three) or CMYK (four)."""
    if ch.get("object_type") != "char":
        return True
    color = ch.get("non_stroking_color")
    color = color if isinstance(color, (tuple, list)) else (color,)
    if any(not isinstance(c, (int, float)) for c in color):
        color = ()
    white = len(color) in (1, 3) and min(color) > 0.95 or len(color) == 4 and max(color) < 0.05
    return ch["size"] > 2 and not white


def _read_pdf(path):
    """Quarantine for PDFs: visible text and invisible text apart. A page without any text is a scan and goes to OCR."""
    import pdfplumber
    text, hidden, how = [], [], {"pdf text"}
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            if not page.chars:
                with tempfile.TemporaryDirectory() as tmp:
                    page.to_image(resolution=200).original.save(f"{tmp}/page.png")
                    seen, by = _ocr(f"{tmp}/page.png")
                text.append(seen)
                how = how - {"pdf text"} | {by}
                continue
            text.append(page.filter(_visible).extract_text())
            hidden.append(page.filter(lambda ch: ch.get("object_type") == "char" and not _visible(ch)).extract_text())
    return Read("\n\f".join(text), ", ".join(sorted(how)), "\n".join(h for h in hidden if h.strip()))


def _open(path):
    from PIL import Image
    return Image.open(path)


def _straighten(image):
    """Remove specks and tilt. Tesseract returns nothing at all for a noisy page that leans by 2.5 degrees."""
    from PIL import Image, ImageFilter
    image = image.convert("L").filter(ImageFilter.MedianFilter(3))
    small = np.asarray(image.resize((max(image.width // 4, 1), max(image.height // 4, 1))), dtype=np.float32)
    ink = Image.fromarray(((small < small.mean() - 35) * 255).astype(np.uint8))

    def contrast(angle):                    # lines of text and gaps between them stand out most when the page is level
        rows = np.asarray(ink.rotate(angle), dtype=np.float32).sum(axis=1)
        return float((np.diff(rows) ** 2).sum())
    angle = max((a / 4 for a in range(-20, 21)), key=lambda a: (contrast(a), -abs(a)))
    return image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=243) if angle else image


def _ocr(path):
    try:
        from rapidocr import RapidOCR
        result = RapidOCR(params={"Global.log_level": "critical"})(np.asarray(_straighten(_open(path)).convert("RGB")))
        return "\n".join(result.txts or ()), "rapidocr"
    except ImportError:
        pass
    try:
        import pytesseract
        langs = "+".join(x for x in ("eng", "chi_tra") if x in pytesseract.get_languages())
        return pytesseract.image_to_string(_straighten(_open(path)), lang=langs or None), f"tesseract ({langs})"
    except (ImportError, OSError):
        return "", "NOT READ: install rapidocr and onnxruntime"


def read_doc(path):
    """A .txt, .pdf or image file as a Read. Needs no network."""
    path = Path(path)
    if path.suffix.lower() == ".txt":
        return Read(path.read_text(encoding="utf-8"), "text")
    return _read_pdf(path) if path.suffix.lower() == ".pdf" else Read(*_ocr(path))


@lru_cache
def reader_version():
    """Changes with our reading code and with the PDF and OCR tools. Another reader can give slightly different text."""
    code = b"".join((Path(__file__).parent / f).read_bytes().replace(b"\r\n", b"\n") for f in ("ingest.py", "seed.py"))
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
        todo = [(k, t) for k, t in dict(zip(keys, texts)).items() if k not in self.mem]
        for i in range(0, len(todo), 500):          # in parts, so that a stop during a long law loses little
            part = dict(todo[i:i + 500])
            self.mem.update(zip(part, np.asarray(self.inner.encode(list(part.values())), dtype=np.float32)))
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
        os.replace(part, self.path)     # a run stopped while saving keeps the older file
        self._saved = len(self.mem)


def _made_from(app, rows, files):
    """Stands for the files, their rows in the version list, the reader and the embedding model. The same value: nothing to do again."""
    what = [rows, [hashlib.sha256(p.read_bytes()).hexdigest() for p in files], reader_version(), getattr(app.embedder, "name", "?")]
    return hashlib.sha256(json.dumps(what, ensure_ascii=False).encode()).hexdigest()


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
    scans = []
    for matter, team in cfg["matters"].items():
        chunks, mine = [], [r for r in rows if r["matter"] == matter]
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
            doc = read_doc(p)
            if doc.how not in ("text", "pdf text") or doc.hidden:
                scans.append({"file": p.name, "read_with": doc.how, "characters": len(doc.text.strip()), "invisible_characters_set_aside": len(doc.hidden)})
            chunks += make_chunks(matter, p.name.replace(".", "_"), doc.text, superseded=r["superseded"] == "true", doc_title=p.stem, flagged=bool(doc.hidden), paper=r)
        app.add_matter(matter, team, chunks, made)
        say(f"  matter: {matter}")
    styles, conflicts = syn / "closed_matter_styles.json", list(cfg["conflicts"])
    for s in json.loads(styles.read_text(encoding="utf-8")) if styles.exists() else []:
        conflicts += [[s["matter"], other] for other in s.get("conflicts_with", [])]
        made = _made_from(app, [s], [])
        try:
            if not app.holds(s["matter"], made, "style"):
                app.add_style(s["matter"], s["team"], s["note"], s["approved_by"], made)
        except Withdrawn as e:
            say(f"  REFUSED: {e}")
    app.seed_access("core", cfg["users"], conflicts)
    return scans


def load_scale(app, dataset, say=lambda *_: None):
    """40 filler matters made of 200 real CUAD contracts, and 60 lawyers."""
    root, sc = Path(dataset), Path(dataset) / "synthetic" / "scale"
    users, files = json.loads((sc / "scale_users.json").read_text(encoding="utf-8")), {}
    for r in csv.DictReader((sc / "scale_matters.csv").open(encoding="utf-8")):
        files.setdefault(r["matter"], []).append(r["cuad_file"])
    for matter, team in users["matters"].items():
        app.add_matter(matter, team, [c for f in files[matter] for c in make_chunks(
            matter, Path(f).stem, read_doc(root / "real" / "cuad_contracts" / f).text, doc_title=Path(f).stem, paper={"author": "neither"})])
        say(f"  scale matter: {matter}")
    app.seed_access("scale", users["users"])
