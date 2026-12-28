"""Audit log. Stores numbers, keyed fingerprints and metadata only, never client text or client file names (R2 + R4).

Each record has a number, the hash of the record before it, and a signature made with a key from the key folder. The number and
the hash of the last record are kept in the key folder too. So the log cannot be cut, rewritten or deleted without being noticed
by anyone who does not also control the key folder. The numbers go on after a cut, so the gap stays in the log for good."""

import hashlib
import json
import os
import threading
import time
from pathlib import Path

START = "0" * 64


def sha(s):
    return hashlib.sha256(s.encode("utf-8") if isinstance(s, str) else s).hexdigest()


def _hash(rec):
    return sha(json.dumps({k: v for k, v in rec.items() if k not in ("hash", "sig")}, sort_keys=True, ensure_ascii=False))


class Audit:
    def __init__(self, path, keys, lock=None):
        """`keys` is the key folder. `notes` says in plain words what happened if the program stopped or a backup was opened.
        `damage` counts what is missing or changed. It stays in the key folder, so new records and restarts do not hide it."""
        self.path, self.keys, self.place, self.notes = Path(path), keys, os.path.normcase(str(Path(path).parent)), []
        self._lock = lock or threading.RLock()  # without it, concurrent requests fork the chain
        end = keys.log_end(self.place)
        self._mend_last_line()
        good, missing, changed = self._look(end["number"] if end else None)
        newest = max(good, default=0)
        if not end and good:
            self.notes.append(
                f"this log is new in this place: a copy, such as a backup that was moved. It has {len(good)} records, the last one from "
                f"{_day(good[newest])}. If any came after that, it cannot be checked here. The log it was copied from is not touched"
            )
        elif end and end.get("backup"):
            self.notes.append(
                f"this is the log of a backup made on {_day(end['backup'])}, with {len(good)} records. New records go into this copy, and the main log is not touched"
            )
        if end and newest > end["number"]:
            self.notes.append(
                "the program had stopped after it wrote a record and before it saved the number of that record. The record is complete and stays"
            )
        if end and end["number"] in good and good[end["number"]]["hash"] != end["hash"]:
            changed = max(changed, 1)  # a real log, but not the one that was here
        self.damage = (end or {}).get("damage")
        self.number, self.last = (
            (newest, good[newest]["hash"])
            if good and (not end or newest > end["number"])
            else (end["number"], end["hash"])
            if end
            else (0, START)
        )
        self._save_end()
        old = self.damage or {"missing": 0, "changed": 0}
        if missing > old["missing"] or changed > old["changed"]:
            self.damage = {
                "missing": max(missing, old["missing"]),
                "changed": max(changed, old["changed"]),
                "since": old.get("since", time.time()),
            }
            self.append(user="system", matter=None, outcome="log_damaged", missing=self.damage["missing"], changed=self.damage["changed"])

    # ---- reading ------------------------------------------------------------------------------------------------
    def _lines(self):
        """The full lines, and what comes after the last line break."""
        *lines, rest = (self.path.read_bytes() if self.path.exists() else b"").split(b"\n")
        return [x for x in lines if x.strip()], rest

    @staticmethod
    def _parse(line):
        try:
            rec = json.loads(line)
        except ValueError:  # also bytes that are no text
            return None
        return rec if isinstance(rec, dict) else None

    def _mend_last_line(self):
        rest = self._lines()[1]
        if self._parse(rest):  # only its line break is missing
            with self.path.open("ab") as f:
                f.write(b"\n")
        elif rest:
            with self.path.open("r+b") as f:
                f.truncate(self.path.stat().st_size - len(rest))
            self.notes.append(
                "the program had stopped in the middle of a record, such as in a power cut. That half line was never a complete record and is removed"
            )

    def signed(self, rec):
        return bool(rec) and rec.get("hash") == _hash(rec) and rec.get("sig") == self.keys.fingerprint("log record", rec["hash"])

    def _look(self, number=None):
        """({number: record}, how many are missing, how many were changed). `number` is the last one that must be there."""
        good, changed, before = {}, 0, None
        for rec in map(self._parse, self._lines()[0]):
            if (
                not self.signed(rec)
                or before
                and (rec["n"] <= before["n"] or rec["n"] == before["n"] + 1 and rec["prev"] != before["hash"])
            ):
                changed += 1
            else:
                good[rec["n"]] = before = rec
        return good, max(0, max(number or 0, max(good, default=0)) - len(good) - changed), changed

    def records(self):
        return [r for r in map(self._parse, self._lines()[0]) if r]

    def verify(self):
        """True if nothing is missing or changed, now and at any earlier start."""
        with self._lock:
            good, missing, changed = self._look(self.number)
            return not self.damage and not missing and not changed and (not self.number or good[self.number]["hash"] == self.last)

    def warning(self):
        """One sentence for the partner, or None."""
        if self.verify():
            return None
        _, missing, changed = self._look(self.number)
        was = self.damage or {"missing": 0, "changed": 0, "since": time.time()}
        missing, changed = max(missing, was["missing"]), max(changed, was["changed"])

        def many(n, what):
            return (
                f"{n} record{' is' if n == 1 else 's are'} missing"
                if what == "missing"
                else f"{n} record{' was' if n == 1 else 's were'} changed or moved"
            )

        said = (
            " and ".join(many(n, what) for n, what in ((missing, "missing"), (changed, "changed")) if n)
            or "it does not end with the last record that was written"
        )
        return f"the audit log was changed from outside: {said}. First noticed on {_day(was['since'])}. This warning stays"

    # ---- writing ------------------------------------------------------------------------------------------------
    def _save_end(self):
        self.keys.save_log_end(self.place, self.end())

    def end(self):
        return {"number": self.number, "hash": self.last, "damage": self.damage}

    def append(self, **event):
        with self._lock:
            rec = {"n": self.number + 1, "ts": time.time(), "prev": self.last, **event}
            rec["hash"] = _hash(rec)
            rec["sig"] = self.keys.fingerprint("log record", rec["hash"])
            size = self.path.stat().st_size if self.path.exists() else 0
            try:
                with self.path.open("ab") as f:
                    f.write(json.dumps(rec, ensure_ascii=False).encode() + b"\n")
                    f.flush()
                    os.fsync(
                        f.fileno()
                    )  # first the record, then its number. After a power cut there is one record too many, never one too few
            except OSError:  # the disk is full: no half line stays
                with self.path.open("r+b") as f:
                    f.truncate(size)
                raise
            self.number, self.last = rec["n"], rec["hash"]
            self._save_end()
            return rec

    def reconstruct(self, record_hash):
        """The full record of one request (a hash prefix is enough), plus whether its matter was erased later."""
        recs = self.records()
        found = [r for r in recs if str(r.get("hash")).startswith(record_hash)]
        if len(found) != 1:
            raise KeyError(f"{len(found)} audit records match {record_hash!r}")
        r = found[0]
        gone = [x["ts"] for x in recs if x.get("outcome") == "revoked" and x.get("matter") == r.get("matter") and x["ts"] >= r["ts"]]
        return {
            **r,
            "record_valid": self.signed(r),
            "chain_valid": self.verify(),
            "matter_revoked": bool(gone),
            "matter_revoked_ts": gone[0] if gone else None,
        }


def _day(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t["ts"] if isinstance(t, dict) else t))
