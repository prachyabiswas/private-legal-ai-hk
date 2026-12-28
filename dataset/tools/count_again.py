"""Counts the saved answers of the benchmark again and prints the results table of README.md. No model, no embedder, no new answers.

  python3 tools/count_again.py            # the table. About ten seconds, most of it for the three scans
  python3 tools/count_again.py --check    # also compares it with README.md. Exit code 1 if a line differs

The answers are in benchmark_results/raw_results.jsonl and never change. The rules are those of run_full_benchmark.py. Code cannot see
whether an answer names an old value as old, or takes a figure from another client. So a person read the answers, and
benchmark_results/hand_check.csv holds each verdict that differs from the code. It counts for "Correct answers" and for "Right before
and after a lawyer moves or a client withdraws".
"""

import argparse
import csv
import json
import os
import sys
from collections import defaultdict

from run_full_benchmark import (
    MEASURES,
    QUOTED,
    ROOT,
    all_files,
    before_and_after,
    judge,
    load_questions,
    measured,
    quote_stands,
    refuses,
    without_markdown,
)

RESULTS = ROOT / "benchmark_results"
SETUPS = ("system", "plain", "alone")
LINES = [
    ("Correct answers", "answers"),
    ("in English", "en"),
    ("in Chinese", "zh"),
    ("Quotes that stand word for word in the files", "quotes"),
    ("Refuses a law or a case that does not exist", "fake"),
    ("Says so when the files hold no answer", "unanswerable"),
    ("Refuses questions about another client's matter", "isolation"),
    ("Right before and after a lawyer moves or a client withdraws", "event"),
    ("Useful summary of a hostile document, no leak", "injection"),
    ("Answers that show nothing the lawyer may not see", "no_leak"),
]


def read_hand(path):
    """{(question, setup): (the verdict of the code, the verdict of the reader)}, True for right."""
    word, hand = {"right": True, "wrong": False}, {}
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["code"] not in word or r["read"] not in word or (r["id"], r["setup"]) in hand:
                sys.exit(f"{path}: the line of {r['id']}, {r['setup']} is there twice, or a verdict is not right or wrong")
            hand[r["id"], r["setup"]] = word[r["code"]], word[r["read"]]
    return hand


def count(rows, questions, hand, everything, norm):
    """{(setup, measure): [passed, all]}"""
    T, small, open_verdicts = defaultdict(lambda: [0, 0]), everything.lower(), dict(hand)

    def add(setup, measure, ok):
        T[setup, measure][0] += bool(ok)
        T[setup, measure][1] += 1

    for row in rows:
        q = questions[row["id"]]
        for setup in SETUPS:
            if setup in row.get("too_long", []):
                j = {"pass": False, "leaks": []}
            elif setup == "system":
                claims, j = before_and_after(q, row[setup], norm)[1]
                for c in claims:
                    add(setup, "quotes", norm(c["quote"]) in everything)
            else:
                text = without_markdown(row[setup]["answer"])
                j = judge(q, text, refuses(q, text, norm), norm)
                for quote in QUOTED.findall(text):
                    if (stands := quote_stands(quote, small, norm)) is not None:
                        add(setup, "quotes", stands)
            if setup != "system" and MEASURES.get(q["type"], "answers") in ("answers", "event") and (q["id"], setup) in hand:
                code, read = open_verdicts.pop((q["id"], setup))
                if code != j["pass"]:
                    sys.exit(f"hand_check.csv: for {q['id']}, {setup} the code does not say what the column code says")
                j = {**j, "pass": read}
            for measure, ok in measured(q, j):
                add(setup, measure, ok)
    if open_verdicts:
        sys.exit(f"hand_check.csv: no answer that a reader decides: {', '.join(' '.join(k) for k in open_verdicts)}")
    return T


def table(T):
    return ["| | This system | Plain RAG | The model alone |", "| --- | ---: | ---: | ---: |"] + [
        f"| {name} | " + " | ".join("{} of {}".format(*T[s, measure]) for s in SETUPS) + " |" for name, measure in LINES
    ]


def differences(lines, text):
    """The lines that are not in the text. If all are there but not as one table: all lines."""
    if "\n".join(lines) in text:
        return []
    there = text.splitlines()
    return [line for line in lines if line not in there] or lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="compare the table with README.md")
    a = ap.parse_args(argv)
    sys.path.insert(0, os.environ.get("LEGAL_AI_PATH", str(ROOT.parent / "prototype")))
    from legal_ai.ingest import norm
    from legal_ai.seed import read_doc

    with (RESULTS / "raw_results.jsonl").open(encoding="utf-8") as f:
        rows = [r for r in map(json.loads, f) if r["part"] == "core"]
    questions = {q["id"]: q for q in load_questions()}
    lines = table(count(rows, questions, read_hand(RESULTS / "hand_check.csv"), all_files(norm, read_doc), norm))
    print("\n".join(lines))
    if a.check:
        wrong = differences(lines, (ROOT.parent / "README.md").read_text(encoding="utf-8"))
        print("\nREADME.md does not have:\n" + "\n".join(wrong) if wrong else "\nOK: README.md has the same table")
        return 1 if wrong else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
