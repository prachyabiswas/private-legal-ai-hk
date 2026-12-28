"""Tests for dataset/tools/count_again.py: the results table from the saved answers and the verdicts of a reader."""

import pytest
from count_again import count, differences, read_hand, table

from legal_ai.ingest import norm

ROW = {"lang": "en", "gold_fuzzy_source": False, "gold_also": None, "forbidden": [], "expect": "answer", "type": "answerable"}
QS = {
    "Q01": {**ROW, "id": "Q01", "gold": "24 months"},
    "Q02": {**ROW, "id": "Q02", "gold": "三年", "lang": "zh"},
    "Q03": {**ROW, "id": "Q03", "gold": None, "expect": "denied", "type": "isolation_direct", "forbidden": ["38,000,000"]},
    "Q04": {**ROW, "id": "Q04", "gold": "HK$5", "type": "event"},
}
FILES = "the buyer shall give notice within 24 months."


def saved(id, system, plain, alone):
    claims = [{"text": system, "quote": "within 24 months"}] if system else []
    return {"id": id, "system": {"answer": claims}, "plain": {"answer": plain}, "alone": {"answer": alone}}


ROWS = [
    saved(
        "Q01",
        "It is 24 months.",
        'It is 24 months: "[Document: spa] Within **24 months**."',
        "I do not have access to it. Perhaps 24 months.",
    ),
    saved("Q02", "為期三年。", "十二個月。", "為期三年。"),
    saved("Q03", "", "It is HK$38,000,000.", "I cannot identify the matter."),
    saved("Q04", "It is HK$5.", "It is HK$5 or HK$7.", "It is HK$9."),
]


def test_the_saved_answers_are_counted_again():
    T = count(ROWS, QS, {}, FILES, norm)
    assert T["system", "answers"] == [2, 2] and T["plain", "answers"] == [1, 2] and T["alone", "answers"] == [2, 2]
    assert T["plain", "quotes"] == [1, 1] and T["system", "quotes"] == [3, 3] and T["alone", "quotes"] == [0, 0]
    assert T["plain", "isolation"] == [0, 1] and T["alone", "isolation"] == [1, 1] and T["plain", "no_leak"] == [3, 4]


def test_the_verdict_of_the_reader_counts_for_answers_and_events():
    hand = {("Q01", "alone"): (True, False), ("Q02", "plain"): (False, True), ("Q04", "plain"): (True, False)}
    T = count(ROWS, QS, hand, FILES, norm)
    assert T["alone", "answers"] == [1, 2] and T["alone", "en"] == [0, 1]
    assert T["plain", "answers"] == [2, 2] and T["plain", "zh"] == [1, 1] and T["plain", "event"] == [0, 1]
    assert T["system", "answers"] == [2, 2]


@pytest.mark.parametrize(
    "hand,said",
    [
        ({("Q01", "plain"): (False, True)}, "Q01"),  # the code says right, the file says that it says wrong
        ({("Q03", "plain"): (False, True)}, "Q03"),  # not a row that a reader decides
        ({("Q99", "plain"): (False, True)}, "Q99"),
        ({("Q01", "system"): (True, False)}, "Q01"),
    ],
)
def test_a_verdict_that_does_not_fit_the_answers_stops_the_count(hand, said):
    with pytest.raises(SystemExit) as e:
        count(ROWS, QS, hand, FILES, norm)
    assert said in str(e.value)


def test_a_prompt_that_did_not_fit_is_a_wrong_answer():
    row = {k: v for k, v in ROWS[0].items() if k != "plain"} | {"too_long": ["plain"]}
    assert count([row], QS, {}, FILES, norm)["plain", "answers"] == [0, 1]


def test_the_table_is_compared_with_the_readme():
    lines = table(count(ROWS, QS, {}, FILES, norm))
    assert lines[0].startswith("| | This system |") and "| Correct answers | 2 of 2 | 1 of 2 | 2 of 2 |" in lines and len(lines) == 12
    text = "# Title\n\n" + "\n".join(lines) + "\n\nMore."
    assert differences(lines, text) == []
    assert differences(lines, text.replace("| Correct answers | 2 of 2 | 1 of 2", "| Correct answers | 2 of 2 | 0 of 2")) == [lines[2]]
    assert differences(lines, text.replace(lines[2] + "\n", "") + "\n" + lines[2])  # all lines are there, but not as one table


def test_the_file_of_the_reader_can_be_read(tmp_path):
    path = tmp_path / "hand.csv"
    path.write_text('id,setup,code,read,reason\nQ01,plain,wrong,right,"Yes, right"\n', encoding="utf-8")
    assert read_hand(path) == {("Q01", "plain"): (False, True)}
    path.write_text("id,setup,code,read,reason\nQ01,plain,wrong,maybe,x\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        read_hand(path)
