"""Orchestrator: gate -> retrieve (one matter + public law) -> LLM -> verify -> gate again -> audit."""
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from . import erase
from .audit import Audit, sha
from .crypto_store import KeyFolder, MatterStore, UnfinishedElsewhere, UnsafeFolder, apart, safe_folder, safe_folders, write_whole
from .gate import Gate, Withdrawn, number
from .ingest import norm
from .retrieve import CachedIndex, detect_authorities, fill, search_cached
from .verify import binding, standing, verify

PROMPT_VERSION = "v4"
NO_ANSWER = "No verifiable source found. I cannot answer this."
MATTER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")       # it is also a file name

TEAM_STYLES = {  # firm-wide templates: no client data, so erasing a matter never touches them
    "ma": "Corporate M&A: clause, risk, recommendation. Keep defined terms and amounts exactly as drafted.",
    "dr": "Dispute Resolution: date-ordered facts first, then issues. Mark pleaded facts as pleaded.",
    "emp": "Employment: separate statutory entitlements from contractual terms.",
    "ip": "IP: separate registered rights, licence terms and procedural deadlines.",
}


class App:
    def __init__(self, root, keys, embedder, generate, model_name="local-llm", reranker=None, forget_model=None, backups=None):
        """`root` is the run folder: encrypted matters and the log. `keys` is the key folder, with the saved access.
        generate(question, hits, style) -> {"claims": [{"text", "source", "quote"}]}
        forget_model() tells the model server to clear its memory and returns True if it did.
        `backups` is a folder that gets a new backup after each withdrawal, because the older ones do not open any more."""
        self.root, self.keys = safe_folders(root, keys)
        self.backups = self._safe_backup(backups, among=True) if backups else None
        self.key_folder, self.forget_model = KeyFolder(self.keys), forget_model
        self.gate, self._backup_due, self.last_backup = Gate(), False, None
        self.embedder, self.generate, self.model, self.reranker = embedder, generate, model_name, reranker
        self._lock = threading.RLock()  # every change of access or data, and every release of an answer, holds it
        self._index = {}                # (matter, include_superseded) -> CachedIndex, dropped on erasure
        self.authority = {"chunks": [], "vecs": []}     # vecs: one array per added file
        self._law, self._law_sha = None, sha("")
        self._styles = {}               # closed matter -> team
        self._seeded = []               # which first lists of lawyers were taken in
        try:
            state = self.key_folder.load()
            if state:
                self.gate.load(state)
                self._styles, self._seeded, self._backup_due = state["styles"], state["seeded"], state["backup_due"]
            cut_off = {m: Path(line["run_folder"]) for m, line in self.gate.withdrawn.items() if not line["finished"]}
            for folder in cut_off.values():     # a new master key made here would lock the matters there for good
                if folder != self.root and (folder / "matter-keys.enc").exists():
                    raise UnfinishedElsewhere(f"a withdrawal was cut off in {folder}. Start with that run folder first, so that it is finished")
            self.store, self.audit = MatterStore(self.root, self.key_folder), Audit(self.root / "audit.jsonl")
            for m in cut_off:
                self._finish(m, stopped=True)
            self._backup_after_withdrawal()
        except BaseException:
            self.close()
            raise

    def close(self):
        """Lets another program use the key folder."""
        self.key_folder.close()

    def _save(self):
        self.key_folder.save({**self.gate.dump(), "styles": self._styles, "seeded": self._seeded, "backup_due": self._backup_due})

    # ---- loading -------------------------------------------------------------------------------------------------
    @staticmethod
    def _encode(chunks, encode):
        return np.asarray(encode([c["text"] for c in chunks]), dtype=np.float32) if chunks else np.zeros((0, 1), np.float32)

    def add_authority(self, chunks):
        vecs = self._encode(chunks, getattr(self.embedder, "encode_law", self.embedder.encode))    # only the law may go to the cache
        with self._lock:
            self.authority["chunks"] += chunks
            self.authority["vecs"].append(vecs)
            self._law = None

    def intake(self, matter):
        """Every file and every style note passes here first. A withdrawn matter is refused in any spelling, and logged."""
        with self._lock:
            try:
                self.gate.refuse_withdrawn(matter)
            except Withdrawn:
                self.audit.append(user="system", matter=next(m for m in self.gate.withdrawn if number(m) == number(matter)), outcome="intake_refused")
                raise
            if not MATTER_RE.fullmatch(matter):
                raise ValueError("a matter number has only letters, digits, - and _")
            twin = [m for m in self._matters() if m != matter and number(m) == number(matter)]
            if twin:
                raise ValueError(f"this matter is already here as {twin[0]}")

    def _matters(self):
        return {*self.gate.team_of, *self._styles, *self.store.matters()}

    def holds(self, matter, made, part=""):
        """True if this matter was already made from the same files, by an earlier start."""
        with self._lock:
            if part == "style" and matter not in self._styles or not part and matter not in self.gate.team_of:
                return False
            return (self.store.try_load(matter, part) or {}).get("made") == made

    def add_matter(self, matter, team, chunks, made=None):
        self.intake(matter)
        vecs = self._encode(chunks, self.embedder.encode)
        with self._lock:
            self.intake(matter)         # it may have been withdrawn in the meantime
            self.store.create(matter)
            self.store.save(matter, chunks, vecs, made=made)
            self.gate.add_matter(matter, team)
            self._forget(matter)
            self._save()

    def seed_access(self, name, users, conflicts=()):
        """The first lawyers and conflicts. Taken in once: afterwards the saved access counts, so that a restart does not
        bring back the access of a lawyer who moved or left."""
        with self._lock:
            if name in self._seeded:
                return
            for a, b in conflicts:
                self.gate.add_conflict(a, b)
            for u in users:
                self.gate.add_user(u["user"], u["team"])
                for m in u["matters"]:
                    if m not in self.gate.withdrawn:
                        self.gate.grant(u["user"], m)
            self._seeded.append(name)
            self._save()

    def add_style(self, matter, team, note, approved_by, made=None):
        """House style learned from a CLOSED matter (R1). It sits under that matter's own key, so withdrawing the
        matter also removes what was learned from it (R2). A partner approves each note; amounts are refused."""
        if re.search(r"\d{1,3}(,\d{3})+|\d{5,}", note):
            raise ValueError("a style note must not contain amounts or other client facts")
        with self._lock:
            self.intake(matter)
            self.store.create(matter)
            self.store.save(matter, [{"matter": matter, "note": note}], np.zeros((0, 1), np.float32), "style", made)
            self._styles[matter] = team
            self._save()
            self.audit.append(user=approved_by, matter=matter, outcome="style_approved")

    # ---- reading ------------------------------------------------------------------------------------------------
    def _forget(self, matter):
        for flag in (False, True):
            self._index.pop((matter, flag), None)

    def _matter_index(self, matter, include_superseded):
        key = (matter, include_superseded)
        with self._lock:                # so an erasure cannot be undone by a request that is still loading
            if key not in self._index:
                m = self.store.load(matter)
                keep = [i for i, c in enumerate(m["chunks"]) if include_superseded or not c["superseded"]]
                self._index[key] = CachedIndex([m["chunks"][i] for i in keep], m["vecs"][keep])
            return self._index[key]

    def _law_index(self):
        with self._lock:
            if self._law is None:
                ch = self.authority["chunks"]
                v = np.concatenate(self.authority["vecs"]) if ch else np.zeros((0, 1), np.float32)
                caps = {c.get("cap", "") for c in ch}
                pick = {cap: [i for i, c in enumerate(ch) if c.get("cap", "") == cap] for cap in caps}
                self._law = {None: CachedIndex(ch, v)}
                self._law.update({cap: CachedIndex([ch[i] for i in ix], v[ix]) for cap, ix in pick.items() if cap})
                self._law_sha = sha("".join(sha(c["id"] + c["text"]) for c in ch))
            return self._law

    def _laws_held(self):
        """Chapters and neutral citations in the library."""
        return {k for k in self._law_index() if k}

    def _style_for(self, team, matter):
        with self._lock:
            used = [m for m, t in sorted(self._styles.items())
                    if t == team and frozenset((m, matter)) not in self.gate.conflicts][-2:]
            notes = [self.store.load(m, "style")["chunks"][0]["note"] for m in used]
        return "\n".join([TEAM_STYLES.get(team, "")] + notes).strip(), used

    def papers(self, user, matter):
        """The version list of one matter: what each paper is, who wrote it and whether it binds."""
        with self._lock:
            try:
                self.gate.check(user, matter)
            except PermissionError:
                self.audit.append(user=user, matter=matter, outcome="denied")
                raise
            first = {}
            for c in self.store.load(matter)["chunks"]:
                first.setdefault(c["doc"], c)
            self.audit.append(user=user, matter=matter, outcome="listed")
        return [{"doc": d, "version": c.get("paper_version"), "date": c["eff_from"], "author": c.get("author"),
                 "standing": standing(c), "binding": binding(c)} for d, c in first.items()]

    def retrieve(self, matter, question, top_matter=5, top_authority=3, include_superseded=False):
        def best(index, top, fetch):
            if top < 1:
                return []
            hits = search_cached(question, index, self.embedder, fetch if self.reranker else top)
            return self.reranker.rerank(question, hits, top) if self.reranker else hits

        most = 3 * top_matter               # as much text as `top_matter` full passages: a clause is often short
        hits = fill(best(self._matter_index(matter, include_superseded), most, max(20, most)), top_matter, 1500 * top_matter, most)
        law, named = self._law_index(), sorted(detect_authorities(question))
        if not named:
            return hits + best(law[None], top_authority, 12)
        # Only the chapters and cases named in the question. One that we do not hold gives nothing, so the system
        # refuses instead of answering from an unrelated ordinance or case. Several of them take turns.
        per_cap = [best(law[c], top_authority, 12) for c in named if c in law]
        return hits + [h for rank in zip(*(p + [None] * (top_authority - len(p)) for p in per_cap)) for h in rank if h][:max(top_authority, len(per_cap))]

    def check(self, user, matter, text, quote):
        """Puts one claim through the citation check, against every passage that holds the quote. None if it passes, or the reason."""
        who = {"user": user, "matter": matter, "q": sha(f"{text}|{quote}")}
        with self._lock:
            try:
                self.gate.check(user, matter)
            except PermissionError:
                self.audit.append(**who, outcome="denied")
                raise
            q, seen = norm(quote), {}
            for c in self._matter_index(matter, True).chunks + self.authority["chunks"]:
                if q and q in c["parent"]:
                    seen.setdefault(c["pid"], c)
            self.audit.append(**who, outcome="checked")
        why = "quote is not in the source"
        for c in seen.values():
            kept, dropped = verify({"claims": [{"text": text, "source": "S1", "quote": quote}]}, [c], self._laws_held())
            if kept:
                return None
            why = dropped[0]["why"]
        return why

    # ---- the request --------------------------------------------------------------------------------------------
    def ask(self, user, matter, question, include_superseded=False, top_matter=5, top_authority=3):
        who = {"user": user, "matter": matter, "q": sha(question)}
        try:
            with self._lock:
                self.gate.check(user, matter)   # one matter per request: no cross-matter or aggregate questions
                team, version = self.gate.users[user]["team"], self.store.blob_sha256(matter)
                style, styles_used = self._style_for(team, matter)
                self._matter_index(matter, include_superseded)
        except PermissionError:
            self.audit.append(**who, outcome="denied")
            raise
        try:
            hits = self.retrieve(matter, question, top_matter, top_authority, include_superseded)
            kept, dropped = verify(self.generate(question, hits, style), hits, self._laws_held())
        except Exception as e:                  # the model is down, or the matter was erased a moment ago
            self.audit.append(**who, outcome="error", error=type(e).__name__)
            raise

        with self._lock:                        # access may have changed while the model was writing
            still_ok = self.store.blob_sha256(matter) == version and all(m in self._styles for m in styles_used)
            try:
                self.gate.check(user, matter)
            except PermissionError:
                still_ok = False
            rec = self.audit.append(
                **who, outcome="withheld" if not still_ok else "answered" if kept else "refused",
                sources=[self._audit_source(c) for c in hits], cited=[self._audit_id(k["chunk"]) for k in kept] if still_ok else [],
                dropped=len(dropped),
                state={"team": team, "model": self.model, "prompt": PROMPT_VERSION, "embedder": getattr(self.embedder, "name", "?"),
                       "reranker": getattr(self.reranker, "model_name", None), "index": version, "law": self._law_sha,
                       "old_drafts": include_superseded, "style": [sha(m) for m in styles_used],
                       "answer": sha(str([k["text"] for k in kept]))})
            if not still_ok:
                raise PermissionError(f"access of {user} to {matter} ended during the request; the answer was withheld")
        out = {"answer": kept or None, "audit_hash": rec["hash"], "hits": hits, "dropped": dropped,
               "warnings": sorted({f"{h['doc']}: holds invisible text or text that looks like an instruction to the AI" for h in hits if h["flagged"]})}
        return out if kept else {**out, "message": NO_ANSWER}

    @staticmethod
    def _audit_id(chunk_id):
        """Public law is named in the log. A client passage is a hash, because file names can carry client names."""
        return chunk_id if chunk_id.startswith("PUBLIC-") else sha(chunk_id)[:24]

    def _audit_source(self, c):
        return {"chunk": self._audit_id(c["id"]), "sha": sha(c["parent"]), "kind": c["kind"], "version": c["eff_from"],
                "superseded": c["superseded"], "flagged": c["flagged"]}

    # ---- changes ------------------------------------------------------------------------------------------------
    def grant(self, user, matter):
        """Open a matter to a lawyer. Refused across a conflict, also with a matter from an earlier team."""
        with self._lock:
            try:
                self.gate.grant(user, matter)
            except PermissionError:
                self.audit.append(user=user, matter=matter, outcome="grant_refused")
                raise
            self._save()
            self.audit.append(user=user, matter=matter, outcome="granted")

    def move_team(self, user, team):
        with self._lock:
            self.gate.move_team(user, team)
            self._save()
            self.audit.append(user=user, matter=None, outcome="moved", team=team)

    def offboard(self, user):
        with self._lock:
            self.gate.offboard_user(user)
            self._save()
            self.audit.append(user=user, matter=None, outcome="left_firm")

    def revoke(self, matter):
        """Client withdraws a matter: access, key, encrypted data, memory and learned style go together. Returns the seconds."""
        with self._lock:
            line = next((m for m in self.gate.withdrawn if number(m) == number(matter)), None)
            if line and self.gate.withdrawn[line]["finished"]:
                raise ValueError(f"{line} was already withdrawn")
            name = line or next((m for m in self._matters() if number(m) == number(matter)), None)
            if not name:
                raise ValueError("there is no matter with this number")
            secs = self._finish(name)
            self._backup_after_withdrawal()
            return secs

    def _finish(self, matter, stopped=False):
        """The whole withdrawal. Each step may run twice: after a stop, the next start runs it again from the top."""
        start = time.perf_counter()
        papers, style = (self.store.try_load(matter, part) or {"chunks": [], "vecs": []} for part in ("", "style"))
        chunks = papers["chunks"] + style["chunks"]
        needles = erase.traces(chunks, papers["vecs"], self.store.key_of(matter))
        self.gate.withdraw(matter, {"time": time.time(), "finished": False, "run_folder": str(self.root), "papers": len({c["doc"] for c in papers["chunks"]}),
                                    "passages": len({c["pid"] for c in papers["chunks"]}), "style_notes": len(style["chunks"])})
        self._styles.pop(matter, None)
        self._save()                            # from here on it is withdrawn, also if the computer stops now
        self._forget(matter)
        if hasattr(self.embedder, "forget"):    # while its text can still be read
            self.embedder.forget([c["text"] for c in papers["chunks"]])
        self.store.erase(matter)
        for p in (self.root / "certificates").glob(f"{matter}.*"):     # of a try that was stopped
            p.unlink()
        cleared = self.forget_model() if self.forget_model else None
        folders = [self.root, self.keys] + ([self.embedder.folder] if hasattr(self.embedder, "folder") else [])
        looked, found = erase.search(folders, matter, needles, {"audit.jsonl": self._other_records(matter), "access.json": self._other_lines(matter)})
        others = self.store.matters()
        found += [f"in the files of {m}" for m in sorted(others) if any(
            c.get("matter") == matter for part in ("", "style") for c in (self.store.try_load(m, part) or {"chunks": []})["chunks"])]
        secs = time.perf_counter() - start
        rec = self.audit.append(user="system", matter=matter, outcome="revoked", seconds=round(secs, 4),
                                search={"files": looked, "found": len(found)}, model_memory_cleared=cleared)
        text = erase.certificate(matter, self.gate.withdrawn[matter], {
            "finished": rec["ts"], "seconds": secs, "stopped": stopped, "model_memory_cleared": cleared, "looked": looked, "found": found,
            "traces": bool(chunks), "others": len(others), "hash": rec["hash"]})
        (self.root / "certificates").mkdir(exist_ok=True)
        write_whole(self.root / "certificates" / f"{matter}.txt", text.encode())
        self.gate.withdrawn[matter]["finished"] = self._backup_due = True
        self.gate.withdrawn[matter].pop("run_folder", None)
        self._save()
        return secs

    # ---- backups -------------------------------------------------------------------------------------------------
    def _safe_backup(self, folder, among=False):
        """`among`: this folder holds many backups. The run folder may be one of them, after a restore."""
        folder = safe_folder(folder, "backup folder", "legal-ai-backup")
        if not apart(folder / "new" if among else folder, self.root) or not apart(folder, self.keys):
            raise UnsafeFolder(f"the backup folder must be apart from the run folder and the key folder, such as {Path.home() / 'legal-ai-backup'}")
        return folder

    def backup(self, folder):
        """A copy of the run folder, never of the keys. It is there in full and opens, or it is not there at all."""
        with self._lock:
            folder = self._safe_backup(folder)
            if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
                raise ValueError(f"the backup needs a new or empty folder: {folder}")
            part = folder.with_name(folder.name + ".part")
            if part.exists():                   # of a try that was stopped
                shutil.rmtree(part)
            part.mkdir(parents=True)
            matters = self.store.copy_to(part)
            if folder.exists():
                folder.rmdir()
            os.rename(part, folder)
            self.audit.append(user="system", matter=None, outcome="backup", matters=matters)
        return folder

    def _backup_after_withdrawal(self):
        """The older backups open nothing any more. If this one fails, the withdrawal still counts and the next start tries again."""
        self.last_backup = None
        if not self._backup_due or not self.backups:
            return
        name, n = time.strftime("after-withdrawal-%Y%m%d-%H%M%S"), 1
        while (folder := self.backups / (name if n == 1 else f"{name}-{n}")).exists():
            n += 1
        try:
            made = self.backup(folder)
        except (OSError, ValueError) as e:
            self.audit.append(user="system", matter=None, outcome="backup_failed", error=type(e).__name__)
            return
        self.last_backup, self._backup_due = made, False
        self._save()

    @staticmethod
    def _other_records(matter):
        """The log without the records of this matter, which stay on purpose."""
        return lambda raw: b"\n".join(x for x in raw.splitlines() if x.strip() and json.loads(x).get("matter") != matter)

    @staticmethod
    def _other_lines(matter):
        """The saved access without the line of this matter in the withdrawn list."""
        def rest(raw):
            state = json.loads(raw)
            state["withdrawn"].pop(matter)
            return json.dumps(state).encode()
        return rest

    def certificate(self, matter):
        """The deletion certificate of a withdrawn matter."""
        name = next((m for m in self.gate.withdrawn if number(m) == number(matter)), None)
        if not name:
            raise ValueError("this matter was not withdrawn")
        return (self.root / "certificates" / f"{name}.txt").read_text(encoding="utf-8")

    def reconstruct(self, record_hash):
        """What a partner sees later. Each source is checked against the text still held in the office."""
        rec = self.audit.reconstruct(record_hash)
        with self._lock:
            held = {c["id"]: c for c in self.authority["chunks"]}
            if not rec["matter_revoked"] and rec["matter"] in self.gate.team_of:
                held.update({self._audit_id(c["id"]): c for c in self.store.load(rec["matter"])["chunks"]})
        for s in rec.get("sources", []):
            c = held.get(s["chunk"])
            s["check"] = "erased" if c is None and rec["matter_revoked"] else "missing" if c is None else \
                "text unchanged" if sha(c["parent"]) == s["sha"] else "TEXT CHANGED"
            if c:
                s["name"] = c["id"]
        return rec
