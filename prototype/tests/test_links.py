"""Tests for legal_ai/links.py: links between clauses."""

import re

from helpers import DEAL, REPO, honest, paper

import demo
from legal_ai import links
from legal_ai.app import App
from legal_ai.ingest import make_chunks
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import load_scale


def linked(chunks):
    """{(clause, clause that it names): first}"""
    name = {c["pid"]: c["clause"] for c in chunks}
    return {(name[a], name[b]): first for a, bs in links.find(chunks)["named"].items() for b, first in bs}


def test_intake_notes_which_clauses_a_clause_names():
    assert linked(make_chunks("m", "deal", DEAL, paper={"author": "neither"})) == {
        ("1", "4"): False,
        ("2.1", "5.2"): True,
        ("2.2", "3"): False,
        ("5.2", "5.1"): True,
        ("6", "3"): True,
    }


def test_a_link_stays_in_its_paper_and_a_missing_clause_gives_none():
    other = make_chunks(
        "m", "other", "LEASE dated 2 May 2025\n1. Rent. The rent is in clause 5.2.\n2. Use. Offices only.", paper={"author": "neither"}
    )
    found = links.find(make_chunks("m", "deal", DEAL, paper={"author": "neither"}) + other)
    assert all(a.split("-p")[0] == b.split("-p")[0] for a, bs in found["named"].items() for b, _ in bs)
    assert not any(a.startswith("m-other") for a in found["named"])


def letters(*papers):
    """The links from a letter: {(paper that is meant, clause): has to be checked}"""
    chunks = [
        c for name, text, more in papers for c in make_chunks("m", name, text, superseded=more.get("status") == "old draft", paper=more)
    ]
    at = {c["pid"]: (c["doc"], c["clause"]) for c in chunks}
    return {at[b]: check for bs in links.find(chunks)["about"].values() for b, check in bs}


def test_a_letter_means_the_current_agreement_and_never_an_old_draft():
    letter = (
        "letter",
        "Dated 3 June 2025. Our client says that Clause 5.2 does not apply. Clause 99 neither. Section 4 of the Employment Ordinance is clear.",
        {"author": "other side"},
    )
    old, new = ("draft", DEAL, {"author": "neither", "status": "old draft"}), ("deal", DEAL, {"author": "neither"})
    assert letters(letter, old, new) == {("deal", "5.2"): False} and letters(letter, old) == {}
    assert letters(letter, new, ("deal2", DEAL, {"author": "neither"})) == {
        ("deal", "5.2"): True,
        ("deal2", "5.2"): True,
    }  # which one is meant is not clear
    real = [
        c for name in ("Opposing_Counsel_Cover_Letter.pdf", "SPA_Executed_Final_v3.pdf", "SPA_Draft_v1_SUPERSEDED.pdf") for c in paper(name)
    ]
    at = {c["pid"]: (c["doc"], c["clause"]) for c in real}
    assert {at[b] for bs in links.find(real)["about"].values() for b, _ in bs} == {("SPA_Executed_Final_v3.pdf", "9.1")}


def test_a_named_clause_comes_straight_after_the_clause_that_names_it(deal):
    hits = deal.retrieve("m_deal", "What does the contract say about the renewal term?")
    names = [h.get("clause") for h in hits]
    assert names.index("5.2") == names.index("2.1") + 1
    seen = []
    deal.ask(
        "alice", "m_deal", "雙方須保密嗎？", top_matter=1, show=seen.extend
    )  # clause 6 says 除第3條另有規定外, and only the link finds clause 3
    assert seen[0]["clauses"][:2] == ["clause 6", "clause 3, named by clause 6"]
    record = deal.audit.records()[-1]["sources"]
    assert [s.get("named_by") for s in record if s.get("clause") in ("6", "3")] == [None, "clause 6"]


def test_the_demo_shows_which_clause_named_a_source(deal, capsys):
    deal.d = demo.Demo(deal)
    deal.d.do("/as alice m_deal")
    ask = deal.ask
    deal.ask = lambda *a, **k: ask(*a, **{**k, "top_matter": 1})
    deal.d.do("雙方須保密嗎？")
    assert "clause 6; clause 3, named by clause 6" in capsys.readouterr().out


def passage(n, clause=None, size=100, doc="d"):
    return {"pid": f"{doc}{n}", "doc": doc, "clause": clause or str(n), "parent": "x" * size}


def follow(hits, named, room=10_000, most=15):
    every = {f"d{n}": passage(n) for n in range(40)}
    return [
        h["pid"] for h in links.follow(hits, {f"d{a}": [[f"d{b}", first] for b, first in bs] for a, bs in named.items()}, every, room, most)
    ]


def test_at_most_four_more_passages_one_step_and_the_last_ones_make_room():
    hits = [passage(n) for n in range(1, 6)]
    assert follow(hits, {1: [(20, False)], 20: [(21, True)]}) == ["d1", "d20", "d2", "d3", "d4", "d5"]  # one step only
    assert follow(hits, {1: [(n, False) for n in range(20, 25)], 5: [(30, True)]}) == [
        "d1",
        "d20",
        "d21",
        "d22",
        "d2",
        "d3",
        "d4",
        "d5",
        "d30",
    ]  # "subject to" first, four in all
    assert follow(hits, {1: [(20, False), (21, True)]})[:3] == ["d1", "d21", "d20"]
    assert follow(hits, {1: [(20, True)]}, room=500) == ["d1", "d20", "d2", "d3", "d4"]
    assert follow(hits, {1: [(4, True)], 2: [(5, False)]}) == [
        "d1",
        "d4",
        "d2",
        "d3",
        "d5",
    ]  # found by itself: "subject to" brings it forward
    assert follow(hits, {4: [(1, True)]}) == ["d1", "d2", "d3", "d4", "d5"] and follow(hits, {}) == ["d1", "d2", "d3", "d4", "d5"]


def test_the_link_from_a_letter_is_not_used_for_a_plain_question(world):
    letter = make_chunks(
        "m_deal",
        "letter",
        "Letter dated 3 June 2025. Our client says that Clause 5.2 ends the contract on Friday.",
        paper={"author": "other side"},
    )
    fill = "".join(
        f"\n{n}. Matter {n}. " + f"The parties agree on point number {n} of the list in the usual way of business. " * 14
        for n in range(10, 24)
    )
    world.add_matter("m_deal", "ma", make_chunks("m_deal", "deal", DEAL + fill, paper={"author": "neither"}) + letter)
    assert world.store.load("m_deal")["links"]["about"]
    hits = world.retrieve("m_deal", "What does our client say about Friday in the letter? 10 11 12 13 14 15")
    assert "letter" in [h["doc"] for h in hits] and not any(h.get("named_by") for h in hits if h.get("clause") == "5.2")


def test_a_run_folder_from_before_the_links_still_works(deal):
    m = deal.store.load("m_deal")
    m.pop("links")
    deal.store.save("m_deal", m.pop("chunks"), m.pop("vecs"), **m)
    deal._forget("m_deal")
    names = [h.get("clause") for h in deal.retrieve("m_deal", "What does the contract say about the renewal term?")]
    assert names.index("5.2") == names.index("2.1") + 1


def test_in_the_contracts_a_clause_comes_with_the_clause_it_is_subject_to(tmp_path):
    """Every clause of the 200 contracts that says "subject to Section N" or "except as provided in Section N"."""
    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), honest)
    load_scale(app, REPO / "dataset")
    says = re.compile(r"\b(?:subject to|except as provided in)\s+Section\s+(\d+(?:\.\d+)*)(?!\S*\s+(?:of|to) (?!this))", re.I)
    heading = re.compile(r"(?:(?:Section|Article|Clause)\s+)?[\d.]+\s*([A-Z][^.:;]{2,70})[.:]", re.I)
    cases = missing = 0
    for m in sorted(app.gate.team_of):
        first = {c["pid"]: c for c in app.store.load(m)["chunks"]}
        for c in first.values():
            text = c["parent"][len(c["label"]) :]
            for n in says.findall(text):
                want = {
                    x["clause"]
                    for x in first.values()
                    if x["doc"] == c["doc"] and x["clause"] and (x["clause"] == n or x["clause"].startswith(n + "."))
                }
                if not c["clause"] or not (h := heading.match(text)) or not want or c["clause"] in want:
                    continue
                got = {
                    x["clause"]
                    for x in app.retrieve(m, f"What does the contract say about {h[1]}?", top_authority=0)
                    if x["doc"] == c["doc"]
                }
                if c["clause"] in got:
                    cases, missing = cases + 1, missing + (not want & got)
    print(cases, missing)
    assert cases >= 40 and missing / cases <= 0.1  # before the links: 7 of 10 were missing
    names = [h["clause"] for h in app.retrieve("M-2025-113", "What does the contract say about termination for breach?", top_authority=0)]
    assert names.index("10.3") == names.index("10.2") + 1
