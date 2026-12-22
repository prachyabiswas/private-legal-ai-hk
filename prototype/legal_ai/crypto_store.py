"""Per-matter encrypted store. One key per matter; deleting the key is the erasure (R2)."""
import base64
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
from cryptography.fernet import Fernet


class MatterStore:
    """Keeps no decrypted copy. The only plaintext in memory is the search index in App, dropped on erasure."""

    def __init__(self, root):
        self.data = Path(root) / "data"
        self.keys = Path(root) / "keys"  # in production: a separate device or HSM, not the same disk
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
