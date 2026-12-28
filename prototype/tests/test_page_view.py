"""Tests for legal_ai/page_view.py: the page beside a quote."""

import io
import json
import os
import re
import sys
import urllib.error
import urllib.request

import pytest
from helpers import MEMO, REPO, find_hit, line, scan_page, told

import demo
from legal_ai import events, page_view, seed
from legal_ai.ingest import make_chunks
from legal_ai.seed import read_doc

SPA = next((REPO / "dataset/synthetic").rglob("SPA_Executed_Final_v3.pdf"))


def yellow(png, box=None):
    """How many points of the picture are marked."""
    from PIL import Image

    picture = Image.open(io.BytesIO(png)).convert("RGB")
    return sum(n for n, c in (picture.crop(box) if box else picture).getcolors(1 << 24) if c == (255, 226, 77))


def test_the_quote_is_marked_on_the_right_page_of_the_pdf():
    import pdfplumber

    with pdfplumber.open(SPA) as pdf:
        page = next(p for p in pdf.pages if "HK$35,000,000" in p.extract_text())
        word = next(w for w in page.extract_words() if "35,000,000" in w["text"])
        pages = len(pdf.pages)
    seen = page_view.picture(SPA.read_bytes(), ".pdf", "HK$35,000,000", "HK$35,000,000")
    assert (seen.page, seen.pages) == (page.page_number, pages) and seen.png.startswith(b"\x89PNG")
    scale = page_view.RESOLUTION / 72
    there = yellow(seen.png, tuple(int(v * scale) for v in (word["x0"] - 3, word["top"] - 3, word["x1"] + 3, word["bottom"] + 3)))
    assert there and there == yellow(seen.png)  # this place, and no other
    assert page_view.picture(SPA.read_bytes(), ".pdf", "HK$99,000,000", "HK$99,000,000") is None


def test_nearly_every_sentence_of_the_core_papers_is_found_on_its_page(whole):
    looked, missed = set(), set()
    for paper_ in (SPA, SPA.with_name("SPA_Draft_v1_SUPERSEDED.pdf")):
        chunks = [c for c in whole.store.load("M-2025-022")["chunks"] if c["doc"] == paper_.name.replace(".", "_")]
        import pdfplumber

        with pdfplumber.open(paper_) as pdf:
            letters = [
                (x, 0, 0) for p in pdf.pages for text, c in p.filter(seed.visible).get_textmap().tuples if c for x in page_view.tight(text)
            ]
        for c in chunks:
            for s in events.sentences(c["parent"][len(c["label"]) :]):
                looked.add((paper_, s))  # passages overlap, and a sentence counts once
                if not page_view._places(letters, s, c["parent"][len(c["label"]) :]):
                    missed.add((paper_, s))
    assert len(looked) > 100 and len(missed) <= 4  # these run over the header of a page


def test_the_place_with_the_same_text_in_front_counts():
    letters = [(x, 1, i) for i, x in enumerate(page_view.tight("Clause 1. The buyer pays. Clause 2. The buyer pays."))]
    first = page_view._places(letters, "The buyer pays.", "Clause 1. The buyer pays.")
    second = page_view._places(letters, "The buyer  pays.", "Clause 2. The buyer\npays.")
    assert first[0] < second[0] and page_view._places(letters, "The seller pays.", "x") is None


def test_the_line_of_a_scan_is_marked_and_the_ocr_does_not_run_again(monkeypatch):
    out = io.BytesIO()
    scan_page("The first line", "The retention sum is HK$6,750,000.").save(out, "PNG")
    found = [("The first line", 0.99, (60, 60, 400, 100)), ("The retention sum is HK$6,750,000.", 0.99, (60, 140, 700, 180))]
    monkeypatch.setattr(seed, "_lines", lambda image: found)
    boxes = seed.read_bytes(out.getvalue(), ".png").boxes
    monkeypatch.setattr(seed, "_lines", lambda image: pytest.fail("the lines are known"))
    seen = page_view.picture(
        out.getvalue(), ".png", "retention sum is HK$6,750,000", "The retention sum is HK$6,750,000.", json.loads(json.dumps(boxes))
    )
    assert (seen.page, seen.pages) == (1, 1) and yellow(seen.png, (0, 130, 1000, 190)) and not yellow(seen.png, (0, 0, 1000, 130))


def test_a_real_scan_shows_its_quote():
    pytest.importorskip("rapidocr")
    read, data = read_doc(MEMO), MEMO.read_bytes()
    quote = max((t for t, s in read.scan if s > 0.9), key=len)
    seen = page_view.picture(data, MEMO.suffix.lower(), quote, read.text, read.boxes)
    assert seen and yellow(seen.png)


def test_a_text_file_and_the_law_show_the_text_around_the_quote(tmp_path):
    text = "Before it. " * 200 + "The price is HK$5." + " After it." * 200
    (tmp_path / "a.txt").write_text(text, encoding="utf-8")
    chunks = make_chunks("m", "a_txt", text)
    passage_ = next(c for c in chunks if "HK$5" in c["parent"])
    known = {"hash": page_view.hashlib.sha256((tmp_path / "a.txt").read_bytes()).hexdigest()}
    for p, path in ((passage_, tmp_path / "a.txt"), ({**passage_, "kind": "authority"}, None)):
        seen = page_view.beside({"quote": "The price is HK$5."}, p, path, known, chunks)
        assert (
            not seen.png
            and not seen.note
            and seen.quote == "The price is HK$5."
            and seen.before.endswith("Before it. ")
            and seen.after.startswith(" After it.")
        )
        assert len(seen.before) <= page_view.AROUND + 4


@pytest.mark.parametrize("suffix", [".txt", ".pdf"])
def test_a_changed_file_shows_no_picture_and_says_so(tmp_path, suffix):
    chunks = make_chunks("m", "a", "The price is HK$5.")
    path = tmp_path / f"a{suffix}"
    path.write_bytes(b"The price is HK$6." if suffix == ".txt" else SPA.read_bytes())
    seen = page_view.beside({"quote": "The price is HK$5."}, chunks[0], path, {"hash": "0" * 64}, chunks)
    assert "THE FILE HAS CHANGED" in seen.note and not seen.png and seen.quote == "The price is HK$5." and "HK$6" not in str(seen)
    path.write_bytes(b"%PDF broken" if suffix == ".pdf" else b"\xff\xfe\xfa")
    assert "THE FILE HAS CHANGED" in page_view.beside({"quote": "The price"}, chunks[0], path, {}, chunks).note
    path.unlink()
    assert "cannot be opened" in page_view.beside({"quote": "The price"}, chunks[0], path, {}, chunks).note
    if suffix == ".txt":
        path.write_bytes(b"The  price is\r\nHK$5.")  # another file, but the same words
        text = tmp_path / "same.txt"
        text.write_bytes(b"The price is HK$5.")
        assert not page_view.beside({"quote": "The price"}, chunks[0], text, {"hash": "0" * 64}, chunks).note


def fetch(address, what="", **headers):
    """(status, headers, bytes)"""
    try:
        with urllib.request.urlopen(urllib.request.Request(address + what, headers=headers), timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def alive(address):
    return json.loads(fetch(address, "alive")[2])["open"]


def test_show_opens_the_claims_and_the_text_beside_them(pages):
    assert "only on this computer" in pages.out("/show")
    address = pages.opened[0]
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/[\w-]{32}/", address) and pages.d.server.http.server_address[0] == "127.0.0.1"
    code, headers, page = fetch(address)
    data = json.loads(re.search(r'id="data"[^>]*>(.*?)</script>', page.decode(), re.S)[1])
    assert code == 200 and headers["Cache-Control"] == "no-store" and data["title"] == "m_acme" and data["start"] == 0
    claim_ = pages.d.last[2]["answer"][0]
    assert {"text", "quote", "source", "status"} <= set(data["claims"][0]) and data["claims"][0]["quote"] == claim_["quote"]
    seen = json.loads(fetch(address, "beside/0")[2])
    assert page_view.tight(seen["quote"]) == page_view.tight(claim_["quote"])
    assert fetch(address, "beside/0")[1]["Cache-Control"] == fetch(address, "nothing")[1]["Cache-Control"] == "no-store"
    assert [fetch(address, w)[0] for w in ("beside/99", "beside/x", "beside", "nothing")] == [404] * 4 or fetch(address, "beside")[0] == 404
    record = pages.audit.records()[-1]
    assert record["outcome"] == "page_shown" and record["of"] == pages.d.last[2]["audit_hash"][:24] and pages.audit.verify()
    assert claim_["quote"] not in json.dumps(record)
    pages.out("/show")
    assert (
        len(set(pages.opened)) == 2 and [r["outcome"] for r in pages.audit.records()[-2:]] == ["page_shown"] * 2
    )  # a new address, and each is kept


def test_nothing_on_the_page_comes_from_another_computer(pages):
    pages.out("/show")
    _, headers, page = fetch(pages.opened[0])
    assert not re.search(rb"https?://|src=|<link|@import", page) and "default-src 'none'" in headers["Content-Security-Policy"]
    address, port = pages.opened[0], pages.d.server.http.server_port
    assert fetch(address, Host=f"evil.example:{port}")[0] == 410 and fetch(address, "beside/0", Host="localhost")[0] == 410
    assert fetch(f"http://127.0.0.1:{port}/")[0] == fetch(f"http://127.0.0.1:{port}/{'x' * 32}/")[0] == 410


def test_words_of_a_paper_cannot_become_part_of_the_page(pages):
    user, matter, r = pages.d.last
    r = {**r, "answer": [{**r["answer"][0], "text": "</script><img src=x onerror=alert(1)>DATA NONCE"}]}
    pages.d.last = user, matter, r
    pages.out("/show")
    page = fetch(pages.opened[0])[2].decode()
    assert "<img" not in page and page.count("</script>") == 2 and "DATA NONCE" in page


@pytest.mark.parametrize(
    "command", ["/as alice m_acme", "/move alice dr", "/leave alice", "/conflict m_acme m_rival", "/revoke m_acme", "/quit"]
)
def test_the_page_goes_blank_when_the_access_ends(pages, command):
    pages.gate.add_matter("m_rival", "ma")
    pages.gate.grant("alice", "m_rival") if "conflict" in command else None
    pages.out("/show")
    address = pages.opened[0]
    assert alive(address) and fetch(address, "beside/0")[0] == 200
    pages.out(command)
    if command == "/quit":
        with pytest.raises(OSError):
            alive(address)
    else:
        assert not alive(address) and fetch(address)[0] == fetch(address, "beside/0")[0] == fetch(address, "picture/0")[0] == 410
        assert "Live demo" not in pages.out("/show") and len(pages.opened) == 1


def test_whoever_comes_back_needs_a_new_page(pages):
    pages.out("/show")
    address = pages.opened[0]
    pages.move_team("alice", "dr")
    pages.move_team("alice", "ma")  # no look at the page in between
    pages.gate.grant("alice", "m_acme")
    assert not alive(address) and not alive(address)


def test_the_access_ends_while_the_picture_is_made(pages, monkeypatch):
    pages.out("/show")
    real = page_view.beside
    monkeypatch.setattr(page_view, "beside", lambda *a: (real(*a), pages.offboard("alice"))[0])
    code, _, out = fetch(pages.opened[0], "beside/0")
    assert code == 410 and out == b"{}"


def test_show_starts_at_the_claim_that_is_named(pages, capsys):
    user, matter, r = pages.d.last
    pages.d.last = user, matter, {**r, "answer": [r["answer"][0]] * 3}
    pages.out("/show 2")
    assert b'"start": 1' in fetch(pages.opened[0])[2]
    for wrong in ("/show 4", "/show 0", "/show two"):
        assert "1 to 3" in pages.out(wrong)
    pages.d.last = None
    assert "no answer to show" in pages.out("/show") and len(pages.opened) == 1


def test_an_answer_of_a_withdrawn_matter_cannot_be_shown(pages):
    pages.grant("alice", "m_acme")
    pages.d.last, last = None, pages.d.last
    pages.revoke("m_acme")
    with pytest.raises(Exception, match="may not open|withdrawn"):
        pages.open_view(*last, [])
    assert pages.audit.records()[-1]["outcome"] == "denied"


def test_a_page_and_its_picture_are_never_written_to_the_disk(whole, monkeypatch, tmp_path):
    asked = told(whole, monkeypatch, lambda request: {"clause": [line("The cap is HK$35,000,000.", *find_hit(request, "HK$35,000,000"))]})
    r = whole.ask("cheryl.fong", "M-2025-022", "clause 9.1", job="risk")
    assert asked and r["answer"]
    page_view.picture(SPA.read_bytes(), ".pdf", "HK$35,000,000", "x")  # the first import may write its own program files
    token = whole.open_view("cheryl.fong", "M-2025-022", r, demo.cards(r))
    made, watch = [], [True]

    def hook(event, args):
        if watch[0] and (
            event in ("tempfile.mkstemp", "tempfile.mkdtemp", "subprocess.Popen", "os.mkdir")
            or event == "open"
            and (isinstance(args[1], str) and set(args[1]) & set("wax+") or args[2] and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        ):
            made.append((event, str(args[0])))

    sys.addaudithook(hook)
    try:
        server_ = page_view.PageServer(whole)
        address = server_.address(token)
        seen = json.loads(fetch(address, "beside/0")[2])
        code, headers, png = fetch(address, "picture/0")
    finally:
        watch[0] = False
    server_.close()
    whole.close_views()
    assert (
        seen["page"] and code == 200 and headers["Content-Type"] == "image/png" and headers["Cache-Control"] == "no-store" and yellow(png)
    )
    assert made == []
    assert demo.cards(r)[0]["part"] and "BINDING" in demo.cards(r)[0]["status"]
