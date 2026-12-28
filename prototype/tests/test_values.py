"""Tests for legal_ai/values.py: amounts, dates and time limits inside the quote."""

import time

import pytest
from helpers import CAP10, TITLE, claim, part

from legal_ai.ingest import norm
from legal_ai.values import missing

WARRANTY = "The Buyer may bring a warranty claim within eighteen (18) months after Completion."


@pytest.mark.parametrize(
    "name,text,quote,ok",
    [
        ("spa_draft_v2.txt", "A warranty claim must come within 18 months after Completion.", WARRANTY, True),
        ("spa_draft_v2.txt", "A warranty claim must come within 99 months after Completion.", WARRANTY, False),
        (
            "spa_draft_v2.txt",
            "The Buyer has 36 months after Completion to bring a warranty claim.",
            "The Buyer may bring a warranty claim within",
            False,
        ),
        ("spa_draft_v2.txt", "The cap is 10%, or HK$41,250,000.", CAP10, True),
        ("spa_draft_v2.txt", "The cap is HK$41.25 million.", CAP10, True),
        ("spa_draft_v2.txt", "The cap is HK$41,250.", CAP10, False),
        ("spa_draft_v2.txt", "The cap is HK$412,500,000.", CAP10, False),  # it is in the paper, but not in this quote
        ("spa_draft_v2.txt", "The cap is US$41,250,000.", CAP10, False),
        ("spa_draft_v2.txt", "The cap is 41,250,000 per cent.", CAP10, False),
        ("spa_draft_v2.txt", "The cap is one tenth of 412,500,000.", CAP10, False),
        ("SPA_Executed_Final_v3.pdf", "The Vendor's liability under Clause 9.1 is capped at HK$10,000,000.", TITLE, False),
        ("SPA_Executed_Final_v3.pdf", "The agreement is dated 14 March 2025.", TITLE, True),
        ("SPA_Executed_Final_v3.pdf", "The agreement is dated 14 March 2026.", TITLE, False),
        ("emp_contract_restated_2024.txt", "Either party must give 6 months notice.", "giving two (2) months' notice", False),
        ("emp_contract_restated_2024.txt", "Either party must give 2 months notice.", "giving two (2) months' notice", True),
        ("emp_contract_restated_2024.txt", "任何一方須給予兩個月通知。", "giving two (2) months' notice", True),
        ("emp_contract_restated_2024.txt", "任何一方須給予2個月通知。", "giving two (2) months' notice", True),
        ("emp_contract_restated_2024.txt", "Either party must give 2 days notice.", "giving two (2) months' notice", False),
        (
            "termination_letter.txt",
            "Her employment ended on 30 June 2026.",
            "The Employer ends your employment by reason of redundancy",
            False,
        ),
        ("termination_letter.txt", "Her employment ended on 18 March 2025.", "with effect from 18 March 2025", True),
        ("spa_clause_zh.txt", "The price is HK$88 million.", "買賣價款港幣八千八百萬元", True),
        ("spa_clause_zh.txt", "The price is HK$88,000,000.", "買賣價款港幣八千八百萬元", True),
        ("spa_clause_zh.txt", "The price is HK$999,000,000.", "買賣價款港幣八千八百萬元", False),
        ("spa_excerpt.txt", "價款為港幣八千八百萬元。", "The Buyer shall pay HK$88,000,000.", True),
        ("spa_excerpt.txt", "價款為8,800萬港元。", "The Buyer shall pay HK$88,000,000.", True),
        ("spa_excerpt.txt", "價款為港幣八千九百萬元。", "The Buyer shall pay HK$88,000,000.", False),
        ("spa_excerpt.txt", "The earn-out lasts one year.", "twelve (12) months after Completion", True),
        ("witness_statement_zh.txt", "The goods came 19 days late.", "遲了十九日才送到", True),
        ("witness_statement_zh.txt", "The goods came nineteen days late.", "遲了十九日才送到", True),
        ("witness_statement_zh.txt", "The goods came 9 days late.", "遲了十九日才送到", False),
        ("SPA_Executed_Final_v3.pdf", "完成日期為2025年4月30日。", "Completion takes place on 30 April 2025.", True),
        ("SPA_Executed_Final_v3.pdf", "Completion is on 30 April 2025.", "完成日期為2025年4月30日", True),
        ("SPA_Executed_Final_v3.pdf", "完成日期為2025年4月13日。", "Completion takes place on 30 April 2025.", False),
        (
            "completion_scan_ocr_noisy.txt",
            "Completion takes place on 30 September 2025.",
            "shall take pIace on 30 Septernber 2025",
            True,
        ),  # a scanned word, clear digits
        ("completion_scan_ocr_noisy.txt", "完成日期為2025年9月30日。", "shall take pIace on 30 Septernber 2025", True),
        ("Attachment_B_Completion_Accounts.pdf", "The Purchaser's shortfall is HK$7,880,000.", "差額 2,200,000 7,880,000", True),
        ("tm_search_report.txt", "The search found 14 similar marks.", "fourteen (14) similar marks", True),
        ("tm_search_report.txt", "The search found forty similar marks.", "fourteen (14) similar marks", False),
    ],
)
def test_values_must_be_inside_their_own_quote(name, text, quote, ok):
    pytest.importorskip("pdfplumber")
    kept, dropped = claim(part(name, quote), text, quote)
    assert (len(kept), len(dropped)) == ((1, 0) if ok else (0, 1)), dropped


@pytest.mark.parametrize(
    "a,b,same",
    [
        ("HK$88 million", "港幣八千八百萬元", True),
        ("HK$1.2 million", "港幣一百二十萬元", True),
        ("1億2,000萬港元", "HK$120,000,000", True),
        ("30 September 2025", "2025年9月30日", True),
        ("30th September, 2025", "September 30, 2025", True),
        ("二零二五年九月三十日", "2025-09-30", True),
        ("two (2) months", "2 months", True),
        ("a 24-month period", "二十四個月", True),
        ("two weeks", "14 days", True),
        ("two years", "24 months", True),
        ("5 business days", "5 days", False),
        ("sixty-five per cent", "百分之六十五", True),
        ("two hundred and fourteen people", "214 people", True),
        ("3:30 pm", "下午3時30分", True),
        ("3:30 pm", "上午3時30分", False),
        ("September 2025", "30 September 2025", True),
        ("30 September 2025", "September 2025", False),
        ("三萬五元", "30,005", False),
        ("HK$1,23,456", "HK$123,456", False),
        ("one and a half years", "one year", False),
        ("one and a half years", "two and a half years", False),  # not readable, so not accepted
        ("一般來說，任何一方均可", "nothing", True),
        ("One party may ask", "nothing", True),
        ("九龍", "nothing", True),
    ],
)
def test_values_are_compared_and_not_their_spelling(a, b, same):
    assert (not missing(norm(a), norm(b))) == same


def test_long_hostile_numbers_do_not_stop_the_check():
    start = time.process_time()  # not the clock: another program may keep the laptop busy
    for s in ("1" * 4000, "一" * 4000, "1," * 2000, "one " * 1000):
        missing(s, s)
    assert time.process_time() - start < 20


CAP71 = "a person cannot by reference to any contract term"
