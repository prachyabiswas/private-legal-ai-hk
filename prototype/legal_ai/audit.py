"""Hash-chained audit log. Stores numbers, keyed fingerprints and metadata only, never client text or client file names (R2 + R4)."""
import hashlib
import json
import threading
import time
from pathlib import Path


def sha(s):
    return hashlib.sha256(s.encode("utf-8") if isinstance(s, str) else s).hexdigest()


class Audit:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()   # without it, concurrent requests fork the chain
        recs = self.records()
        self.last = recs[-1]["hash"] if recs else "0" * 64

    def append(self, **event):
        with self._lock:
            rec = {"ts": time.time(), "prev": self.last, **event}
            rec["hash"] = sha(json.dumps(rec, sort_keys=True, ensure_ascii=False))
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.last = rec["hash"]
            return rec

    def records(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def verify(self):
        prev = "0" * 64
        for rec in self.records():
            h = rec.pop("hash")
            if rec["prev"] != prev or sha(json.dumps(rec, sort_keys=True, ensure_ascii=False)) != h:
                return False
            prev = h
        return prev == self.last        # also catches lines cut off the end while the system is running

    def reconstruct(self, record_hash):
        """The full record of one request (a hash prefix is enough), plus whether its matter was erased later."""
        recs = self.records()
        found = [r for r in recs if r["hash"].startswith(record_hash)]
        if len(found) != 1:
            raise KeyError(f"{len(found)} audit records match {record_hash!r}")
        r = found[0]
        gone = [x["ts"] for x in recs if x.get("outcome") == "revoked" and x.get("matter") == r.get("matter") and x["ts"] >= r["ts"]]
        return {**r, "chain_valid": self.verify(), "matter_revoked": bool(gone), "matter_revoked_ts": gone[0] if gone else None}
