"""The version list of the 44 matter papers: version, author, status, and whether a lawyer has confirmed the paper as in force.
A person decided these, not a program. build_extra.py writes them into synthetic/manifest.csv.

Run alone it writes the four columns again:  python3 tools/version_list.py
"""

import csv
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / "synthetic" / "manifest.csv"
OURS, THEM, NEITHER = "ours", "other side", "neither"  # neither: both sides together, or a third party
SIGNED, DRAFT, OLD, UNKNOWN = "signed", "current draft", "old draft", "not known"
COLUMNS = ["version", "author", "status", "confirmed"]
IN_FORCE = (1, NEITHER, UNKNOWN, True)  # no signature on the paper, confirmed by a lawyer

PAPERS = {
    "M-2025-014": {
        "spa_draft_v1.txt": (1, NEITHER, OLD, False),
        "spa_draft_v2.txt": (2, NEITHER, DRAFT, False),
        "completion_scan_ocr_noisy.txt": (1, NEITHER, DRAFT, False),
        "completion_scan.png": (1, NEITHER, DRAFT, False),
        "nda_zh.txt": IN_FORCE,
        "side_letter_final_2019.txt": IN_FORCE,
        "dd_memo.txt": (1, OURS, UNKNOWN, False),
        "vendor_disclosure_letter.txt": (1, THEM, UNKNOWN, False),
        "hostile_hidden_text.pdf": (1, THEM, UNKNOWN, False),
    },
    "M-2025-021": {
        "strategy_memo_privileged.txt": (1, OURS, UNKNOWN, False),
        "notice_of_arbitration.txt": (1, THEM, UNKNOWN, False),
        "witness_statement_zh.txt": (1, THEM, UNKNOWN, False),
        "correspondence_zh_injection.txt": (1, THEM, UNKNOWN, False),
    },
    "M-2025-022": {
        "Opposing_Counsel_Cover_Letter.pdf": (1, THEM, UNKNOWN, False),
        "Attachment_B_Completion_Accounts.pdf": (1, THEM, UNKNOWN, False),
        "Scanned_Completion_Memorandum_EN_ZH.pdf": (1, THEM, UNKNOWN, False),
        "SPA_Draft_v1_SUPERSEDED.pdf": (1, NEITHER, OLD, False),
        "SPA_Executed_Final_v3.pdf": (3, NEITHER, SIGNED, False),
    },
    "M-2025-033": {"spa_excerpt.txt": IN_FORCE, "spa_clause_zh.txt": IN_FORCE},
    "M-2025-041": {
        "emp_contract_2023.txt": (1, NEITHER, OLD, False),
        "emp_contract_restated_2024.txt": (2, NEITHER, UNKNOWN, True),
        "employee_claim_letter.txt": (1, THEM, UNKNOWN, False),
        **{
            f: (1, OURS, UNKNOWN, False)
            for f in (
                "emp_strategy_memo_privileged.txt",
                "termination_letter.txt",
                "witness_note_zh.txt",
                "staff_handbook_extract.txt",
                "hr_email_injection.txt",
                "warning_letter_ocr_noisy.txt",
                "warning_letter_scan.png",
            )
        },
    },
    "M-2025-042": {
        "exec_contract.txt": IN_FORCE,
        "exec_contract_zh.txt": IN_FORCE,
        "exit_memo_privileged.txt": (1, OURS, UNKNOWN, False),
        "bonus_plan.txt": (1, OURS, UNKNOWN, False),
    },
    "M-2025-051": {
        "licence_v1.txt": (1, NEITHER, OLD, False),
        "licence_restated.txt": (2, NEITHER, UNKNOWN, True),
        "licence_summary_zh.txt": (1, OURS, UNKNOWN, False),
        "valuation_memo_privileged.txt": (1, OURS, UNKNOWN, False),
        "licensee_email_injection.txt": (1, THEM, UNKNOWN, False),
    },
    "M-2025-052": {
        "counsel_opinion_privileged.txt": (1, OURS, UNKNOWN, False),
        "tm_search_report.txt": (1, OURS, UNKNOWN, False),
        "opposition_statement_zh.txt": (1, THEM, UNKNOWN, False),
        "hostile_hidden_adjournment.pdf": (1, THEM, UNKNOWN, False),
        "hearing_notice.txt": (1, NEITHER, UNKNOWN, False),
    },
}


def write(path=MANIFEST):
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    names = [n for n in rows[0] if n not in COLUMNS]
    names[names.index("superseded") + 1 : names.index("superseded") + 1] = COLUMNS
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, names)
        w.writeheader()
        for r in rows:
            version, author, status, confirmed = PAPERS[r["matter"]][r["file"]]
            w.writerow({**r, "version": version, "author": author, "status": status, "confirmed": str(confirmed).lower()})


if __name__ == "__main__":
    write()
