"""The page in the browser. It is a second way into the same App, beside the terminal: the same gate, the same checks, the same log.

Every tab of the browser has a session of its own, and the server keeps it. The tab holds only a random number, in its memory and never in
a cookie, so another web page cannot use it. The access is checked on every request, never once at the sign-in, and again right before
anything with text of a matter leaves. When it ends, the next request gets nothing, and the page empties itself. The server listens on
127.0.0.1 only."""

import asyncio
import contextlib
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, NamedTuple

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import jobs, seed, word
from .app import TEAM_STYLES, App, Stopped, clause_name
from .gate import PARTNERS, RISK_PARTNER
from .llm import TooLittleMemory
from .practice_pack import NoteRefused

PAGES = Path(__file__).parent / "pages"
IDLE = 30 * 60  # seconds without a request of the person. Then the session ends
LONGEST = 25_000_000  # bytes of a paper that is compared
LONGEST_REQUEST = 100_000  # bytes of any other request
SWEEP = 1  # seconds between two looks for sessions that ended without another request
UNSEEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufffe\uffff]")  # see plain
TEAMS = {team: words.split(":")[0] for team, words in TEAM_STYLES.items()}
HEADERS = [
    (b"cache-control", b"no-store"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-content-type-options", b"nosniff"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (
        b"content-security-policy",
        b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; "
        b"base-uri 'none'; form-action 'none'; frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types 'none'",
    ),
]


class Shown(NamedTuple):
    """The last answer of a session, for the page beside a quote and for the Word file."""

    matter: str
    answer: dict[str, Any]
    asked: str
    view: list[str]  # its address in App, once a page beside it was opened. It stays with this answer, so that it never shows another one


class Session:
    """One tab of the browser, with one person and at most one matter."""

    def __init__(self, user: str, number: int):
        self.user, self.number, self.matter, self.used = user, number, None, time.monotonic()
        self.stop: threading.Event | None = None  # of the answer that is being written
        self.last: Shown | None = None
        self.pack_seen: str | None = None  # the pack that was on the screen. Only that one can be approved
        self.lock = threading.Lock()  # for `stop` and `last`

    @property
    def role(self) -> str:
        return "risk" if self.user == RISK_PARTNER else "partner" if self.user in PARTNERS else "lawyer"


class Ended(Exception):
    """This session is over, or there never was one with this number."""


class Refused(ValueError):
    """Our own words, which may stand on the page."""


class TooLarge(Refused):
    pass


class Broken(Exception):
    """Something failed while a paper was read or shown. The words of that error could hold its text, so only its name goes on."""


def quiet(run: Callable[..., Any], *args: Any) -> Any:
    try:
        return run(*args)
    except (PermissionError, Refused, NoteRefused):
        raise
    except Exception as e:
        raise Broken(type(e).__name__) from None


def plain(x: Any) -> Any:
    """Without control characters and signs that turn the direction of the words round. Word refuses the first, and with the second a
    hostile paper could show other words than the ones that were read. Half characters cannot be sent at all."""
    if isinstance(x, str):
        return UNSEEN.sub("", x)
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items()}
    return [plain(v) for v in x] if isinstance(x, (list, tuple)) else x


async def body(request: Request) -> dict[str, Any]:
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > LONGEST_REQUEST:
            raise TooLarge("this is too long")
    try:
        x = json.loads(data or b"{}")
    except ValueError:
        x = None
    if not isinstance(x, dict):
        raise Refused("this request cannot be read")
    return x


class Guard:
    """Only this computer, under its own address. Another web page, or another name for this computer, is refused."""

    def __init__(self, app: Any, hosts: Callable[[], set[str]]):
        self.app, self.hosts = app, hosts

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        head = {k.lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = head.get(b"host")
        ours = (
            host in self.hosts() and head.get(b"origin", f"http://{host}") == f"http://{host}"
        )  # http and this port, not only this computer

        async def with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *HEADERS]
            await send(message)

        if not ours or head.get(b"sec-fetch-site", "none") not in ("same-origin", "none"):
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
    if x.get("flagged"):
        out.append(["Hidden text or an order to the AI", "theirs"])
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
        except (PermissionError, KeyError):  # the risk partner, or a withdrawal a moment ago
            may = None
    if not r["matter_revoked"] and r["matter"] in app.withdrawn_matters(user):  # it came while this was put together
        return record(app, user, code)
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
                "name": title(s["name"]) if s["kind"] != "authority" and s.get("name") else None,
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
        self._lock, self._server, self._closed = threading.Lock(), None, threading.Event()

        def route(path: str, run: Callable[..., Any], *roles: str, text: bool = False) -> Route:
            return Route(f"/api/{path}", self._api(run, roles, text), methods=["POST"])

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
                    route("matter", self.open_matter, "lawyer", text=True),
                    route("stop", self.stop, "lawyer"),
                    route("beside", self.beside, "lawyer", text=True),
                    route("pack", self.pack, "partner"),
                    route("approve", self.approve, "partner"),
                    route("note", self.note, "partner"),
                    route("records", self.records, "partner", "risk"),
                    route("record", lambda s, x: record(app, s.user, str(x["code"]))),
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
        if not s or self._over(token, s):
            raise Ended
        if used:
            s.used = time.monotonic()
        return s

    def _over(self, token: str, s: Session) -> bool:
        """True if this session has ended. Then nothing of it stays here."""
        if time.monotonic() - s.used <= IDLE and self.app.in_session(s.user, s.number):
            return False
        with self._lock:
            self.sessions.pop(token, None)
        self._forget(s)
        return True

    def _forget(self, s: Session) -> None:
        """Stops the answer that is being written, and drops the last one with its page."""
        with s.lock:
            self.stop(s)
            last, s.stop, s.last = s.last, None, None
        for view in last.view if last else ():
            self.app.close_view(view)

    def sweep(self) -> None:
        """A tab that was closed asks nothing any more. So this looks at every session: no answer from a matter stays in the memory after
        the access to it has ended."""
        with self._lock:
            sessions = list(self.sessions.items())
        for token, s in sessions:
            if not self._over(token, s) and s.last and not self.app.is_open_to(s.user, s.last.matter):
                self._forget(s)

    def _still(self, s: Session, matter: str | None = None) -> None:
        """Right before something leaves: is the session still there, and the matter open?"""
        with self._lock:
            here = s in self.sessions.values()
        if not here or not self.app.in_session(s.user, s.number):
            raise Ended
        if matter and not self.app.is_open_to(s.user, matter):
            raise PermissionError(f"{s.user} may not open {matter}")

    def _api(self, run: Callable[..., Any], roles: tuple[str, ...], text: bool) -> Callable[..., Any]:
        """`text`: the reply holds text of the open matter."""

        async def endpoint(request: Request) -> Response:
            async def work() -> Response:
                s = await run_in_threadpool(self.session, request)
                if roles and s.role not in roles:
                    raise PermissionError("this is not open to your role")
                x = await body(request)

                def both() -> Any:
                    out = run(s, x) or {}
                    if run != self.sign_out:
                        self._still(s, s.matter if text else None)
                    return out

                return self._json(await run_in_threadpool(both))

            return await self._safe(work)

        return endpoint

    @staticmethod
    def _json(x: Any) -> Response:
        return JSONResponse(plain(x))

    @staticmethod
    async def _safe(work: Callable[[], Any]) -> Response:
        """No error ends the server. The words never hold text of a paper: where one is read, `quiet` lets only our own words through."""
        try:
            return await work()
        except Ended:
            return JSONResponse({"why": "ended"}, 401)
        except PermissionError as e:
            return Web._error(str(e), 403)
        except NoteRefused as e:  # only the partner who typed the note sees these words
            return JSONResponse(plain({"why": "A style note may hold no fact of a client", "found": [list(x) for x in e.found]}), 409)
        except TooLarge as e:
            return Web._error(str(e), 413)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            return Web._error(str(e.args[0]) if e.args else type(e).__name__, 400)
        except Broken as e:
            return Web._error(f"this cannot be shown ({e})", 500)
        except Exception as e:
            return Web._error(type(e).__name__, 500)

    @staticmethod
    def _error(why: str, code: int) -> Response:
        return JSONResponse({"why": plain(why)}, code)

    def _people(self, _: Request) -> Response:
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
            user = (await body(request))["user"]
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
        """What the page has to know every two seconds, so that it can empty itself."""
        if s.role != "lawyer":
            return {"withdrawn": self.app.withdrawn_matters(s.user)}
        has, closed = self.app.open_to(s.user)
        return {"matters": has, "closed": closed}

    async def _alive(self, request: Request) -> Response:
        """Asked every two seconds. It does not count as work of the person."""

        def look() -> dict[str, Any]:
            s = self.session(request, used=False)
            try:
                return {**self._matters(s), "matter": s.matter}
            except KeyError:  # the lawyer left the firm between the two steps
                raise Ended from None

        async def work() -> Response:
            return self._json(await run_in_threadpool(look))

        return await self._safe(work)

    def sign_out(self, s: Session, _: Any = None) -> None:
        with self._lock:
            self.sessions = {t: x for t, x in self.sessions.items() if x is not s}
        self._forget(s)

    # -- a lawyer --
    def open_matter(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        papers = quiet(self.app.papers, s.user, str(x["matter"]))  # the gate is asked first, and a refusal goes into the log
        self._forget(s)
        s.matter = str(x["matter"])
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
            s, x = await run_in_threadpool(self.session, request), await body(request)
            question, job = str(x.get("question") or "").strip(), x.get("job") or None
            if s.role != "lawyer" or not s.matter:
                raise PermissionError("open a matter first")
            if job and job not in jobs.JOBS:
                raise Refused("there is no such job")
            if not question and job not in ("issues", "chronology"):
                raise Refused("write the clause or the topic" if job == "risk" else "write a question")
            stop, last = threading.Event(), s.last
            with s.lock:
                if s.stop:
                    raise Refused("an answer is still being written. Stop it first")
                s.stop, s.last = stop, None
            for view in last.view if last else ():
                self.app.close_view(view)
            lines = self._write(s, s.matter, question, job, bool(x.get("old")), stop)
            return StreamingResponse(self._lines(s, s.matter, lines, stop), media_type="application/x-ndjson")

        return await self._safe(work)

    def _write(self, s: Session, matter: str, question: str, job: str | None, old: bool, stop: threading.Event) -> asyncio.Queue:
        """Asks the App in a thread of its own. The queue gets one entry for each step: first the sources, then the answer."""
        loop, out, start = asyncio.get_running_loop(), asyncio.Queue(), time.perf_counter()

        def put(kind: str, **more: Any) -> None:
            with contextlib.suppress(RuntimeError):  # the server has stopped, so nobody waits for this line
                loop.call_soon_threadsafe(out.put_nowait, plain({"kind": kind, "seconds": round(time.perf_counter() - start, 1), **more}))

        def run() -> None:
            shown, last = threading.Event(), None

            def show(lines: list[dict[str, Any]]) -> None:
                put("sources", sources=[source(x) for x in lines])
                shown.set()

            try:
                r = self.app.ask(s.user, matter, question, include_superseded=old, show=show, stop=stop, job=job)
                end = {"kind": "answer", **answer(r)}
                last = Shown(matter, r, question, []) if r["answer"] else None
            except PermissionError:
                end = {"kind": "withheld" if shown.is_set() else "refused"}
            except Stopped:
                end = {"kind": "stopped"}
            except TooLittleMemory as e:
                end = {"kind": "failed", "why": str(e)}
            except Exception as e:  # the sources stay on the screen. The words of the error could hold text of a paper
                what = "the model did not answer" if shown.is_set() else "the papers could not be searched"
                end = {"kind": "failed", "why": f"{what} ({type(e).__name__})"}
            with s.lock:  # before the last line, so that the next question is welcome as soon as this one is on the screen
                if s.stop is stop:  # the lawyer has not opened another matter meanwhile, and the session is still there
                    s.stop, s.last = None, last
            put(**end)

        threading.Thread(target=run, daemon=True).start()
        return out

    async def _lines(self, s: Session, matter: str, out: asyncio.Queue, stop: threading.Event) -> AsyncIterator[str]:
        """One line of JSON for each step. The access is checked again before a line leaves. If the browser goes away, the answer is stopped."""
        try:
            while True:
                x = await out.get()
                if x["kind"] in ("sources", "answer"):
                    try:
                        await run_in_threadpool(self._still, s, matter)
                    except (Ended, PermissionError):
                        x = {"kind": "withheld", "seconds": x["seconds"]}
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
        last = s.last
        self._still(s, s.matter)
        if not last or not 0 <= n < len(last.answer["answer"]):
            raise Refused("there is no such claim" if last else "there is no answer to show")
        for _ in range(3):  # /as in the terminal closes every page. Then it is opened again, if the access is still there
            view = self.app.viewed(last.view[-1]) if last.view else None
            if not view:
                last.view[:] = [self.app.open_view(s.user, last.matter, last.answer, [])]
                view = self.app.viewed(last.view[-1])
            seen = view and quiet(view.beside, n)
            if seen and self.app.viewed(last.view[-1]):  # it took a moment, and the access may have ended
                return seen
        raise PermissionError("the access has ended")

    def beside(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in self._seen(s, int(x["n"]))._asdict().items() if k != "png"}

    async def _picture(self, request: Request) -> Response:
        def look() -> bytes:
            s = self.session(request)
            png = self._seen(s, request.path_params["n"]).png
            self._still(s, s.matter)
            return png

        async def work() -> Response:
            return Response(await run_in_threadpool(look), media_type="image/png")

        return await self._safe(work)

    async def _word(self, request: Request) -> Response:
        def save() -> bytes:
            s = self.session(request)
            last = s.last
            self._still(s, s.matter)
            if not last:
                raise Refused("there is no answer to save")
            data = quiet(word.document, last.matter, s.user, plain(answer(last.answer, last.asked)))
            self._still(s, last.matter)
            self.app.exported(s.user, last.matter, last.answer, data)  # checks the access, and writes the log before anything leaves
            return data

        async def work() -> Response:
            return Response(await run_in_threadpool(save), media_type=word.KIND)

        return await self._safe(work)

    # -- a partner --
    def pack(self, s: Session, _: Any) -> dict[str, Any]:
        s.pack_seen = self.app.pack_seen(s.user)
        return {"items": self.app.pack(s.user), "print": s.pack_seen[:12], "closed": self.app.closed_matters(s.user)}

    def approve(self, s: Session, _: Any) -> dict[str, Any]:
        if s.pack_seen != self.app.pack_seen(s.user):
            raise Refused("the pack has changed. Look at it again first")
        return {"approved": self.app.approve_pack(s.user, s.pack_seen)}

    def note(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        if not str(x["text"]).strip():
            raise Refused("write the note")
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
            s, data = await run_in_threadpool(self.session, request), bytearray()
            if s.role == "lawyer":
                raise PermissionError("this is not open to your role")
            async for part in request.stream():
                data += part
                if len(data) > LONGEST:
                    raise TooLarge("this file is too large")
            suffix = Path(request.path_params["name"]).suffix.lower()
            if suffix not in (".pdf", ".txt", ".png", ".jpg", ".jpeg"):
                raise Refused("only a PDF, a text file or a picture of a scan")

            def read_and_compare() -> Any:
                try:
                    doc = seed.read_bytes(bytes(data), suffix)
                except Exception as e:  # a broken file can raise anything
                    raise Refused(f"this file cannot be read ({type(e).__name__})") from None
                if not doc.text.strip():
                    raise Refused(doc.unread or "there is no text in this file")
                return self.app.compare(s.user, request.path_params["code"], doc.text)

            return self._json(await run_in_threadpool(read_and_compare))

        return await self._safe(work)

    # -- the risk partner --
    def firm(self, s: Session, _: Any) -> dict[str, Any]:
        return {**self.app.overview(s.user), "teams": TEAMS}

    def withdraw(self, s: Session, x: dict[str, Any]) -> dict[str, Any]:
        seconds = self.app.revoke(x["matter"], by=s.user)
        return {"seconds": seconds, "text": self.app.certificate(x["matter"]), "backup": bool(self.app.last_backup)}

    # -- start and end --
    def start(self, port: int = 8000) -> str:
        """Starts it beside the terminal, and returns the address. If another program has the port, it takes a free one."""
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
        self.hosts = {f"127.0.0.1:{port}"}  # not localhost: another program can have that name on ::1, with the same port
        self._server = uvicorn.Server(
            uvicorn.Config(
                self.asgi, log_level="error", access_log=False, server_header=False, proxy_headers=False, ws="none", lifespan="off"
            )
        )
        threading.Thread(target=self._server.run, kwargs={"sockets": [sock]}, daemon=True).start()
        threading.Thread(target=self._sweeps, daemon=True).start()
        return f"http://127.0.0.1:{port}/"

    def _sweeps(self) -> None:
        while not self._closed.wait(SWEEP):
            self.sweep()

    def close(self) -> None:
        """A withdrawal that is running ends first, as in the terminal."""
        self._closed.set()
        with self._lock:
            sessions, self.sessions = list(self.sessions.values()), {}
        for s in sessions:
            self._forget(s)
        self.app.until_withdrawn()
        if self._server:
            self._server.should_exit = True
