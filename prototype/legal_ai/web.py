"""The page in the browser. It is a second way into the same App, beside the terminal: the same gate, the same checks, the same log.

Every tab of the browser has a session of its own, and the server keeps it. The tab holds only a random number, in its memory and never in
a cookie, so another web page cannot use it. The access is checked on every request, never once at the sign-in. When it ends, the next
request gets nothing, and the page empties itself. The server listens on 127.0.0.1 only."""

import asyncio
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import jobs, seed, word
from .app import TEAM_STYLES, App, Stopped, clause_name
from .gate import PARTNERS, RISK_PARTNER
from .practice_pack import NoteRefused

PAGES = Path(__file__).parent / "pages"
IDLE = 30 * 60  # seconds without a request of the person. Then the session ends
LONGEST = 25_000_000  # bytes of a paper that is compared
TEAMS = {team: words.split(":")[0] for team, words in TEAM_STYLES.items()}
HEADERS = [
    (b"cache-control", b"no-store"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-content-type-options", b"nosniff"),
    (
        b"content-security-policy",
        b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; "
        b"base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    ),
]


class Session:
    """One tab of the browser, with one person and at most one matter."""

    def __init__(self, user: str, number: int):
        self.user, self.number, self.matter, self.used = user, number, None, time.monotonic()
        self.stop: threading.Event | None = None  # of the answer that is being written
        self.last: tuple[str, dict[str, Any], str] | None = None  # (matter, answer, question) for the pages and the Word file
        self.view: str | None = None
        self.pack_seen: str | None = None  # the pack that was on the screen. Only that one can be approved
        self.lock = threading.Lock()

    @property
    def role(self) -> str:
        return "risk" if self.user == RISK_PARTNER else "partner" if self.user in PARTNERS else "lawyer"


class Ended(Exception):
    """This session is over, or there never was one with this number."""


class Guard:
    """Only this computer, under its own address. Another web page, or another name for this computer, is refused."""

    def __init__(self, app: Any, hosts: Callable[[], set[str]]):
        self.app, self.hosts = app, hosts

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        head = {k.lower(): v.decode("latin-1") for k, v in scope["headers"]}
        hosts, origin = self.hosts(), head.get(b"origin")

        async def with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *HEADERS]
            await send(message)

        if head.get(b"host") not in hosts or origin is not None and origin not in {f"http://{h}" for h in hosts}:
            await JSONResponse({"why": "refused"}, 421)(scope, receive, with_headers)
        else:
            await self.app(scope, receive, with_headers)


# ---- what the page shows, made from what the App returns ------------------------------------------------------------------
def badges(x: dict[str, Any], law: bool, name: str) -> list[list[str]]:
    """[words, kind] for a paper or a law. The kind is only the colour: the words always say it too."""
    if law:
        return [["Invented case", "invented"] if "SYNTHETIC" in name else ["Hong Kong law", "law"]]
    out = []
    if x.get("superseded") or x["standing"].startswith("old draft"):
        out.append(["Old draft, not in force", "old"])
    elif x["author"] not in ("ours", "neither"):
        out.append(["The other side says", "theirs"])
    elif x["binding"]:
        out.append(["Signed, binding" if x["standing"] == "signed" else "In force, binding", "binds"])
    else:
        out.append(["Draft, not signed", "draft"] if "draft" in x["standing"] else ["Not known if signed", "unknown"])
    if x["author"] == "ours":
        out.append(["Our side", "ours"])
    if x.get("scan"):
        out.append([x["scan"][0].upper() + x["scan"][1:], "scan"])
    return out


def title(doc: str) -> str:
    """The name of a paper without the ending of its file, as the labels of the passages have it."""
    return re.sub(r"_(txt|pdf|png|jpe?g)$", "", doc)


def source(x: dict[str, Any]) -> dict[str, Any]:
    law = x["kind"] == "authority"
    return {
        "number": x["document"],
        "name": x["name"] if law else title(x["name"]),
        "places": [p.removeprefix("no clause number, ") for p in x["clauses"] if p != "no clause number"],
        "date": x["date"],
        "badges": badges(x, law, x["name"]),
    }


def claim(c: dict[str, Any]) -> dict[str, Any]:
    where = (c["where"] or c["doc"]).removeprefix("Document: ")
    return {
        "part": c.get("part"),
        "row": c.get("row", 0),
        "date": c.get("date"),
        "text": c["text"],
        "quote": c["quote"],
        "source": where,
        "dated": c["version"],
        "badges": badges(c, not c["standing"], where),
        "warning": bool(c.get("flagged")),
    }


def answer(r: dict[str, Any], asked: str = "") -> dict[str, Any]:
    fixed, note = r.get("repair"), r.get("note")
    said = []
    if fixed and fixed["removed"]:
        said.append(
            f"{fixed['removed']} claim{'' if fixed['removed'] == 1 else 's'} failed the citation check: {fixed['repaired']} corrected by the model, {fixed['lost']} left out"
        )
    said += [f"Removed by the citation check: {d['why']}" for d in r["dropped"]]
    if note:
        note = {
            **note,
            "words": {k: jobs.say(k, note["lang"]) for k in ("decide", "empty")},
            "whose": f"In the form of the {TEAMS[note['team']]} team, approved by {note['partner']}"
            if note["team"]
            else "In the form of the firm",
        }
    return {
        "asked": asked,
        "claims": [claim(c) for c in r["answer"] or []],
        "message": r.get("message"),
        "note": note,
        "nearby": r.get("nearby", []),
        "checks": said,
        "warnings": [re.sub(r"_(txt|pdf|png|jpe?g)(?=: )", "", w) for w in r["warnings"]],
        "code": r["audit_hash"][:12],
    }


def record(app: App, user: str, code: str) -> dict[str, Any]:
    r = app.reconstruct(code, user)
    st, may = r.get("state", {}), None
    if r.get("sealed") and not r["matter_revoked"]:
        try:
            may = app.open_sealed(user, code)
        except PermissionError:
            may = None
    return {
        "code": r["hash"][:12],
        "time": r["ts"],
        "user": r["user"],
        "matter": r["matter"],
        "outcome": r["outcome"],
        "job": r.get("job"),
        "seen": r.get("sources_seen"),
        "unbroken": r["chain_valid"],
        "unchanged": r["record_valid"],
        "erased": r["matter_revoked"],
        "state": {
            k: str(st[k])[:12] if k in ("index", "law") else st[k]
            for k in ("model", "prompt", "embedder", "team", "index", "law", "reader")
            if st.get(k)
        },
        "sources": [
            {
                "cited": s["cited"],
                "what": s["chunk"] if s["kind"] == "authority" else f"Document {s['document']}, {clause_name(s['clause'])}",
                "name": s.get("name") if s["kind"] != "authority" else None,
                "date": s["version"],
                "print": s["fp"][:12],
                "check": s["check"],
            }
            for s in r.get("sources", [])
        ],
        "sealed": may and {"question": may["question"], "answer": [a["text"] for a in may["answer"]]},
    }


# ---- the server -----------------------------------------------------------------------------------------------------------
class Web:
    """All sessions, and the addresses of the page. `people` are the names that the demo offers at its sign-in."""

    def __init__(self, app: App, model: str = "none"):
        self.app, self.model, self.sessions, self.hosts = app, model, {}, set()
        self._lock, self._server = threading.Lock(), None

        def route(path: str, run: Callable[..., Any], role: str | None = None, method: str = "POST") -> Route:
            return Route(f"/api/{path}", self._api(run, role), methods=[method])

        def page(name: str) -> Route:
            return Route("/" if name == "index.html" else f"/{name}", lambda _: FileResponse(PAGES / name))

        self.asgi = Guard(
            Starlette(
                routes=[
                    *map(page, ("index.html", "app.js", "app.css", "icon.svg")),
                    Route("/api/health", lambda _: JSONResponse({"ok": True})),
                    Route("/api/people", self._people),
                    Route("/api/sign-in", self._sign_in, methods=["POST"]),
                    Route("/api/session", self._alive),
                    Route("/api/ask", self._ask, methods=["POST"]),
                    Route("/api/picture/{n:int}", self._picture),
                    Route("/api/word", self._word, methods=["POST"]),
                    Route("/api/compare/{code}/{name}", self._compare, methods=["POST"]),
                    route("sign-out", self.sign_out),
                    route("matter", self.open_matter, "lawyer"),
                    route("stop", self.stop, "lawyer"),
                    route("beside", self.beside, "lawyer"),
                    route("pack", self.pack, "partner"),
                    route("approve", self.approve, "partner"),
                    route("note", self.note, "partner"),
                    route("records", self.records),
                    route("record", lambda s, x: record(app, s.user, x["code"])),
                    route("firm", self.firm, "risk"),
                    route("move", lambda s, x: app.move_team(x["user"], x["team"], by=s.user), "risk"),
                    route("grant", lambda s, x: app.grant(x["user"], x["matter"], by=s.user), "risk"),
                    route("leave", lambda s, x: app.offboard(x["user"], by=s.user), "risk"),
                    route("conflict", lambda s, x: {"closed": app.add_conflict(x["a"], x["b"], by=s.user)}, "risk"),
                    route("decide", lambda s, x: {"closed": app.decide(s.user, x["user"], x["matter"])}, "risk"),
                    route("withdraw", self.withdraw, "risk"),
                    route("certificate", lambda s, x: {"text": app.certificate(x["matter"])}, "risk"),
                ]
            ),
            lambda: self.hosts,
        )

    # -- sessions --
    def session(self, request: Request, used: bool = True) -> Session:
        """The session of this tab, or Ended. A move, a decision or a conflict ends it at once, also if the lawyer signs in again later."""
        token = request.headers.get("x-session", "")
        with self._lock:
            s = self.sessions.get(token)
            if s and time.monotonic() - s.used > IDLE or s and not self.app.in_session(s.user, s.number):
                del self.sessions[token]
                self.stop(s)
                s = None
            if not s:
                raise Ended
            if used:
                s.used = time.monotonic()
            return s

    def _api(self, run: Callable[..., Any], role: str | None) -> Callable[..., Any]:
        async def endpoint(request: Request) -> Response:
            async def work() -> Response:
                s = self.session(request)
                if role and s.role != role:
                    raise PermissionError("this is not open to your role")
                body = json.loads(await request.body() or b"{}")
                return JSONResponse(await run_in_threadpool(run, s, body) or {})

            return await self._safe(work)

        return endpoint

    @staticmethod
    async def _safe(work: Callable[[], Any]) -> Response:
        """No error ends the server. The words never hold text of a paper."""
        try:
            return await work()
        except Ended:
            return JSONResponse({"why": "ended"}, 401)
        except PermissionError as e:
            return JSONResponse({"why": str(e)}, 403)
        except NoteRefused as e:  # only the partner who typed the note sees these words
            return JSONResponse({"why": "A style note may hold no fact of a client", "found": [list(x) for x in e.found]}, 409)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            return JSONResponse({"why": str(e.args[0]) if e.args else type(e).__name__}, 400)
        except Exception as e:
            return JSONResponse({"why": type(e).__name__}, 500)

    async def _people(self, _: Request) -> Response:
        """Only names and teams. Who works on which matter can itself be secret."""
        users = self.app.who(RISK_PARTNER)
        return JSONResponse(
            {
                "lawyers": [{"user": u, "team": TEAMS[t]} for u, t in sorted(users.items(), key=lambda x: (x[1], x[0])) if t in TEAMS],
                "partners": [{"user": u, "team": TEAMS[t]} for u, t in PARTNERS.items()],
                "risk": RISK_PARTNER,
                "model": self.model,
            }
        )

    async def _sign_in(self, request: Request) -> Response:
        async def work() -> Response:
            user = json.loads(await request.body())["user"]
            if user != RISK_PARTNER and user not in PARTNERS and user not in self.app.who(RISK_PARTNER):
                raise PermissionError("there is nobody with this name")
            token, s = secrets.token_urlsafe(32), Session(user, self.app.session_number(user))
            with self._lock:
                self.sessions[token] = s
            return JSONResponse({"token": token, "user": user, "role": s.role, "team": self._team(user), **self._matters(s)})

        return await self._safe(work)

    def _team(self, user: str) -> str | None:
        team = PARTNERS.get(user) or self.app.who(RISK_PARTNER).get(user)
        return TEAMS.get(team) if team else None

    def _matters(self, s: Session) -> dict[str, Any]:
        has, closed = self.app.open_to(s.user) if s.role == "lawyer" else ([], [])
        return {"matters": has, "closed": closed}

    async def _alive(self, request: Request) -> Response:
        """Asked every two seconds. It does not count as work of the person."""

        async def work() -> Response:
            s = self.session(request, used=False)
            return JSONResponse({**self._matters(s), "matter": s.matter})

        return await self._safe(work)

    def sign_out(self, s: Session, _: Any = None) -> None:
        self.stop(s)
        with self._lock:
            self.sessions = {t: x for t, x in self.sessions.items() if x is not s}

    # -- a lawyer --
    def open_matter(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        papers = self.app.papers(s.user, x["matter"])  # the gate is asked first, and a refusal goes into the log
        self.stop(s)
        s.matter, s.stop, s.last, s.view = x["matter"], None, None, None
        return {
            "matter": s.matter,
            "papers": [
                {
                    "number": d["number"],
                    "name": title(d["doc"]),
                    "date": d["date"],
                    "version": d["version"],
                    "unread": d["unread"],
                    "badges": badges({**d, "superseded": False}, False, d["doc"]),
                }
                for d in papers
            ],
        }

    async def _ask(self, request: Request) -> Response:
        async def work() -> Response:
            s, x = self.session(request), json.loads(await request.body())
            question, job = str(x.get("question") or "").strip(), x.get("job") or None
            if s.role != "lawyer" or not s.matter:
                raise PermissionError("open a matter first")
            if not question and job not in ("issues", "chronology"):
                raise ValueError("write the clause or the topic" if job == "risk" else "write a question")
            with s.lock:
                if s.stop:
                    raise ValueError("an answer is still being written. Stop it first")
                s.stop, s.last, s.view = threading.Event(), None, None
            return StreamingResponse(self._lines(s, s.matter, question, job, bool(x.get("old"))), media_type="application/x-ndjson")

        return await self._safe(work)

    async def _lines(self, s: Session, matter: str, question: str, job: str | None, old: bool) -> AsyncIterator[str]:
        """One line of JSON for each step: first the sources, then the answer. If the browser goes away, the answer is stopped."""
        loop, out, stop, start = asyncio.get_running_loop(), asyncio.Queue(), s.stop, time.perf_counter()

        def put(kind: str, **more: Any) -> None:
            loop.call_soon_threadsafe(out.put_nowait, {"kind": kind, "seconds": round(time.perf_counter() - start, 1), **more})

        def run() -> None:
            shown = threading.Event()

            def show(lines: list[dict[str, Any]]) -> None:
                put("sources", sources=[source(x) for x in lines])
                shown.set()

            try:
                r = self.app.ask(s.user, matter, question, include_superseded=old, show=show, stop=stop, job=job)
                if s.stop is stop:  # the lawyer has not opened another matter meanwhile
                    s.last = (matter, r, question) if r["answer"] else None
                end = {"kind": "answer", **answer(r)}
            except PermissionError:
                end = {"kind": "withheld" if shown.is_set() else "refused"}
            except Stopped:
                end = {"kind": "stopped"}
            except (KeyError, ValueError, TypeError, IndexError) as e:
                end = {"kind": "failed", "why": str(e.args[0]) if e.args else type(e).__name__}
            except Exception as e:  # the sources stay on the screen
                end = {"kind": "failed", "why": f"the model did not answer ({type(e).__name__})"}
            if s.stop is stop:  # before the last line, so that the next question is welcome as soon as this one is on the screen
                s.stop = None
            put(**end)

        threading.Thread(target=run, daemon=True).start()
        try:
            while True:
                x = await out.get()
                yield json.dumps(x, ensure_ascii=False) + "\n"
                if x["kind"] != "sources":
                    return
        finally:
            stop.set()

    @staticmethod
    def stop(s: Session, _: Any = None) -> None:
        if s.stop:
            s.stop.set()

    def _seen(self, s: Session, n: int) -> Any:
        """What stands beside claim n, after another check of the access. The first page of an answer goes into the log."""
        if not s.last:
            raise ValueError("there is no answer to show")
        matter, r, _ = s.last
        view = s.view and self.app.viewed(s.view)
        if not view:
            s.view = self.app.open_view(s.user, matter, r, [])
            view = self.app.viewed(s.view)
        if not view or not 0 <= n < len(r["answer"]):
            raise ValueError("there is no such claim")
        seen = view.beside(n)
        if not self.app.viewed(s.view):  # it took a moment, and the access may have ended
            raise PermissionError("the access has ended")
        return seen

    def beside(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in self._seen(s, int(x["n"]))._asdict().items() if k != "png"}

    async def _picture(self, request: Request) -> Response:
        async def work() -> Response:
            s = self.session(request)
            return Response((await run_in_threadpool(self._seen, s, request.path_params["n"])).png, media_type="image/png")

        return await self._safe(work)

    async def _word(self, request: Request) -> Response:
        async def work() -> Response:
            s = self.session(request)
            if not s.last:
                raise ValueError("there is no answer to save")
            data = await run_in_threadpool(self._export, s)
            return Response(data, media_type=word.KIND)

        return await self._safe(work)

    def _export(self, s: Session) -> bytes:
        matter, r, asked = s.last
        told = answer(r, asked)
        data = word.document(matter, s.user, told)
        self.app.exported(s.user, matter, r, data)  # checks the access, and writes the log before anything leaves
        return data

    # -- a partner --
    def pack(self, s: Session, _: Any) -> dict[str, Any]:
        s.pack_seen = self.app.pack_seen(s.user)
        return {"items": self.app.pack(s.user), "print": s.pack_seen[:12], "closed": self.app.closed_matters(s.user)}

    def approve(self, s: Session, _: Any) -> dict[str, Any]:
        if s.pack_seen != self.app.pack_seen(s.user):
            raise ValueError("the pack has changed. Look at it again first")
        return {"approved": self.app.approve_pack(s.user, s.pack_seen)}

    def note(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        if not str(x["text"]).strip():
            raise ValueError("write the note")
        return {"matter": self.app.note(s.user, x["matter"], x["text"].strip())}

    # -- records --
    def records(self, s: Session, _: Any) -> dict[str, Any]:
        keys = ("ts", "outcome", "user", "matter", "by", "job", "others")
        return {
            "records": [{"code": r["hash"][:12], **{k: r.get(k) for k in keys}} for r in reversed(self.app.log_for(s.user)[-200:])],
            "unbroken": self.app.audit.verify(),
            "warning": self.app.audit.warning(),
        }

    async def _compare(self, request: Request) -> Response:
        """The firm's own copy of a paper, against the fingerprints in the log. The file is read in memory and not kept."""

        async def work() -> Response:
            s, data = self.session(request), b""
            async for part in request.stream():
                data += part
                if len(data) > LONGEST:
                    raise ValueError("this file is too large")
            suffix = Path(request.path_params["name"]).suffix.lower()
            if suffix not in (".pdf", ".txt", ".png", ".jpg", ".jpeg"):
                raise ValueError("only a PDF, a text file or a picture of a scan")
            doc = await run_in_threadpool(seed.read_bytes, data, suffix)
            if not doc.text.strip():
                raise ValueError(doc.unread or "there is no text in this file")
            return JSONResponse(await run_in_threadpool(self.app.compare, s.user, request.path_params["code"], doc.text))

        return await self._safe(work)

    # -- the risk partner --
    def firm(self, s: Session, _: Any) -> dict[str, Any]:
        gate, people = self.app.gate, []
        for user, team in sorted(self.app.who(s.user).items(), key=lambda x: (x[1], x[0])):
            has, closed = self.app.open_to(user)
            people.append({"user": user, "team": team, "matters": has, "closed": closed})
        return {
            "people": people,
            "teams": TEAMS,
            "matters": dict(sorted(gate.team_of.items())),
            "closed_matters": self.app.closed_matters(s.user),
            "conflicts": sorted(sorted(p) for p in gate.conflicts),
            "withdrawn": sorted(gate.withdrawn),
        }

    def withdraw(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        seconds = self.app.revoke(x["matter"], by=s.user)
        return {"seconds": seconds, "text": self.app.certificate(x["matter"]), "backup": bool(self.app.last_backup)}

    # -- start and end --
    def start(self, port: int = 8000) -> str:
        """Starts it beside the terminal, and returns the address. If the port is in use, it takes a free one."""
        for wanted in (port, 0):
            sock = socket.socket()
            if exclusive := getattr(socket, "SO_EXCLUSIVEADDRUSE", None):  # Windows: no other program may take the same port
                sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            else:  # Linux: a port that was in use a moment ago is free again
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", wanted))
                sock.listen()  # now, so that the browser may knock before the server is ready
                break
            except OSError:
                sock.close()
        port = sock.getsockname()[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self._server = uvicorn.Server(
            uvicorn.Config(
                self.asgi, log_level="error", access_log=False, server_header=False, proxy_headers=False, ws="none", lifespan="off"
            )
        )
        threading.Thread(target=self._server.run, kwargs={"sockets": [sock]}, daemon=True).start()
        return f"http://127.0.0.1:{port}/"

    def close(self) -> None:
        with self._lock:
            for s in self.sessions.values():
                self.stop(s)
            self.sessions.clear()
        if self._server:
            self._server.should_exit = True
