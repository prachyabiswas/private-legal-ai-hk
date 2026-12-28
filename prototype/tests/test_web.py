"""Tests for legal_ai/web.py and legal_ai/word.py: the page in the browser. No browser is needed."""

import http.client
import io
import json
import re
import threading
import time

import pytest
from helpers import REPO, Q, honest, until
from starlette.testclient import TestClient

from legal_ai import web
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
