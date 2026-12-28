"""Tests for dataset/tools/new_questions.py: 30 questions that were written after the build, counted from the saved answers."""

import pytest
from new_questions import QUESTIONS, SAVED, count, main, read_saved, right, table

PAPER, CASE = "Document: spa, clause 9.3", "SYNTHETIC CASE A v B [2024] HKCFI 91182, para. 7"


def test_the_saved_answers_give_27_of_30(capsys):
    text = SAVED.read_text(encoding="utf-8")
    verdicts = count(read_saved(text))
    assert len(verdicts) == len(QUESTIONS) == 30 and sum(verdicts) == 27
    assert [n for n, ok in enumerate(verdicts, 1) if not ok] == [3, 10, 22]
    lines = table(verdicts)
    assert "all: 27 of 30" in lines and "paper: 15 of 17" in lines and lines[-1] == "not right: 3, 10, 22"
    assert text.startswith("\n".join(lines) + "\n\n") and "The first count was 29 of 30" in text  # the top of the file says the same
    main(["--count"])
    assert capsys.readouterr().out.splitlines() == lines


def test_the_words_have_to_stand_in_the_answer_and_a_paper_has_to_be_the_source():
    assert right("paper", "HK$5|two years", [("It is HK$5", PAPER), ("for TWO  years.", PAPER)])  # over two sentences, as a lawyer reads it
    assert not right("paper", "HK$5", [])
    assert not right("paper", "HK$5", [("It is HK$5.", CASE)]) and not right("paper", "HK$5", [("It is HK$5.", "Cap. 57, s. 25")])
    assert right("law, named", "7 days", [("Within 7 days.", "Cap. 57, s. 25")])
    assert right("no answer", "", []) and not right("no answer", "", [("It is HK$5.", PAPER)])
    assert not right("no answer", "", [], failed=True)  # a crash is not a refusal


def test_words_that_stand_only_in_the_quote_do_not_count():
    text = SAVED.read_text(encoding="utf-8")
    assert "quote:  Project Lotus. Crestwave Capital Limited buys" in text
    assert not count(read_saved(text))[9]
    assert count(read_saved(text.replace("answer: Project Lotus buys", "answer: Crestwave Capital Limited buys")))[9]


def test_a_saved_file_with_other_questions_is_not_counted():
    text = SAVED.read_text(encoding="utf-8")
    for wrong in (text.replace("lift No. 2?", "lift No. 3?"), text[: text.index("\n30. [")], ""):
        with pytest.raises(SystemExit):
            read_saved(wrong)
