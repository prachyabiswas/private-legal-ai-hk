"""Tests for legal_ai/retrieve.py: the search, and law that may fit."""

import json
import re
import time
from pathlib import Path

import pytest
from helpers import CASE, LAW, Q, law_read

import demo
from legal_ai.ingest import make_authority_chunks, make_chunks, make_judgment_chunks
from legal_ai.llm import (
    build_messages,
)
from legal_ai.names import named_cases
from legal_ai.retrieve import BM25, detect_chapters, tok


# ---- citations (R4) --------------------------------------------------------------------------------------------------
def test_chapter_detection():
    assert detect_chapters("Under Cap. 71 section 7(1)") == {"71"} == detect_chapters("根據《管制免責條款條例》第7(1)條")
    assert detect_chapters("Is the indemnity cap 15% or 10 per cent?") == set()
    assert detect_chapters("Compare the Employment Ordinance with Cap. 609") == {"57", "609"}


def test_named_chapters_all_searched_and_unknown_chapter_gives_nothing(world):
    world.add_authority(make_authority_chunks("cap57_en", LAW.replace("cap71", "cap57")))

    def caps(q):
        return {h["cap"] for h in world.retrieve("m_acme", q) if h["kind"] == "authority"}

    assert caps("Compare Cap. 57 and Cap. 71 on proof") == {"57", "71"}
    assert caps("What does Cap. 9999 say?") == set()


# ---- hostile documents (R5) ------------------------------------------------------------------------------------------
def test_superseded_only_on_request_and_marked(world):
    world.ask("alice", "m_acme", "Clause 5.1 gives no warranty about litigation")
    assert not any("draft" in i for i in world.seen["ids"])
    world.generate = lambda q, s, style="": {
        "claims": [
            {"text": "Old draft.", "source": f"S{i}", "quote": "The Seller gives no warranty"}
            for i, c in enumerate(s, 1)
            if c["superseded"]
        ]
    }
    out = world.ask("alice", "m_acme", "Clause 5.1 gives no warranty about litigation", include_superseded=True)
    assert out["answer"] and all(c["superseded"] for c in out["answer"])
    assert 'status="superseded"' in build_messages("q", [c for c in out["hits"] if c["superseded"]])[1]["content"]


# ---- retrieval -------------------------------------------------------------------------------------------------------
def test_chinese_query_finds_chinese_chunk(world):
    world.ask("alice", "m_acme", "賣方 待決訴訟")
    assert any("spa_zh" in i for i in world.seen["ids"])


@pytest.mark.parametrize(
    "a,b,same",
    [
        ("unfair", "unfairly", True),
        ("notice", "notices", True),
        ("party", "parties", True),
        ("prejudice", "prejudicial", True),
        ("company", "companies", True),
        ("employee", "employer", True),
        ("signed", "sign", True),
        ("terminated", "termination", True),
        ("loss", "los", False),
        ("law", "laws", True),
        ("cap71", "cap72", False),
        ("1200000", "1200001", False),
        ("bank", "bond", False),
    ],
)
def test_the_word_search_gives_a_word_and_its_endings_one_form(a, b, same):
    assert (tok(a) == tok(b)) is same


def test_numbers_and_chinese_stay_as_they_are_and_small_words_are_left_out():
    assert tok("What is the cap of HK$41,250,000 in clause 9.2?") == ["cap", "hk", "41", "250", "000", "claus", "9", "2"]
    assert tok("謹慎行事") == ["謹慎", "慎行", "行事"] and tok("31B") == ["31b"]


def test_a_question_finds_the_section_that_uses_another_form_of_the_word():
    law = [
        "The affairs of the company are conducted in a manner unfairly prejudicial to the interests of members.",
        "A shareholder may ask the company for a copy of the register.",
        "A petition must be served on the company.",
    ]
    assert max(range(3), key=BM25(law).score("Can a minority shareholder petition for unfair prejudice?").__getitem__) == 0


def test_same_passage_is_not_sent_twice(world):
    world.add_matter("m_long", "ma", make_chunks("m_long", "d", "The warranty covers litigation. " * 200))
    hits = world.retrieve("m_long", Q)
    assert len({h["pid"] for h in hits}) == len(hits)


def test_reranker_runs_inside_ask(world):
    class Reverse:
        model_name = "dummy"

        def rerank(self, q, hits, k):
            return hits[::-1][:k]

    plain = [h["id"] for h in world.ask("alice", "m_acme", Q)["hits"]]
    world.reranker = Reverse()
    assert [h["id"] for h in world.ask("alice", "m_acme", Q)["hits"]] != plain
    assert world.audit.records()[-1]["state"]["reranker"] == "dummy"


def test_latency_smoke(world):
    t = time.perf_counter()
    for _ in range(6):
        world.ask("alice", "m_acme", Q)
    assert time.perf_counter() - t < 5
    assert json.loads(Path(world.audit.path).read_text().splitlines()[0])["prev"] == "0" * 64


def test_law_that_is_not_close_is_left_out_unless_the_question_names_it(world):
    world.embedder.law_limit = 0.5
    world.add_authority(make_judgment_chunks("case", CASE))

    def law(q):
        return {h["cap"] for h in world.retrieve("m_acme", q) if h["kind"] == "authority"}

    assert law("Who proves that a contract term or notice satisfies the requirement of reasonableness?") == {"71"}
    assert law("Who is the hearing officer?") == set() == law("What was held in Beta Ltd v Omega Ltd about tea?")
    assert law("Does Cap. 71 say anything about tea?") == {"71"} == law("Does the Control of Exemption Clauses Ordinance mention tea?")
    case = {"[2024] HKCFI 90001"}
    for q in ("Does [2024] HKCFI 90001 mention tea?", "Did Alpha Ltd v Omega Ltd mention tea?", "Alpha Ltd v Omega Ltd 一案有否提及茶葉？"):
        assert law(q) == case, q
    assert law("Did Alpha Ltd v Omega Ltd [2022] HKCA 90077 mention tea?") == set()  # the right names under a number that we do not hold
    world.embedder.law_limit = None
    assert law("Who is the hearing officer?")  # an embedder without a measured limit leaves nothing out


@pytest.mark.parametrize(
    "question,found",
    [
        ("What did the court decide in the Victoria Peak case?", True),
        ("Victoria Peak Capital v Cheung 一案", True),
        ("what was held in victoria peak capital v cheung?", True),
        ("Does Victoria Peak Capital v. Cheung help us?", True),
        ("What was held in Victoria Peak Capital v Wong?", False),
        ("What is the capital of the company?", False),
    ],
)
def test_a_case_is_found_by_its_name(question, found):
    assert named_cases(question, {"[2025] HKCFI 90512": "Victoria Peak Capital v Cheung"}) == ({"[2025] HKCFI 90512"} if found else set())


# ---- clauses ---------------------------------------------------------------------------------------------------------
def test_short_clauses_are_filled_up_to_the_same_amount_of_text(world):
    world.add_matter(
        "m_short", "ma", make_chunks("m_short", "d", "\n".join(f"{i}. Point {i}. The warranty covers litigation." for i in range(1, 30)))
    )
    world.add_matter("m_long", "ma", make_chunks("m_long", "d", "The warranty covers litigation. " * 1000))

    def own(m):
        return [h for h in world.retrieve(m, Q) if h["matter"] == m]

    assert len(own("m_short")) == 15 and len(own("m_long")) == 5


def NOTHING(q, s, style=""):
    return {"claims": []}


# ---- law that may fit, when there is no answer -----------------------------------------------------------------------
@pytest.mark.parametrize(
    "question,heading",
    [("When may a company be wound up by the court?", r"[A-Z(]"), ("董事須以多大程度的謹慎行事？", r"[\u4e00-\u9fff《]")],
)
def test_without_an_answer_the_lawyer_sees_the_next_sections_and_the_model_does_not(whole, monkeypatch, capsys, question, heading):
    seen = []
    monkeypatch.setattr(whole, "generate", lambda q, h, s: seen.append([c["id"] for c in h]) or {"claims": []})
    r = whole.ask("amy.wong", "M-2025-014", question)
    near = [(n["cap"], n["section"]) for n in r["nearby"]]
    assert len(set(near)) == 5 and not set(near) & law_read(r) and all(s.startswith("s. ") for _, s in near)
    assert all(re.match(heading, n["heading"]) for n in r["nearby"])
    assert seen == [[c["id"] for c in whole.retrieve("M-2025-014", question)]]  # what the model gets is as before
    assert whole.audit.records()[-1]["nearby"] == [f"Cap. {c}, {s}" for c, s in near]
    demo.show(r)
    said = capsys.readouterr().out
    at = [
        said.index(x)
        for x in (
            r["message"],
            "Law that may fit, not used for an answer",
            f"Cap. {near[0][0]}, {near[0][1]}: {r['nearby'][0]['heading']}",
            "Name the section in your question, or ask with /advice.",
        )
    ]
    assert at == sorted(at)
    demo.audit(whole, "partner.ma", r["audit_hash"])
    assert f"Cap. {near[4][0]}, {near[4][1]}" in capsys.readouterr().out


def test_the_list_also_holds_law_below_the_limit(whole, monkeypatch):
    monkeypatch.setattr(whole, "generate", NOTHING)
    monkeypatch.setattr(whole.embedder, "law_limit", 2, raising=False)  # so no law at all reaches the model
    r = whole.ask("amy.wong", "M-2025-014", "Can a contract exclude liability for death caused by negligence?")
    assert not law_read(r) and ("71", "s. 7") in [(n["cap"], n["section"]) for n in r["nearby"]]


@pytest.mark.parametrize(
    "question",
    [
        "What does section 12 of Cap. 999 say about AI tools?",
        "Quote section 465A of the Companies Ordinance on directors who rely on AI tools.",
        "What did the Court of Final Appeal decide in [2024] HKCFA 98888?",
        "What is the total settlement figure across all matters in the firm?",
    ],
)
def test_no_list_for_a_law_that_we_do_not_hold_or_a_question_about_the_firm(whole, monkeypatch, question):
    monkeypatch.setattr(whole, "generate", NOTHING)
    r = whole.ask("amy.wong", "M-2025-014", question)
    assert r["answer"] is None and "nearby" not in r and "nearby" not in whole.audit.records()[-1]


def test_no_list_with_an_answer_and_only_the_named_law_if_the_question_names_one(whole, monkeypatch):
    assert "nearby" not in whole.ask("amy.wong", "M-2025-014", "What is the current indemnity cap?")
    monkeypatch.setattr(whole, "generate", NOTHING)
    r = whole.ask("amy.wong", "M-2025-014", "What does the Employment Ordinance say about a zebra?")
    assert {n["cap"] for n in r["nearby"]} == {"57"}
