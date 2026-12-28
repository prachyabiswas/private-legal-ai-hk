"""Tests for legal_ai/verify.py: the citation check."""

from pathlib import Path

import pytest
from helpers import REAL, S3, Q, claim, paper

from legal_ai.ingest import make_authority_chunks, make_chunks
from legal_ai.verify import verify, wrong_language


# ---- citations (R4) --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,quote,ok",
    [
        ("Under section 3(6) of Cap. 71 the person relying on the term must prove it.", REAL, True),
        ("The burden is on the party relying on the term.", REAL, True),
        ("In Re Ghost Holdings Ltd [2019] HKCFA 999 the court held the same.", REAL, False),
        ("Smith v Jones settled this point.", REAL, False),
        ("Section 99 says so.", REAL, False),
        ("Cap. 9999 says so.", REAL, False),
        ("Liability is capped at HK$99,000,000.", REAL, False),
        ("Liability is capped at 15%.", REAL, False),
        ("The burden is on that party.", "[Cap. 71, s. 3]", False),  # our label is not evidence
        ("The burden is on that party.", "The court decides who must prove it", False),
    ],
)
def test_claims_are_checked_against_the_sources(text, quote, ok):
    kept, dropped = verify({"claims": [{"text": text, "source": "S1", "quote": quote}]}, [S3])
    assert (len(kept), len(dropped)) == ((1, 0) if ok else (0, 1))
    if ok:
        assert kept[0]["where"] == "Cap. 71, s. 3" and kept[0]["version"] == "2026-11-16"


def test_amount_in_chinese_numerals_is_accepted():
    src = make_chunks("m", "d", "第一條 買賣價款。收購方須支付買賣價款港幣八千八百萬元。")[0]
    assert verify({"claims": [{"text": "The price is HK$88,000,000.", "source": "S1", "quote": "買賣價款港幣八千八百萬元"}]}, [src])[0]


@pytest.mark.parametrize("bad", [None, [], {"claims": None}, {"claims": ["x", {"source": "S9", "quote": "y"}]}])
def test_broken_model_output_is_a_refusal(world, bad):
    world.generate = lambda q, s, style="": bad
    assert world.ask("alice", "m_acme", Q)["answer"] is None
    assert world.audit.records()[-1]["outcome"] == "refused"


# ---- links between clauses (R4) --------------------------------------------------------------------------------------
def test_other_sides_paper_is_shown_only_as_they_say():
    pytest.importorskip("pdfplumber")
    letter = paper("Opposing_Counsel_Cover_Letter.pdf")

    def point(n):
        return next(c for c in letter if c["clause"] == n)

    kept, _ = claim(point("3"), "Clause 9.1 limits its liability to HK$10,000,000.", "Clause 9.1 limits its liability to HK$10,000,000")
    assert kept[0]["text"] == "The other side says: Clause 9.1 limits its liability to HK$10,000,000." and not kept[0]["binding"]
    kept, _ = claim(point("5"), "第9.1條將責任限制於港幣10,000,000元。", "第9.1條將其責任限制於港幣10,000,000元")
    assert kept[0]["text"] == "對方稱：第9.1條將責任限制於港幣10,000,000元。"
    kept, _ = claim(point("3"), "The other side says that Clause 9.1 limits its liability.", "Clause 9.1 limits its liability")
    assert kept[0]["text"] == "The other side says: Clause 9.1 limits its liability."  # not twice
    nobody = make_chunks("m", "d", "The delivery was late and the goods were wet.")[0]  # an unknown author counts as the other side
    assert claim(nobody, "The delivery was late.", "The delivery was late")[0][0]["text"].startswith("The other side says: ")
    assert (
        claim(paper("dd_memo.txt")[0], "The company has staff.", "The company employs 214 people")[0][0]["text"] == "The company has staff."
    )


def test_only_a_signed_or_confirmed_paper_is_shown_as_binding():
    pytest.importorskip("pdfplumber")

    def show(name, quote, text="The cap is agreed."):
        return claim(next(c for c in paper(name) if quote in c["parent"]), text, quote)

    draft = show("spa_draft_v2.txt", "is capped at ten per cent")[0][0]
    assert draft["standing"] == "latest draft, not signed" and not draft["binding"] and draft["paper_version"] == 2
    signed = show("SPA_Executed_Final_v3.pdf", "shall not exceed", "The cap is binding.")[0][0]
    assert signed["binding"] and signed["standing"] == "signed"
    assert show("emp_contract_restated_2024.txt", "monthly salary is")[0][0]["binding"]
    old = show("spa_draft_v1.txt", "is capped at fifteen per cent")[0][0]
    assert not old["binding"] and old["standing"] == "old draft, not current"
    kept, dropped = show("spa_draft_v2.txt", "is capped at ten per cent", "The binding cap is ten per cent.")
    assert not kept and "neither signed nor confirmed" in dropped[0]["why"]  # also when the model says it
    for honest_text in ("The cap is not binding.", "The cap isn't binding.", "該上限不具有約束力。", "該上限沒有法律約束力。"):
        assert show("spa_draft_v2.txt", "is capped at ten per cent", honest_text)[0]
    assert not show("spa_draft_v2.txt", "is capped at ten per cent", "該上限具有約束力。")[0]


# ---- values and names inside the quote -------------------------------------------------------------------------------
def test_check_command_needs_access_and_gives_the_reason(world):
    world.add_matter("m_pay", "ma", make_chunks("m_pay", "d", "1. Price. The Buyer shall pay HK$88,000,000."))
    world.gate.grant("alice", "m_pay")
    assert world.check("alice", "m_pay", "The price is HK$88 million.", "The Buyer shall pay HK$88,000,000") is None
    assert "HK$89 million" in world.check("alice", "m_pay", "The price is HK$89 million.", "The Buyer shall pay HK$88,000,000")
    assert "not in the source" in world.check("alice", "m_pay", "The price is HK$88 million.", "The Buyer shall pay HK$99,000,000")
    with pytest.raises(PermissionError):
        world.check("bob", "m_pay", "The price is HK$88 million.", "The Buyer shall pay HK$88,000,000")
    log = Path(world.audit.path).read_text()
    assert [r["outcome"] for r in world.audit.records()] == ["checked"] * 3 + ["denied"] and "price" not in log.lower()


# ---- what the first run with a real model showed (R1, R4) ------------------------------------------------------------
@pytest.mark.parametrize(
    "text,lang,wrong",
    [
        ("The purchase price is HK$88,000,000.", "zh", True),
        ("A finance director falls below the standard in section 465.", "zh", True),
        ("買賣價款為港幣88,000,000元。", "zh", False),
        ("HK$88,000,000", "zh", False),
        ("30 September 2025", "zh", False),
        ("Orion Meridian Ltd and the Bank of East Asia", "zh", False),
        ("within thirty (30) days", "zh", False),
        ("賣方在 Share Purchase Agreement 下的 total liability 上限為港幣八千萬元。", "zh", False),
        ("收購方須支付買賣價款。", "en", True),
        ("港幣八千八百萬元", "en", False),
        ("南源食品有限公司", "en", False),
        ("The buyer is 南源食品有限公司.", "en", False),
        ("三年", "en", False),
        ("The term is three years (三年).", "en", False),
        ("", "en", False),
    ],
)
def test_a_name_or_an_amount_alone_is_never_the_wrong_language(text, lang, wrong):
    assert wrong_language(text, lang) is wrong


def test_a_quote_may_differ_in_capital_letters_and_the_text_of_the_source_is_shown(world):
    src = make_chunks(
        "m", "d", "Clause 3. Employees May carry forward up to five (5) days of unused annual leave.", paper={"author": "ours"}
    )[0]
    said = {
        "claims": [
            {"text": "Employees may carry forward five days.", "source": "S1", "quote": "employees may carry forward UP TO five (5) days"}
        ]
    }
    assert verify(said, [src])[0][0]["quote"] == "Employees May carry forward up to five (5) days"
    assert (
        verify({"claims": [{**said["claims"][0], "quote": "employees may carry forward five (5) days"}]}, [src])[1][0]["why"]
        == "quote is not in the source"
    )
    assert world.check("alice", "m_acme", "No litigation is pending.", "the seller WARRANTS that no litigation is pending") is None


# ---- what the real model showed in the jobs --------------------------------------------------------------------------
def test_a_quote_may_differ_in_the_form_of_quotation_marks_and_the_text_of_the_source_is_shown():
    law = make_authority_chunks(
        "cap622_en",
        "724. When Court may order remedies\nThe Court may act if the company’s affairs are “unfairly prejudicial” to a member.",
    )

    def say(quote):
        return verify({"claims": [{"text": "The Court may act on unfair prejudice.", "source": "S1", "quote": quote}]}, law)

    kept, dropped = say('the company\'s affairs are "unfairly prejudicial" to a member')
    assert not dropped and kept[0]["quote"] == "the company’s affairs are “unfairly prejudicial” to a member"
    for wrong in ("the companys affairs are unfairly prejudicial", "the company's affair's are \"unfairly", 'the company"s affairs are'):
        assert not say(wrong)[0]
