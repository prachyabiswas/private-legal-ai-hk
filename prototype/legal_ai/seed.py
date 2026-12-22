"""Loads the dataset folder into an App. Used by demo.py and by the dataset's smoke test and benchmark."""
import csv
import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np

from .ingest import make_authority_chunks, make_chunks


def read_doc(path):
    """Text of a .txt, .pdf or image file, and how it was read. Needs no network."""
    path, ext = Path(path), Path(path).suffix.lower()
    if ext == ".txt":
        return path.read_text(encoding="utf-8"), "text"
    if ext == ".pdf":
        try:
            return subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout, "pdftotext"
        except (FileNotFoundError, subprocess.CalledProcessError):
            from pypdf import PdfReader
            return "\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages), "pypdf"
    try:
        from rapidocr_onnxruntime import RapidOCR
        result, _ = RapidOCR()(str(path))
        return "\n".join(line[1] for line in result or []), "rapidocr"
    except ImportError:
        pass
    try:
        import pytesseract
        from PIL import Image
        langs = "+".join(x for x in ("eng", "chi_tra") if x in pytesseract.get_languages())
        return pytesseract.image_to_string(Image.open(path), lang=langs or None), f"tesseract ({langs})"
    except (ImportError, OSError):
        return "", "NOT READ: install rapidocr-onnxruntime, or Tesseract with pytesseract"


class DiskCache:
    """Remembers embeddings between runs. Only for this public and fictional dataset, never for client files."""
    def __init__(self, embedder, folder):
        self.inner, self.name = embedder, embedder.name
        self.path = Path(folder) / f"embeddings-{hashlib.sha256(self.name.encode()).hexdigest()[:10]}.npz"
        self.mem = dict(np.load(self.path)) if self.path.exists() else {}

    def encode(self, texts):
        keys = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
        new = {k: t for k, t in zip(keys, texts) if k not in self.mem}
        if len(new) > 1:                # questions come one at a time and are not worth keeping
            self.mem.update(zip(new, np.asarray(self.inner.encode(list(new.values())), dtype=np.float32)))
        elif new:
            one = dict(zip(new, self.inner.encode(list(new.values()))))
            return np.array([one.get(k, self.mem.get(k)) for k in keys], dtype=np.float32)
        return np.array([self.mem[k] for k in keys], dtype=np.float32)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(self.path, **self.mem)


def load_core(app, dataset, say=lambda *_: None):
    """Law, the seven synthetic matters, house style, lawyers and conflicts. Returns the list of OCR results."""
    root, syn = Path(dataset), Path(dataset) / "synthetic"
    for f in sorted((root / "real" / "authority").glob("cap*.txt")):
        app.add_authority(make_authority_chunks(f.stem, read_doc(f)[0]))
        say(f"  law: {f.stem}")
    cfg = json.loads((syn / "users.json").read_text(encoding="utf-8"))
    rows = list(csv.DictReader((syn / "manifest.csv").open(encoding="utf-8")))
    scans = []
    for matter, team in cfg["matters"].items():
        chunks = []
        for r in (r for r in rows if r["matter"] == matter):
            p = syn / "matters" / matter / r["file"]
            text, how = read_doc(p)
            if p.suffix == ".png":
                scans.append({"file": p.name, "read_with": how, "characters": len(text.strip())})
            chunks += make_chunks(matter, p.name.replace(".", "_"), text, superseded=r["superseded"] == "true", doc_title=p.stem)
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
            matter, Path(f).stem, read_doc(root / "real" / "cuad_contracts" / f)[0], doc_title=Path(f).stem)])
        say(f"  scale matter: {matter}")
    for u in users["users"]:
        app.gate.add_user(u["user"], u["team"])
        for m in u["matters"]:
            app.gate.grant(u["user"], m)
