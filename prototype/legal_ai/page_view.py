"""The page beside each quote (F24). The picture is made in memory from the file of the firm, after the gate check, and only if the
file still gives the text that was read at intake. A small server on this computer sends it to the browser. Nothing is written to the disk."""

import hashlib
import io
import json
import re
import secrets
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple

from . import seed
from .ingest import ZERO_WIDTH_RE, make_chunks
from .verify import body

AROUND = 900  # characters of the text before and after a quote
RESOLUTION = 150  # of the picture of a PDF page


def tight(s):
    """Without spaces and in one form, so that a line break of the page does not matter."""
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", ZERO_WIDTH_RE.sub("", s))).lower()


class Seen(NamedTuple):
    """What the lawyer sees beside a claim: a picture (PNG) of one page, or the text around the quote."""

    png: bytes = b""
    page: int = 0
    pages: int = 0
    before: str = ""
    quote: str = ""
    after: str = ""
    note: str = ""
    top: float = 0  # where the mark begins on the picture: 0 is the top of it, 1 the end


def _places(letters, quote, passage):
    """Where the quote is in the letters of a paper, as (start, end), or None. If it stands there more than once, the place counts
    that has the same text in front of it as the passage."""
    text, want, around = "".join(x for x, *_ in letters), tight(quote), tight(passage)
    before, best = around[: max(around.find(want), 0)][-200:], None
    at = text.find(want) if want else -1
    while at >= 0:
        same = 0
        while same < min(len(before), at) and before[-1 - same] == text[at - 1 - same]:
            same += 1
        if best is None or same > best[0]:
            best = same, at
        at = text.find(want, at + 1)
    return best and (best[1], best[1] + len(want))


def _mark(image, boxes):
    """Yellow over the words, which stay readable."""
    from PIL import Image, ImageChops, ImageDraw

    layer = Image.new("RGB", image.size, "white")
    draw = ImageDraw.Draw(layer)
    for x0, top, x1, bottom in boxes:
        draw.rectangle((x0 - 2, top - 2, x1 + 2, bottom + 2), fill=(255, 226, 77))
    out = io.BytesIO()
    ImageChops.multiply(image.convert("RGB"), layer).save(out, "PNG")
    return out.getvalue()


def _top(image, boxes):
    return round(max(min(b[1] for b in boxes), 0) / image.height, 4)


def picture(data, suffix, quote, passage, boxes=()):
    """The page with the quote marked, or None if the quote cannot be found on a page. `boxes` are the lines of the scanned pages, as
    intake kept them: with them the OCR does not run again."""
    letters, scans = [], {}
    kept = {page: (straight, lines) for page, straight, lines in boxes}

    def scan(image, n):
        """The letters of a scanned page, each with the box of its line. The picture is the one that was read."""
        if n not in kept:
            kept.update((n, (straight, lines)) for _, straight, lines in seed._ocr(image).boxes)
        straight, lines = kept.get(n, (False, []))
        scans[n] = seed._straighten(image) if straight else image
        return [(x, n, tuple(box)) for text, score, box in lines if score >= seed.WEAK for x in tight(text)]

    if suffix != ".pdf":
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            letters = scan(image.convert("RGB"), 1)
        found = _places(letters, quote, passage)
        hit = found and {b for _, _, b in letters[found[0] : found[1]]}
        return hit and Seen(_mark(scans[1], hit), 1, 1, top=_top(scans[1], hit))
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for n, page in enumerate(pdf.pages, 1):
            seen = page.filter(seed.visible)
            if seen.extract_text().strip():  # the same order of the letters as in the text that was read
                letters += [
                    (x, n, (c["x0"], c["top"], c["x1"], c["bottom"])) for text, c in seen.get_textmap().tuples if c for x in tight(text)
                ]
            else:
                letters += scan(page.to_image(resolution=seed.SCAN).original, n)
        found, pages = _places(letters, quote, passage), len(pdf.pages)
        if not found:
            return None
        hit = letters[found[0] : found[1]]
        n, last = hit[0][1], hit[-1][1]
        boxes = {b for _, p, b in hit if p == n}
        if n in scans:
            image = scans[n]
        else:
            image, scale = pdf.pages[n - 1].to_image(resolution=RESOLUTION).original, RESOLUTION / 72
            boxes = {tuple(v * scale for v in b) for b in boxes}
        return Seen(_mark(image, boxes), n, pages, note=f"The quote goes on on page {last}." if last != n else "", top=_top(image, boxes))


def around(passage, quote, note=""):
    """The text around the quote. Capital letters do not count."""
    text = body(passage)
    at = max(text.lower().find(quote.lower()), 0)
    end = at + len(quote)
    start, stop = max(0, at - AROUND), min(len(text), end + AROUND)
    return Seen(
        before=("... " if start else "") + text[start:at],
        quote=text[at:end],
        after=text[end:stop] + (" ..." if stop < len(text) else ""),
        note=note,
    )


def unchanged(data, suffix, known, passages):
    """True if the file is the one that was read, or if another file gives the same text."""
    if hashlib.sha256(data).hexdigest() == known:
        return True
    try:
        text = seed.read_bytes(data, suffix).text
    except Exception:  # a broken PDF can raise anything
        return False
    return {body(c) for c in make_chunks("compare", "file", text)} == {body(c) for c in passages}


def beside(claim, passage, path, known, passages):
    """What stands beside one claim. `path` is the file of the firm, `known` what intake kept about it, `passages` all of the same paper."""
    if passage["kind"] == "authority":
        return around(passage, claim["quote"])
    try:
        data = path.read_bytes() if path else None
    except OSError:
        data = None
    if data is None:
        return around(passage, claim["quote"], "The file of the firm cannot be opened now. This is the text that was read at intake.")
    if not unchanged(data, path.suffix.lower(), known.get("hash"), passages):
        return around(
            passage,
            claim["quote"],
            "THE FILE HAS CHANGED since it was read, so there is no picture. This is the text that was read at intake.",
        )
    if path.suffix.lower() == ".txt":
        return around(passage, claim["quote"])
    return picture(
        data,
        path.suffix.lower(),
        claim["quote"],
        body(passage),
        known.get("boxes", ()) if hashlib.sha256(data).hexdigest() == known.get("hash") else (),
    ) or around(
        passage, claim["quote"], "The quote runs over a page header, so no place on the page can be marked. This is the text that was read."
    )


# ---- the server -----------------------------------------------------------------------------------------------------------
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Sources</title><meta name="viewport" content="width=device-width">
<style nonce="NONCE">
:root { --ink: #1d2733; --soft: #5b6875; --line: #d5dbe1; --mark: #ffe24d; --on: #eef4fb; --edge: #2b6cb0 }
* { box-sizing: border-box } body { margin: 0; font: 15px/1.5 "Segoe UI", "Microsoft JhengHei", sans-serif; color: var(--ink); background: #f6f7f9 }
header { padding: 10px 20px; border-bottom: 1px solid var(--line); background: #fff } header b { margin-right: 12px } header span { color: var(--soft) }
main { display: grid; grid-template-columns: minmax(300px, 2fr) 3fr; height: calc(100vh - 46px) }
#claims { overflow: auto; border-right: 1px solid var(--line); background: #fff }
#claims button { display: block; width: 100%; text-align: left; font: inherit; color: inherit; background: none; border: 0; border-left: 4px solid transparent; border-bottom: 1px solid var(--line); padding: 14px 18px; cursor: pointer }
#claims button:hover { background: #f8fafc } #claims button:focus-visible { outline: 2px solid var(--edge); outline-offset: -2px }
#claims button[aria-current=true] { background: var(--on); border-left-color: var(--edge) }
.part { font-weight: 600; color: var(--edge); font-size: 13px } .small { color: var(--soft); font-size: 13px } .quote { margin: 6px 0; padding-left: 10px; border-left: 2px solid var(--line) }
#page { overflow: auto; padding: 18px 24px } #page img { max-width: 100%; border: 1px solid var(--line); background: #fff } #page p { max-width: 46em; white-space: pre-wrap }
mark { background: var(--mark); color: inherit } .note { font-weight: 600 } #ended { padding: 20vh 24px; text-align: center; font-size: 18px }
@media (max-width: 800px) { main { grid-template-columns: 1fr; height: auto } #claims { border-right: 0 } }
</style></head><body><header><b id="who"></b><span id="when"></span></header><main><div id="claims"></div><div id="page" aria-live="polite"></div></main>
<script type="application/json" id="data" nonce="NONCE">DATA</script>
<script nonce="NONCE">
const data = JSON.parse(document.getElementById("data").textContent), base = location.pathname, page = document.getElementById("page"), list = document.getElementById("claims");
let ended = false, now = 0;
const make = (tag, text, name) => { const e = document.createElement(tag); e.textContent = text; if (name) e.className = name; return e; };
function end() { if (ended) return; ended = true; const e = make("div", "The access has ended. This page shows nothing any more.", ""); e.id = "ended"; document.title = "Access ended"; document.body.replaceChildren(e); }
async function ask(what) { const r = await fetch(base + what, { cache: "no-store" }); if (!r.ok) throw 0; return r.json(); }
async function check() { if (ended) return; try { if (!(await ask("alive")).open) end(); } catch { end(); } }
async function open(n) {
  now = n; [...list.children].forEach((b, i) => b.setAttribute("aria-current", i === n)); list.children[n].scrollIntoView({ block: "nearest" });
  page.replaceChildren(make("p", "Opening the page ...", "small"));
  let s; try { s = await ask("beside/" + n); } catch { await check(); if (!ended && now === n) page.replaceChildren(make("p", "This page cannot be shown.", "note")); return; }
  if (ended || now !== n) return;
  const out = [make("p", data.claims[n].source + (s.page ? ", page " + s.page + " of " + s.pages : ""), "small")];
  if (s.note) out.push(make("p", s.note, "note"));
  if (s.page) { const i = new Image(); i.alt = "Page " + s.page + " with the quote marked"; i.src = base + "picture/" + n; out.push(i); }
  else { const p = document.createElement("p"); p.append(s.before, make("mark", s.quote), s.after); out.push(p); }
  page.replaceChildren(...out); const m = page.querySelector("mark"); if (m) m.scrollIntoView({ block: "center" });
}
document.getElementById("who").textContent = data.title; document.getElementById("when").textContent = data.who;
data.claims.forEach((c, n) => { const b = make("button", "", ""); b.append(make("div", (n + 1) + (c.part ? ". " + c.part : "."), "part"), make("div", c.text), make("div", "\\u201c" + c.quote + "\\u201d", "quote"), make("div", c.source, "small"), make("div", c.status, "small")); b.onclick = () => open(n); list.append(b); });
open(data.start); setInterval(check, 2000); document.addEventListener("visibilitychange", check); window.addEventListener("pageshow", e => { if (e.persisted) end(); });
</script></body></html>"""


class PageServer:
    """Sends the pages of /show, on 127.0.0.1 only. Every request goes through `app.viewed`, which checks the access again."""

    def __init__(self, app):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server.answer(self)

            def log_message(self, *a):  # the address of a page is a secret
                pass

        self.app, self.http = app, ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.host = f"127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def address(self, token):
        return f"http://{self.host}/{token}/"

    def close(self):
        self.http.shutdown()
        self.http.server_close()

    def answer(self, request):
        _, token, what, *more = [*request.path.split("/"), "", ""]
        nonce, code, kind, out = secrets.token_urlsafe(12), 200, "application/json", b'{"open": false}'
        view = self.app.viewed(token) if request.headers.get("Host") == self.host else None  # another name for this computer is refused
        try:
            if not view:
                code = 200 if what == "alive" else 410
            elif what == "alive":
                out = b'{"open": true}'
            elif what == "":
                data = json.dumps(
                    {"title": view.title, "who": view.who, "claims": view.cards, "start": view.start}, ensure_ascii=False
                ).replace("<", "\\u003c")
                kind, out = "text/html; charset=utf-8", PAGE.replace("NONCE", nonce).replace("DATA", data, 1).encode()
            elif what in ("beside", "picture") and more[0].isdigit() and int(more[0]) < len(view.claims):
                seen = view.beside(int(more[0]))
                if what == "picture":
                    kind, out = "image/png", seen.png
                else:
                    out = json.dumps({k: v for k, v in seen._asdict().items() if k != "png"}, ensure_ascii=False).encode()
                if not self.app.viewed(token):  # it took a moment, and the access may have ended
                    code, kind, out = 410, "application/json", b"{}"
            else:
                code, out = 404, b"{}"
        except Exception:  # the message could hold text of a paper
            code, kind, out = 500, "application/json", b"{}"
        try:
            request.send_response(code)
            for name, value in (
                ("Content-Type", kind),
                ("Content-Length", str(len(out))),
                ("Cache-Control", "no-store"),
                ("Referrer-Policy", "no-referrer"),
                ("X-Content-Type-Options", "nosniff"),
                (
                    "Content-Security-Policy",
                    f"default-src 'none'; img-src 'self'; connect-src 'self'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                ),
            ):
                request.send_header(name, value)
            request.end_headers()
            request.wfile.write(out)
        except OSError:  # the browser was closed
            pass


class View:
    """One /show: the claims, and what stands beside each. It lives in memory and goes when the access ends."""

    def __init__(self, app, user, matter, session, claims, cards, start):
        self.app, self.user, self.matter, self.session, self.claims, self.cards, self.start = (
            app,
            user,
            matter,
            session,
            claims,
            cards,
            start,
        )
        self.title, self.who = matter, f"{user}, {time.strftime('%Y-%m-%d %H:%M')}"
        self._seen, self._lock = {}, threading.Lock()

    def beside(self, n):
        with self._lock:  # the page and its picture are asked for one after the other
            if n not in self._seen:
                self._seen[n] = beside(self.claims[n], *self.app.paper_of(self, self.claims[n]))
            return self._seen[n]
