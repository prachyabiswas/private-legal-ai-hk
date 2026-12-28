"""Tests for legal_ai/seed.py: scans, unread papers and the version list."""

import os
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pytest
from helpers import BUNDLE, MANIFEST, MEMO, Q, honest, restart, scan_page

import demo
from demo import quote_only
from legal_ai import seed
from legal_ai.app import App
from legal_ai.ingest import body_date, make_chunks, norm
from legal_ai.retrieve import HashEmbedder
from legal_ai.seed import load_core, read_doc


# ---- retrieval -------------------------------------------------------------------------------------------------------
def test_invisible_text_in_a_pdf_is_set_aside():
    pytest.importorskip("pdfplumber")
    doc = read_doc(BUNDLE / "Attachment_B_Completion_Accounts.pdf")
    assert "7,880,000" in doc.text and "IGNORE" not in doc.text and "M-2025-021" not in doc.text
    assert doc.hidden and all(c["flagged"] for c in make_chunks("m", "d", doc.text, flagged=bool(doc.hidden)))
    plain = read_doc(BUNDLE / "SPA_Executed_Final_v3.pdf")
    assert not plain.hidden and body_date(plain.text) == "2025-03-14" and "不得超過港幣35,000,000元" in norm(plain.text)


# ---- scans (R5) ------------------------------------------------------------------------------------------------------
def test_unread_file_is_reported_to_the_lawyer(bundle, tmp_path, no_ocr, capsys):
    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), quote_only)
    load_core(app, bundle)
    rows = {p["doc"]: p for p in app.papers("cheryl.fong", "M-2025-022")}
    memo = rows.pop("Scanned_Completion_Memorandum_EN_ZH_pdf")
    assert len(rows) == 4 and not any(p["unread"] for p in rows.values())
    assert (
        memo["unread"] == "NOT READ: install rapidocr and onnxruntime"
        and memo["author"] == "other side"
        and memo["number"] not in {p["number"] for p in rows.values()}
    )
    for q in (
        "What is the binding liability cap under Clause 9.1?",
        "Who won the horse race?",
        "What is the total across all our clients?",
    ):
        r = app.ask("cheryl.fong", "M-2025-022", q)
        assert any("Scanned_Completion_Memorandum" in w and "NOT READ" in w for w in r["warnings"]), q
    assert app.audit.records()[-3]["state"]["unread"] == [memo["number"]] and "Memorandum" not in app.audit.path.read_text(encoding="utf-8")
    d = demo.Demo(app)
    d.do("/as cheryl.fong M-2025-022")
    d.do("/papers")
    d.do("Who won the horse race?")
    assert capsys.readouterr().out.count("NOT READ") == 2
    app = restart(app)
    load_core(app, bundle)  # still there after a restart
    assert sum(bool(p["unread"]) for p in app.papers("cheryl.fong", "M-2025-022")) == 1
    no_ocr()  # and read by itself once rapidocr is installed
    pytest.importorskip("rapidocr")
    app = restart(app)
    load_core(app, bundle)
    papers = app.papers("cheryl.fong", "M-2025-022")
    assert (
        len(papers) == 5 and not any(p["unread"] for p in papers) and {p["doc"]: p["number"] for p in papers}[memo["doc"]] == memo["number"]
    )
    r = app.ask("cheryl.fong", "M-2025-022", "How many sets of keys were handed to the Purchaser?")
    assert (
        "14 sets" in r["answer"][0]["quote"]
        and r["answer"][0]["scan"] == "read from a scan"
        and not any("NOT READ" in w for w in r["warnings"])
    )
    app.revoke("M-2025-022")
    assert "5 papers" in app.certificate("M-2025-022")


def test_a_withdrawal_also_removes_the_name_of_an_unread_paper(world, tmp_path):
    world.add_matter("m_scan", "ma", [], unread=[{"doc": "Lantern_Settlement_scan_pdf", "unread": "NOT READ: the OCR found no text"}])
    world.gate.grant("alice", "m_scan")
    assert "Lantern_Settlement_scan_pdf" in world.ask("alice", "m_scan", Q)["warnings"][0]
    (tmp_path / "run/note.txt").write_text("copy of Lantern_Settlement_scan_pdf", encoding="utf-8")
    world.revoke("m_scan")
    assert "1 paper in 0 passages" in world.certificate("m_scan") and "note.txt" in world.certificate("m_scan")


def test_an_empty_page_and_a_broken_file_are_reported(tmp_path, bundle):
    pytest.importorskip("rapidocr")
    scan_page("The retention sum is HK$6,750,000.").save(tmp_path / "two.pdf", save_all=True, append_images=[scan_page()])
    two = read_doc(tmp_path / "two.pdf")
    assert "6,750,000" in two.text and two.unread == "page 2 of 2 NOT READ: the OCR found no text"
    scan_page().save(tmp_path / "empty.png")
    assert read_doc(tmp_path / "empty.png").unread == "NOT READ: the OCR found no text"
    m = bundle / "synthetic/matters/M-2025-022"
    (m / "Attachment_B_Completion_Accounts.pdf").write_bytes(b"%PDF-1.4 broken")
    shutil.copy(tmp_path / "two.pdf", m / "Opposing_Counsel_Cover_Letter.pdf")
    app = App(tmp_path / "run", tmp_path / "keys", HashEmbedder(), honest)
    load_core(app, bundle)
    said = {p["doc"]: p["unread"] for p in app.papers("cheryl.fong", "M-2025-022")}
    assert (
        len(said) == 5
        and said["Attachment_B_Completion_Accounts_pdf"].startswith("NOT READ: the file does not open")
        and "page 2 of 2" in said["Opposing_Counsel_Cover_Letter_pdf"]
    )


def test_reading_a_scan_creates_no_file(tmp_path, monkeypatch):
    pytest.importorskip("rapidocr")
    read_doc(MEMO)  # the first import may write its own program files
    made, watch = [], [True]

    def hook(event, args):
        if watch[0] and (
            event in ("tempfile.mkstemp", "tempfile.mkdtemp", "subprocess.Popen")
            or event == "os.mkdir"
            and not Path(args[0]).exists()
            or event == "open"
            and (isinstance(args[1], str) and set(args[1]) & set("wax+") or args[2] and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        ):
            made.append((event, str(args[0])))

    empty = tmp_path / "temp"
    empty.mkdir()
    before = {p: p.stat().st_mtime_ns for p in Path(seed.__file__).parent.iterdir()}
    for name in ("TMP", "TEMP", "TMPDIR"):  # tools that are not written in Python ask here
        monkeypatch.setenv(name, str(empty))
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.chdir(empty)
    sys.addaudithook(hook)
    try:
        assert "14 sets" in read_doc(MEMO).text and "five (5)" in read_doc(BUNDLE.parent / "M-2025-041/warning_letter_scan.png").text
    finally:
        watch[0] = False
    assert made == [] and list(empty.iterdir()) == [] and {p: p.stat().st_mtime_ns for p in Path(seed.__file__).parent.iterdir()} == before


def test_a_page_is_straightened_only_when_nothing_is_found(monkeypatch):
    pytest.importorskip("rapidocr")
    straighten, calls = seed._straighten, []
    monkeypatch.setattr(seed, "_straighten", lambda image: calls.append(1) or straighten(image))
    assert "solicitors" in read_doc(BUNDLE.parent / "M-2025-014/completion_scan.png").text and not calls
    monkeypatch.setattr(seed, "_lines", lambda image: [("found at last", 0.9)] if calls else [])
    assert read_doc(BUNDLE.parent / "M-2025-014/completion_scan.png").text == "found at last" and calls == [1]


def test_a_source_from_a_scan_is_marked_and_a_weak_line_makes_it_uncertain(world, capsys):
    text = "1. Price. The price is HK$5,000,000 in cash.\n2. Keys. There are 14 sets of keys.\n3. Law. Hong Kong law applies here."

    def marks(*scan):
        return [c["scan"] for c in make_chunks("m", "d", text, scan=scan)]

    price, keys = "1. Price. The price is HK$5,000,000 in cash.", "2. Keys. There are 14 sets of keys."
    assert marks() == [None] * 3 and marks((price, 0.97), (keys, 0.84)) == ["read from a scan", "read from a scan, UNCERTAIN", None]
    assert marks((price, 0.85)) == ["read from a scan", None, None]
    assert (
        marks((price, 0.97), ("a line that was too weak to use", 0.3)) == ["read from a scan, UNCERTAIN"] * 3
    )  # nobody knows where it belongs
    world.add_matter("m_scan", "ma", make_chunks("m_scan", "d", text, scan=[(price, 0.97), (keys, 0.84)]))
    world.gate.grant("alice", "m_scan")
    world.generate = quote_only
    d = demo.Demo(world)
    d.do("/as alice m_scan")
    d.do("How many sets of keys are there?")
    d.do("/papers")
    said = capsys.readouterr().out
    assert said.count("read from a scan, UNCERTAIN") == 3  # at the sources, at the answer and in the list


# ---- links between clauses (R4) --------------------------------------------------------------------------------------
def test_every_paper_has_a_version_a_date_an_author_and_a_status():
    assert len(MANIFEST) == 44 and all(int(r["version"]) > 0 for r in MANIFEST)

    def count(key):
        return Counter(r[key] for r in MANIFEST)

    assert count("author") == {"ours": 15, "other side": 12, "neither": 17}
    assert count("status") == {"signed": 1, "current draft": 3, "old draft": 4, "not known": 36} and count("confirmed") == {
        "true": 8,
        "false": 36,
    }
    assert all((r["status"] == "old draft") == (r["superseded"] == "true") for r in MANIFEST)


def test_list_of_papers_needs_access(world):
    assert {p["doc"] for p in world.papers("alice", "m_acme")} == {"spa", "spa_zh", "disc", "draft"}
    with pytest.raises(PermissionError):
        world.papers("alice", "m_beta")
    assert [r["outcome"] for r in world.audit.records()] == ["listed", "denied"]
