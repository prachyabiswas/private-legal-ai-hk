"""Per-matter encrypted store and the key folder (R2).

Each matter has its own key. All those keys are in one file of the run folder, locked with the master key, which is only in the
key folder. A withdrawal makes a new master key, locks the other keys with it and destroys the old one, so a copy of the run
folder from before the withdrawal opens nothing any more."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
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
    if not apart(run, keys):
        raise UnsafeFolder(f"the run folder and the key folder must be apart, such as {Path.home() / 'legal-ai-demo'} and {Path.home() / 'legal-ai-keys'}")
    return run, keys


def apart(a, b):
    return not _inside(a, b) and not _inside(b, a)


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


class OldBackup(RuntimeError):
    pass


class UnfinishedElsewhere(RuntimeError):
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
        secret = self.folder / "fingerprint.key"    # stays after a withdrawal, so that the firm can still compare its own file
        if not secret.exists():
            write_whole(secret, secrets.token_bytes(32))
        self._secret = secret.read_bytes()
        self._ends_file = self.folder / "log-ends.json"
        self._ends = json.loads(self._ends_file.read_text(encoding="utf-8")) if self._ends_file.exists() else {}

    def fingerprint(self, kind, text):
        """Stands for a text in the log. Without the key nobody can test a guess, as they could with a plain hash."""
        return hmac.new(self._secret, f"{kind}\0{text}".encode(), hashlib.sha256).hexdigest()

    def log_end(self, run_folder):
        """Number and hash of the last log record of this run folder. None for a folder that was never used."""
        return self._ends.get(run_folder)

    def save_log_end(self, run_folder, end):
        self._ends[run_folder] = end
        write_whole(self._ends_file, json.dumps(self._ends, ensure_ascii=False, indent=1).encode())

    def close(self):
        self._lock.close()

    def load(self):
        return json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}

    def save(self, state):
        write_whole(self.file, json.dumps(state, ensure_ascii=False, indent=1).encode())

    def masters(self):
        """{file: Fernet}. There is one, or two if a withdrawal was cut off."""
        out = {}
        for p in sorted(self.folder.glob("master-*.key")):
            try:
                out[p] = Fernet(p.read_bytes())
            except ValueError:                  # it was being destroyed
                pass
        return out

    def new_master(self):
        path = self.folder / f"master-{secrets.token_hex(6)}.key"
        write_whole(path, Fernet.generate_key())
        return path

    def destroy_masters(self, but):
        for p in [p for p in self.folder.glob("master-*.key") if p != but]:
            with p.open("r+b") as f:            # best effort; SSD wear-levelling is why keys belong on their own device
                f.write(b"\0" * p.stat().st_size)
                f.flush()
                os.fsync(f.fileno())
            p.unlink()
        for p in self.folder.glob("*.part"):
            p.unlink()


class MatterStore:
    """Keeps no decrypted copy. The only plaintext in memory is the search index in App, dropped on erasure."""

    def __init__(self, root, key_folder):
        self.root, self.data, self.ring, self.key_folder = Path(root), Path(root) / "data", Path(root) / "matter-keys.enc", key_folder
        masters = key_folder.masters()
        if self.ring.exists():
            self.master = next((p for p, f in masters.items() if self._opens(f)), None)
            if not self.master:
                raise OldBackup(f"nothing in {self.root} can be opened. It is from before the last withdrawal, or it belongs to another key folder. "
                                "Use the backup that was made after that withdrawal, or a new folder")
        else:
            self.master = next(iter(masters), None) or key_folder.new_master()
        self.data.mkdir(parents=True, exist_ok=True)

    def _opens(self, master):
        try:
            return bool(master.decrypt(self.ring.read_bytes()))
        except InvalidToken:
            return False

    def _keys(self):
        """The key of each matter. Read again each time, so nothing stays in memory after a withdrawal."""
        return json.loads(Fernet(self.master.read_bytes()).decrypt(self.ring.read_bytes())) if self.ring.exists() else {}

    def _lock_keys(self, keys, master):
        write_whole(self.ring, Fernet(master.read_bytes()).encrypt(json.dumps(keys).encode()))
        self.master = master

    def _fernet(self, matter):
        key = self._keys().get(matter)
        if not key:
            raise KeyError(f"key for {matter} does not exist (erased or never created)")
        return Fernet(key)

    def matters(self):
        """Every matter that has a key."""
        return set(self._keys())

    def key_of(self, matter):
        """The key itself, so that the search after a withdrawal can look for it. Empty if it is gone."""
        return self._keys().get(matter, "").encode()

    def create(self, matter):
        """A matter that is loaded again keeps its key, so a stop between the key and the files loses nothing."""
        keys = self._keys()
        if matter not in keys:
            self._lock_keys({**keys, matter: Fernet.generate_key().decode()}, self.master)

    def _file(self, matter, part):
        return self.data / f"{matter}{part and '.' + part}.enc"

    def save(self, matter, chunks, vecs, part="", **more):
        """`part` keeps the style note apart from the papers. `more` is saved with them, such as what they were made from."""
        vecs = np.asarray(vecs, dtype=np.float32)
        blob = json.dumps({"chunks": chunks, "shape": vecs.shape, "vecs": base64.b64encode(vecs.tobytes()).decode(), **more},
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

    def seal(self, matter, what):
        """Adds one question with its answer, under the key of the matter. Returns its number for the log."""
        number = secrets.token_hex(8)
        token = self._fernet(matter).encrypt(json.dumps({"id": number, **what}, ensure_ascii=False).encode())
        with self._file(matter, "asked").open("ab") as f:
            f.write(b"\n" + token + b"\n")          # the first line break ends a line that was cut off by a stop
        return number

    def sealed(self, matter):
        f, out = self._fernet(matter), []
        path = self._file(matter, "asked")
        for line in path.read_bytes().split() if path.exists() else []:
            try:
                out.append(json.loads(f.decrypt(line)))
            except InvalidToken:                    # cut off by a stop
                pass
        return out

    def blob_sha256(self, matter):
        p = self.data / f"{matter}.enc"
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

    def erase(self, matter):
        """Crypto-shred: the keys first (that alone makes every older backup unreadable), then the data. At each moment there is
        a master key that opens the keys of the other matters, and running it again after a stop is safe."""
        others = {m: k for m, k in self._keys().items() if m != matter}
        self._lock_keys(others, self.key_folder.new_master())
        self.key_folder.destroy_masters(but=self.master)
        for p in [*self.data.glob(f"{matter}.*"), *self.root.glob("*.part"), *self.data.glob("*.part")]:
            p.unlink()

    def copy_to(self, folder):
        """Copies the locked keys, the matters, the log and the certificates, and opens each matter from the copy."""
        files = [self.ring, *self.data.glob("*.enc"), *self.root.glob("audit.jsonl"), *(self.root / "certificates").glob("*.txt")]
        for p in files:
            to = folder / p.relative_to(self.root)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, to)
            with to.open("r+b") as f:
                os.fsync(f.fileno())
        copy = MatterStore(folder, self.key_folder)
        for p in copy.data.glob("*.enc"):
            matter, _, part = p.stem.partition(".")
            copy.sealed(matter) if part == "asked" else copy.load(matter, part)
        return len(copy.matters())
