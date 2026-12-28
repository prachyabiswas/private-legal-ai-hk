"""Tests for demo.py."""

import _thread
import os
import re
import socket
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection, IncompleteRead
from pathlib import Path

import pytest
from helpers import MANIFEST, NO_MEMORY, REPO, SPOKEN, Q, honest, passages, restart, short_lines

import demo
from demo import quote_only
from legal_ai import llm, seed
from legal_ai.app import App
from legal_ai.ingest import make_chunks
from legal_ai.llm import (
    PromptTooLong,
)
from legal_ai.retrieve import BGEEmbedder, HashEmbedder
from legal_ai.seed import DiskCache, load_core


# ---- a lawyer moves to another team (R2) -----------------------------------------------------------------------------
def test_the_demo_signs_a_lawyer_out_after_a_move(world, capsys):
    d = demo.Demo(world)
    d.do("/as alice m_acme")
    d.do("/move alice DR")
    assert "no team" in capsys.readouterr().out and "alice @ m_acme" in d.prompt()
    d.do("/move bob ma")
    assert "alice @ m_acme" in d.prompt()  # somebody else moved
    d.do("/move alice dr")
    assert "signed out" in capsys.readouterr().out and "alice" not in d.prompt() and "m_acme" not in d.prompt()
    for line in (Q, "/old " + Q, "/papers"):
        records = len(world.audit.records())
        d.do(line)
        assert "/as" in capsys.readouterr().out and len(world.audit.records()) == records
    d.do("/as bob m_beta")
    d.do("/leave bob")
    assert "bob" not in d.prompt()


# ---- partners --------------------------------------------------------------------------------------------------------
def test_conflict_and_decision_in_the_demo(two, capsys):
    d = demo.Demo(two)
    d.do("/as alice m_acme")

    def out(line):
        capsys.readouterr()
        d.do(line)
        return capsys.readouterr().out

    code = two.ask("alice", "m_acme", Q)["audit_hash"][:12]
    assert "alice" in out("/conflict m_acme m_new") and "REFUSED: alice may not open m_acme" in out(Q)
    assert "REFUSED" in out("/decide alice m_acme") and "REFUSED" in out(f"/audit {code}")  # she cannot decide for herself
    assert "m_acme" in out("/who").split("alice")[1].split("\n")[0]
    d.do("/as risk.partner")
    assert d.prompt() == "risk.partner> " and "m_new stays closed" in out("/decide alice m_acme")
    assert "/as" in out(Q)  # a partner asks nothing
    assert "risk.partner" in out("/log")
    d.do("/as partner.ma")
    assert d.prompt() == "partner.ma> " and f"sealed question: {Q}" in out(f"/audit {code}")
    assert "matter" in out("/as alice") and d.prompt() == "partner.ma> "
    records = {r["outcome"]: r.get("by") for r in two.audit.records()}
    assert records["conflict"] == records["decided"] == "risk.partner"


# ---- sources first (R3, R4) ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("error", [ConnectionRefusedError(), IncompleteRead(b""), RuntimeError("x"), PromptTooLong(), KeyError("message")])
def test_the_demo_keeps_the_sources_and_stays_open_when_the_model_is_off(screen, error):
    def off(*a):
        raise error

    screen.generate = off
    said = screen.out(Q)
    assert "Sources" in said and "spa" in said and said.count("The model did not answer") == 1 and "Traceback" not in said
    assert screen.audit.records()[-1]["outcome"] == "error" and screen.audit.records()[-1]["error"] == type(error).__name__
    screen.generate = honest
    assert "quote:" in screen.out(Q)


def test_ctrl_c_stops_the_answer_and_not_the_demo(screen, monkeypatch, capsys):
    go = threading.Event()

    def slow(q, s, style=""):
        _thread.interrupt_main()
        go.wait(20)
        return honest(q, s)

    screen.generate = slow
    said = screen.out(Q)
    go.set()
    assert "Sources" in said and "Stopped" in said and "quote:" not in said and screen.audit.records()[-1]["outcome"] == "stopped"
    screen.generate = honest
    erase = screen.store.erase
    monkeypatch.setattr(screen.store, "erase", lambda m: _thread.interrupt_main() or time.sleep(0.4) or erase(m))
    said = screen.out("/revoke m_acme")  # a withdrawal is never cut in half
    assert "wait" in said and "Nothing of this matter was found" in said
    typed = iter([KeyboardInterrupt(), "/who", KeyboardInterrupt(), "/quit"])

    def read(prompt):
        x = next(typed)
        if isinstance(x, BaseException):
            raise x
        return x

    demo.loop(screen.d, read)
    assert "alice" in capsys.readouterr().out and next(typed, None) is None


def test_ctrl_c_never_ends_the_wait_too_early(monkeypatch):
    """Before Python 3.13, a thread counts as finished once Ctrl+C has interrupted join(). So the wait may not ask the thread."""
    monkeypatch.setattr(threading.Thread, "is_alive", lambda self: False)
    assert demo.Demo.wait(lambda: time.sleep(0.3) or "done") == "done"
    with pytest.raises(ValueError):
        demo.Demo.wait(lambda: time.sleep(0.3) or int("x"))


def test_a_command_during_an_answer(screen):
    screen.generate = quote_only
    question = "What does the seller warrant about pending litigation against the company?"
    start = time.monotonic()
    assert "quote:" in screen.out(question) and time.monotonic() - start < 5
    said = screen.out(f"/during /move alice dr | {question}")
    order = [said.index(x) for x in ("Sources", "alice is now in dr", "signed out", "withheld")]
    assert order == sorted(order) and "quote:" not in said and "sources" in said[order[-1] :]
    assert [r["outcome"] for r in screen.audit.records()[-3:]] == ["sources_shown", "moved", "withheld"]
    screen.d.do("/as bob m_beta")
    said = screen.out("/during /move alice DR | How late was the delivery in weeks?")
    assert "no team" in said and "quote:" in said  # the command failed, and the answer comes
    for bad in ("/during /quit | x", "/during /as alice m_acme | x", "/during /who", "/during hello | x", "/during /during /who | x"):
        assert "/during" in screen.out(bad) and "bob" in screen.d.prompt()
    screen.d.do("/as bob m_acme")
    assert "alice" not in screen.out("/during /who | anything")  # refused at once, so nothing was written during which it could run


# ---- run folder and key folder ---------------------------------------------------------------------------------------
def test_the_demo_uses_the_agreed_folders_and_refuses_a_bad_one(capsys):
    a = demo.options(["--dataset", "x"])
    assert Path(a.run_dir) == Path.home() / "legal-ai-demo" and Path(a.key_dir) == Path.home() / "legal-ai-keys"
    with pytest.raises(SystemExit):
        demo.build(demo.options(["--dataset", "x", "--embedder", "hash", "--llm", "none", "--run-dir", str(REPO / "prototype/run")]))
    assert not (REPO / "prototype/run").exists()


def test_the_demo_finds_the_dataset_next_to_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # from every folder
    assert Path(demo.options([]).dataset) == REPO / "dataset"
    assert demo.options(["--dataset", "x"]).dataset == "x"
    base = ["--embedder", "hash", "--llm", "none", "--run-dir", str(tmp_path / "run"), "--key-dir", str(tmp_path / "keys")]
    with pytest.raises(SystemExit) as e:
        demo.build(demo.options([*base, "--dataset", str(tmp_path / "nothing")]))
    assert "no dataset" in str(e.value) and "--dataset" in str(e.value) and not (tmp_path / "run").exists()


@pytest.mark.parametrize(
    "error, words",
    [
        (ImportError("No module named 'sentence_transformers'"), ("sentence-transformers", "pip install")),
        (OSError("a long text of the hub"), ("BAAI/bge-m3", "not on this computer")),
    ],
)
def test_without_the_model_packages_the_demo_says_what_is_missing(tmp_path, monkeypatch, error, words):
    def missing(name):
        raise error

    monkeypatch.setattr(demo, "BGEEmbedder", missing)
    with pytest.raises(SystemExit) as e:
        demo.build(demo.options(["--run-dir", str(tmp_path / "run"), "--key-dir", str(tmp_path / "keys")]))
    assert all(w in str(e.value) for w in (*words, demo.NO_MODELS)) and "long text" not in str(e.value) and not (tmp_path / "run").exists()


def test_fresh_deletes_only_the_three_folders_of_the_demo(home, tmp_path):
    for f in ("legal-ai-demo", "legal-ai-keys", "legal-ai-backup", "legal-ai-run", "Documents"):
        (home / f / "deep").mkdir(parents=True)
        (home / f / "deep/x").write_text("x")

    def here():
        return sorted(p.name for p in home.iterdir())

    base = ["--dataset", "x", "--fresh"]
    for more in (["--run-dir", str(tmp_path / "other")], ["--key-dir", str(home / "Documents")], ["--backup-dir", str(home)]):
        with pytest.raises(SystemExit, match="REFUSED"):
            demo.start_again(demo.options([*base, *more]))
        assert len(here()) == 5
    app = App(home / "legal-ai-demo", home / "legal-ai-keys", HashEmbedder(), honest)  # another demo is still open
    with pytest.raises(SystemExit, match="REFUSED"):
        demo.start_again(demo.options(base))
    assert len(here()) == 5
    app.close()
    demo.start_again(demo.options(base))
    assert here() == ["Documents", "legal-ai-run"]
    demo.start_again(demo.options(base))  # nothing there is fine too
    assert here() == ["Documents", "legal-ai-run"]


# ---- the withdrawn list and saved access -----------------------------------------------------------------------------
def test_the_demo_data_is_loaded_once_and_a_withdrawn_matter_never_again(small, tmp_path):
    app, said = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), honest), []
    load_core(app, small, said.append)
    app.move_team("edward.tam", "dr")
    app.revoke("M-2025-014")
    app.revoke("C-2023-017")
    blob = app.store.blob_sha256("M-2025-033")
    app = restart(app)
    said.clear()
    load_core(app, small, said.append)
    assert [s.split()[1] for s in said if "REFUSED" in s] == ["M-2025-014", "C-2023-017"]
    assert app.store.blob_sha256("M-2025-033") == blob  # taken from the run folder, not read again
    assert app.gate.users["edward.tam"]["team"] == "dr" and "C-2023-017" not in app._styles and "C-2021-008" in app._styles
    f = (
        small
        / "synthetic/matters/M-2025-033"
        / next(r["file"] for r in MANIFEST if r["matter"] == "M-2025-033" and r["file"].endswith(".txt"))
    )
    f.write_text(f.read_text(encoding="utf-8") + "\nOne more line.", encoding="utf-8")
    load_core(app, small)
    assert app.store.blob_sha256("M-2025-033") != blob  # a changed file is read again


def test_the_start_says_in_plain_words_how_each_paper_was_read(bundle, tmp_path, monkeypatch, capsys):
    base = ["--dataset", str(bundle), "--embedder", "hash", "--llm", "none"]

    def said(name, scan):
        monkeypatch.setattr(seed, "_ocr", lambda image: scan)
        folders = [x for what in ("run", "key", "backup") for x in (f"--{what}-dir", str(tmp_path / f"{name}-{what}"))]
        demo.build(demo.options([*base, *folders])).close()
        return capsys.readouterr().out

    out = said("a", seed.Read("Retention sum", "rapidocr"))  # two pages
    assert "[{" not in out and "'file'" not in out and "Ready: 1 matters" in out
    lines = [line for line in out.splitlines() if line.startswith("  ")]
    assert "  Scanned_Completion_Memorandum_EN_ZH.pdf: read with OCR, 28 characters" in lines
    assert "  Attachment_B_Completion_Accounts.pdf: read as text, 854 characters, 492 invisible characters set aside" in lines
    assert len(lines) == 2  # the other papers have nothing to tell
    unread = said("b", seed.Read("", "not read", unread="NOT READ: no OCR in this test"))
    assert "  Scanned_Completion_Memorandum_EN_ZH.pdf: NOT READ" in unread and "[{" not in unread


# ---- retrieval -------------------------------------------------------------------------------------------------------
def test_the_demo_searches_without_the_slow_reranker_and_with_the_measured_limit(tmp_path):
    assert demo.options(["--dataset", "x"]).reranker == "none"
    e = HashEmbedder()
    e.law_limit = 0.6
    assert DiskCache(e, tmp_path).law_limit == 0.6 and BGEEmbedder.law_limits["BAAI/bge-m3"] == 0.6


# ---- clauses ---------------------------------------------------------------------------------------------------------
def test_demo_without_a_model_quotes_the_clause_and_not_only_its_heading():
    pytest.importorskip("pdfplumber")
    (claim,) = quote_only("What is the binding liability cap under Clause 9.1?", list(passages("SPA_Executed_Final_v3.pdf")))["claims"]
    assert "HK$35,000,000" in claim["quote"]


# ---- the model server ------------------------------------------------------------------------------------------------
def test_the_demo_loads_the_model_before_the_first_question(ollama, waits, capsys):
    ollama.first, ollama.reply = [NO_MEMORY], (200, {"message": {"content": ""}, "done_reason": "load"})
    demo.load_model("some-model", ollama.url)
    assert re.search(r"some-model is loaded, after \d+\.\d s", capsys.readouterr().out)
    assert (
        ollama.got["messages"] == [] and ollama.got["options"] == llm.OPTIONS and ollama.asked == 2
    )  # as a question loads it, or it is loaded twice
    ollama.reply = NO_MEMORY
    demo.load_model("some-model", ollama.url)
    assert "too little free memory" in capsys.readouterr().out
    ollama.reply = 404, {"error": "model not found"}
    demo.load_model("some-model", ollama.url)
    assert "some-model is not on this computer" in capsys.readouterr().out
    demo.load_model("some-model", "http://127.0.0.1:9")
    said = capsys.readouterr().out
    assert "does not answer" in said and demo.NO_MODELS in said


# ---- the table of events (F15) ---------------------------------------------------------------------------------------
def test_overnight_in_the_demo_needs_a_model_and_ends(diary, capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["demo.py", "--dataset", "x", "--overnight", "--llm", "none"])
    with pytest.raises(SystemExit, match="needs the model"):
        demo.main()
    diary.shorten = short_lines
    demo.overnight(diary)
    assert "m_long: 11 of 11 long sentences are shorter now" in capsys.readouterr().out
    diary.add_matter("m_more", "ma", make_chunks("m_more", "log", SPOKEN))

    def off(sentences):
        raise ConnectionRefusedError()

    diary.shorten = off
    demo.overnight(diary)
    assert "did not answer" in capsys.readouterr().out


# ---- what the real model showed in the jobs --------------------------------------------------------------------------
def test_the_screen_counts_one_passage():
    assert demo.passages(1) == "1 passage was read" and demo.passages(2) == "2 passages were read"


def test_a_long_quote_is_cut_on_the_screen_with_a_mark():
    c = {"where": "Document: a", "doc": "a", "version": "2025-01-01", "standing": None, "quote": "word " * 60}
    assert '[...]"' in demo.source_of(c) and len(demo.source_of(c)) < 300 and "[...]" not in demo.source_of({**c, "quote": "x" * 200})


# ---- the options -----------------------------------------------------------------------------------------------------
def test_the_help_can_go_into_a_file_that_cannot_show_chinese(tmp_path):
    """Windows writes a file in cp1252 unless it is told otherwise."""
    path = tmp_path / "help.txt"
    with path.open("wb") as f:
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        done = subprocess.run([sys.executable, demo.__file__, "--help"], stdout=f, stderr=subprocess.PIPE, env=env, timeout=120)
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-300:]
    assert "/chronology ??" in path.read_text(encoding="cp1252") and "--fresh" in path.read_text(encoding="cp1252")


def test_the_page_and_the_terminal_run_side_by_side(firm, monkeypatch, capsys):
    opened, seen = [], []
    monkeypatch.setattr(demo.webbrowser, "open", opened.append)

    def health(address):
        line = HTTPConnection(address.split("/")[2], timeout=5)
        line.request("GET", "/api/health")
        return line.getresponse().status

    def loop(d):
        d.do("/move alice dr")
        seen.append(health(opened[-1]))

    monkeypatch.setattr(demo, "loop", loop)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        demo.in_the_browser(firm, demo.options(["--web", "--port", str(port), "--llm", "none"]))
    said = capsys.readouterr().out
    assert seen == [200] and f"Another program uses port {port}" in said and opened[0] in said and "alice is now in dr" in said
    for wrong in ("70000", "-1", "x"):
        with pytest.raises(SystemExit):
            demo.options(["--port", wrong])
