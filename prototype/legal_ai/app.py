"""Orchestrator: gate -> retrieve (one matter + public law) -> LLM -> verify -> gate again -> audit."""
import re
import threading

import numpy as np

from .audit import Audit, sha
from .crypto_store import MatterStore, safe_folders
from .gate import Gate
from .ingest import norm
from .retrieve import CachedIndex, detect_authorities, fill, search_cached
from .verify import binding, standing, verify

PROMPT_VERSION = "v4"
NO_ANSWER = "No verifiable source found. I cannot answer this."

TEAM_STYLES = {  # firm-wide templates: no client data, so erasing a matter never touches them
    "ma": "Corporate M&A: clause, risk, recommendation. Keep defined terms and amounts exactly as drafted.",
    "dr": "Dispute Resolution: date-ordered facts first, then issues. Mark pleaded facts as pleaded.",
    "emp": "Employment: separate statutory entitlements from contractual terms.",
    "ip": "IP: separate registered rights, licence terms and procedural deadlines.",
}


class App:
    def __init__(self, root, keys, embedder, generate, model_name="local-llm", reranker=None):
        """`root` is the run folder: encrypted matters and the log. `keys` is the key folder.
        generate(question, hits, style) -> {"claims": [{"text", "source", "quote"}]}"""
        self.root, self.keys = safe_folders(root, keys)
        self.store, self.gate, self.audit = MatterStore(self.root, self.keys), Gate(), Audit(self.root / "audit.jsonl")
        self.embedder, self.generate, self.model, self.reranker = embedder, generate, model_name, reranker
        self._lock = threading.RLock()  # every change of access or data, and every release of an answer, holds it
        self._index = {}                # (matter, include_superseded) -> CachedIndex, dropped on erasure
        self.authority = {"chunks": [], "vecs": []}     # vecs: one array per added file
        self._law, self._law_sha = None, sha("")
        self._styles = {}               # closed matter -> team

    # ---- loading -------------------------------------------------------------------------------------------------
    def _encode(self, chunks):
        return np.asarray(self.embedder.encode([c["text"] for c in chunks]), dtype=np.float32) if chunks else np.zeros((0, 1), np.float32)

    def add_authority(self, chunks):
        vecs = self._encode(chunks)
        with self._lock:
            self.authority["chunks"] += chunks
            self.authority["vecs"].append(vecs)
            self._law = None

    def add_matter(self, matter, team, chunks):
        vecs = self._encode(chunks)
        with self._lock:
            self.gate.add_matter(matter, team)
            self.store.create(matter)
            self.store.save(matter, chunks, vecs)
            self._forget(matter)

    def add_style(self, matter, team, note, approved_by):
        """House style learned from a CLOSED matter (R1). It sits under that matter's own key, so withdrawing the
        matter also removes what was learned from it (R2). A partner approves each note; amounts are refused."""
        if re.search(r"\d{1,3}(,\d{3})+|\d{5,}", note):
            raise ValueError("a style note must not contain amounts or other client facts")
        with self._lock:
            self.store.create(matter)
            self.store.save(matter, [{"note": note}], np.zeros((0, 1), np.float32))
            self._styles[matter] = team
        self.audit.append(user=approved_by, matter=matter, outcome="style_approved", note=sha(note))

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
            notes = [self.store.load(m)["chunks"][0]["note"] for m in used]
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
            self.audit.append(user=user, matter=matter, outcome="granted")

    def move_team(self, user, team):
        with self._lock:
            self.gate.move_team(user, team)
            self.audit.append(user=user, matter=None, outcome="moved", team=team)

    def offboard(self, user):
        with self._lock:
            self.gate.offboard_user(user)
            self.audit.append(user=user, matter=None, outcome="left_firm")

    def revoke(self, matter):
        """Client withdraws a matter: access, key, encrypted data, memory and learned style go together."""
        with self._lock:
            self.gate.revoke_matter_everywhere(matter)
            secs = self.store.erase(matter)
            self._forget(matter)
            self._styles.pop(matter, None)
            self.audit.append(user="system", matter=matter, outcome="revoked", seconds=round(secs, 4))
        return secs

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
