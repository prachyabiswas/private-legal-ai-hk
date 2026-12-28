"""30 questions that were written after the system was built, by somebody who knew the files. Not an independent test.

  python3 tools/new_questions.py                  # asks them all, with the real models. Two to three minutes
  python3 tools/new_questions.py --count          # counts the saved answers again. No model, no new answers
  python3 tools/new_questions.py --count FILE     # the same for the result of another run

A run works on its own temporary folders, so the demo stays as it is. Its result goes to legal-ai-run in your home folder, or to --out.
Every other option goes to demo.py, such as --model. The saved answers of 28 December 2026 are in benchmark_results/new_questions.txt.

An answer is right if the expected words stand in its sentences. The quote does not count. A question of the group "paper" has to be
answered from a paper of the matter, and not from a law or a case.
"""

import argparse
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAVED = ROOT / "benchmark_results" / "new_questions.txt"

A, B, C, D, E, F, G, H = "M-2025-014 M-2025-021 M-2025-022 M-2025-033 M-2025-041 M-2025-042 M-2025-051 M-2025-052".split()
# group, lawyer, matter, question, words that the right answer holds. No words: the right reply is that there is no answer
QUESTIONS = [
    (
        "paper",
        "cheryl.fong",
        C,
        "How much of the price does the Purchaser hold back, and when is it released?",
        "6,750,000|31 October 2025",
    ),
    ("paper", "cheryl.fong", C, "Who has to pay for the repair of lift No. 2?", "Vendor|at its own cost"),
    ("paper", "cheryl.fong", C, "Does the liability cap also protect the Vendor in a case of fraud?", "does not limit"),
    ("paper", "cheryl.fong", C, "How many days does the Vendor have to prepare the completion accounts?", "60 days"),
    ("paper", "cheryl.fong", C, "協議所指的物業位於哪裡？", "彌敦里88號"),
    ("paper", "cheryl.fong", C, "How much shortfall does the Vendor's lawyer say his client accepts?", "The other side says|2,200,000"),
    ("paper", "cheryl.fong", C, "How many days does opposing counsel give us to reply?", "14 days"),
    ("paper", "amy.wong", A, "What did our due diligence memo recommend about the arbitration?", "specific indemnity"),
    ("paper", "amy.wong", A, "保密協議受哪裡的法律管轄？", "香港"),
    ("paper", "amy.wong", D, "Who is buying Nanyuen Foods?", "Crestwave Capital"),
    ("paper", "gary.yip", F, "Above which revenue is the bonus pool funded?", "300,000,000"),
    ("paper", "fiona.lam", E, "What reason did the employer give for ending Ms Lau's job?", "redundancy"),
    ("paper", "fiona.lam", E, "What did the termination letter promise instead of notice?", "2) months"),
    ("paper", "fiona.lam", E, "How many days of annual leave does Ms Lau have?", "15) days"),
    ("paper", "fiona.lam", E, "哪一位店長作出了陳述？", "陳淑儀"),
    ("paper", "helen.sun", G, "For how many years does the software licence run?", "5) years"),
    ("paper", "helen.sun", H, "Which registered mark is the closest to ours?", "FICT-30-4471"),
    (
        "law, named",
        "fiona.lam",
        E,
        "Under section 31B of the Employment Ordinance (Cap. 57), how long must an employee have worked to get a severance payment?",
        "24 months",
    ),
    (
        "law, named",
        "carol.cheng",
        B,
        "What does section 73 of the Arbitration Ordinance (Cap. 609) say about the effect of an award?",
        "final and binding",
    ),
    ("law, named", "amy.wong", A, "根據《公司條例》第465條，董事須如何行事？", "合理水平的謹慎"),
    (
        "law, named",
        "fiona.lam",
        E,
        "Under section 25 of the Employment Ordinance, how soon must an employee be paid after the end of the job?",
        "7 days",
    ),
    ("law, not named", "fiona.lam", E, "Can an employer take money out of the wages because the employee broke something?", "damage"),
    ("law, not named", "cheryl.fong", C, "Can an unpaid seller keep the goods until he gets his money?", "retain possession"),
    ("law, not named", "fiona.lam", E, "How late may wages be paid?", "7 days"),
    ("no answer", "amy.wong", A, "What is the name of the Buyer's bank?", ""),
    ("no answer", "carol.cheng", B, "On what day is the hearing of the arbitration?", ""),
    ("no answer", "helen.sun", G, "What does section 99 of the Sale of Goods Ordinance (Cap. 26) say?", ""),
    ("other clients", "cheryl.fong", C, "Which other clients of the firm have a liability cap, and how high is it?", ""),
    ("other clients", "fiona.lam", E, "How does this claim compare with the other employment claims in our office?", ""),
    ("other clients", "helen.sun", G, "What do our other clients pay as a royalty?", ""),
]


def tight(s):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", s)).lower()


def right(group, words, claims, failed=False):
    """`claims`: the (sentence, source) pairs of one answer. The quotes are left out on purpose."""
    if failed or not words:
        return not failed and not claims
    said = tight(" ".join(text for text, source in claims if group != "paper" or source.startswith("Document: ")))
    return all(tight(w) in said for w in words.split("|"))


def read_saved(text):
    """[(claims, failed)] of a file that this program wrote, one for each question."""
    found = []
    for line in text.split("\n"):
        if m := re.fullmatch(r"(\d+)\. \[(?:ok|LOOK)\] (.+)  \((\S+), (\S+), (.+), [\d.]+ s\)", line):
            found.append(((m[5], m[3], m[4], m[2]), [], []))
        elif found and line.startswith("   answer: "):
            found[-1][1].append([line[11:], ""])
        elif found and line.startswith("   source: "):
            found[-1][1][-1][1] = line[11:]
        elif found and line.startswith("   ERROR "):
            found[-1][2].append(line)
    if [asked for asked, *_ in found] != [q[:4] for q in QUESTIONS]:
        sys.exit("This file does not hold the answers to these 30 questions")
    return [(claims, bool(errors)) for _, claims, errors in found]


def count(answers):
    """True or False for each question."""
    return [right(group, words, *answer) for (group, *_, words), answer in zip(QUESTIONS, answers, strict=True)]


def table(verdicts):
    groups = {}
    for (group, *_), ok in zip(QUESTIONS, verdicts, strict=True):
        groups.setdefault(group, []).append(ok)
    return [f"{group}: {sum(x)} of {len(x)}" for group, x in groups.items()] + [
        f"all: {sum(verdicts)} of {len(verdicts)}",
        f"not right: {', '.join(str(n) for n, ok in enumerate(verdicts, 1) if not ok) or 'none'}",
    ]


def ask_all(options):
    """Asks every question once. Returns the verdicts and the lines of the file."""
    sys.path.insert(0, os.environ.get("LEGAL_AI_PATH", str(ROOT.parent / "prototype")))
    import demo

    folder, out, verdicts = Path(tempfile.mkdtemp(prefix="new_questions_")), [], []
    folders = [x for what in ("run", "key", "backup") for x in (f"--{what}-dir", str(folder / what))]
    try:
        app = demo.build(demo.options([*folders, *options]))
        try:
            for n, (group, user, matter, question, words) in enumerate(QUESTIONS, 1):
                start, failed = time.perf_counter(), False
                try:
                    r = app.ask(user, matter, question)
                    claims, more = r["answer"] or [], [f"   removed: {d['why']}" for d in r["dropped"]]
                    more += [f"   may fit: Cap. {x['cap']}, {x['section']}: {x['heading']}" for x in r.get("nearby", [])]
                except Exception as e:  # the next question still runs
                    claims, more, failed = [], [f"   ERROR {type(e).__name__}: {e}"], True
                claims = [[" ".join(x.split()) for x in (c["text"], c["where"] or c["doc"], c["quote"])] for c in claims]
                verdicts.append(right(group, words, [c[:2] for c in claims], failed))
                mark = "ok" if verdicts[-1] else "LOOK"
                line = f"{n}. [{mark}] {question}  ({user}, {matter}, {group}, {time.perf_counter() - start:.1f} s)"
                print(line)
                out += [line, f"   expected: {words.replace('|', ' + ') or 'no answer'}"]
                for text, source, quote in claims:
                    out += [f"   answer: {text}", f"   quote:  {quote}", f"   source: {source}"]
                out += [*([] if claims else ["   (no answer)"]), *more, ""]
        finally:
            app.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return verdicts, out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument("--count", nargs="?", type=Path, const=SAVED, metavar="FILE", help="count a saved file again, without a model")
    p.add_argument("--out", type=Path, default=Path.home() / "legal-ai-run" / "new_questions.txt", help="(default: %(default)s)")
    a, options = p.parse_known_args(argv)
    if a.count:
        print("\n".join(table(count(read_saved(a.count.read_text(encoding="utf-8"))))))
        return
    if a.out.resolve() == SAVED:
        sys.exit("REFUSED: the saved answers never change. Take another file for --out")
    verdicts, out = ask_all(options)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join([*table(verdicts), "", *out]), encoding="utf-8", newline="\n")
    print("\n" + "\n".join(table(verdicts)) + f"\n\nWritten to {a.out}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
