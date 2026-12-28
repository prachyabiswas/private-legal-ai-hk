"""Orchestrator: gate -> retrieve (one matter + public law) -> LLM -> verify -> gate again -> audit."""

import json
import os
import re
import secrets
import shutil
import threading
import time
from collections import Counter
from concurrent.futures import Future, wait
from contextlib import contextmanager
from itertools import zip_longest
from pathlib import Path

import numpy as np

from . import erase, events, jobs, links, page_view, practice_pack
from .audit import Audit, sha
from .crypto_store import KeyFolder, MatterStore, UnfinishedElsewhere, UnsafeFolder, apart, safe_folder, safe_folders, write_whole
from .gate import PARTNERS, RISK_PARTNER, Gate, Withdrawn, number
from .ingest import CITE_RE, lang_of, make_chunks, norm, question_language
from .names import PLACE_RE, beyond_the_matter, named_cases, not_held, place_numbers, sections
from .practice_pack import NoteRefused, problems, rules
from .retrieve import CachedIndex, detect_authorities, fill, search_cached, tok
from .seed import reader_version
from .verify import binding, body, merge, standing, to_repair, verify

PROMPT_VERSION = "v6"
NO_ANSWER = "No verifiable source found. I cannot answer this."
ONLY_THIS_MATTER = {
    "en": "I can only look in the open matter. I do not answer questions about the whole firm, all clients or other matters.",
    "zh": "我只能查閱已開啟的案件。有關全所、所有客戶或其他案件的問題，我不會回答。",
}
MATTER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")  # it is also a file name

TEAM_STYLES = {  # firm-wide templates: no client data, so erasing a matter never touches them
    "ma": "Corporate M&A: clause, risk, recommendation. Keep defined terms and amounts exactly as drafted.",
    "dr": "Dispute Resolution: date-ordered facts first, then issues. Mark pleaded facts as pleaded.",
    "emp": "Employment: separate statutory entitlements from contractual terms.",
    "ip": "IP: separate registered rights, licence terms and procedural deadlines.",
}


def clause_name(clause):
    return "no clause number" if not clause else clause if "para." in clause else f"clause {clause}"


class Stopped(Exception):
    """The lawyer stopped the question. The log says so."""


def source_lines(hits):
    """One entry for each paper or law, in the order of the search: its clauses, its date and whether it binds."""
    out = {}
    for c in hits:
        law = c["kind"] == "authority"
        name = c["label"].strip(" []").removesuffix(f", {c['section']}") if law else c["doc"]
        x = out.setdefault(
            (law, c["cap"] if law else name),
            {
                "kind": c["kind"],
                "name": name,
                "document": c.get("doc_no"),
                "clauses": [],
                "date": c["eff_from"],
                "version": c.get("paper_version"),
                "author": c.get("author"),
                "scan": None,
                "standing": standing(c)
                if not law
                else "invented case"
                if "SYNTHETIC" in name
                else "law"
                if name.startswith("Cap.")
                else "court judgment",
                "binding": binding(c) if not law else name.startswith("Cap."),
            },
        )
        x["scan"] = max(filter(None, (x["scan"], c.get("scan"))), key=len, default=None)  # the longer one says that it is uncertain
        where = (
            c["section"]
            if law
            else clause_name(c["clause"])
            + (f", named by {c['named_by']}" if c.get("named_by") else f", talks about {c['about']}" if c.get("about") else "")
        )
        if where not in x["clauses"]:
            x["clauses"].append(where)
    return list(out.values())


class App:
    def __init__(
        self,
        root,
        keys,
        embedder,
        generate,
        model_name="local-llm",
        reranker=None,
        forget_model=None,
        backups=None,
        repair=None,
        shorten=None,
        work=None,
    ):
        """`root` is the run folder: encrypted matters and the log. `keys` is the key folder, with the saved access.
        generate(question, hits, style) -> {"claims": [{"text", "source", "quote"}]}
        repair(question, hits, style, reply, failed) -> the same form, with the claims that failed corrected. None: no repair, see llm.ollama_repair.
        work(request, reply=None, failed=()) -> the parts of a note, see jobs.Request and llm.ollama_job. With `reply` it is the one repair.
        shorten(sentences) -> {"lines": [{"source", "text"}]}, for the table of events, see llm.ollama_shorten.
        forget_model() empties the memory of the model server, see llm.forget.
        `backups` is a folder that gets a new backup after each withdrawal, because the older ones do not open any more."""
        self.root, self.keys = safe_folders(root, keys)
        self.backups = self._safe_backup(backups, among=True) if backups else None
        self.key_folder, self.forget_model = KeyFolder(self.keys), forget_model
        self.gate, self._backup_due, self.last_backup = Gate(), False, None
        self.embedder, self.generate, self.repair, self.shorten, self.model, self.reranker = (
            embedder,
            generate,
            repair,
            shorten,
            model_name,
            reranker,
        )
        self.work = work
        self._lock = threading.RLock()  # every change of access or data, and every release of an answer, holds it
        self._one_withdrawal = threading.Lock()  # taken before the other lock, never after it
        self._model, self._writing, self._held, self.model_wait = (
            threading.Condition(),
            0,
            0,
            300,
        )  # answers now at the model; withdrawals that hold new ones; seconds
        self._index = {}  # (matter, include_superseded) -> CachedIndex, dropped on erasure
        self.authority = {"chunks": [], "vecs": []}  # vecs: one array per added file
        self._law, self._law_sha, self._cases, self._sections = None, sha(""), {}, {}  # cases: number -> name. sections: law -> its numbers
        self._styles = {}  # closed matter with style notes -> team
        self._closed = {}  # every closed matter -> team
        self._habits = {}  # closed matter -> what was learned from it, see practice_pack.learn
        self._approved = set()  # keyed fingerprints of the pack items that a partner approved
        self._views = {}  # secret address -> page_view.View, dropped as soon as the access ends
        self.file_of = lambda matter, doc: None  # the file of a paper in the files of the firm
        self.read_closed = None  # read_closed(matter) gives the parties and the texts of a closed matter, from the files of the firm. They are not kept here
        self._ended = Counter()  # lawyer -> how many sessions were ended. An answer belongs to the session it was asked in
        self._seeded = []  # which first lists of lawyers were taken in
        try:
            state = self.key_folder.load()
            if state:
                self.gate.load(state)
                self._styles, self._seeded, self._backup_due = state["styles"], state["seeded"], state["backup_due"]
                self._closed, self._approved = state.get("closed", {}), set(state.get("approved", []))
            cut_off = {m: Path(line["run_folder"]) for m, line in self.gate.withdrawn.items() if not line["finished"]}
            for folder in cut_off.values():  # a new master key made here would lock the matters there for good
                if folder != self.root and (folder / "matter-keys.enc").exists():
                    raise UnfinishedElsewhere(
                        f"a withdrawal was cut off in {folder}. Start with that run folder first, so that it is finished"
                    )
            self.store, self.audit = MatterStore(self.root, self.key_folder), Audit(self.root / "audit.jsonl", self.key_folder, self._lock)
            self._habits = {m: h["learned"] for m in self._closed if (h := self.store.try_load(m, "habits"))}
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
        self.key_folder.save(
            {
                **self.gate.dump(),
                "styles": self._styles,
                "closed": self._closed,
                "approved": sorted(self._approved),
                "seeded": self._seeded,
                "backup_due": self._backup_due,
            }
        )

    # ---- loading -------------------------------------------------------------------------------------------------
    @staticmethod
    def _encode(chunks, encode):
        return np.asarray(encode([c["text"] for c in chunks]), dtype=np.float32) if chunks else np.zeros((0, 1), np.float32)

    def add_authority(self, chunks):
        vecs = self._encode(chunks, getattr(self.embedder, "encode_law", self.embedder.encode))  # only the law may go to the cache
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
                self.audit.append(
                    user="system", matter=next(m for m in self.gate.withdrawn if number(m) == number(matter)), outcome="intake_refused"
                )
                raise
            if not MATTER_RE.fullmatch(matter):
                raise ValueError("a matter number has only letters, digits, - and _")
            twin = [m for m in self._matters() if m != matter and number(m) == number(matter)]
            if twin:
                raise ValueError(f"this matter is already here as {twin[0]}")

    def _matters(self):
        return {*self.gate.team_of, *self._styles, *self._closed, *self.store.matters()}

    def holds(self, matter, made, part=""):
        """True if this matter was already made from the same files, by an earlier start."""
        with self._lock:
            if part == "style" and matter not in self._styles or not part and matter not in self.gate.team_of:
                return False
            return (self.store.try_load(matter, part) or {}).get("made") == made

    def add_matter(self, matter, team, chunks, made=None, unread=(), files=None):
        """`unread` has one line for each paper that could not be read, or not in full: {"doc", "unread": why, ...}.
        `files` is {paper: {"hash": of its file, "boxes": the places of the lines of a scan}}, for the page beside a quote."""
        self.intake(matter)
        vecs = self._encode(chunks, self.embedder.encode)
        with self._lock:
            self.intake(matter)  # it may have been withdrawn in the meantime
            self.store.create(matter)
            # Each paper has a number for the log, where its name may not stand. It keeps the number, also if others come or go.
            numbers = (self.store.try_load(matter) or {}).get("numbers", {})
            for c in [*chunks, *unread]:
                numbers.setdefault(c["doc"], len(numbers) + 1)
            chunks, unread = ([{**c, "doc_no": numbers[c["doc"]]} for c in cs] for cs in (chunks, unread))
            self.store.save(
                matter,
                chunks,
                vecs,
                made=made,
                numbers=numbers,
                reader=reader_version(),
                unread=unread,
                links=links.find(chunks),
                events=events.find(chunks),
                files=files or {},
            )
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

    def add_closed(self, matter, team):
        """Reads a closed matter once and keeps its habits, under its own key. Its files stay in the files of the firm. An item that
        comes into the pack through it waits for the partner."""
        with self._lock:
            self.intake(matter)
            if matter in self.gate.team_of:
                raise ValueError("this matter is open")
            new = self._closed.get(matter) != team
            self._closed[matter] = team
            if (self.store.try_load(matter, "habits") or {}).get("made") != practice_pack.LEARNER:
                learned = practice_pack.learn(*self._papers_of(matter))
                learned["clients"] = [self.key_folder.fingerprint("client", c) for c in learned["clients"]]
                self.store.create(matter)
                self.store.save(
                    matter,
                    [{"matter": matter, "habit": h} for h in learned["habits"]],
                    np.zeros((0, 1), np.float32),
                    "habits",
                    made=practice_pack.LEARNER,
                    learned=learned,
                )
                self._habits[matter], new = learned, True
            if new:
                self._save()

    # ---- the practice pack of a team ---------------------------------------------------------------------------------
    def _pack(self, team, matter=None, user=None):
        """Worked out from the habits each time, and never written to the disk. With a matter: no closed matter counts that conflicts
        with it, or with any matter that the lawyer has ever opened."""
        items = practice_pack.pack(
            {m: h for m, h in self._habits.items() if self._closed.get(m) == team and (not matter or self._style_fits(m, matter, user))}
        )
        return [{**i, "approved": self._item(team, i) in self._approved} for i in items]

    def _item(self, team, item):
        return self.key_folder.fingerprint("pack item", team + practice_pack.key_of(item))

    def _usable(self, team, matter, user):
        """The items for this lawyer and this matter that a partner has approved."""
        return [i for i in self._pack(team, matter, user) if i["approved"]]

    def _pack_print(self, items):
        return self.key_folder.fingerprint("pack", "\n".join(map(practice_pack.key_of, items)))

    def pack(self, user):
        """The items of the team, for its partner: what, value, the number of closed matters behind it, and whether it is approved."""
        with self._lock:
            if user not in PARTNERS:
                self.audit.append(**self._names(user, None), outcome="denied")
                raise PermissionError("only the partner of a team sees its practice pack")
            return self._pack(PARTNERS[user])

    def pack_seen(self, user):
        """Stands for the pack as it is now. approve_pack wants it back, so that nobody approves an item that was not shown."""
        return self._pack_print(self.pack(user))

    def approve_pack(self, user, seen, by=None):
        """Approves every item of the pack that the partner has seen. Returns how many were waiting."""
        with self._lock:
            items = self.pack(user)
            if seen != self._pack_print(items):
                raise ValueError("the pack has changed since it was shown. Look at it first")
            new = [i for i in items if not i["approved"]]
            self._approved |= {self._item(PARTNERS[user], i) for i in new}
            self._save()
            self.audit.append(user=user, matter=None, outcome="pack_approved", items=len(new), pack=seen, **({"by": by} if by else {}))
            return len(new)

    def approve_first_packs(self):
        """Once, for the first closed matters: in the name of the partners, and the log says so. Later items wait for /pack approve."""
        with self._lock:
            if "packs" in self._seeded:
                return
            for partner in PARTNERS:
                self.approve_pack(partner, self.pack_seen(partner), by="the first start")
            self._seeded.append("packs")
            self._save()

    def _papers_of(self, matter):
        """(parties, texts) to check a style note against. Never of a withdrawn matter: the intake comes first."""
        if matter not in self._closed:
            return [], [p["parent"][len(p["label"]) :] for p in (self.store.try_load(matter) or {"chunks": []})["chunks"]]
        try:
            parties, texts = self.read_closed(matter)
        except Exception:  # the message could hold the name of a file
            parties, texts = [], []
        if not parties or not texts:
            raise ValueError("the files of this closed matter cannot be read, so the note cannot be checked")
        return parties, texts

    def note(self, user, matter, text):
        """A partner writes a style note for a closed matter of the team."""
        with self._lock:
            matter = next((m for m in self._closed if number(m) == number(matter)), None)
            if user not in PARTNERS or not matter:
                self.audit.append(**self._names(user, matter), outcome="denied")
                raise PermissionError("a style note needs a closed matter of the team, and the partner of that team")
            self.add_style(matter, self._closed[matter], text, user)
            return matter

    def add_style(self, matter, team, note, approved_by, made=None):
        """House style learned from a CLOSED matter (R1). It sits under that matter's own key, so withdrawing the
        matter also removes what was learned from it (R2). Only the partner of the team approves a note, and a note with a fact of
        the client is refused. `made`: the note comes from a file, and a new version of that file replaces it."""
        with self._lock:
            self.intake(matter)
            if PARTNERS.get(approved_by) != team or self._closed.get(matter, team) != team:
                self.audit.append(**self._names(approved_by, matter), outcome="denied")
                raise PermissionError("only the partner of the team approves a style note")
            if found := problems(note, *self._papers_of(matter)):
                self.audit.append(**self._names(approved_by, matter), outcome="style_refused", rules=rules(found))
                raise NoteRefused(found)
            old = self.store.try_load(matter, "style") or {"chunks": [], "made": None}
            keep = [c for c in old["chunks"] if c.get("typed")] if made else old["chunks"]
            new = {"matter": matter, "note": note, **({} if made else {"typed": True})}
            self.store.create(matter)
            self.store.save(
                matter, [new, *keep] if made else [*keep, new], np.zeros((0, 1), np.float32), "style", made=made or old.get("made")
            )
            self._styles[matter] = team
            self._save()
            self.audit.append(user=approved_by, matter=matter, outcome="style_approved")

    # ---- the table of events -------------------------------------------------------------------------------------------
    def _events(self, matter):
        """(rows of the table, {sentence: short line})"""
        m = self.store.load(matter)
        rows = m["events"] if "events" in m else events.find(m["chunks"])  # a run folder from before has none
        return rows, {c["sentence"]: c["note"] for c in (self.store.try_load(matter, "events") or {"chunks": []})["chunks"]}

    def overnight(self, say=lambda *_: None, stop=None):
        """The model shortens the long sentences of the tables: the open matters one after the other, never two in one request."""
        for matter in sorted(self.gate.team_of):
            if done := self.shorten_events(matter, stop):
                say(matter, *done)

    def shorten_events(self, matter, stop=None):
        """Returns (long sentences, lines that passed the check), or None if the matter was withdrawn. Each request is checked and saved
        before the next one starts, so a stop loses little and a withdrawal ends the work at once."""
        with self._lock:
            if matter not in self.gate.team_of:
                return None
            version = self.store.blob_sha256(matter)
            rows, short = self._events(matter)
            first = {c["pid"]: c for c in self.store.load(matter)["chunks"]}
            todo, of = events.long_ones(rows, short), {s: first[r["pid"]] for r in rows for s in (r["sentence"], *r["also"])}

        def is_open():
            return matter in self.gate.team_of and self.store.blob_sha256(matter) == version and not (stop and stop.is_set())

        passed = 0
        for i in range(0, len(todo), events.BATCH):
            part = todo[i : i + events.BATCH]
            with self._at_the_model():
                with self._lock:
                    go_on = is_open()
                reply = self.shorten(part) if go_on else None
            with self._lock:
                if not go_on or not is_open():
                    return None
                good = events.accept(reply, [{**of[s], "parent": of[s]["label"] + s} for s in part], self._laws_held())
                passed += len(good)
                keep = {s: x for s, x in {**self._events(matter)[1], **good}.items() if s in of}
                self.store.save(
                    matter, [{"matter": matter, "sentence": s, "note": x} for s, x in keep.items()], np.zeros((0, 1), np.float32), "events"
                )
        self.audit.append(user="system", matter=matter, outcome="events_shortened", sentences=len(todo), shortened=passed, model=self.model)
        return len(todo), passed

    # ---- reading ------------------------------------------------------------------------------------------------
    def _forget(self, matter):
        for flag in (False, True):
            self._index.pop((matter, flag), None)

    def _matter_index(self, matter, include_superseded):
        key = (matter, include_superseded)
        with self._lock:  # so an erasure cannot be undone by a request that is still loading
            if key not in self._index:
                m = self.store.load(matter)
                keep = [i for i, c in enumerate(m["chunks"]) if include_superseded or not c["superseded"]]
                index = self._index[key] = CachedIndex([m["chunks"][i] for i in keep], m["vecs"][keep])
                index.reader, index.unread = m["reader"], m["unread"]
                found = m["links"] if "links" in m else links.find(m["chunks"])  # a run folder from before has none
                index.named, index.about = found["named"], {}
                for letter, meant in found["about"].items():  # clause -> the papers of either side that talk about it
                    for clause, unsure in meant:
                        index.about.setdefault(clause, []).append((letter, unsure))
                index.first = {}  # one chunk of each passage: a link never leads to a paper that this question may not use
                for c in index.chunks:
                    index.first.setdefault(c["pid"], c)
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
                self._cases = {c["cap"]: m[1] for c in ch if (m := re.match(r"\[(?:SYNTHETIC CASE )?(.+? v .+?) \[\d{4}\]", c["label"]))}
                self._sections = {cap: set().union(*(sections(ch[i].get("section", "")) for i in ix)) for cap, ix in pick.items() if cap}
                self._law_sha = sha("".join(sha(c["id"] + c["text"]) for c in ch))
            return self._law

    def _laws_held(self):
        """Chapters and neutral citations in the library."""
        return {k for k in self._law_index() if k}

    def _style_for(self, team, matter, user=None):
        """No note from a matter that conflicts with this one, or with any matter that the lawyer has ever opened."""
        with self._lock:
            used = [m for m, t in sorted(self._styles.items()) if t == team and self._style_fits(m, matter, user)][-2:]
            notes = [
                c["note"] for m in used for c in self.store.load(m, "style")["chunks"][-3:]
            ]  # the newest three of each, so that the prompt stays short
        return "\n".join([TEAM_STYLES.get(team, "")] + notes).strip(), used

    def _style_fits(self, note_from, matter, user):
        return not any(frozenset((note_from, m)) in self.gate.conflicts for m in {matter, *self.gate.history.get(user, ())})

    def _team(self, matter):
        """The team of a matter, also after its withdrawal. None if there is no such matter."""
        return (
            self.gate.team_of.get(matter)
            or self._closed.get(matter)
            or self._styles.get(matter)
            or self.gate.withdrawn.get(matter, {}).get("team")
        )

    def _names(self, user, matter):
        """For the log. A name or a number that we do not know can be any typed text, such as the name of a client."""
        known = user in self.gate.users or user in self.gate.history or user in PARTNERS or user == RISK_PARTNER
        return {"user": user if known else "unknown", "matter": matter if matter in self.gate.withdrawn or self._team(matter) else None}

    def papers(self, user, matter):
        """The version list of one matter: what each paper is, who wrote it and whether it binds."""
        with self._lock:
            try:
                self.gate.check(user, matter)
            except PermissionError:
                self.audit.append(**self._names(user, matter), outcome="denied")
                raise
            first, m = {}, self.store.load(matter)
            for c in [*m["chunks"], *({"kind": "matter", "eff_from": None, **u} for u in m["unread"])]:
                first.setdefault(c["doc"], c)
            unread, scan = {u["doc"]: u["unread"] for u in m["unread"]}, {x["name"]: x["scan"] for x in source_lines(m["chunks"])}
            self.audit.append(user=user, matter=matter, outcome="listed")
        return [
            {
                "number": c["doc_no"],
                "doc": d,
                "version": c.get("paper_version"),
                "date": c["eff_from"],
                "author": c.get("author"),
                "standing": standing(c),
                "binding": binding(c),
                "unread": unread.get(d),
                "scan": scan.get(d),
            }
            for d, c in first.items()
        ]

    def retrieve(self, matter, question, top_matter=5, top_authority=3, include_superseded=False, law_limit=True):
        def best(index, top, fetch, limit=None):
            if top < 1:
                return []
            hits = search_cached(question, index, self.embedder, fetch if self.reranker else top, limit)
            return self.reranker.rerank(question, hits, top) if self.reranker else hits

        most, room = 3 * top_matter, 1500 * top_matter  # as much text as `top_matter` full passages: a clause is often short
        index = self._matter_index(matter, include_superseded)
        hits = links.follow(fill(best(index, most, max(20, most)), top_matter, room, most), index.named, index.first, room, most)
        law, named = self._law_index(), self._named_law(question)
        if not named:
            return hits + best(law[None], top_authority, 12, getattr(self.embedder, "law_limit", None) if law_limit else None)
        # Only the chapters and cases named in the question. One that we do not hold gives nothing, so the system
        # refuses instead of answering from an unrelated ordinance or case. Several of them take turns.
        per_cap = [best(law[c], top_authority, 12) for c in named if c in law]
        return (
            hits
            + [h for rank in zip(*(p + [None] * (top_authority - len(p)) for p in per_cap), strict=False) for h in rank if h][
                : max(top_authority, len(per_cap))
            ]
        )

    # ---- what a job reads (F14) ------------------------------------------------------------------------------------------
    def _for_job(self, job, matter, topic):
        """The passages of a job, the most important ones first. None of them is an old draft."""
        index = self._matter_index(matter, False)
        first = list(index.first.values())
        if job == "advice":  # the lawyer asks for the law: more places, no limit, and less room for the papers
            return self.retrieve(matter, topic, 2, 5, law_limit=False)
        if job == "issues":
            agreed = sorted((c for c in first if jobs.agreement(c)), key=lambda c: not c["clause"])  # the title page of an agreement last
            sides = [[c for c in first if jobs.fits_rule(rule, c)] for rule in ("ours", "theirs")]
            return jobs.in_turn(agreed, *sides, [c for c in first if c.get("author") == "neither" and not jobs.agreement(c)])
        if job == "chronology":
            return [index.first[pid] for pid in dict.fromkeys(r["pid"] for r in self._events(matter)[0])]
        ranked = search_cached(topic, index, self.embedder, len(first))
        numbers = [n for m in PLACE_RE.finditer(norm(topic)) if (found := place_numbers(m))[0] in links.CLAUSE_KINDS for n, _ in found[1]]
        if numbers:
            papers = links.by_clause([c for c in first if jobs.agreement(c)])
            blocks = [paper[at][1] for n in numbers for paper in papers.values() if (at := links.place(paper, n)) is not None]
            if not blocks:
                raise jobs.NoClause(f"no current agreement of this matter has a clause {', '.join(numbers)}")
            rank = {c["pid"]: i for i, c in enumerate(ranked)}
            blocks = sorted(blocks, key=lambda b: rank[b[0]["pid"]]) if len(numbers) == 1 else blocks
        else:
            blocks = [[c] for c in ranked if jobs.agreement(c) and c["clause"]][:1] or [[c] for c in ranked if jobs.agreement(c)][:1]
        main = [p for b in blocks[:3] for p in b]
        out = {p["pid"]: p for p in main}
        named = [
            (p, target)
            for p in main
            for target, _ in sorted(index.named.get(p["pid"], ()), key=lambda t: not t[1])
            if target in index.first
        ]
        for p, target in named[: links.MORE]:
            out.setdefault(target, {**index.first[target], "named_by": f"clause {p['clause']}" if p["clause"] else "the paper itself"})
        for p in main:
            for letter, unsure in index.about.get(p["pid"], ()):
                if letter in index.first:
                    out.setdefault(
                        letter,
                        {
                            **index.first[letter],
                            "about": f"{clause_name(p['clause'])}{', please check which agreement it means' if unsure else ''}",
                        },
                    )
        for rule in ("ours", "theirs"):  # no paper of this side names the clause: then the best one with the same subject
            if main and not any(jobs.fits_rule(rule, c) for c in out.values()):
                about = set().union(*(jobs.subject(p, "" if numbers else topic) for p in main))
                out.update(
                    {
                        c["pid"]: {**c, "about": "the same subject"}
                        for c in [c for c in ranked if jobs.fits_rule(rule, c) and about & set(tok(body(c)))][:1]
                    }
                )
        return list(out.values())

    def _named_law(self, question):
        """The chapters and cases that a question names, also those that we do not hold."""
        named = detect_authorities(question)
        if not CITE_RE.search(norm(question)):  # with a number, only the number counts: a real name may stand in front of an invented one
            named |= named_cases(question, self._cases)
        return sorted(named)

    def nearby(self, question, hits, top=5):
        """The next sections by rank that the model did not get, also those below the limit. Only the lawyer sees them, when there is
        no answer: {"cap", "section", "heading"} of each, with the heading in the language of the question."""
        law, lang = self._law_index(), question_language(question)
        seen, out = {(c["cap"], c["section"]) for c in hits if c["kind"] == "authority"}, []
        indexes = [law[c] for c in self._named_law(question) if c in law] or [law[None]]
        ranked = [search_cached(question, index, self.embedder, 60) for index in indexes]
        for c in (c for rank in zip_longest(*ranked) for c in rank if c):
            place = c["cap"], c["section"]
            if c.get("heading") and place not in seen and len(out) < top:
                seen.add(place)
                same = (
                    x["heading"]
                    for x in law[c["cap"]].chunks
                    if x["section"] == c["section"] and x.get("heading") and lang_of(x["heading"]) == lang
                )
                out.append({"cap": c["cap"], "section": c["section"], "heading": next(same, c["heading"])})
        return out

    def check(self, user, matter, text, quote):
        """Puts one claim through the citation check, against every passage that holds the quote. None if it passes, or the reason."""
        who = {**self._names(user, matter), "q": self.key_folder.fingerprint("claim", f"{text}|{quote}")}
        with self._lock:
            try:
                self.gate.check(user, matter)
            except PermissionError:
                self.audit.append(**who, outcome="denied")
                raise
            q, seen = norm(quote), {}
            for c in self._matter_index(matter, True).chunks + self.authority["chunks"]:
                if q and q.lower() in c["parent"].lower():
                    seen.setdefault(c["pid"], c)
            self.audit.append(**who, outcome="checked")
        why = "quote is not in the source"
        for c in seen.values():
            kept, dropped = verify({"claims": [{"text": text, "source": "S1", "quote": quote}]}, [c], self._laws_held())
            if kept:
                return None
            why = dropped[0]["why"]
        return why

    @contextmanager
    def _at_the_model(self):
        """A withdrawal lets the answers in here finish and keeps new ones out until the model server is empty."""
        with self._model:
            self._model.wait_for(lambda: not self._held)
            self._writing += 1
        try:
            yield
        finally:
            with self._model:
                self._writing -= 1
                self._model.notify_all()

    @staticmethod
    def _until_stopped(write, stop):
        """The model cannot be interrupted, so it writes in its own thread. After a stop its answer goes nowhere, and a
        withdrawal still waits until it is done."""
        f = Future()

        def run():
            try:
                f.set_result(write())
            except BaseException as e:
                f.set_exception(e)

        threading.Thread(target=run, daemon=True).start()
        while not wait([f], 0.05).done:
            if stop.is_set():
                raise Stopped()
        if stop.is_set():
            raise Stopped()
        return f.result()

    # ---- the request --------------------------------------------------------------------------------------------
    def ask(self, user, matter, question, include_superseded=False, top_matter=5, top_authority=3, show=None, stop=None, job=None):
        """One matter for each request. `job` is None for a plain question, or one of jobs.JOBS: then `question` is its clause, topic or question.
        show(source_lines) is called before the model starts, after another access check and with its own log record.
        stop is a threading.Event. When it is set, the request ends at once with Stopped, also while the model is writing."""
        fingerprint = self.key_folder.fingerprint
        if job and job not in jobs.JOBS:
            raise ValueError(f"there is no such job. The jobs are {', '.join(jobs.JOBS)}")
        asked, lang, form, left, table = f"/{job} {question}".strip() if job else question, question_language(question), None, 0, None
        who = {**self._names(user, matter), "q": fingerprint("question", asked), **({"job": job} if job else {})}
        if job == "risk" and PLACE_RE.fullmatch(bare := f"clause {norm(question).strip().rstrip('.')}"):
            question = bare  # "/risk 9.2" means "/risk clause 9.2"
        try:
            with self._lock:
                self.gate.check(user, matter)  # one matter per request: no cross-matter or aggregate questions
                team, version = self.gate.users[user]["team"], self.store.blob_sha256(matter)
                style, styles_used = self._style_for(team, matter, user)
                session = self._ended[user]
                index = self._matter_index(matter, include_superseded)
                reader, unread = index.reader, index.unread
        except PermissionError:
            self.audit.append(**who, outcome="denied")
            raise
        pack = given = []  # the approved pack for this lawyer, and what of it goes into the prompt
        not_read = [f"{u['doc']}: {u['unread']}. The answer does not take it into account" for u in unread]
        if beyond_the_matter(question, matter):  # the figure of this matter would look like that of the firm
            rec = self.audit.append(**who, outcome="refused", why="beyond the open matter")
            return {
                "answer": None,
                "audit_hash": rec["hash"],
                "hits": [],
                "dropped": [],
                "warnings": not_read,
                "message": ONLY_THIS_MATTER[question_language(question)],
            }
        if show:
            who["request"] = secrets.token_hex(6)  # the same in the record of the sources and in the one of the answer

        def sources(cited=()):
            return [{**self._audit_source(c), "cited": c["id"] in cited} for c in hits]

        def withheld():
            return PermissionError(f"access of {user} to {matter} ended during the request; the answer was withheld")

        def at_the_model(call):
            def write():
                with self._at_the_model():
                    with self._lock:
                        go_on = allowed() and not (
                            stop and stop.is_set()
                        )  # after the wait, so that no prompt of a withdrawn matter follows the clearing
                    return go_on, call() if go_on else None

            return self._until_stopped(write, stop) if stop else write()

        def allowed():  # hold the lock. Access may have changed since the question was asked
            return (
                self._may_open(user, matter)
                and self.store.blob_sha256(matter) == version
                and session == self._ended[user]
                and all(m in self._styles and self._style_fits(m, matter, user) for m in styles_used)
                and (not given or {*map(practice_pack.key_of, given)} <= {*map(practice_pack.key_of, self._usable(team, matter, user))})
            )

        try:
            hits = (
                self._for_job(job, matter, question)
                if job
                else self.retrieve(matter, question, top_matter, top_authority, include_superseded)
            )
            with self._lock:
                pack = self._usable(team, matter, user)
            given = practice_pack.fitting(pack, question, [body(h) for h in hits], lang)
            style = "\n".join([style, *practice_pack.as_style(given), *([practice_pack.NAMES] if given or styles_used else [])])
            if job:
                form = jobs.form(job, lang, pack, team)
                given = [*(given if job != "chronology" else []), *form.items]
            if job == "chronology":
                write_date, item = jobs.date_form(pack, lang)
                given += [item] * bool(item)
                table = jobs.chronology(*self._events(matter), {h["pid"]: h for h in hits}, form, write_date)
            elif job:
                request = jobs.Request(form, question, hits, style)
                hits, left = request.hits, request.left
                who["left_out"] = left
            if show:
                with self._lock:  # the check and the record are one step. The screen comes after it, because it can be slow
                    if not allowed():
                        self.audit.append(**who, outcome="withheld", sources=sources())
                        raise withheld()
                    self.audit.append(**who, outcome="sources_shown", sources=sources())
                show(source_lines(hits))
            check = (
                (lambda reply: jobs.check(reply, form, hits, self._laws_held()))
                if job
                else (lambda reply: verify(reply, hits, self._laws_held()))
            )
            if job == "chronology":  # code writes it, without the model
                go_on, reply, kept, dropped = True, None, table, []
            else:
                go_on, reply = at_the_model((lambda: self.work(request)) if job else lambda: self.generate(question, hits, style))
                kept, dropped = check(reply) if go_on else ([], [])
            first, removed, repair = kept, len(dropped), {"repairs": 0}
            failed = to_repair(kept, dropped, lang) if job != "chronology" else []
            # a refusal is the right answer to a question about a law that we do not hold
            unheld = (failed or not kept) and not_held(
                question, self._sections, self._cases, [c["parent"] for c in hits if c["kind"] != "authority"]
            )
            if failed and self.repair and not unheld:
                start = time.perf_counter()
                try:  # access is checked again before it starts
                    go_on, reply = at_the_model(
                        (lambda: self.work(request, reply, failed)) if job else lambda: self.repair(question, hits, style, reply, failed)
                    )
                    if go_on:
                        kept, dropped = merge(kept, failed, check(reply)[0], lang)
                except Stopped:
                    raise
                except Exception as e:  # it does not fit, or the model is down: the first answer stays as it is
                    repair["repair_error"] = type(e).__name__
                repair.update(repairs=1 if go_on else 0, repair_seconds=round(time.perf_counter() - start, 2))
            nearby = self.nearby(question, hits) if go_on and not kept and not unheld and not job else []
            if job and job != "chronology":
                kept, terms = jobs.with_terms(jobs.arrange(kept, form), pack)
                given = [*given, *terms]
        except Stopped:
            self.audit.append(**who, outcome="stopped")
            raise
        except jobs.NoClause as e:
            rec = self.audit.append(**who, outcome="refused", why="no such clause")
            return {
                "answer": None,
                "audit_hash": rec["hash"],
                "hits": [],
                "dropped": [],
                "warnings": not_read,
                "message": f"{str(e)[0].upper()}{str(e)[1:]}.",
            }
        except PermissionError:
            raise
        except Exception as e:  # the model is down, or the matter was erased a moment ago
            with self._lock:
                gone = not allowed()
                self.audit.append(**who, outcome="withheld" if gone else "error", error=type(e).__name__)
            if gone:  # an error about a missing key would tell that the matter was withdrawn
                raise withheld() from None
            raise

        with self._lock:
            still_ok = go_on and allowed()
            cited = {k["chunk"] for k in kept} if still_ok else set()
            sealed = (
                self.store.seal(
                    matter,
                    {"question": asked, "answer": [{x: k[x] for x in ("text", "where", "quote", "part", "date") if x in k} for k in kept]},
                )
                if still_ok
                else None
            )
            rec = self.audit.append(
                **who,
                outcome="withheld" if not still_ok else "answered" if kept else "refused",
                **({"nearby": [f"Cap. {n['cap']}, {n['section']}" for n in nearby]} if nearby and still_ok else {}),
                sources=sources(cited),
                sealed=sealed,
                **repair,
                claims={"removed": removed, "repaired": removed - len(dropped), "lost": len(dropped)},
                state={
                    "team": team,
                    "model": self.model,
                    "prompt": jobs.PROMPT if job else PROMPT_VERSION,
                    "embedder": getattr(self.embedder, "name", "?"),
                    "reranker": getattr(self.reranker, "model_name", None),
                    "index": version,
                    "law": self._law_sha,
                    "reader": reader,
                    "unread": [u["doc_no"] for u in unread],
                    "old_drafts": include_superseded,
                    "style": [fingerprint("matter", m) for m in styles_used],
                    "pack": self._pack_print(pack),
                    **({"form": form.team or "firm"} if job else {}),
                    "answer": fingerprint("answer", str([k["text"] for k in kept])),
                },
            )
            if not still_ok:
                raise withheld()
        out = {
            "answer": kept or None,
            "audit_hash": rec["hash"],
            "hits": hits,
            "dropped": dropped,
            "warnings": not_read
            + sorted({f"{h['doc']}: holds invisible text or text that looks like an instruction to the AI" for h in hits if h["flagged"]}),
        }
        if repair["repairs"]:
            out |= {"first": first, "repair": {**rec["claims"], "seconds": repair["repair_seconds"]}}
        if job:
            out["note"] = self._note(matter, form, len(hits), left)
        return out if kept else {**out, "message": NO_ANSWER, **({"nearby": nearby} if nearby else {})}

    def _note(self, matter, form, read, left):
        """What the screen needs beside the lines of a note: its headings, whose form it is, and what is not there at all."""
        with self._lock:
            index = self._matter_index(matter, False)
            papers = {c["doc"]: c for c in [*index.first.values(), *({"kind": "matter", **u} for u in index.unread if not u["superseded"])]}
            dated = {r["doc"] for r in self._events(matter)[0]} if form.job == "chronology" else set()
        rules = {k: jobs.PARTS[k].rule for k, _ in form.parts}
        absent = {
            k: jobs.say(rule, form.lang)
            for k, rule in rules.items()
            if rule in ("ours", "theirs") and not any(jobs.fits_rule(rule, c) for c in papers.values())
        }
        return {
            "job": form.job,
            "title": form.title,
            "lang": form.lang,
            "parts": form.parts,
            "team": form.team,
            "partner": next((p for p, t in PARTNERS.items() if t == form.team), None),
            "read": read,
            "left": left,
            "absent": absent,
            "decide": [k for k, rule in rules.items() if rule == "lawyer"],
            "papers": len(papers),
            "dated": len(dated),
            "undated": sorted(d for d in papers if d not in dated) if form.job == "chronology" else [],
        }

    def _passage(self, c):
        """The fingerprint of a passage, without our label: it holds the name of the paper, and the firm may have renamed its file."""
        return self.key_folder.fingerprint("passage", body(c))

    def _audit_source(self, c):
        """Public law is named in the log. A client paper has only its number, because file names can carry client names."""
        which = {"chunk": c["id"]} if c["kind"] == "authority" else {"document": c["doc_no"], "clause": c["clause"]}
        if c.get("named_by"):
            which["named_by"] = c["named_by"]
        if c.get("about"):
            which["about"] = c["about"]
        return {
            **which,
            "fp": self._passage(c),
            "kind": c["kind"],
            "version": c["eff_from"],
            "superseded": c["superseded"],
            "flagged": c["flagged"],
        }

    # ---- the page beside a quote (F24) -------------------------------------------------------------------------------------
    def open_view(self, user, matter, r, cards, start=0):
        """A new secret address for the claims of one answer. `cards` is what the page writes about each claim."""
        who = {**self._names(user, matter), "of": r["audit_hash"][:24]}
        with self._lock:
            if not self._may_open(user, matter):
                self.audit.append(**who, outcome="denied")
                raise PermissionError(f"{user} may not open {matter}")
            token = secrets.token_urlsafe(24)
            self._views[token] = page_view.View(self, user, matter, self._ended[user], r["answer"], cards, start)
            self.audit.append(**who, outcome="page_shown", claims=len(r["answer"]))
            return token

    def viewed(self, token):
        """The view behind an address, or None. Whoever loses the access does not get it back with the same address."""
        with self._lock:
            view = self._views.get(token)
            if view and not (self._may_open(view.user, view.matter) and view.session == self._ended[view.user]):
                del self._views[token]
                return None
            return view

    def close_views(self, user=None):
        with self._lock:
            self._views = {t: v for t, v in self._views.items() if user and v.user != user}

    def paper_of(self, view, claim):
        """(passage, file, what intake kept about the file, all passages of that paper) of a claim, after another access check."""
        with self._lock:
            self.gate.check(view.user, view.matter)
            law = next((c for c in self.authority["chunks"] if c["id"] == claim["chunk"]), None)
            if law:
                return law, None, {}, []
            m = self.store.load(view.matter)
        passage = next(c for c in m["chunks"] if c["id"] == claim["chunk"])
        return (
            passage,
            self.file_of(view.matter, passage["doc"]),
            m.get("files", {}).get(passage["doc"], {}),
            [c for c in m["chunks"] if c["doc"] == passage["doc"]],
        )

    # ---- for the page in the browser ----------------------------------------------------------------------------
    def session_number(self, user):
        """A new session keeps this number. Every move, decision or conflict that ends the sessions of a lawyer changes it."""
        with self._lock:
            return self._ended[user]

    def in_session(self, user, number):
        with self._lock:
            return (user in self.gate.users or user in PARTNERS or user == RISK_PARTNER) and self._ended[user] == number

    def closed_matters(self, user):
        """The closed matters whose style a partner looks after. The risk partner sees all."""
        with self._lock:
            return sorted(m for m, team in self._closed.items() if user == RISK_PARTNER or PARTNERS.get(user) == team)

    def is_open_to(self, user, matter):
        with self._lock:
            return self._may_open(user, matter)

    def withdrawn_matters(self, user):
        """Those whose records a partner opens. The page empties itself when one more is in this list."""
        with self._lock:
            return sorted(m for m in self.gate.withdrawn if user == RISK_PARTNER or self._leads(user, m))

    def overview(self, user):
        """Lawyers, matters and conflicts, for the risk partner."""
        with self._lock:
            if user != RISK_PARTNER:
                self.audit.append(**self._names(user, None), outcome="denied")
                raise PermissionError(f"only {RISK_PARTNER} sees the whole firm")
            people = [
                {"user": u, "team": team, **dict(zip(("matters", "closed"), self.open_to(u), strict=True))}
                for u, team in sorted(self.who(user).items(), key=lambda x: (x[1], x[0]))
            ]
            return {
                "people": people,
                "matters": dict(sorted(self.gate.team_of.items())),
                "closed_matters": self.closed_matters(user),
                "conflicts": sorted(sorted(p) for p in self.gate.conflicts),
                "withdrawn": sorted(self.gate.withdrawn),
            }

    def close_view(self, token):
        with self._lock:
            self._views.pop(token, None)

    def until_withdrawn(self):
        """Returns when no withdrawal is running."""
        with self._one_withdrawal:
            pass

    def exported(self, user, matter, r, data):
        """An answer leaves as a file. From then on this program cannot delete it, so the log and the deletion certificate say so."""
        who = {**self._names(user, matter), "of": r["audit_hash"][:24]}
        with self._lock:
            if not self._may_open(user, matter):
                self.audit.append(**who, outcome="denied")
                raise PermissionError(f"{user} may not open {matter}")
            self.audit.append(**who, outcome="exported", file=self.key_folder.fingerprint("file", sha(data)), claims=len(r["answer"]))

    # ---- changes ------------------------------------------------------------------------------------------------
    # `by` is the name of the person who recorded the change
    def grant(self, user, matter, by="system"):
        """Open a matter to a lawyer. Refused across a conflict, also with a matter from an earlier team."""
        with self._lock:
            try:
                self.gate.grant(user, matter)
            except PermissionError:
                self.audit.append(**self._names(user, matter), outcome="grant_refused", by=by)
                raise
            self._save()
            self.audit.append(user=user, matter=matter, outcome="granted", by=by)

    def _known(self, matter):
        """The matter number as we write it, for any spelling."""
        name = next((m for m in {*self._matters(), *self.gate.withdrawn} if number(m) == number(matter)), None)
        if not name:
            raise ValueError("there is no matter with this number")
        return name

    def add_conflict(self, a, b, by="system"):
        """A conflict that is found later. Returns the lawyers who had opened both: both matters are closed to them at once,
        also for an answer that is being written, until risk.partner decides."""
        with self._lock:
            a, b = self._known(a), self._known(b)
            if a == b or frozenset((a, b)) in self.gate.conflicts:
                raise ValueError("a matter cannot conflict with itself" if a == b else "this conflict is recorded already")
            self.gate.add_conflict(a, b)
            both = sorted(u for u in self.gate.users if {a, b} <= self.gate.history.get(u, set()))
            self._ended.update(both)
            self._save()
            self.audit.append(user="system", matter=a, others=[b], outcome="conflict", by=by)
            return both

    def decide(self, by, user, matter):
        """risk.partner gives a lawyer one side of a conflict back. Returns the matters that stay closed."""
        with self._lock:
            if by != RISK_PARTNER:
                self.audit.append(**self._names(by, matter), outcome="denied")
                raise PermissionError(f"only {RISK_PARTNER} decides which matter a lawyer gets back")
            matter = self._known(matter)
            against = self.gate.decide(user, matter)
            self._ended[user] += 1
            self._save()
            self.audit.append(user=user, matter=matter, others=against, outcome="decided", by=by)
            return against

    def open_to(self, user):
        """(matters that are open to this lawyer, matters that a conflict closes until a decision)"""
        with self._lock:
            has = sorted(self.gate.users[user]["matters"])
            return [m for m in has if self._may_open(user, m)], [m for m in has if self.gate.closed(user, m)]

    def move_team(self, user, team, by="system"):
        """The session ends at once, also if the lawyer comes back a moment later."""
        with self._lock:
            if user not in self.gate.users:
                raise ValueError("there is no lawyer with this name")
            if team not in TEAM_STYLES:  # a wrong name would lock the lawyer out of every matter
                raise ValueError(f"there is no team with this name. The teams are {', '.join(TEAM_STYLES)}")
            if team == self.gate.users[user]["team"]:
                raise ValueError(f"{user} is in {team} already")
            self.gate.move_team(user, team)
            self._ended[user] += 1
            self._save()
            self.audit.append(user=user, matter=None, outcome="moved", team=team, by=by)

    def offboard(self, user, by="system"):
        with self._lock:
            if user not in self.gate.users:
                raise ValueError("there is no lawyer with this name")
            self.gate.offboard_user(user)
            self._ended[user] += 1
            self._save()
            self.audit.append(user=user, matter=None, outcome="left_firm", by=by)

    def revoke(self, matter, by="system"):
        """Client withdraws a matter: access, key, encrypted data, memory and learned style go together. Returns the seconds."""
        with self._one_withdrawal:
            with self._lock:
                name = self._known(matter)
                if self.gate.withdrawn.get(name, {}).get("finished"):
                    raise ValueError(f"{name} was already withdrawn")
            secs = self._finish(name, by=by)
            with self._lock:
                self._backup_after_withdrawal()
            return secs

    def _finish(self, matter, stopped=False, by="system"):
        """The whole withdrawal. Each step may run twice: after a stop, the next start runs it again from the top.
        The waiting for the model server is done without the lock: the running answers need it to finish."""
        start = time.perf_counter()
        with self._lock:
            result = self._close_and_erase(matter, by)
        server = self._empty_the_model_server()
        with self._lock:
            return self._certify(matter, start, stopped, server, **result)

    def _empty_the_model_server(self):
        """None without a model server, or what llm.forget says. Never longer than the time limits."""
        if not self.forget_model:
            return None
        with self._model:
            self._held += 1
        try:
            with self._model:
                quiet = self._model.wait_for(lambda: not self._writing, self.model_wait)
            return (
                self.forget_model()
                if quiet
                else {"cleared": False, "loaded": False, "why": f"was still writing an answer after {self.model_wait} seconds"}
            )
        finally:
            with self._model:
                self._held -= 1
                self._model.notify_all()

    def _close_and_erase(self, matter, by):
        papers, style, habits, short = (
            self.store.try_load(matter, part) or {"chunks": [], "vecs": []} for part in ("", "style", "habits", "events")
        )
        names = {x["doc"] for x in [*papers["chunks"], *papers.get("unread", [])]}
        chunks, team = papers["chunks"] + style["chunks"] + habits["chunks"] + short["chunks"], self._team(matter)
        sealed = self.store.sealed(matter) if matter in self.store.matters() else []
        needles = erase.traces(chunks, papers["vecs"], sealed, self.store.key_of(matter), names)
        items, was_closed = {*map(practice_pack.key_of, self._pack(team))}, matter in self._closed
        self._habits.pop(matter, None)
        left = self._pack(team)
        gone = {"pack_items": len(items - {*map(practice_pack.key_of, left)})} if was_closed else {}
        self.gate.withdraw(
            matter,
            {
                "time": time.time(),
                "finished": False,
                "run_folder": str(self.root),
                "by": by,
                "team": team,
                **gone,
                "papers": len(names),
                "passages": len({c["pid"] for c in papers["chunks"]}),
                "style_notes": len(style["chunks"]),
                "questions": len(sealed),
                "exports": sum(r["outcome"] == "exported" and r.get("matter") == matter for r in self.audit.records()),
            },
        )
        self._styles.pop(matter, None)
        self._closed.pop(matter, None)
        self._approved &= {self._item(t, i) for t in PARTNERS.values() for i in self._pack(t)}  # an item that comes back later waits again
        self._save()  # from here on it is withdrawn, also if the computer stops now
        self._forget(matter)
        self._views = {t: v for t, v in self._views.items() if v.matter != matter}
        if hasattr(self.embedder, "forget"):  # while its text can still be read
            self.embedder.forget([c["text"] for c in papers["chunks"]])
        self.store.erase(matter)
        for p in (self.root / "certificates").glob(f"{matter}.*"):  # of a try that was stopped
            p.unlink()
        folders = [self.root, self.keys] + ([self.embedder.folder] if hasattr(self.embedder, "folder") else [])
        looked, found = erase.search(
            folders, matter, needles, {"audit.jsonl": self._other_records(matter), "access.json": self._other_lines(matter)}
        )
        others = self.store.matters()
        found += [
            f"in the files of {m}"
            for m in sorted(others)
            if any(
                c.get("matter") == matter
                for part in ("", "style", "habits", "events")
                for c in (self.store.try_load(m, part) or {"chunks": []})["chunks"]
            )
        ]
        return {"looked": looked, "found": found, "others": len(others), "traces": bool(chunks or names)}

    def _certify(self, matter, start, stopped, server, looked, found, others, traces):
        secs = time.perf_counter() - start
        rec = self.audit.append(
            user="system",
            matter=matter,
            outcome="revoked",
            by=self.gate.withdrawn[matter].get("by"),
            seconds=round(secs, 4),
            search={"files": looked, "found": len(found)},
            model_memory_cleared=server and server["cleared"],
        )
        text = erase.certificate(
            matter,
            self.gate.withdrawn[matter],
            {
                "finished": rec["ts"],
                "seconds": secs,
                "stopped": stopped,
                "model_server": server,
                "looked": looked,
                "found": found,
                "traces": traces,
                "others": others,
                "hash": rec["hash"],
            },
        )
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
            raise UnsafeFolder(
                f"the backup folder must be apart from the run folder and the key folder, such as {Path.home() / 'legal-ai-backup'}"
            )
        return folder

    def backup(self, folder):
        """A copy of the run folder, never of the keys. It is there in full and opens, or it is not there at all."""
        with self._lock:
            folder = self._safe_backup(folder)
            if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
                raise ValueError(f"the backup needs a new or empty folder: {folder}")
            part = folder.with_name(folder.name + ".part")
            if part.exists():  # of a try that was stopped
                shutil.rmtree(part)
            part.mkdir(parents=True)
            matters = self.store.copy_to(part)
            self.key_folder.save_log_end(os.path.normcase(str(folder)), {**self.audit.end(), "backup": time.time()})  # its log ends here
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

        def names(line):
            rec = Audit._parse(line) or {}
            return [rec.get("matter"), *rec.get("others", [])]

        return lambda raw: b"\n".join(x for x in raw.split(b"\n") if matter not in names(x))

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

    # ---- what a partner sees later ---------------------------------------------------------------------------------
    def _record(self, code, user):
        """One audit record, for risk.partner and for the partner of that matter's team. For anyone else the refusal does not
        say whether there is such a record."""
        try:
            rec = self.audit.reconstruct(code)
        except KeyError:
            if user == RISK_PARTNER:
                raise
            rec = {}
        if user != RISK_PARTNER and not self._leads(user, rec.get("matter"), *rec.get("others", [])):
            self.audit.append(**self._names(user, None), outcome="audit_refused")
            raise PermissionError(f"{user} may not open this audit record")
        return rec

    def _leads(self, user, *matters):
        return user in PARTNERS and PARTNERS[user] in map(self._team, matters)

    def who(self, user):
        """The lawyers that this user may see. Who works on which matter can itself be secret, also inside the firm."""
        with self._lock:
            return {u: d["team"] for u, d in self.gate.users.items() if user in (u, RISK_PARTNER) or PARTNERS.get(user) == d["team"]}

    def log_for(self, user):
        """The records that this user may see: risk.partner all of them, a partner those of the team, a lawyer the own ones."""
        with self._lock:

            def mine(r):
                if user in PARTNERS:  # a record without a matter, such as a move, belongs to the team where the lawyer is now
                    return (
                        self._leads(user, r.get("matter"), *r.get("others", []))
                        or r["user"] == user
                        or not r.get("matter")
                        and self.gate.users.get(r["user"], {}).get("team") == PARTNERS[user]
                    )
                return user == RISK_PARTNER or user in self.gate.users and r["user"] == user

            return [r for r in self.audit.records() if mine(r)]

    def reconstruct(self, code, user):
        """One request as it was. Each source is checked against the text still held in the office. After a withdrawal the
        document number, clause, date and fingerprint of a client passage stay. Names of papers only for the partner of the team."""
        rec = self._record(code, user)
        with self._lock:
            law, own = {c["id"]: c for c in self.authority["chunks"]}, {}
            if rec["matter"] in self.gate.team_of:
                for c in {c["pid"]: c for c in self.store.load(rec["matter"])["chunks"]}.values():
                    own.setdefault((c["doc_no"], c["clause"]), {})[self._passage(c)] = c
            may_open = self._leads(user, rec["matter"])
            notes = {self.key_folder.fingerprint("matter", m): m for m in self._styles}
            state = rec.get("state", {})
            if state.get("pack"):
                rec["pack"] = (
                    "the same"
                    if state["pack"] == self._pack_print(self._usable(state["team"], rec["matter"], rec["user"]))
                    else "changed since"
                )
        rec["sources_seen"] = next(
            (
                r["ts"]
                for r in self.audit.records()
                if rec.get("request") and r.get("request") == rec["request"] and r["outcome"] == "sources_shown"
            ),
            None,
        )
        rec["style_notes"] = [notes.get(fp, "withdrawn since") for fp in rec.get("state", {}).get("style", [])]
        for s in rec.get("sources", []):
            if s["kind"] == "authority":
                c = law.get(s["chunk"])
                held = {self._passage(c): c} if c else {}
            else:
                held = own.get((s["document"], s["clause"]), {})
            s["check"] = (
                "text unchanged"
                if s["fp"] in held
                else "TEXT CHANGED"
                if held
                else "erased"
                if rec["matter_revoked"] and s["kind"] != "authority"
                else "missing"
            )
            if s["fp"] in held and (s["kind"] == "authority" or may_open):
                s["name"] = held[s["fp"]]["id" if s["kind"] == "authority" else "doc"]
        return rec

    def _may_open(self, user, matter):
        try:
            self.gate.check(user, matter)
            return True
        except PermissionError:
            return False

    def open_sealed(self, user, code):
        """The question and the answer of an earlier request, for the partner of the team. After a withdrawal for nobody."""
        rec = self._record(code, user)
        who = {"user": user, "matter": rec["matter"], "of": rec["hash"][:24]}
        with self._lock:
            if not self._leads(user, rec["matter"]) or rec["matter"] in self.gate.withdrawn:
                self.audit.append(**who, outcome="denied")
                raise PermissionError("only the partner of the team opens the question and the answer, until the matter is withdrawn")
            found = [s for s in self.store.sealed(rec["matter"]) if s["id"] == rec.get("sealed")]
            if not found:
                raise KeyError("this request has no sealed question")
            self.audit.append(**who, outcome="opened")
        return {k: found[0][k] for k in ("question", "answer")}

    def compare(self, user, code, text):
        """Is this the text that was read then? `text` comes from the firm's own copy of a paper. It is a match if every passage
        that was read from that paper is in it. Works after a withdrawal, because the fingerprints and their key stay."""
        rec = self._record(code, user)
        who = {"user": user, "matter": rec["matter"], "of": rec["hash"][:24]}
        with self._lock:
            here = {self._passage(c) for c in make_chunks("compare", "file", text)}
            papers = {}
            for s in rec.get("sources", []):
                if s["kind"] != "authority":
                    d = papers.setdefault(s["document"], {"document": s["document"], "same": [], "different": []})
                    d["same" if s["fp"] in here else "different"].append(clause_name(s["clause"]))
            found = [d for d in papers.values() if d["same"]]
            match = any(not d["different"] for d in found)
            self.audit.append(**who, outcome="compared", match=match)
        return {"match": match, "same_reader": rec.get("state", {}).get("reader") == reader_version(), "documents": found}
