"""Per-matter encrypted store. One key per matter; deleting the key is the erasure (R2)."""
import base64
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
from cryptography.fernet import Fernet


REPO = Path(__file__).resolve().parents[2]


class UnsafeFolder(ValueError):
    pass


def _inside(path, folder):
    path, folder = (Path(os.path.normcase(p)) for p in (path, folder))
    return path == folder or folder in path.parents


def safe_folder(path, what, instead):
    """The real place of this folder. Refused inside this repo or OneDrive: keys saved there would be copied to the cloud,
    and OneDrive could bring back a key that was destroyed. Nothing is created here."""
    path = Path(path).expanduser().resolve()
    cloud = [Path(v).resolve() for k, v in os.environ.items() if k.upper().startswith("ONEDRIVE") and v.strip()]
    if any(part.lower().startswith("onedrive") for part in path.parts) or any(_inside(path, c) for c in cloud):
        where = "inside OneDrive"
    elif _inside(path, REPO):
        where = "inside this repo"
    else:
        return path
    raise UnsafeFolder(f"the {what} is {where}: {path}. Use a folder outside both, such as {Path.home() / instead}")


def safe_folders(run, keys):
    """Both folders, or an error. A copy of the run folder must never hold the keys."""
    run, keys = safe_folder(run, "run folder", "legal-ai-demo"), safe_folder(keys, "key folder", "legal-ai-keys")
    if _inside(keys, run) or _inside(run, keys):
        raise UnsafeFolder(f"the run folder and the key folder must be apart, such as {Path.home() / 'legal-ai-demo'} and {Path.home() / 'legal-ai-keys'}")
    return run, keys


class MatterStore:
    """Keeps no decrypted copy. The only plaintext in memory is the search index in App, dropped on erasure."""

    def __init__(self, root, keys):
        self.data, self.keys = Path(root) / "data", Path(keys)      # in production the keys are on a separate device or HSM
        self.data.mkdir(parents=True, exist_ok=True)
        self.keys.mkdir(parents=True, exist_ok=True)

    def _fernet(self, matter):
        kp = self.keys / f"{matter}.key"
        if not kp.exists():
            raise KeyError(f"key for {matter} does not exist (erased or never created)")
        return Fernet(kp.read_bytes())

    def create(self, matter):
        kp = self.keys / f"{matter}.key"
        kp.write_bytes(Fernet.generate_key())
        os.chmod(kp, 0o600)

    def save(self, matter, chunks, vecs):
        vecs = np.asarray(vecs, dtype=np.float32)
        blob = json.dumps({"chunks": chunks, "shape": vecs.shape, "vecs": base64.b64encode(vecs.tobytes()).decode()},
                          ensure_ascii=False).encode()
        (self.data / f"{matter}.enc").write_bytes(self._fernet(matter).encrypt(blob))

    def load(self, matter):
        f = self._fernet(matter)  # raises KeyError first if the key was erased
        m = json.loads(f.decrypt((self.data / f"{matter}.enc").read_bytes()))
        m["vecs"] = np.frombuffer(base64.b64decode(m["vecs"]), dtype=np.float32).reshape(m.pop("shape"))
        return m

    def blob_sha256(self, matter):
        p = self.data / f"{matter}.enc"
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

    def erase(self, matter):
        """Crypto-shred: the key first (that alone makes every backup copy unreadable), then the data."""
        t0 = time.perf_counter()
        kp = self.keys / f"{matter}.key"
        if kp.exists():
            kp.write_bytes(b"\0" * kp.stat().st_size)  # best effort; SSD wear-levelling is why keys belong off-box
            kp.unlink()
        (self.data / f"{matter}.enc").unlink(missing_ok=True)
        return time.perf_counter() - t0
