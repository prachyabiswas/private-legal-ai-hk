"""Loads the dataset folder into an App. Used by demo.py and by the dataset's smoke test and benchmark."""
import csv
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import NamedTuple

import numpy as np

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
        from rapidocr_onnxruntime import RapidOCR
        result, _ = RapidOCR()(np.asarray(_straighten(_open(path)).convert("RGB")))
        return "\n".join(line[1] for line in result or []), "rapidocr"
    except ImportError:
        pass
    try:
        import pytesseract
        langs = "+".join(x for x in ("eng", "chi_tra") if x in pytesseract.get_languages())
        return pytesseract.image_to_string(_straighten(_open(path)), lang=langs or None), f"tesseract ({langs})"
    except (ImportError, OSError):
        return "", "NOT READ: install rapidocr-onnxruntime, or Tesseract with pytesseract"


def read_doc(path):
    """A .txt, .pdf or image file as a Read. Needs no network."""
    path = Path(path)
    if path.suffix.lower() == ".txt":
        return Read(path.read_text(encoding="utf-8"), "text")
    return _read_pdf(path) if path.suffix.lower() == ".pdf" else Read(*_ocr(path))


class DiskCache:
    """Remembers embeddings between runs. Only for this public and fictional dataset, never for client files."""
    def __init__(self, embedder, folder):
        self.inner, self.name = embedder, embedder.name
        self.path = Path(folder) / f"embeddings-{hashlib.sha256(self.name.encode()).hexdigest()[:10]}.npz"
        self.mem = dict(np.load(self.path)) if self.path.exists() else {}
        self._saved = len(self.mem)

    def encode(self, texts):
        keys = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
        new = {k: t for k, t in zip(keys, texts) if k not in self.mem}
        if len(new) > 1:                # questions come one at a time and are not worth keeping
            todo = list(new.items())
            for i in range(0, len(todo), 500):      # in parts, so that a stop during a long law loses little
                part = dict(todo[i:i + 500])
                self.mem.update(zip(part, np.asarray(self.inner.encode(list(part.values())), dtype=np.float32)))
                if len(todo) > 500:
                    self.save()
        elif new:
            one = dict(zip(new, self.inner.encode(list(new.values()))))
            return np.array([one.get(k, self.mem.get(k)) for k in keys], dtype=np.float32)
        return np.array([self.mem[k] for k in keys], dtype=np.float32)

    def save(self):
        if len(self.mem) == self._saved:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part.npz")
        np.savez(part, **self.mem)
        os.replace(part, self.path)     # a run stopped while saving keeps the older file
        self._saved = len(self.mem)


def load_core(app, dataset, say=lambda *_: None):
    """Law, judgments, the synthetic matters, house style, lawyers and conflicts. Returns what OCR and quarantine did."""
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
        chunks = []
        for r in (r for r in rows if r["matter"] == matter):
            p = syn / "matters" / matter / r["file"]
            doc = read_doc(p)
            if doc.how not in ("text", "pdf text") or doc.hidden:
                scans.append({"file": p.name, "read_with": doc.how, "characters": len(doc.text.strip()), "invisible_characters_set_aside": len(doc.hidden)})
            chunks += make_chunks(matter, p.name.replace(".", "_"), doc.text, superseded=r["superseded"] == "true", doc_title=p.stem, flagged=bool(doc.hidden), paper=r)
        app.add_matter(matter, team, chunks)
        say(f"  matter: {matter}")
    for a, b in cfg["conflicts"]:
        app.gate.add_conflict(a, b)
    styles = syn / "closed_matter_styles.json"
    for s in json.loads(styles.read_text(encoding="utf-8")) if styles.exists() else []:
        app.add_style(s["matter"], s["team"], s["note"], s["approved_by"])
        for other in s.get("conflicts_with", []):
            app.gate.add_conflict(s["matter"], other)
    for u in cfg["users"]:
        app.gate.add_user(u["user"], u["team"])
        for m in u["matters"]:
            app.gate.grant(u["user"], m)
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
    for u in users["users"]:
        app.gate.add_user(u["user"], u["team"])
        for m in u["matters"]:
            app.gate.grant(u["user"], m)
