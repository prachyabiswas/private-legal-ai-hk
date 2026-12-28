"""The fixtures. No network, no models."""

import csv
import json
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import pytest

import demo
import offline_proof
from demo import quote_only
from legal_ai import llm, seed
from legal_ai.app import App
from legal_ai.ingest import make_authority_chunks, make_chunks
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import DiskCache, load_core, reader_version

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dataset/tools"))
from helpers import (
    ACME_BAD,
    ACME_EN,
    ACME_OLD,
    ACME_ZH,
    BETA,
    BUNDLE,
    CAP,
    CAP_Q,
    DEAL,
    LAW,
    MANIFEST,
    REPO,
    S3,
    SPOKEN,
    Limited,
    Q,
    Vectors,
    honest,
)


@pytest.fixture
def world(tmp_path):
    seen = {}

    def spy(q, s, style=""):
        seen.update(ids=[c["id"] for c in s], text=" ".join(c["parent"] for c in s), style=style)
        return honest(q, s)

    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), spy)
    app.add_authority(make_authority_chunks("cap71_en", LAW))
    app.add_matter(
        "m_acme",
        "ma",
        make_chunks("m_acme", "spa", ACME_EN)
        + make_chunks("m_acme", "spa_zh", ACME_ZH)
        + make_chunks("m_acme", "disc", ACME_BAD)
        + make_chunks("m_acme", "draft", ACME_OLD, superseded=True),
    )
    app.add_matter("m_beta", "dr", make_chunks("m_beta", "ws", BETA))
    app.gate.add_user("alice", "ma")
    app.gate.grant("alice", "m_acme")
    app.gate.add_user("bob", "dr")
    app.gate.grant("bob", "m_beta")
    app.seen = seen
    return app


@pytest.fixture
def two(firm):
    """alice has opened m_acme and m_new. carl has only m_acme, and dora only m_new."""
    firm.add_matter("m_new", "ma", make_chunks("m_new", "note", "The litigation about NEW-FACT needs a warranty."))
    firm.gate.add_user("dora", "ma")
    firm.grant("alice", "m_new")
    firm.grant("dora", "m_new")
    return firm


@pytest.fixture
def screen(world, capsys, monkeypatch):
    world.d = demo.Demo(world)
    world.d.do("/as alice m_acme")

    def out(line):
        capsys.readouterr()
        world.d.do(line)
        return capsys.readouterr().out

    world.out = out
    monkeypatch.setattr(demo, "WAIT", 0.3)
    return world


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder for the test, so that the real one is never touched."""
    for name in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    assert Path.home() == tmp_path / "home"
    return tmp_path / "home"


@pytest.fixture
def firm(world):
    """The same two matters, with lawyers, a conflict and a style note that were entered through the App."""
    world.gate.users.clear()
    world.gate.history.clear()
    world.seed_access(
        "test",
        [
            {"user": "alice", "team": "ma", "matters": ["m_acme"]},
            {"user": "bob", "team": "dr", "matters": ["m_beta"]},
            {"user": "carl", "team": "ma", "matters": ["m_acme"]},
        ],
        [["m_acme", "m_beta"]],
    )
    world.add_style("m_acme", "ma", "Name the buyer first, then the clause.", "partner.ma")
    return world


@pytest.fixture
def cached(tmp_path):
    cache = DiskCache(Vectors(), tmp_path / "cache")
    app = App(tmp_path / "run", tmp_path / "keys", cache, honest)
    app.add_authority(make_authority_chunks("cap71_en", LAW))
    acme = make_chunks("m_acme", "spa_draft_final", ACME_EN, doc_title="spa draft final") + make_chunks("m_acme", "spa_chinese", ACME_ZH)
    app.add_matter("m_acme", "ma", acme)
    app.add_matter("m_beta", "dr", make_chunks("m_beta", "ws", BETA))
    app.seed_access(
        "test",
        [{"user": "alice", "team": "ma", "matters": ["m_acme"]}, {"user": "bob", "team": "dr", "matters": ["m_beta"]}],
        [["m_acme", "m_beta"]],
    )
    app.acme = acme
    return app


@pytest.fixture
def server():
    """A stand-in for Ollama that keeps prompts in its memory. After an unload request the model stays on the list for three more looks."""

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            srv = self.server
            if srv.leaving:
                srv.leaving -= not srv.stuck
                if not srv.leaving:
                    srv.loaded, srv.memory = False, []
            srv.did.append(self.path + (" listed" if srv.loaded else " empty"))
            self.reply({"models": [{"name": "some:model", "model": "some:model"}] if srv.loaded else []})

        def do_POST(self):
            srv, body = self.server, json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/api/chat" or body["model"] != "some:model":
                return self.reply({"error": "wrong request"})
            if not body["messages"]:
                srv.did.append("unload" if body.get("keep_alive") == 0 else "load")
                if body.get("keep_alive") == 0:
                    srv.leaving = 3
                    return self.reply({"message": {"content": ""}, "done": True, "done_reason": "unload"})
                srv.loaded, srv.options = True, body["options"]
                return self.reply({"message": {"content": ""}, "done": True, "done_reason": "load"})
            question = body["messages"][-1]["content"].rpartition("Question: ")[2].partition("\n")[0]
            srv.loaded = True
            srv.memory.append(body["messages"][-1]["content"])
            srv.asked_with = body["options"]
            srv.did.append(f"start {question}")
            assert srv.go.wait(20)
            srv.did.append(f"end {question}")
            self.reply({"message": {"content": '{"claims": []}'}, "done": True, "done_reason": "stop", "eval_count": 5})

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.url, srv.did, srv.memory, srv.loaded, srv.leaving, srv.stuck, srv.go = (
        f"http://127.0.0.1:{srv.server_port}",
        [],
        [],
        False,
        0,
        False,
        threading.Event(),
    )
    srv.go.set()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.go.set()
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def small(tmp_path):
    """Two matters of the dataset, without the law and without files that need a PDF or OCR tool."""
    src, dst = BUNDLE.parents[1], tmp_path / "dataset/synthetic"
    names = "M-2025-014", "M-2025-033"
    rows = [r for r in csv.DictReader((src / "manifest.csv").open(encoding="utf-8")) if r["matter"] in names and r["file"].endswith(".txt")]
    for r in rows:
        (dst / "matters" / r["matter"]).mkdir(parents=True, exist_ok=True)
        shutil.copy(src / "matters" / r["matter"] / r["file"], dst / "matters" / r["matter"])
    with (dst / "manifest.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)
    cfg = json.loads((src / "users.json").read_text(encoding="utf-8"))
    cfg["matters"] = {m: "ma" for m in names}
    cfg["users"] = [{**u, "matters": [m for m in u["matters"] if m in names]} for u in cfg["users"]]
    (dst / "users.json").write_text(json.dumps(cfg), encoding="utf-8")
    for f in ("closed_matter_styles.json", "closed_matters.json"):
        shutil.copy(src / f, dst)
    shutil.copytree(src / "closed", dst / "closed")
    return tmp_path / "dataset"


@pytest.fixture
def asked(small, tmp_path):
    """amy.wong asked about the cap in Draft 2 of M-2025-014. The second value is the audit code."""
    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), quote_only, "some-model")
    app.add_authority(make_authority_chunks("cap71_en", LAW))
    load_core(app, small)
    return app, app.ask("amy.wong", "M-2025-014", CAP_Q)["audit_hash"][:12]


@pytest.fixture
def firm_notes(small, tmp_path):
    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), quote_only)
    load_core(app, small)
    return app


@pytest.fixture
def no_ocr(monkeypatch):
    """As if rapidocr were not installed. Returns a function that installs it."""
    version = seed.metadata.version

    def without(name):
        if name == "rapidocr":
            raise seed.metadata.PackageNotFoundError(name)
        return version(name)

    monkeypatch.setitem(sys.modules, "rapidocr", None)
    monkeypatch.setattr(seed.metadata, "version", without)
    reader_version.cache_clear()

    def install():
        monkeypatch.undo()
        reader_version.cache_clear()

    yield install
    install()


@pytest.fixture
def bundle(tmp_path):
    """M-2025-022 alone, with its five papers."""
    dst = tmp_path / "dataset/synthetic"
    shutil.copytree(BUNDLE, dst / "matters/M-2025-022")
    rows = [r for r in MANIFEST if r["matter"] == "M-2025-022"]
    with (dst / "manifest.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)
    (dst / "users.json").write_text(
        json.dumps(
            {"matters": {"M-2025-022": "dr"}, "conflicts": [], "users": [{"user": "cheryl.fong", "team": "dr", "matters": ["M-2025-022"]}]}
        ),
        encoding="utf-8",
    )
    return tmp_path / "dataset"


@pytest.fixture
def deal(world):
    """Many clauses, so that the search alone does not send them all."""
    fill = "".join(
        f"\n{n}. Matter {n}. " + f"The parties agree on point number {n} of the list as they do in the usual way of business. " * 14
        for n in range(10, 24)
    )
    world.add_matter("m_deal", "ma", make_chunks("m_deal", "deal", DEAL + fill, paper={"author": "neither"}))
    world.gate.grant("alice", "m_deal")
    return world


@pytest.fixture
def ollama():
    """A stand-in for Ollama: keeps the last request and gives the reply that the test sets."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.server.got = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.asked += 1
            code, reply = self.server.first.pop(0) if self.server.first else self.server.reply
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.url, srv.asked, srv.first = f"http://127.0.0.1:{srv.server_port}", 0, []  # `first`: replies that come before the usual one
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def waits(monkeypatch):
    """The seconds that llm.py wanted to wait. The test does not wait."""
    out = []
    monkeypatch.setattr(llm, "sleep", out.append)
    return out


@pytest.fixture
def capped(world):
    """alice's matter with one clause, section 3 of Cap. 71 as S2, and a model that gives the next reply of `world.replies`."""
    clause, law = make_chunks("m_acme", "spa", CAP, paper={"author": "neither", "status": "signed"}), [S3]
    world.retrieve = lambda *a, **k: [{**clause[0], "doc_no": 1}, *law]
    world.asked, world.replies = [], []

    def say(kind, *args):
        world.asked.append((kind, *args))
        reply = world.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return {"claims": reply}

    world.generate = lambda *a: say("answer", *a)
    world.repair = lambda *a: say("repair", *a)
    return world


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    """The whole core dataset, read once for all tests that only ask. Scans are left out, because the OCR is slow and changes."""
    tmp = tmp_path_factory.mktemp("whole")
    with pytest.MonkeyPatch.context() as m:
        m.setattr(seed, "_ocr", lambda image: seed.Read("", "not read", unread="NOT READ: no OCR in this test"))
        app = App(tmp / "run", tmp / "keys", Limited(), honest)
        load_core(app, REPO / "dataset")
    yield app
    app.close()


@pytest.fixture
def diary(world):
    world.add_matter(
        "m_long", "ma", make_chunks("m_long", "log", "".join(f"{n}. {SPOKEN.replace('30 April', f'{n} April')}\n" for n in range(1, 12)))
    )
    world.grant("alice", "m_long")
    return world


@pytest.fixture
def pages(screen, monkeypatch, tmp_path):
    """The demo with a paper on the disk, one answer on the screen, and a browser that only notes the address."""
    opened = []
    monkeypatch.setattr(demo.webbrowser, "open", opened.append)
    path = tmp_path / "spa.txt"
    path.write_text(ACME_EN, encoding="utf-8")
    monkeypatch.setattr(screen, "file_of", lambda matter, doc: path if doc == "spa" else None)
    screen.opened = opened
    screen.out(Q)
    yield screen
    screen.d.close()


@pytest.fixture
def proof(tmp_path, monkeypatch):
    """Runs the proof without a model and without any change of the network. Every address outside this computer is refused by its guard."""
    monkeypatch.setattr(seed, "_ocr", lambda image: seed.Read("", "not read", unread="NOT READ: no OCR in this test"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    out = tmp_path / "offline_proof.md"

    def run(outside=lambda: [], ask=lambda words: ""):
        code = offline_proof.main(
            ["--dataset", str(REPO / "dataset"), "--embedder", "hash", "--llm", "none", "--out", str(out)], ask=ask, outside=outside
        )
        return code, out.read_text(encoding="utf-8")

    run.temp = tmp_path / "temp"
    return run
