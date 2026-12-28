"""Tests for legal_ai/web.py and legal_ai/word.py: the page in the browser. No browser is needed."""

import http.client
import io
import json
import re
import socket
import threading
import time

import pytest
from helpers import BUNDLE, REPO, Q, honest, until
from starlette.testclient import TestClient

from legal_ai import page_view, web
from legal_ai.ingest import make_chunks as web_chunks
from legal_ai.web import Web

HOST = "127.0.0.1:8000"
PAGES = REPO / "prototype/legal_ai/pages"


class Tab:
    """One tab of the browser."""

    def __init__(self, site, user=None, matter=None):
        self.site, self.token = site, None
        if user:
            r = self.post("sign-in", user=user)
            assert r.status_code == 200, r.text
            self.token, self.me = r.json()["token"], r.json()
        if matter:
            self.papers = self.post("matter", matter=matter).json()["papers"]

    def head(self):
        return {"X-Session": self.token} if self.token else {}

    def post(self, path, **body):
        return self.site.http.post(f"/api/{path}", json=body, headers=self.head())

    def get(self, path):
        return self.site.http.get(f"/api/{path}", headers=self.head())

    def ask(self, question=Q, **more):
        r = self.post("ask", question=question, **more)
        return [json.loads(line) for line in r.text.splitlines()] if r.status_code == 200 else r

    def ask_while(self, change):
        """`change` runs while the model is writing."""
        started, go, got, app = threading.Event(), threading.Event(), [], self.site.app

        def slow(q, s, style=""):
            started.set()
            assert go.wait(20)
            return honest(q, s)

        before, app.generate = app.generate, slow
        t = threading.Thread(target=lambda: got.append(self.ask()))
        t.start()
        try:
            assert started.wait(20)
            change()
        finally:
            go.set()
            t.join()
            app.generate = before
        return got[0]


@pytest.fixture
def site(firm):
    w = Web(firm)
    w.hosts = {HOST}
    w.http = TestClient(w.asgi, base_url=f"http://{HOST}")
    yield w
    w.close()


def test_the_door(site):
    assert site.http.get("/api/health").json() == {"ok": True}
    page = site.http.get("/")
    assert page.status_code == 200 and "script" in page.text and page.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in page.headers["content-security-policy"] and "unsafe" not in page.headers["content-security-policy"]
    for head in ({"Host": "evil.example"}, {"Origin": "http://evil.example"}, {"Origin": "null"}):
        r = site.http.get("/api/people", headers=head)
        assert r.status_code == 421 and "alice" not in r.text
    people = site.http.get("/api/people").text
    assert "alice" in people and "m_acme" not in people  # who works on which matter can itself be secret
    assert Tab(site).post("sign-in", user="nobody").status_code == 403


def test_nothing_without_a_session(site):
    for route in (r for r in site.asgi.app.routes if r.path.startswith("/api/")):
        path = route.path.replace("{n:int}", "0").replace("{code}", "abc").replace("{name}", "x.txt")
        if path not in ("/api/health", "/api/people", "/api/sign-in"):
            for head in ({}, {"X-Session": "guess"}):
                r = site.http.request("GET" if "GET" in route.methods else "POST", path, headers=head, content=b"{}")
                assert (r.status_code, r.json()) == (401, {"why": "ended"}), path


def test_the_sources_come_first_and_the_log_knows_it(site):
    alice = Tab(site, "alice", "m_acme")
    first, last = alice.ask()
    assert first["kind"] == "sources" and first["sources"] and last["kind"] == "answer" and last["claims"][0]["quote"]
    assert [r["outcome"] for r in site.app.audit.records()[-2:]] == ["sources_shown", "answered"]
    assert last["code"] == site.app.audit.records()[-1]["hash"][:12]
    assert alice.ask("").status_code == 400 and alice.ask("What do all our clients pay?")[-1]["claims"] == []


def test_the_page_beside_a_quote(site):
    alice = Tab(site, "alice", "m_acme")
    claim = alice.ask()[-1]["claims"][0]
    seen = alice.post("beside", n=0).json()
    assert seen["quote"].lower() == claim["quote"].lower() and site.app.audit.records()[-1]["outcome"] == "page_shown"
    assert alice.post("beside", n=5).status_code == 400
    bob = Tab(site, "bob", "m_beta")  # the number of a claim opens only the own answer
    assert bob.post("beside", n=0).status_code == 400 and "litigation" not in bob.post("beside", n=0).text


def test_a_move_while_the_answer_is_written(site):
    alice = Tab(site, "alice", "m_acme")
    lines = alice.ask_while(lambda: Tab(site, "risk.partner").post("move", user="alice", team="dr"))
    assert [x["kind"] for x in lines] == ["sources", "withheld"] and "claims" not in lines[-1]
    for r in (alice.get("session"), alice.post("beside", n=0), alice.post("word"), alice.post("matter", matter="m_acme")):
        assert r.status_code == 401
    again = Tab(site, "alice")
    assert again.me["matters"] == [] and again.post("matter", matter="m_acme").status_code == 403


def test_a_withdrawal_empties_the_tab_of_the_lawyer(site):
    alice, risk = Tab(site, "alice", "m_acme"), Tab(site, "risk.partner")
    alice.ask()
    alice.post("beside", n=0)
    done = risk.post("withdraw", matter="m_acme").json()
    assert "Nothing of this matter was found" in done["text"] and "STILL OUTSIDE" not in done["text"]
    assert alice.get("session").json()["matters"] == []  # the page empties itself when its matter is not in this list
    for r in (alice.post("beside", n=0), alice.get("picture/0"), alice.post("word")):
        assert r.status_code == 403 and "litigation" not in r.text
    assert alice.ask()[-1]["kind"] == "refused"
    assert risk.post("certificate", matter="m_acme").json()["text"] == done["text"]


def test_each_role_opens_only_its_own_rooms(site):
    alice, partner, risk = Tab(site, "alice", "m_acme"), Tab(site, "partner.ma"), Tab(site, "risk.partner")
    records = len(site.app.audit.records())
    for path, body in (
        ("move", {"user": "alice", "team": "dr"}),
        ("grant", {"user": "bob", "matter": "m_beta"}),
        ("leave", {"user": "bob"}),
        ("conflict", {"a": "m_acme", "b": "m_beta"}),
        ("decide", {"user": "alice", "matter": "m_acme"}),
        ("withdraw", {"matter": "m_acme"}),
        ("firm", {}),
    ):
        assert alice.post(path, **body).status_code == partner.post(path, **body).status_code == 403
    for path in ("pack", "approve"):
        assert alice.post(path).status_code == risk.post(path).status_code == 403
    assert partner.ask().status_code == risk.ask().status_code == 403 and risk.post("matter", matter="m_acme").status_code == 403
    assert "m_acme" in site.app.gate.team_of and len(site.app.audit.records()) == records  # nothing has changed
    assert risk.post("firm").json()["people"]


def test_a_word_file_leaves_and_the_certificate_says_so(site):
    docx = pytest.importorskip("docx")
    alice = Tab(site, "alice", "m_acme")
    assert alice.post("word").status_code == 400  # there is no answer yet
    last = alice.ask()[-1]
    r = alice.post("word")
    doc = docx.Document(io.BytesIO(r.content))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert Q in text and last["claims"][0]["quote"] in text and last["code"] in doc.sections[0].footer.paragraphs[0].text
    assert doc.core_properties.author == "alice" and site.app.audit.records()[-1]["outcome"] == "exported"
    site.app.revoke("m_acme")
    assert "STILL OUTSIDE THIS SYSTEM: 1 Word file" in site.app.certificate("m_acme")


def test_two_tabs_are_two_sessions(site):
    one, two = Tab(site, "alice", "m_acme"), Tab(site, "alice")
    assert one.ask()[-1]["kind"] == "answer" and two.ask().status_code == 403  # the second tab has no matter open
    two.post("sign-out")
    assert two.get("session").status_code == 401 and one.get("session").json()["matter"] == "m_acme"


def test_one_answer_at_a_time_and_stop(site):
    alice, seen = Tab(site, "alice", "m_acme"), []

    def meanwhile():
        seen.append(alice.ask().status_code)
        alice.post("stop")

    assert [x["kind"] for x in alice.ask_while(meanwhile)] == ["sources", "stopped"] and seen == [400]
    assert alice.ask()[-1]["kind"] == "answer"


def test_a_closed_browser_stops_the_answer(firm):
    go, site = threading.Event(), Web(firm)
    firm.generate = lambda q, s, style="": go.wait(20) and honest(q, s)
    host = re.sub(r"http://|/$", "", site.start(0))
    try:
        site.http = TestClient(site.asgi, base_url=f"http://{host}")
        alice = Tab(site, "alice", "m_acme")
        line = http.client.HTTPConnection(host, timeout=20)
        line.request("POST", "/api/ask", json.dumps({"question": Q}), alice.head())
        assert json.loads(line.getresponse().readline())["kind"] == "sources"
        line.close()
        until(lambda: firm.audit.records()[-1]["outcome"] == "stopped")
    finally:
        go.set()
        site.close()


def test_a_forgotten_tab_ends(site, monkeypatch):
    alice = Tab(site, "alice", "m_acme")
    now = time.monotonic()
    monkeypatch.setattr(web.time, "monotonic", lambda: now + web.IDLE - 5)
    assert alice.get("session").status_code == 200  # the page asks this by itself, so it is no work of the person
    monkeypatch.setattr(web.time, "monotonic", lambda: now + web.IDLE + 5)
    assert alice.get("session").status_code == 401


def test_records_and_the_comparison_with_the_paper_of_the_firm(site):
    code = Tab(site, "alice", "m_acme").ask()[-1]["code"]
    partner, other = Tab(site, "partner.ma"), Tab(site, "partner.dr")
    r = partner.post("record", code=code).json()
    assert r["user"] == "alice" and r["unbroken"] and r["sealed"]["question"] == Q and any(s["cited"] for s in r["sources"])
    assert other.post("record", code=code).status_code == 403 and code not in other.post("records").text
    from helpers import ACME_EN

    def compare(tab, text, name="spa.txt"):
        return site.http.post(f"/api/compare/{code}/{name}", content=text.encode(), headers=tab.head())

    assert (
        compare(partner, ACME_EN).json()["match"]
        and not compare(partner, ACME_EN.replace("no litigation", "some litigation")).json()["match"]
    )
    assert compare(other, ACME_EN).status_code == 403 and compare(partner, ACME_EN, "spa.exe").status_code == 400


def test_the_page_comes_from_this_computer_and_shows_text_only():
    for p in PAGES.iterdir():
        text = p.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        assert not re.search(r"https?://|//cdn|@import|url\(", text), p.name
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|localStorage|document\.cookie", text), p.name


# ---- holes that a second look found ---------------------------------------------------------------------------------------
def after(monkeypatch, where, name, change):
    """`change` runs once, right after this function gave its result: the access ends between two steps."""
    run, left = getattr(where, name), [change]

    def slow(*a, **k):
        out = run(*a, **k)
        if left:
            left.pop()()
        return out

    monkeypatch.setattr(where, name, slow)


CHANGES = {
    "move": lambda app: app.move_team("alice", "dr"),
    "leave": lambda app: app.offboard("alice"),
    "withdrawal": lambda app: app.revoke("m_acme"),
    "conflict": lambda app: app.add_conflict("m_acme", "m_new"),
}


@pytest.fixture
def torn(two):
    """alice has opened both sides of a conflict that is not found yet."""
    w = Web(two)
    w.hosts = {HOST}
    w.http = TestClient(w.asgi, base_url=f"http://{HOST}")
    yield w
    w.close()


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("step", ["source", "answer"])
def test_the_last_lines_on_their_way_are_held_back(torn, monkeypatch, change, step):
    alice = Tab(torn, "alice", "m_acme")
    after(monkeypatch, web, step, lambda: CHANGES[change](torn.app))  # the App has released it, and the browser does not have it yet
    r = torn.http.post("/api/ask", json={"question": Q}, headers=alice.head())
    assert json.loads(r.text.splitlines()[-1])["kind"] == "withheld" and '"claims"' not in r.text
    assert step == "answer" or "litigation" not in r.text and '"sources"' not in r.text


def test_a_sign_out_holds_the_last_lines_back(site, monkeypatch):
    alice = Tab(site, "alice", "m_acme")
    after(monkeypatch, web, "answer", lambda: alice.post("sign-out"))
    assert [x["kind"] for x in alice.ask()] == ["sources", "withheld"]


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("path", ["matter", "beside", "word", "picture"])
def test_what_was_made_before_the_access_ended_does_not_leave(torn, monkeypatch, change, path):
    alice = Tab(torn, "alice", "m_acme")
    alice.ask()
    where, name = {"matter": (torn.app, "papers"), "word": (web.word, "document")}.get(path, (torn.app, "paper_of"))
    after(monkeypatch, where, name, lambda: CHANGES[change](torn.app))
    r = alice.get("picture/0") if path == "picture" else alice.post(path, matter="m_acme", n=0)
    assert r.status_code in (401, 403) and "spa" not in r.text and "litigation" not in r.text
    assert not any(x["outcome"] == "exported" for x in torn.app.audit.records())


def test_a_sign_out_during_a_request(site, monkeypatch):
    alice = Tab(site, "alice", "m_acme")
    alice.ask()
    after(monkeypatch, web.word, "document", lambda: alice.post("sign-out"))
    assert alice.post("word").status_code == 401


def test_a_withdrawal_leaves_no_answer_in_the_memory_of_a_forgotten_tab(firm):
    site = Web(firm)
    site.start(0)
    site.http = TestClient(site.asgi, base_url=f"http://{next(iter(site.hosts))}")
    try:
        alice, gone = Tab(site, "alice", "m_acme"), Tab(site, "carl", "m_acme")
        alice.ask()
        gone.ask()
        assert sum(bool(s.last) for s in site.sessions.values()) == 2
        firm.revoke("m_acme")  # typed in the terminal. Neither tab says anything any more
        until(lambda: not any(s.last for s in site.sessions.values()))
        firm.offboard("carl")
        until(lambda: gone.token not in site.sessions)
    finally:
        site.close()


def test_the_page_of_a_partner_hears_of_a_withdrawal(site, monkeypatch):
    """An open record shows the question, the answer and the names of papers, so the page has to know when to empty itself."""
    code = Tab(site, "alice", "m_acme").ask()[-1]["code"]
    partner, other, risk = Tab(site, "partner.ma"), Tab(site, "partner.dr"), Tab(site, "risk.partner")
    assert partner.get("session").json()["withdrawn"] == []
    after(monkeypatch, site.app, "open_sealed", lambda: site.app.revoke("m_acme"))
    r = partner.post("record", code=code)  # the withdrawal came while the record was being opened
    assert r.json()["erased"] and not r.json()["sealed"] and Q not in r.text and "spa" not in r.text
    assert partner.get("session").json()["withdrawn"] == risk.get("session").json()["withdrawn"] == ["m_acme"]
    assert other.get("session").json()["withdrawn"] == [] and "withdrawn" not in Tab(site, "alice").get("session").json()


def test_every_other_door_of_a_partner_and_of_the_risk_partner(site):
    code = Tab(site, "alice", "m_acme").ask()[-1]["code"]
    alice, partner, other = Tab(site, "alice", "m_acme"), Tab(site, "partner.ma"), Tab(site, "partner.dr")
    assert alice.post("records").status_code == 403  # the page has no such room for a lawyer. A refused grant names a matter
    for tab in (alice, partner, other):
        assert tab.post("certificate", matter="m_acme").status_code == 403
    known, unknown = other.post("record", code=code), other.post("record", code="0" * 12)
    assert (known.status_code, known.text) == (unknown.status_code, unknown.text) == (403, known.text)
    assert alice.post("record", code=code).status_code == 403
    r = site.http.post(f"/api/compare/{code}/x.pdf", content=b"broken", headers=alice.head())
    assert r.status_code == 403  # before any file of a lawyer is read


def test_a_closed_matter_looks_like_none_at_all(torn):
    torn.app.revoke("m_beta")
    torn.app.add_conflict("m_acme", "m_new")
    alice, said = Tab(torn, "alice"), set()
    for matter in ("m_acme", "m_beta", "m_nothing"):
        r = alice.post("matter", matter=matter)
        said.add((r.status_code, r.text.replace(matter, "*")))
    assert len(said) == 1 and next(iter(said))[0] == 403


def test_no_other_page_and_no_other_name(site):
    for head in (
        {"Host": "localhost:8000"},  # another program can hold this name on ::1, with the same port
        {"Origin": "http://localhost:8000"},
        {"Origin": "http://127.0.0.1:9000"},
        {"Origin": "https://127.0.0.1:8000"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},  # another port of this computer
    ):
        for method, path in (("GET", "/api/people"), ("GET", "/app.js"), ("POST", "/api/sign-in"), ("OPTIONS", "/api/sign-in")):
            r = site.http.request(method, path, headers=head, content=b'{"user": "alice"}')
            assert r.status_code == 421 and "access-control-allow-origin" not in r.headers, head
    assert not site.sessions
    assert site.http.get("/", headers={"Sec-Fetch-Site": "none"}).status_code == 200
    head = site.http.get("/").headers
    assert head["cross-origin-resource-policy"] == "same-origin" and head["cross-origin-opener-policy"] == "same-origin"
    assert "require-trusted-types-for 'script'" in head["content-security-policy"]


@pytest.mark.parametrize("taken", ["127.0.0.1", "0.0.0.0"])
def test_a_port_that_another_program_holds(firm, taken):
    with socket.socket() as other:
        other.bind((taken, 0))
        other.listen()
        port, site = other.getsockname()[1], Web(firm)
        try:
            address = site.start(port)
            assert next(iter(site.hosts)) in address and (taken != "127.0.0.1" or not address.endswith(f":{port}/"))
            line = http.client.HTTPConnection(next(iter(site.hosts)), timeout=20)  # our page answers there, and not the other program
            line.request("GET", "/api/health")
            assert json.loads(line.getresponse().read()) == {"ok": True}
            line.close()
            with pytest.raises(OSError), socket.socket() as thief:  # nobody else gets our port either
                thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                thief.bind(("127.0.0.1", int(address.rstrip("/").rpartition(":")[2])))
        finally:
            site.close()


def test_a_request_that_is_too_large_or_no_object(site):
    alice = Tab(site, "alice", "m_acme")
    for path in ("ask", "matter", "sign-in"):
        for body, code in ((b"[1]", 400), (b"5", 400), (b"{", 400), (b'{"question": "' + b"x" * 200_000 + b'"}', 413)):
            assert site.http.post(f"/api/{path}", content=body, headers=alice.head()).status_code == code, (path, body[:9])


SECRET = "the settlement figure is nine million"


def test_no_error_shows_text_of_a_paper(site, monkeypatch):
    def broken(*a, **k):
        raise ValueError(SECRET)

    alice, partner = Tab(site, "alice", "m_acme"), Tab(site, "partner.ma")
    code = alice.ask()[-1]["code"]
    monkeypatch.setattr(web.seed, "read_bytes", broken)
    r = site.http.post(f"/api/compare/{code}/x.pdf", content=b"broken", headers=partner.head())
    assert r.status_code == 400 and SECRET not in r.text
    for where, name, path in ((site.app, "paper_of", "beside"), (web.word, "document", "word")):
        with monkeypatch.context() as m:
            m.setattr(where, name, broken)
            r = alice.post(path, n=0)
            assert r.status_code == 500 and SECRET not in r.text, path
    with monkeypatch.context() as m:
        m.setattr(site.app, "paper_of", broken)
        assert SECRET not in alice.get("picture/0").text
    for step in ("generate", "retrieve"):
        with monkeypatch.context() as m:
            m.setattr(site.app, step, broken)
            last = alice.ask()[-1]
            assert last["kind"] == "failed" and SECRET not in str(last), step


HOSTILE = (
    "Clause 5.3: <img src=x onerror=alert(1)><script>alert(1)</script> The Seller\u202e warrants\x0b that no\x00 litigation is pending."
)


def test_a_hostile_paper_changes_neither_the_page_nor_the_word_file(site):
    docx = pytest.importorskip("docx")
    app = site.app
    app.add_matter("m_bad", "ma", web_chunks("m_bad", "letter", HOSTILE))
    app.grant("alice", "m_bad")
    app.generate = lambda q, s, style="": {
        "claims": [{"text": "The Seller\x0b warrants\u202e it.", "source": "S1", "quote": s[0]["parent"][len(s[0]["label"]) :]}]
    }
    alice = Tab(site, "alice", "m_bad")
    r = site.http.post("/api/ask", json={"question": Q}, headers=alice.head())
    last = json.loads(r.text.splitlines()[-1])
    seen, saved = alice.post("beside", n=0), alice.post("word")
    assert last["kind"] == "answer" and seen.status_code == saved.status_code == 200
    quote = last["claims"][0]["quote"]
    assert "<script>alert(1)</script>" in quote  # as words. The page puts every word in as text
    doc = docx.Document(io.BytesIO(saved.content))
    words = "\n".join(p.text for p in doc.paragraphs)
    assert quote in words
    for text in (r.text, seen.text, words, *last["claims"][0].values()):
        assert not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", str(text))


def test_the_mark_on_a_page_is_where_the_browser_scrolls_to():
    data = (BUNDLE / "SPA_Executed_Final_v3.pdf").read_bytes()
    high = page_view.picture(data, ".pdf", "GOLDEN WHARF ESTATES LIMITED", "GOLDEN WHARF ESTATES LIMITED")
    low = page_view.picture(data, ".pdf", "6.1 Retention. The Purchaser keeps back", "6.1 Retention. The Purchaser keeps back")
    assert high.page == low.page == 1 and 0 < high.top < 0.4 < low.top < 1


def test_half_a_character_cannot_break_the_page():
    assert web.plain({"a": ["x\ud800y", ("\u202e1\x00",)], "n": 5, "中文\n": "中文\t\n"}) == {
        "a": ["xy", ["1"]],
        "n": 5,
        "中文\n": "中文\t\n",
    }


def test_the_word_file_carries_the_warnings(site):
    docx = pytest.importorskip("docx")
    alice = Tab(site, "alice", "m_acme")
    last = alice.ask()[-1]
    assert any("instruction to the AI" in w for w in last["warnings"])  # one of the papers holds an order to the AI
    paper = {"standing": "a letter", "author": "neither", "binding": False}
    assert not any("order" in words for words, _ in web.badges(paper, False, "x"))
    assert any("order to the AI" in words for words, _ in web.badges({**paper, "flagged": True}, False, "x"))
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(alice.post("word").content)).paragraphs)
    assert all(w in text for w in last["warnings"])


def test_a_page_belongs_to_its_answer(site, monkeypatch):
    """The page of an earlier answer that comes late never stands beside the new one."""
    alice = Tab(site, "alice", "m_acme")
    alice.ask()
    session, paper_of = site.sessions[alice.token], site.app.paper_of

    def slow(view, claim):
        monkeypatch.setattr(site.app, "paper_of", paper_of)
        site.app.generate = lambda q, s, style="": {
            "claims": [{"text": "b", "source": "S2", "quote": s[1]["parent"][len(s[1]["label"]) :][:30]}]
        }
        slow.new = alice.ask()[-1]
        return paper_of(view, claim)

    monkeypatch.setattr(site.app, "paper_of", slow)
    alice.post("beside", n=0)
    assert session.last and alice.post("beside", n=0).json()["quote"].lower() == slow.new["claims"][0]["quote"].lower()


def test_the_terminal_does_not_close_a_page_that_is_open_in_the_browser(site, monkeypatch):
    alice = Tab(site, "alice", "m_acme")
    alice.ask()
    after(monkeypatch, site.app, "paper_of", site.app.close_views)  # /as in the terminal
    assert alice.post("beside", n=0).status_code == 200


def test_the_end_waits_for_a_withdrawal(firm, monkeypatch):
    site, started, go = Web(firm), threading.Event(), threading.Event()
    finish = firm._finish

    def slow(*a, **k):
        started.set()
        assert go.wait(20)
        return finish(*a, **k)

    monkeypatch.setattr(firm, "_finish", slow)
    t = threading.Thread(target=lambda: firm.revoke("m_acme"))
    t.start()
    assert started.wait(20)
    end = threading.Thread(target=site.close)
    end.start()
    end.join(0.3)
    assert end.is_alive()  # /quit in the terminal does not cut it in half
    go.set()
    end.join(20)
    t.join(20)
    assert not end.is_alive() and "DELETION CERTIFICATE" in firm.certificate("m_acme")


def test_the_browser_sends_no_words_away():
    """Chrome and Edge can send typed words to a spelling service, and a whole page to a translation service."""
    page = (PAGES / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<html [^>]*translate="no"', page) and re.search(r'<html [^>]*spellcheck="false"', page)
    assert 'name="google" content="notranslate"' in page and 'writingsuggestions="false"' in page


def test_the_page_covers_itself_while_the_check_gets_no_reply():
    """A withdrawal with the real models searches for leftovers for some seconds and holds the lock, so the check has to wait. No text
    leaves in that time, but the page still showed what it had. The browser itself was looked at by hand."""
    code = (PAGES / "app.js").read_text(encoding="utf-8")
    check = code[code.index("async function check()") : code.index("setInterval(check, 2000)")]
    assert 'setTimeout(() => { if (me && me === mine && holdsText()) { main.classList.add("wait")' in check and "}, 1000)" in check
    assert 'finally { clearTimeout(cover); check.busy = false; main.classList.remove("wait"); }' in check
    assert 'x.kind === "stopped" && mine.byHand' in code  # an answer that the server stopped is not one that the lawyer stopped
    assert "#main.wait { opacity: 0 }" in (PAGES / "app.css").read_text(encoding="utf-8")
