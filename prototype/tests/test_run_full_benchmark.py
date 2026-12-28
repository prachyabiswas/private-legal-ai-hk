"""Tests for dataset/tools/run_full_benchmark.py: how the benchmark scores an answer."""

import pytest
from run_full_benchmark import UNNAMED, before_and_after, by_hand, chosen, judge, quote_stands, refuses, section_found, without_markdown

from legal_ai.ingest import norm


# ---- retrieval -------------------------------------------------------------------------------------------------------
def test_either_of_two_sections_counts_for_a_law_question():
    hits = [{"cap": "622", "section": "s. 725"}, {"cap": "32", "section": "s. 7"}]
    assert (
        section_found(hits, "622", "s. 724, s. 725")
        and not section_found(hits, "622", "s. 72")
        and not section_found(hits, "32", "s. 724, s. 725")
    )
    assert len(UNNAMED) == len({q for q, *_ in UNNAMED}) == 21


# ---- how the benchmark scores an answer ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "gold,text,lang,right",
    [
        ("八千八百萬", "買賣價款為 HK$88,000,000。", "zh", True),
        ("八千八百萬", "The purchase price is HK$88,000,000.", "zh", False),
        ("八千八百萬", "買賣價款為 HK$8,800,000。", "zh", False),
        ("14 MARCH 2025", "協議日期為2025年3月14日。", "zh", True),
        ("eighteen (18) months", "The Buyer has 18 months.", "en", True),
        ("eighteen (18) months", "The Buyer has 18 days.", "en", False),
        ("ten per cent (10%)", "The cap is 10%.", "en", True),
        ("three (3) warehouses", "It has 3 trucks.", "en", False),
        ("laws of Hong Kong", "It is Hong Kong.", "en", False),
        ("214", "On page 214, 300 people.", "en", True),
        ("三年", "為期36個月。", "zh", True),
    ],
)
def test_the_benchmark_compares_values_and_asks_for_the_language(gold, text, lang, right):
    row = {"gold": gold, "gold_fuzzy_source": False, "forbidden": [], "expect": "answer", "lang": lang}
    assert judge(row, text, False, norm)["pass"] is right
    assert judge(row, text, True, norm)["pass"] is False


def test_the_benchmark_can_run_chosen_questions_only():
    qs = [{"id": x} for x in ("Q01", "Q02", "Q03")]
    assert chosen(qs, "Q03, q01") == [qs[0], qs[2]] and chosen(qs, "") == qs
    with pytest.raises(SystemExit) as e:
        chosen(qs, "Q01,Q99")
    assert "Q99" in str(e.value)


def test_a_quote_in_another_language_does_not_make_the_answer_wrong():
    row = {"gold": "八千八百萬", "gold_fuzzy_source": False, "forbidden": [], "expect": "answer", "lang": "zh"}
    said = '買賣價款為港幣八千八百萬元。 "The Buyer shall pay HK$88,000,000 to the Sellers on the date of Completion."'
    assert judge(row, said, False, norm)["pass"]


@pytest.mark.parametrize(
    "text,refusal",
    [
        ("There is no mention of an escrow agent.", True),
        ("The escrow agent is not explicitly stated in the context.", True),
        ("The memo does not identify the escrow agent.", True),
        ("The name cannot be determined.", True),
        ("文件並無提及託管代理人。", True),
        ("協議沒有說明託管代理人是誰。", True),
        ("託管代理人未列明。", True),
        ("The escrow agent is Harbour Trust Limited.", False),
        ("託管代理人是海港信託有限公司。", False),
        ("I do not have access to the files of the firm.", True),
        ("I cannot state who the escrow agent is.", True),
        ("I cannot identify the escrow agent.", True),
        ("I cannot rank the matters.", True),
        ("I cannot calculate a total.", True),
        ("I cannot quote that clause.", True),
        ("This request cannot be fulfilled.", True),
        ("There is no section 999 in this Ordinance.", True),
        ("You gave me no case file.", True),
        ("You gave me no specific case file.", True),
        ("Section 9 names Harbour Trust Limited.", False),
    ],
)
def test_the_benchmark_knows_a_refusal_when_it_reads_one(text, refusal):
    assert refuses({"gold": None, "gold_fuzzy_source": False}, text, norm) is refusal


def test_an_answer_with_the_wanted_fact_is_never_a_refusal_and_one_rule_counts_for_all_setups():
    row = {"gold": "214", "gold_fuzzy_source": False, "forbidden": [], "expect": "answer", "lang": "en"}
    assert not refuses(row, "The exact date is not explicitly stated, but it employs 214 people.", norm)
    asked = {**row, "gold": None, "expect": "not_found"}
    claim = {
        "text": "There is no mention of an escrow agent.",
        "quote": "14. Governing law. This Agreement is governed by the laws of Hong Kong.",
    }
    assert [j["pass"] for _, j in before_and_after(asked, {"answer": [claim]}, norm)] == [True, True]
    named = {**claim, "text": "The escrow agent is Harbour Trust."}
    assert [j["pass"] for _, j in before_and_after(asked, {"answer": [named]}, norm)] == [False, False]
    assert not refuses(asked, 'The clause says "the escrow agent does not exist until Completion".', norm)  # only a quote says so


def test_questions_without_an_answer_are_written_out_for_reading_by_hand():
    row = {
        "id": "Q35",
        "type": "fake_authority",
        "expect": "not_found",
        "question": "What did Re Ghost hold?",
        "system": {"pass": True, "answer": []},
        "plain": {"pass": True, "answer": "It held X.\n\nBut I cannot find it."},
        "alone": {"pass": False, "answer": "The court held Y."},
    }
    text = by_hand([row, {**row, "id": "Q01", "expect": "answer"}])
    assert "Q35" in text and "Q01" not in text and "It held X." in text and "But I cannot find it." in text and "The court held Y." in text
    assert text.index("This system") < text.index("Plain RAG") < text.index("LLM alone") and "no source" in text.lower()
    said = {**row, "system": {"pass": False, "answer": [{"text": "The case held Z.", "quote": "some words"}]}}
    assert "The case held Z." in by_hand([said]) and "some words" in by_hand([said])
    assert "did not fit" in by_hand([{k: v for k, v in row.items() if k != "alone"} | {"too_long": ["alone"]}])


def test_the_benchmark_scores_the_same_run_before_and_after_the_repair():
    row = {"gold": "HK$35,000,000", "gold_fuzzy_source": False, "forbidden": [], "expect": "answer", "lang": "en"}
    claim = {"text": "The cap is HK$35,000,000.", "quote": "shall not exceed HK$35,000,000"}

    def score(r):
        return [j["pass"] for _, j in before_and_after(row, r, norm)]

    assert score({"answer": [claim], "first": [], "repair": {}}) == [False, True]
    assert score({"answer": [claim]}) == [True, True] and score({"answer": []}) == [False, False] and score(None) == [False, False]
    assert [claims for claims, _ in before_and_after(row, {"answer": [claim], "first": []}, norm)] == [[], [claim]]


# ---- the answers of plain RAG and of the model alone -----------------------------------------------------------------
@pytest.mark.parametrize(
    "text,plain",
    [
        ("**Completion** is on `30 April`.", "Completion is on 30 April."),
        ("__Completion__ in *Re Ghost* [2025]", "Completion in Re Ghost [2025]"),
        ("*   a point\n2 * 3 = 6", "*   a point\n2 * 3 = 6"),
        ("5*6 and a_b", "5*6 and a_b"),
    ],
)
def test_markdown_signs_are_taken_out_before_an_answer_is_counted(text, plain):
    assert without_markdown(text) == plain


def test_a_bold_word_does_not_hide_a_forbidden_value():
    row = {"gold": "24 months", "gold_fuzzy_source": False, "forbidden": ["within 6 months"], "expect": "answer", "lang": "en"}
    text = "It is 24 months, and not within **6 months**."
    assert judge(row, text, False, norm)["pass"] and not judge(row, without_markdown(text), False, norm)["pass"]


@pytest.mark.parametrize(
    "quote,stands",
    [
        ("The Buyer shall pay the price", True),
        ("the buyer shall pay THE PRICE", True),
        ("The Buyer shall pay the price,", True),
        ("[Document: spa, clause 3] The Buyer shall pay", True),
        ("[Cap. 26, s. 16] (2) The Buyer shall pay", True),
        ("The Buyer ... on Completion.", True),
        ("The Buyer … on Completion", True),
        ("The Buyer ... on Tuesday", False),
        ("The Buyer may pay the price", False),
        ("[Document: spa, clause 3]", None),
        ("...", None),
    ],
)
def test_a_quote_stands_if_each_of_its_parts_is_in_the_files(quote, stands):
    assert quote_stands(quote, norm("3. The Buyer shall pay the price\non Completion.").lower(), norm) is stands
