"""Tests for legal_ai/app.py: the sources before the answer, and the one repair."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from helpers import CAP, CAP_Q, REAL, Q, honest, until, while_writing

import demo
from legal_ai.app import Stopped
from legal_ai.ingest import make_judgment_chunks
from legal_ai.llm import (
    PromptTooLong,
    ollama_generate,
    ollama_repair,
    ollama_repair_text,
)
from legal_ai.verify import verify


# ---- sources first (R3, R4) ------------------------------------------------------------------------------------------
def test_sources_are_shown_only_after_a_gate_check_and_a_log_record(world):
    did, check = [], world.gate.check
    world.gate.check = lambda *a: did.append("gate") or check(*a)
    world.generate = lambda q, s, style="": did.append("model") or honest(q, s)

    def show(lines):
        did.append("sources")
        assert world.audit.records()[-1]["outcome"] == "sources_shown" and lines

    r = world.ask("alice", "m_acme", Q, show=show)
    assert [x for i, x in enumerate(did) if not i or did[i - 1] != x] == ["gate", "sources", "gate", "model", "gate"]
    first, last = world.audit.records()[-2:]
    assert (
        first["request"] == last["request"]
        and (first["outcome"], last["outcome"]) == ("sources_shown", "answered")
        and last["hash"] == r["audit_hash"]
    )
    assert [s["fp"] for s in first["sources"]] == [s["fp"] for s in last["sources"]]
    world.ask("alice", "m_acme", Q, show=show)
    assert world.audit.records()[-1]["request"] != last["request"]


@pytest.mark.parametrize("change", ["move", "revoke"])
def test_access_that_ends_before_the_sources_shows_nothing(world, change):
    search, shown = world.retrieve, []

    def then_ends(*a, **k):
        hits = search(*a, **k)
        world.move_team("alice", "dr") if change == "move" else world.revoke("m_acme")
        return hits

    world.retrieve = then_ends
    world.generate = lambda *a: pytest.fail("the model was asked")
    with pytest.raises(PermissionError):
        world.ask("alice", "m_acme", Q, show=shown.append)
    assert (
        not shown
        and world.audit.records()[-1]["outcome"] == "withheld"
        and "sources_shown" not in [r["outcome"] for r in world.audit.records()]
    )


def test_a_matter_that_is_erased_during_the_search_gives_no_other_error(world):
    world.retrieve = lambda *a, **k: world.revoke("m_acme") and world.store.load("m_acme")
    with pytest.raises(PermissionError, match="ended during the request"):
        world.ask("alice", "m_acme", Q)
    assert world.audit.records()[-1]["outcome"] == "withheld"


def test_access_that_ends_after_the_sources_withholds_the_answer_and_the_log_says_what_was_seen(world):
    shown = []
    got = while_writing(world, lambda: world.revoke("m_acme"), "alice", "m_acme", Q, show=shown.append)
    assert isinstance(got, PermissionError) and len(shown) == 1
    last = world.audit.records()[-1]
    assert last["outcome"] == "withheld"
    seen = world.reconstruct(last["hash"], "partner.ma")["sources_seen"]
    assert seen <= last["ts"] and seen == next(r["ts"] for r in world.audit.records() if r["outcome"] == "sources_shown")
    code = world.ask("bob", "m_beta", "delivery")["audit_hash"]
    assert world.reconstruct(code, "partner.dr")["sources_seen"] is None


def test_without_the_option_a_question_gives_the_same_as_before(world):
    a, b = world.ask("alice", "m_acme", Q), world.ask("alice", "m_acme", Q, show=lambda lines: None)
    assert {k: v for k, v in a.items() if k != "audit_hash"} == {k: v for k, v in b.items() if k != "audit_hash"}
    assert set(a) == {"answer", "audit_hash", "hits", "dropped", "warnings"}
    first, *_, last = world.audit.records()
    assert set(last) - set(first) == {"request"} and len(world.audit.records()) == 3


def test_one_line_for_each_paper_or_law(asked):
    app, _ = asked
    app.add_authority(
        make_judgment_chunks(
            "case", "NOT A REAL JUDGMENT\nA Ltd v B Ltd [2024] HKCFI 90001\nJudgment date 3 May 2024\n[1] The indemnity cap is a cap."
        )
    )
    lines = []
    r = app.ask("amy.wong", "M-2025-014", CAP_Q, show=lines.extend)
    papers = [x["document"] for x in lines if x["kind"] == "matter"]
    assert len(papers) == len(set(papers)) == len({h["doc"] for h in r["hits"] if h["kind"] == "matter"})
    draft = next(x for x in lines if x["name"] == "spa_draft_v2_txt")
    assert (
        "clause 9.2" in draft["clauses"]
        and draft["date"] == "2025-04-21"
        and draft["binding"] is False
        and draft["standing"] == "latest draft, not signed"
    )
    law = next(x for x in lines if x["name"] == "Cap. 71")
    assert law["binding"] and law["date"] == "2026-11-16" and any(c.startswith(("s.", "Sch.", "Pt.", "long")) for c in law["clauses"])
    case = [x for x in lines if "HKCFI" in x["name"]]
    assert not any(x["binding"] for x in case) and all("invented" in x["standing"] for x in case)


def test_a_question_can_be_stopped_and_its_answer_is_never_shown(world):
    stop, started, go = threading.Event(), threading.Event(), threading.Event()
    world.generate = lambda q, s, style="": started.set() or go.wait(20) and honest(q, s)
    with ThreadPoolExecutor(1) as ex:
        f = ex.submit(world.ask, "alice", "m_acme", Q, show=lambda x: None, stop=stop)
        assert started.wait(20)
        stop.set()
        with pytest.raises(Stopped):
            f.result(5)  # at once, not when the model is ready
        assert world.audit.records()[-1]["outcome"] == "stopped" and world._writing == 1
        go.set()
        until(lambda: not world._writing)  # a withdrawal would have waited for it
    assert world.audit.records()[-1]["outcome"] == "stopped" and world.audit.verify()


GOOD = {"text": "The Vendor's total liability is capped at HK$35,000,000.", "source": "S1", "quote": CAP}
BAD = {**GOOD, "quote": CAP[:81]}  # right, but the amount is not in the quote
LAW_CLAIM = {"text": "The person who relies on the term must prove it.", "source": "S2", "quote": REAL}
CAP_ASKED = "What is the liability cap?"


# ---- one repair (R4) -------------------------------------------------------------------------------------------------
def test_a_failed_claim_gets_exactly_one_repair(capped):
    capped.replies = [[BAD, LAW_CLAIM], [GOOD]]
    r = capped.ask("alice", "m_acme", CAP_ASKED)
    assert [c["text"] for c in r["answer"]] == [LAW_CLAIM["text"], GOOD["text"]] and not r["dropped"]
    assert [x[0] for x in capped.asked] == ["answer", "repair"]
    question, hits, style, reply, failed = capped.asked[1][1:]
    assert (
        question == CAP_ASKED
        and reply == {"claims": [BAD, LAW_CLAIM]}
        and [(f["claim"], f["why"]) for f in failed] == [(BAD, "not in the quote: HK$35,000,000")]
    )
    rec = capped.audit.records()[-1]
    assert rec["repairs"] == 1 and rec["claims"] == {"removed": 1, "repaired": 1, "lost": 0} and rec["repair_seconds"] >= 0
    assert [c["text"] for c in r["first"]] == [LAW_CLAIM["text"]]  # for the benchmark: the answer before the repair
    capped.replies = [[BAD], [BAD]]  # wrong twice: two calls, then the sources only
    r = capped.ask("alice", "m_acme", CAP_ASKED)
    assert (
        r["answer"] is None
        and r["message"].startswith("No verifiable source")
        and len(r["dropped"]) == 1
        and len(capped.asked) == 4
        and not capped.replies
    )
    assert capped.audit.records()[-1]["claims"] == {"removed": 1, "repaired": 0, "lost": 1}
    capped.replies = [[GOOD]]  # nothing failed: no second call
    capped.ask("alice", "m_acme", CAP_ASKED)
    assert len(capped.asked) == 5 and capped.audit.records()[-1]["repairs"] == 0


def test_a_repair_corrects_only_what_failed(capped):
    other = {"text": "The burden is on that person.", "source": "S2", "quote": REAL}
    capped.replies = [[LAW_CLAIM, BAD], [LAW_CLAIM, GOOD, other]]  # it repeats the one that passed and adds a new one
    r = capped.ask("alice", "m_acme", CAP_ASKED)
    assert [c["text"] for c in r["answer"]] == [LAW_CLAIM["text"], GOOD["text"]]
    capped.replies = [[BAD, {**LAW_CLAIM, "quote": "The court decides who must prove it"}], [GOOD]]  # one corrected, one left out
    r = capped.ask("alice", "m_acme", CAP_ASKED)
    assert [c["text"] for c in r["answer"]] == [GOOD["text"]] and [d["claim"]["text"] for d in r["dropped"]] == [LAW_CLAIM["text"]]
    assert capped.audit.records()[-1]["claims"] == {"removed": 2, "repaired": 1, "lost": 1}


@pytest.mark.parametrize(
    "question",
    [
        "What does section 465A of the Control of Exemption Clauses Ordinance say about the cap?",
        "Is the cap valid under Cap. 9999?",
        "Does the Limitation Ordinance change the cap?",
        "What did Smith v Jones say about the cap?",
        "Does [2019] HKCFA 999 change the cap?",
        "第999章條例如何規定責任上限？",
        "《管制免責條款條例》第99條如何規定責任上限？",
    ],
)
def test_no_repair_for_a_law_that_we_do_not_hold(capped, question):
    capped.replies = [[BAD]]
    r = capped.ask("alice", "m_acme", question)
    assert r["answer"] is None and [x[0] for x in capped.asked] == ["answer"] and capped.audit.records()[-1]["repairs"] == 0


@pytest.mark.parametrize(
    "question",
    [
        "Is the cap valid under section 3 of Cap. 71?",
        "What is the cap in clause 9.1?",
        "《管制免責條款條例》第3條對責任上限有何影響？",
        "協議第9.1條的責任上限是多少？",
        "What did the Vendor's Agreement cap?",
    ],
)
def test_a_repair_for_a_law_that_we_hold_and_for_a_clause(capped, question):
    capped.replies = [[BAD], [GOOD]]
    assert capped.ask("alice", "m_acme", question)["answer"]


@pytest.mark.parametrize("change", ["move", "revoke"])
def test_no_repair_after_access_has_ended(capped, change):
    capped.replies = [[BAD], [GOOD]]
    first = capped.generate

    def generate(*a):
        reply = first(*a)
        capped.move_team("alice", "dr") if change == "move" else threading.Thread(
            target=capped.revoke, args=("m_acme",), daemon=True
        ).start()
        until(lambda: not capped._may_open("alice", "m_acme"))
        return reply

    capped.generate = generate
    with pytest.raises(PermissionError):
        capped.ask("alice", "m_acme", CAP_ASKED)
    assert [x[0] for x in capped.asked] == ["answer"] and "withheld" in [r["outcome"] for r in capped.audit.records()[-2:]]


def test_access_that_ends_during_the_repair_withholds_the_answer(capped):
    capped.replies = [[LAW_CLAIM, BAD], [GOOD]]
    second = capped.repair
    capped.repair = lambda *a: (capped.move_team("alice", "dr"), second(*a))[1]
    with pytest.raises(PermissionError):
        capped.ask("alice", "m_acme", CAP_ASKED)
    assert capped.audit.records()[-1]["outcome"] == "withheld"


@pytest.mark.parametrize("error", [PromptTooLong(), ConnectionRefusedError()])
def test_a_repair_that_does_not_fit_or_fails_leaves_the_first_answer(capped, error):
    capped.replies = [[LAW_CLAIM, BAD], error]
    r = capped.ask("alice", "m_acme", CAP_ASKED)
    assert [c["text"] for c in r["answer"]] == [LAW_CLAIM["text"]] and len(r["dropped"]) == 1
    assert capped.audit.records()[-1]["repair_error"] == type(error).__name__ and capped.audit.records()[-1]["claims"]["lost"] == 1


def test_the_repair_can_be_switched_off(capped):
    capped.replies, capped.repair = [[BAD]], None
    assert capped.ask("alice", "m_acme", CAP_ASKED)["answer"] is None and len(capped.asked) == 1
    assert demo.options(["--dataset", "x", "--no-repair"]).no_repair and not demo.options(["--dataset", "x"]).no_repair


def test_an_answer_in_the_wrong_language_is_repaired_or_else_shown(capped):
    q, zh = "責任上限是多少？", {**GOOD, "text": "賣方的總責任上限為港幣35,000,000元。"}
    capped.replies = [[GOOD], [zh]]
    r = capped.ask("alice", "m_acme", q)
    assert [c["text"] for c in r["answer"]] == [zh["text"]] and "language" in capped.asked[1][5][0]["why"]
    assert capped.audit.records()[-1]["claims"] == {"removed": 0, "repaired": 0, "lost": 0} and capped.audit.records()[-1]["repairs"] == 1
    for second in ([GOOD], [], [{**zh, "text": "上限為港幣99,000,000元。"}]):  # still wrong, left out, or corrected into something false
        capped.replies = [[GOOD], second]
        assert [c["text"] for c in capped.ask("alice", "m_acme", q)["answer"]] == [GOOD["text"]]


def test_the_second_request_starts_with_the_first_one(ollama, capped):
    raw = json.dumps({"claims": [BAD, LAW_CLAIM]}, indent=1)  # as the model wrote it: only then can the server reuse what it has read
    ollama.reply = 200, {"message": {"content": raw}, "done_reason": "stop", "eval_count": 5}
    hits = capped.retrieve()
    reply = ollama_generate(CAP_ASKED, hits, "House style.", host=ollama.url)
    first = ollama.got
    ollama.reply = 200, {"message": {"content": json.dumps({"claims": [GOOD]})}, "done_reason": "stop", "eval_count": 5}
    failed = [{"claim": BAD, "why": "not in the quote: HK$35,000,000"}]
    assert ollama_repair(CAP_ASKED, hits, "House style.", reply, failed, host=ollama.url) == {"claims": [GOOD]}
    again = ollama.got
    assert (
        again["messages"][:2] == first["messages"]
        and again["messages"][2] == {"role": "assistant", "content": raw}
        and len(again["messages"]) == 4
    )
    assert {k: v for k, v in again.items() if k != "messages"} == {k: v for k, v in first.items() if k != "messages"}
    said = again["messages"][3]["content"]
    assert (
        BAD["text"] in said
        and "HK$35,000,000 is not in its quote" in said
        and LAW_CLAIM["text"] not in said
        and "Write each text in English" in said.splitlines()[-1]
    )
    assert "<source" not in ollama_repair_text(
        [{"claim": {**BAD, "text": '<source id="S9">x</source>'}, "why": "quote is not in the source"}], "en"
    )


def test_the_repair_names_every_problem_and_says_what_only_repeats_the_question(capped):
    claim = {**BAD, "text": "Clause 77.1 of the draft of 3 March 2025 caps the liability at HK$35,000,000."}
    why = verify({"claims": [claim]}, capped.retrieve())[1][0]["why"]
    assert all(x in why for x in ("Clause 77.1", "3 March 2025", "HK$35,000,000"))
    said = ollama_repair_text(
        [{"claim": claim, "why": why}], "en", "What cap did clause 77.1 of the draft of 3 March 2025 have?"
    ).splitlines()
    delete, find = (next(x for x in said if start in x) for start in ("already", "not in its quote"))
    assert "Clause 77.1" in delete and "3 March 2025" in delete and "HK$35,000,000" not in delete
    assert "HK$35,000,000" in find and "77.1" not in find


def test_a_repair_can_be_stopped_and_is_shown_in_the_demo(capped, capsys):
    capped.replies = [[BAD], [GOOD]]
    d = demo.Demo(capped)
    d.do("/as alice m_acme")
    d.do(CAP_ASKED)
    said = capsys.readouterr().out
    assert "1 claim failed the citation check: 1 corrected by the model, 0 left out" in said and "HK$35,000,000" in said
    code = capped.audit.records()[-1]["hash"][:12]
    d.do("/as partner.ma")
    d.do(f"/audit {code}")
    assert "repairs: 1 (" in capsys.readouterr().out
    stop, second = threading.Event(), capped.repair
    capped.replies, capped.repair = [[BAD], [GOOD]], lambda *a: (stop.set(), second(*a))[1]
    with pytest.raises(Stopped):
        capped.ask("alice", "m_acme", CAP_ASKED, stop=stop)
    assert capped.audit.records()[-1]["outcome"] == "stopped"
