"""Per-matter encrypted store and the key folder. One key per matter; deleting the key is the erasure (R2)."""
import base64
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
from cryptography.fernet import Fernet, InvalidToken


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


def write_whole(path, data):
    """After a stop there is the old file or the new one, never half of one."""
    part = path.with_name(path.name + ".part")
    with part.open("wb") as f:
        os.chmod(part, 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    for wait in (.05, .1, .2, .4, 0):
        try:
            return os.replace(part, path)
        except PermissionError:                 # on Windows a virus scanner can hold a file for a moment
            if not wait:
                raise
            time.sleep(wait)


class FolderInUse(RuntimeError):
    pass


class KeyFolder:
    """Stands for the key device, which is never in a backup. Besides the keys it holds the saved access and the withdrawn
    list, so an older copy of the run folder cannot bring a withdrawn matter or an old access right back."""

    def __init__(self, folder):
        self.folder, self.file = Path(folder), Path(folder) / "access.json"
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = (self.folder / "in-use").open("a+b")
        try:                                    # a second program would save its older list over this one
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lock.close()
            raise FolderInUse(f"another program is using the key folder {self.folder}. Close it first") from None

    def close(self):
        self._lock.close()

    def load(self):
        return json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}

    def save(self, state):
        write_whole(self.file, json.dumps(state, ensure_ascii=False, indent=1).encode())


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

    def matters(self):
        """Every matter that has a key."""
        return {p.stem for p in self.keys.glob("*.key")}

    def key_of(self, matter):
        """The key itself, so that the search after a withdrawal can look for it. Empty if it is gone."""
        kp = self.keys / f"{matter}.key"
        return kp.read_bytes() if kp.exists() else b""

    def create(self, matter):
        """A matter that is loaded again keeps its key, so a stop between the key and the files loses nothing."""
        if matter not in self.matters():
            write_whole(self.keys / f"{matter}.key", Fernet.generate_key())

    def _file(self, matter, part):
        return self.data / f"{matter}{part and '.' + part}.enc"

    def save(self, matter, chunks, vecs, part="", made=None):
        """`part` keeps the style note apart from the papers. `made` says what the passages were made from (seed.py)."""
        vecs = np.asarray(vecs, dtype=np.float32)
        blob = json.dumps({"chunks": chunks, "shape": vecs.shape, "vecs": base64.b64encode(vecs.tobytes()).decode(), "made": made},
                          ensure_ascii=False).encode()
        write_whole(self._file(matter, part), self._fernet(matter).encrypt(blob))

    def load(self, matter, part=""):
        f = self._fernet(matter)  # raises KeyError first if the key was erased
        m = json.loads(f.decrypt(self._file(matter, part).read_bytes()))
        m["vecs"] = np.frombuffer(base64.b64decode(m["vecs"]), dtype=np.float32).reshape(m.pop("shape"))
        return m

    def try_load(self, matter, part=""):
        """None if it is not there or does not open."""
        try:
            return self.load(matter, part)
        except (KeyError, FileNotFoundError, InvalidToken):
            return None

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
        for p in [*self.data.glob(f"{matter}.*"), *self.keys.glob("*.part")]:
            p.unlink()
        return time.perf_counter() - t0
