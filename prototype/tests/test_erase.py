"""Tests for legal_ai/erase.py: the withdrawal of a matter, the certificate and the withdrawn list."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from helpers import ACME_EN, Q, Stop, Vectors, leftovers, restart, until

from legal_ai.audit import sha
from legal_ai.gate import Withdrawn
from legal_ai.ingest import make_chunks
from legal_ai.llm import (
    forget,
    ollama_generate,
)
from legal_ai.seed import DiskCache


# ---- erasure and audit (R2, R4) --------------------------------------------------------------------------------------
def test_revocation_erases_and_audit_survives(world):
    h = world.ask("alice", "m_acme", Q)["audit_hash"]
    before = world.reconstruct(h, "risk.partner")
    assert {s["check"] for s in before["sources"]} == {"text unchanged"} and not before["matter_revoked"]
    assert world.revoke("m_acme") < 15 * 60
    assert not list(world.store.data.glob("m_acme*")) and "m_acme" not in world.store.matters()
    assert not world._index
    with pytest.raises(PermissionError):
        world.ask("alice", "m_acme", Q)
    with pytest.raises(KeyError):
        world.store.load("m_acme")
    after = world.reconstruct(h[:12], "risk.partner")
    assert after["chain_valid"] and after["matter_revoked"] and after["user"] == "alice"
    assert after["state"] == before["state"] and [s["fp"] for s in after["sources"]] == [s["fp"] for s in before["sources"]]
    assert {s["check"] for s in after["sources"]} == {"erased", "text unchanged"}  # client text gone, public law still there


# ---- the withdrawn list and saved access -----------------------------------------------------------------------------
def test_withdrawn_matter_is_refused_after_a_restart(firm):
    firm.ask("alice", "m_acme", Q)
    firm.revoke("m_acme")
    for app in (firm, restart(firm)):
        for spelling in ("m_acme", "M_ACME ", "m-acme", "\uff4d_acme", "m_\u200bacme"):
            before = len(app.audit.records())
            with pytest.raises(Withdrawn):
                app.add_matter(spelling, "ma", make_chunks("m_acme", "spa", ACME_EN))
            with pytest.raises(Withdrawn):
                app.add_style(spelling, "ma", "Name the buyer first.", "partner.ma")
            assert [(r["outcome"], r["matter"]) for r in app.audit.records()[before:]] == [("intake_refused", "m_acme")] * 2
        with pytest.raises(PermissionError):
            app.grant("alice", "m_acme")
        with pytest.raises(PermissionError):
            app.ask("alice", "m_acme", Q)
        assert "m_acme" not in app.store.matters() and app.ask("bob", "m_beta", "delivery")["hits"]


def test_a_withdrawal_that_stopped_halfway_is_finished_at_the_next_start(firm, monkeypatch):
    def off(*a):
        raise Stop()

    monkeypatch.setattr(firm.store, "erase", off)
    with pytest.raises(Stop):
        firm.revoke("m_acme")
    with pytest.raises(PermissionError):
        firm.ask("alice", "m_acme", Q)
    app = restart(firm)
    assert (
        "m_acme" not in app.store.matters() and not list(app.store.data.glob("m_acme*")) and app.audit.records()[-1]["outcome"] == "revoked"
    )
    assert "finished at the next start" in app.certificate("m_acme")
    records = len(app.audit.records())
    assert len(restart(app).audit.records()) == records  # once is enough


def test_only_a_matter_that_we_have_can_be_withdrawn(firm):
    with pytest.raises(ValueError):
        firm.revoke("m_acmee")  # a typing mistake must not look like a success
    firm.revoke(" M-ACME")
    with pytest.raises(ValueError, match="already"):
        firm.revoke("m_acme")
    for bad in ("../m_x", "m x", "m.x", ""):
        with pytest.raises(ValueError):
            firm.add_matter(bad, "ma", make_chunks("m", "d", "Some text here."))
    with pytest.raises(ValueError, match="m_beta"):
        firm.add_matter("M_Beta", "dr", make_chunks("m", "d", "Some text here."))  # on Windows this would be the same file


def test_the_cache_holds_only_public_law(cached, tmp_path):
    cache = cached.embedder
    cached.ask("alice", "m_acme", Q)
    cache.save()
    law = {sha(c["text"]) for c in cached.authority["chunks"]}
    assert set(cache.mem) == law == set(DiskCache(Vectors(), tmp_path / "cache").mem)


def test_a_cache_from_before_loses_the_withdrawn_matter_on_disk_and_in_memory(cached, tmp_path):
    cache = cached.embedder
    old = [c["text"] for c in cached.acme] + ["another client"]  # as the older program saved it
    cache.mem.update({sha(t): v for t, v in zip(old, Vectors().encode(old), strict=False)})
    cache.save()
    assert sha(old[0]) in DiskCache(Vectors(), tmp_path / "cache").mem
    cached.revoke("m_acme")
    on_disk = DiskCache(Vectors(), tmp_path / "cache").mem
    assert not {sha(t) for t in old[:-1]} & (set(cache.mem) | set(on_disk)) and sha("another client") in on_disk
    cache.only_law()
    cache.save()
    assert set(DiskCache(Vectors(), tmp_path / "cache").mem) == {sha(c["text"]) for c in cached.authority["chunks"]}


def test_nothing_of_a_withdrawn_matter_is_left(cached, tmp_path):
    cached.add_style("m_acme", "ma", "Name the buyer first, then the clause.", "partner.ma")
    cached.ask("alice", "m_acme", Q)
    cached.ask("bob", "m_beta", "delivery")
    cached.embedder.save()
    folders = tmp_path / "run", tmp_path / "keys", tmp_path / "cache"
    assert "m_acme.enc" in {p.name for f in folders for p in f.rglob("*")}
    cached.revoke("m_acme")
    assert leftovers(cached, cached.acme, *folders) == []
    assert not cached._index.keys() & {("m_acme", False), ("m_acme", True)} and "m_acme" not in cached._styles
    assert cached._style_for("ma", "m_other")[1] == []
    app = restart(cached)
    assert leftovers(app, cached.acme, *folders) == [] and "m_acme" not in app._styles


def test_the_certificate_says_what_was_deleted_and_that_nothing_was_found(cached):
    cached.add_style("m_acme", "ma", "Name the buyer first, then the clause.", "partner.ma")
    cached.revoke("m_acme")
    text = (cached.root / "certificates/m_acme.txt").read_text(encoding="utf-8")
    assert text == cached.certificate("m_acme") and len(text.splitlines()) < 25
    for words in (
        "m_acme",
        time.strftime("%Y-%m-%d"),
        "seconds",
        "2 papers",
        "1 style note",
        "Nothing of this matter was found",
        cached.audit.records()[-1]["hash"],
    ):
        assert words in text, words
    assert "spa" not in text.lower() and "Acme" not in text


def test_a_stop_after_the_certificate_does_not_make_the_next_search_find_it(cached, monkeypatch):
    save, calls = cached._save, []

    def last_save():
        calls.append(1)
        if len(calls) == 2:
            raise Stop()
        save()

    monkeypatch.setattr(cached, "_save", last_save)
    cached.ask("alice", "m_acme", Q)
    with pytest.raises(Stop):
        cached.revoke("m_acme")
    assert "Nothing of this matter was found" in restart(cached).certificate("m_acme")


@pytest.mark.parametrize("place", ["run", "keys", "cache"])
@pytest.mark.parametrize("what", ["text", "number", "file name", "vector"])
def test_the_search_after_a_withdrawal_finds_a_leftover(cached, tmp_path, place, what):
    c = cached.acme[-1]
    left = {
        "text": json.dumps({"x": c["text"]}).encode(),
        "number": b"see M_ACME!",
        "file name": b"spa_draft_final",
        "vector": b"??" + Vectors().encode([c["text"]])[0].tobytes(),
    }[what]
    (tmp_path / place / "deep").mkdir(parents=True)
    (tmp_path / place / "deep/forgotten.bin").write_bytes(left)
    cached.revoke("m_acme")
    assert cached.audit.records()[-1]["search"]["found"] == 1 and "forgotten.bin" in cached.certificate("m_acme")
    assert "Nothing of this matter was found" not in cached.certificate("m_acme")


def with_server(app, server, **limits):
    app = restart(app, forget_model=lambda: forget("some:model", server.url, **limits))
    app.generate = lambda q, s, style="": ollama_generate(q, s, style, "some:model", server.url)
    return app


def test_the_model_server_is_unloaded_and_loaded_again_after_a_withdrawal(firm, server):
    app = with_server(firm, server)
    app.ask("alice", "m_acme", Q)
    assert "Acme" in "".join(server.memory)
    app.revoke("m_acme")
    assert server.memory == [] and server.loaded and server.options == server.asked_with
    assert server.did[2:] == ["unload", "/api/ps listed", "/api/ps listed", "/api/ps empty", "load"]
    text, rec = app.certificate("m_acme"), app.audit.records()[-1]
    assert "model server cleared its memory" in text and "loaded again" in text and rec["model_memory_cleared"] is True
    app.forget_model = lambda: forget("some:model", "http://127.0.0.1:1")  # nobody answers
    app.revoke("m_beta")
    assert "did not answer" in app.certificate("m_beta") and "RESTART" in app.certificate("m_beta")


def test_a_model_that_stays_on_the_list_is_reported_within_the_time_limit(firm, server):
    server.stuck, start = True, time.monotonic()
    app = with_server(firm, server, unload_within=0.5)
    app.ask("alice", "m_acme", Q)
    app.revoke("m_acme")
    assert time.monotonic() - start < 15 and "load" not in server.did
    assert "RESTART" in app.certificate("m_acme") and app.audit.records()[-1]["model_memory_cleared"] is False


def test_running_answers_finish_and_new_questions_wait_while_the_model_is_unloaded(firm, server):
    app = with_server(firm, server)
    server.go.clear()
    with ThreadPoolExecutor(4) as ex:
        acme = ex.submit(app.ask, "alice", "m_acme", "acme question")
        running = ex.submit(app.ask, "bob", "m_beta", "first")
        until(lambda: {"start acme question", "start first"} <= set(server.did))
        gone = ex.submit(app.revoke, "m_acme")
        until(lambda: "m_acme" in app.gate.withdrawn and app._held)
        late = ex.submit(app.ask, "bob", "m_beta", "second")
        assert ex._max_workers == 4 and app.papers("bob", "m_beta")  # the lock is free while it waits
        time.sleep(0.3)
        assert "unload" not in server.did and "start second" not in server.did and not gone.done()
        server.go.set()
        assert running.result(20)["message"] and late.result(20)["message"] and gone.result(20) > 0.3
        with pytest.raises(PermissionError):
            acme.result(20)
    order = [server.did.index(x) for x in ("end first", "unload", "/api/ps empty", "load", "start second")]
    assert order == sorted(order) and server.did.index("end acme question") < order[1]
    assert "Acme" not in "".join(server.memory)


def test_a_waiting_question_on_the_withdrawn_matter_never_reaches_the_model(firm, server):
    app, searched, go = with_server(firm, server), threading.Event(), threading.Event()
    search = app.retrieve

    def slow(*a, **k):
        hits = search(*a, **k)
        searched.set()
        assert go.wait(20)
        return hits

    app.retrieve = slow
    with ThreadPoolExecutor(1) as ex:
        late = ex.submit(app.ask, "alice", "m_acme", "too late")
        assert searched.wait(20)
        app.revoke("m_acme")
        go.set()
        with pytest.raises(PermissionError):
            late.result(20)
    assert not [x for x in server.did if "too late" in x] and server.memory == [] and app.audit.records()[-1]["outcome"] == "withheld"


def test_an_answer_that_never_ends_does_not_stop_the_withdrawal(firm, server):
    app = with_server(firm, server)
    app.model_wait = 0.3
    server.go.clear()
    with ThreadPoolExecutor(1) as ex:
        running = ex.submit(app.ask, "bob", "m_beta", "first")
        until(lambda: "start first" in server.did)
        app.revoke("m_acme")
        assert "RESTART" in app.certificate("m_acme") and "still writing" in app.certificate("m_acme") and not app._held
        server.go.set()
        running.result(20)
    assert app.ask("bob", "m_beta", "second")
