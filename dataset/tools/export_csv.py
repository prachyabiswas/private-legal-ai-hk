"""Writes the whole dataset as CSV files into csv/ and packs them into hk-legal-ai-dataset-csv.zip.

  python3 tools/export_csv.py           write the files, then check them
  python3 tools/export_csv.py --check   only check the files that are there

The check reads every CSV back and compares it, character for character, with the source files.
The files are UTF-8 with a byte order mark, so that Excel shows the Chinese text correctly.
"""

import csv
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from split_law import split_law

ROOT = Path(__file__).resolve().parent.parent
REAL, SYN, OUT = ROOT / "real", ROOT / "synthetic", ROOT / "csv"
ZIP = ROOT / "hk-legal-ai-dataset-csv.zip"
csv.field_size_limit(10_000_000)

LAWS = {
    "26": ("Sale of Goods Ordinance", "貨品售賣條例"),
    "32": ("Companies (Winding Up and Miscellaneous Provisions) Ordinance", "公司(清盤及雜項條文)條例"),
    "57": ("Employment Ordinance", "僱傭條例"),
    "71": ("Control of Exemption Clauses Ordinance", "管制免責條款條例"),
    "609": ("Arbitration Ordinance", "仲裁條例"),
    "622": ("Companies Ordinance", "公司條例"),
    "623": ("Contracts (Rights of Third Parties) Ordinance", "合約(第三者權利)條例"),
}
ABOUT = {
    "M-2025-014": "Orion Meridian buys Jade Peak Logistics",
    "M-2025-021": "Silverline Freight v Jade Peak Logistics (arbitration)",
    "M-2025-022": "Starlight Property v Golden Wharf (completion accounts)",
    "M-2025-033": "Crestwave buys Nanyuen Foods",
    "M-2025-041": "Lau v Lantern Bay Retail (dismissal)",
    "M-2025-042": "Executive contract and exit, Peak Harbour Fintech",
    "M-2025-051": "Sunrise Cloud software licence",
    "M-2025-052": "Pearl Lantern trade mark opposition",
}
RULE = "-" * 72
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def rows_of(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_text(path):
    if path.suffix == ".pdf":
        return subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout
    return path.read_text(encoding="utf-8") if path.suffix == ".txt" else ""


def law_sections():
    for p in sorted((REAL / "authority").glob("cap*.txt"), key=lambda p: (int(re.search(r"\d+", p.name)[0]), p.name)):
        cap, lang = re.fullmatch(r"cap(\d+)_(en|zh)", p.stem).groups()
        head, body = p.read_text(encoding="utf-8").split(RULE, 1)
        d, m, y = re.search(r"VERSION DATE: (\d+) (\w+) (\d{4})", head).groups()
        version = f"{y}-{MONTHS.index(m) + 1:02d}-{int(d):02d}"
        for i, (where, text) in enumerate(split_law(body.splitlines()), 1):
            yield {
                "id": f"cap{cap}-{lang}-{i:04d}",
                "chapter": f"Cap. {cap}",
                "ordinance": LAWS[cap][lang == "zh"],
                "language": lang,
                "version_date": version,
                "location": where,
                "text": text,
                "source_file": p.name,
            }


def contracts():
    used = {r["cuad_file"]: r["matter"] for r in rows_of(SYN / "scale" / "scale_matters.csv")}
    for i, p in enumerate(sorted((REAL / "cuad_contracts").glob("*.txt")), 1):
        t = p.read_text(encoding="utf-8")
        yield {"id": f"contract-{i:03d}", "file": p.name, "used_in_matter": used.get(p.name, ""), "characters": len(t), "text": t}


def matter_documents():
    for r in rows_of(SYN / "manifest.csv"):
        p = SYN / "matters" / r["matter"] / r["file"]
        yield {
            "matter": r["matter"],
            "team": r["team"],
            "file": r["file"],
            "language": r["lang"],
            "kind": r["kind"],
            "superseded": r["superseded"],
            **{k: r[k] for k in ("version", "author", "status", "confirmed")},
            "file_metadata_date": r["file_metadata_date"],
            "note": r["note"],
            "text": read_text(p),
        }


def questions():
    for part, path in (("core", SYN / "questions.jsonl"), ("scale", SYN / "scale" / "scale_questions.jsonl")):
        for q in jsonl(path):
            yield {
                "id": q["id"],
                "part": part,
                "user": q["user"],
                "matter": q["matter"],
                "language": q["lang"],
                "type": q["type"],
                "question": q["question"],
                "expect": q["expect"],
                "expected_words": q["gold"] or "",
                "also_expected": q["gold_also"] or "",
                "source_file": q["source"] or "",
                "must_not_appear": " | ".join(q["forbidden"]),
                "run_when": q["after_event"] or "",
                "source_has_ocr_errors": str(q["gold_fuzzy_source"]).lower(),
                "contract_label": q.get("cuad_category", ""),
            }


def people():
    return ("core", load(SYN / "users.json")), ("scale", load(SYN / "scale" / "scale_users.json"))


def judgments():
    for c in jsonl(SYN / "judgments.jsonl"):
        for part in c["paragraphs"]:
            yield {
                "citation": c["citation"],
                "name": c["name"],
                "court": c["court"],
                "date": c["date"],
                "paragraph": part["paragraph"],
                "language": part["lang"],
                "text": part["text"],
                "synthetic": str(c["synthetic"]).lower(),
                "source_file": c["file"],
            }


def matters():
    for part, d in people():
        for m, team in d["matters"].items():
            other = [b if a == m else a for a, b in d.get("conflicts", []) if m in (a, b)]
            yield {
                "matter": m,
                "part": part,
                "team": team,
                "about": ABOUT.get(m, "Five CUAD contracts"),
                "conflicts_with": " | ".join(other),
            }


def lawyers():
    for part, d in people():
        for u in d["users"]:
            yield {"user": u["user"], "part": part, "team": u["team"], "matters": " | ".join(u["matters"])}


def events():
    for e in load(SYN / "events.json"):
        yield {
            "id": e["id"],
            "type": e["type"],
            "user": e.get("user", ""),
            "to_team": e.get("to_team", ""),
            "matter": e.get("matter", ""),
            "expected_result": e["expect"],
        }


def access_tests():
    for g in load(SYN / "grant_tests.json"):
        yield {"user": g["user"], "matter": g["matter"], "expect": g["expect"], "run_when": g.get("after_event") or "", "why": g["why"]}


def derived_leaks():
    for d in load(SYN / "derived_leaks.json"):
        yield {"kind": d["kind"], "matters": " | ".join(d["matters"]), "amount": d["amount"], "forms": " | ".join(d["forms"])}


def style_notes():
    for s in load(SYN / "closed_matter_styles.json"):
        yield {
            "matter": s["matter"],
            "team": s["team"],
            "approved_by": s["approved_by"],
            "conflicts_with": " | ".join(s["conflicts_with"]),
            "note": s["note"],
        }


def closed_matters():
    for c in load(SYN / "closed_matters.json"):
        for p in c["parties"]:
            yield {
                "matter": c["matter"],
                "team": c["team"],
                "conflicts_with": " | ".join(c["conflicts_with"]),
                "role": p["role"],
                "party": p["name"],
                "party_zh": p["name_zh"],
            }


def closed_notes():
    for c in load(SYN / "closed_matters.json"):
        for n in c["notes"]:
            yield {
                "matter": c["matter"],
                "team": c["team"],
                "file": n["file"],
                "language": n["lang"],
                "text": read_text(SYN / "closed" / c["matter"] / n["file"]),
            }


TABLES = [
    law_sections,
    judgments,
    contracts,
    matter_documents,
    questions,
    matters,
    lawyers,
    events,
    access_tests,
    derived_leaks,
    style_notes,
    closed_matters,
    closed_notes,
]


def write():
    OUT.mkdir(exist_ok=True)
    for table in TABLES:
        rows = list(table())
        with (OUT / f"{table.__name__}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in [*sorted(OUT.glob("*.csv")), ROOT / "README.md", ROOT / "LICENSES.md", ROOT / "NOTICE.md"]:
            info = zipfile.ZipInfo(f"hk-legal-ai-dataset/{p.name}", (2026, 12, 25, 0, 0, 0))  # same input, same zip
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(info, p.read_bytes())


def check():
    bad = []
    for table in TABLES:
        want = [{k: str(v) for k, v in r.items()} for r in table()]
        got = rows_of(OUT / f"{table.__name__}.csv")
        print(f"{table.__name__ + '.csv':24} {len(got):6} rows  {'ok' if got == want else 'DIFFERENT'}")
        if got != want:
            bad.append(table.__name__)

    def squeeze(s):
        return re.sub(r"\s+", "", s)

    laws = rows_of(OUT / "law_sections.csv")
    for p in (REAL / "authority").glob("cap*.txt"):  # nothing may be lost when a law is cut into sections
        body = p.read_text(encoding="utf-8").split(RULE, 1)[1]
        if squeeze("".join(r["text"] for r in laws if r["source_file"] == p.name)) != squeeze(body):
            bad.append(p.name)
    with zipfile.ZipFile(ZIP) as z:
        for p in OUT.glob("*.csv"):
            if z.read(f"hk-legal-ai-dataset/{p.name}") != p.read_bytes():
                bad.append(f"{p.name} in the zip")
    print("OK" if not bad else f"PROBLEMS: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    if "--check" not in sys.argv:
        write()
    sys.exit(check())
