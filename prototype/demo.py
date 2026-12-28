"""Live demo. Runs offline once the models are on the machine.

  python3 demo.py                                   # real models
  python3 demo.py --embedder hash --llm none        # no models: quotes only
  python3 demo.py --web                             # the same in the browser. The commands below work beside it
  python3 demo.py --overnight                       # shortens the long sentences in the tables of events, then ends
  Add --fresh to start again from zero. It deletes the three folders of the demo in your home folder.

Then type a question, or a command:
  /as amy.wong M-2025-014     work as this lawyer on this matter
  /as partner.ma              a partner needs no matter: partner.ma, partner.dr, partner.emp, partner.ip or risk.partner
  /risk <clause or topic>     a risk note, such as /risk clause 9.2. The four jobs have fixed parts, in the form of the team if it has one
  /advice <question>          an advice note: here the law gets the most room
  /issues                     the issues between the two sides. In Chinese: /issues 中文
  /chronology                 every sentence with a full date in the current papers. It needs no model. In Chinese: /chronology 中文
  /show   /show 2             opens the last answer or note in the browser: each quote, and beside it the page of the paper with the quote marked
  /old <question>             the same, with superseded drafts included and marked
  /during <command> | <question>    asks the question and runs the command while the answer is being written
  /papers                     the papers of this matter: version, date, author and status
  /check <claim> | <quote>    put a claim through the citation check: kept, or the reason why it is removed
  /move edward.tam dr         a lawyer changes team
  /grant edward.tam M-2025-022   open a matter to a lawyer (refused across a conflict)
  /leave edward.tam           a lawyer leaves the firm
  /conflict M-2025-014 M-2025-033   a conflict found later: closes both to every lawyer who had opened both
  /decide amy.wong M-2025-014       risk.partner gives one of them back. Only after /as risk.partner
  /revoke M-2025-014          the client withdraws the matter: shows the deletion certificate
  /note C-2021-008 <text>     a partner adds a style note to a closed matter of the team. A note with a fact of the client is refused
  /pack   /pack approve       the practice pack of the team, for its partner: each item, and how many closed matters show it
  /backup <new folder>        copy the run folder, without the keys. Start with --run-dir <folder> to use it
  /audit <first characters>   reconstruct an earlier request. Only for risk.partner and the partner of that team
  /compare <code> <file>      is the firm's own copy of a paper the text that was read then?
  /who   /log                 the lawyers and the log: risk.partner sees all, a partner the own team, a lawyer only the own lines
  /help   /quit               Ctrl+C stops an answer, not the demo
"""

import argparse
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import webbrowser
from concurrent.futures import Future
from http.client import HTTPException
from pathlib import Path

from legal_ai import events, jobs
from legal_ai.app import TEAM_STYLES, App, Stopped, clause_name
from legal_ai.crypto_store import FolderInUse, KeyFolder, OldBackup, UnfinishedElsewhere, UnsafeFolder, safe_folders
from legal_ai.gate import PARTNERS, RISK_PARTNER
from legal_ai.llm import (
    HOST,
    MODEL,
    TooLittleMemory,
    forget,
    load,
    ollama_generate,
    ollama_job,
    ollama_repair,
    ollama_shorten,
    own_computer,
)
from legal_ai.page_view import PageServer
from legal_ai.practice_pack import NoteRefused
from legal_ai.retrieve import BGEEmbedder, CrossEncoderReranker, HashEmbedder, tok
from legal_ai.seed import DiskCache, load_core, read_doc

STOP = set(
    tok("what which who whom when where how is are was were the a an of in on to for and or under does do did can has have it this that")
)


WAIT = 3  # seconds that the stand-in needs for an answer in /during, so that there is something to interrupt
MEANWHILE = (
    "/move",
    "/leave",
    "/grant",
    "/conflict",
    "/decide",
    "/revoke",
    "/backup",
    "/papers",
    "/check",
    "/who",
    "/log",
    "/audit",
    "/compare",
)


def quote_only(question, hits, style=""):
    """Stand-in when no LLM is running: quotes the clause or the sentence that covers most of the question, or nothing."""
    time.sleep(quote_only.wait)
    want, best = {t for t in tok(question) if t not in STOP}, (0.45, None)
    for i, h in enumerate(hits, 1):
        text, start = h["parent"][len(h["label"]) :], 0
        for m in re.finditer("$" if h.get("clause") and len(text) < 800 and not h["flagged"] else r"[.;](?=\s+[A-Z(\d])|[。；]|$", text):
            if m.end() - start < 40 and m.end() < len(text):
                continue  # a clause heading stays with the sentence after it
            s, start = text[start : m.end()].strip(), m.end()
            cover = len(want & set(tok(f"clause {h['clause']} {s}" if h.get("clause") else s))) / max(len(want), 1) - len(s) / 20000
            if len(s) > 24 and cover > best[0]:
                best = (cover, {"text": s, "source": f"S{i}", "quote": s})
    return {"claims": [best[1]] if best[1] else []}


def quote_only_job(request, reply=None, failed=()):
    """The stand-in for the jobs: it fills only the parts that have a rule for their quote, with a sentence of a source. No advice of its own."""
    time.sleep(quote_only.wait)
    note = {}
    for key in request.keys:
        rule = jobs.PARTS[key].rule
        if rule in ("any", "lawyer"):
            continue
        for i, h in enumerate(request.hits, 1):
            said = [s for s in events.sentences(h["parent"][len(h["label"]) :]) if len(s) > 24 and jobs.fits_rule(rule, h, s)]
            if said and not h["flagged"] and jobs.fits_rule(rule, h):
                quote = max(
                    reversed(said), key=lambda s: len(set(tok(s)) & set(tok(request.topic)))
                )  # the last one, if none has a word of the request
                note[key] = [{"text": quote, "source": f"S{i}", "quote": quote}]
                break
    return {"rows": [note]} if request.form.job == "issues" else note


def start_again(a):
    """--fresh: deletes the demo's own three folders and nothing else. The keys go first: without them the rest cannot be opened."""
    own = {what: Path.home() / name for what, name in FOLDERS.items()}
    if any(Path(getattr(a, what)).expanduser().resolve() != folder.resolve() for what, folder in own.items()):
        sys.exit(
            f"REFUSED: --fresh deletes only {', '.join(FOLDERS.values())} in {Path.home()}. Leave the other folder options out, or delete that folder yourself"
        )
    try:
        if own["key_dir"].exists():
            KeyFolder(own["key_dir"]).close()  # is another demo still using them?
        for folder in own.values():
            if folder.exists():
                shutil.rmtree(folder)
    except (FolderInUse, OSError) as e:
        sys.exit(
            f"REFUSED: {e if isinstance(e, FolderInUse) else 'could not delete everything (' + type(e).__name__ + '). Close other programs and use --fresh again'}"
        )


quote_only.wait = 0
DATASET = Path(__file__).resolve().parent.parent / "dataset"
NO_MODELS = "python demo.py --embedder hash --llm none"


def embedder(name):
    """The real one. If something is missing, the program ends and says what, without a traceback."""
    try:
        return BGEEmbedder(name)
    except ImportError:
        why = "The package sentence-transformers is not installed, or it cannot be loaded. Get it with: pip install sentence-transformers"
    except OSError:  # the message of the hub is long and talks about a network that we never use
        why = f"The embedding model {name} is not on this computer. README.md in this folder shows how to get it"
    sys.exit(f"{why}\nWithout any model, the demo runs with: {NO_MODELS}")


def how_read(paper):
    """One line of the start, for a scan and for a paper with invisible text or a part that could not be read."""
    how = {"rapidocr": "read with OCR", "pdf text, rapidocr": "read as text and with OCR"}.get(paper["read_with"], "read as text")
    how = paper["read_with"] if "NOT READ" in paper["read_with"] else how
    hidden = paper["invisible_characters_set_aside"]
    return f"  {paper['file']}: {how}, {paper['characters']} characters" + (f", {hidden} invisible characters set aside" if hidden else "")


def build(a):
    try:
        safe_folders(a.run_dir, a.key_dir)  # before the models, which take a while to load
        if a.llm != "none":
            own_computer(a.host)
    except (UnsafeFolder, ValueError) as e:
        sys.exit(f"REFUSED: {e}")
    if not (Path(a.dataset) / "synthetic").is_dir():
        sys.exit(f"There is no dataset in {a.dataset}. Give its folder with --dataset")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    emb = HashEmbedder() if a.embedder == "hash" else DiskCache(embedder(a.embedder), Path(__file__).parent / "cache")  # public law only
    rer = None if a.reranker == "none" or a.embedder == "hash" else CrossEncoderReranker(a.reranker)
    gen = quote_only if a.llm == "none" else lambda q, h, s: ollama_generate(q, h, s, a.model, a.host)
    try:
        app = App(
            a.run_dir,
            a.key_dir,
            emb,
            gen,
            "quote-only" if a.llm == "none" else a.model,
            rer,
            None if a.llm == "none" else lambda: forget(a.model, a.host),
            a.backup_dir,
            None
            if a.llm == "none" or a.no_repair
            else lambda q, h, s, reply, failed: ollama_repair(q, h, s, reply, failed, a.model, a.host),
            None if a.llm == "none" else lambda sentences: ollama_shorten(sentences, a.model, a.host),
            quote_only_job
            if a.llm == "none"
            else lambda request, reply=None, failed=(): ollama_job(request, reply, failed, a.model, a.host),
        )
    except (FolderInUse, OldBackup, UnfinishedElsewhere, UnsafeFolder) as e:
        sys.exit(f"REFUSED: {e}")
    print("Loading the dataset ...")
    kept = []

    def say(s):
        if "REFUSED" in s:
            print(s)
        elif "from the run folder" in s:
            kept.append(s)

    for paper in load_core(app, a.dataset, say):
        print(how_read(paper))
    app._law_index()  # now, so that the first question does not wait for it
    if hasattr(emb, "save"):
        emb.only_law()
        emb.save()
    for note in app.audit.notes:
        print(f"Note: {note}")
    warn(app)
    if a.llm != "none":
        load_model(a.model, a.host)
    print(f"Ready: {len(app.gate.team_of)} matters ({len(kept)} of them from the run folder), {len(app.authority['chunks'])} law passages")
    return app


def load_model(model, host):
    """Before the first question. If it does not work, the demo still opens: the sources need no model."""
    print("Loading the model ...")
    try:
        print(f"{model} is loaded, after {load(model, host):.1f} s")
        return
    except TooLittleMemory as e:
        why = str(e)
    except urllib.error.HTTPError as e:
        why = (
            f"{model} is not on this computer. Get it with: ollama pull {model}"
            if e.code == 404
            else f"The model server refused to load {model} (HTTP error {e.code})"
        )
    except (OSError, HTTPException, ValueError):
        why = f"The model server at {host} does not answer. Start Ollama"
    print(f"WARNING: {why}. Until it works you see the sources, but no answers.\n  Without any model, the demo runs with: {NO_MODELS}")


def warn(app):
    if said := app.audit.warning():
        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        if color and os.name == "nt":
            os.system("")  # switches colours on in the Windows console
        print(f"{chr(27) + '[91m' if color else ''}WARNING: {said}{chr(27) + '[0m' if color else ''}")


def describe(version, author, standing, binding, scan=None):
    who = {"ours": "our side", "neither": "both sides or a third party"}.get(author, "THE OTHER SIDE")
    return f"version {version}, from {who}, {standing}: {'BINDING' if binding else 'not binding'}{', ' + scan if scan else ''}"


def cards(r):
    """What the page of /show writes about each claim."""
    names = dict(r["note"]["parts"]) if r.get("note") else {}
    return [
        {
            "part": f"{names.get(c.get('part'), '')}{' ' + c['date'] if c.get('date') else ''}".strip(),
            "text": c["text"],
            "quote": c["quote"],
            "source": c["where"] or c["doc"],
            "status": describe(c["paper_version"], c["author"], c["standing"], c["binding"], c["scan"])
            if c["standing"]
            else "public law or a case",
        }
        for c in r["answer"]
    ]


def source_of(c):
    paper = f"\n    paper:  {describe(c['paper_version'], c['author'], c['standing'], c['binding'], c['scan'])}" if c["standing"] else ""
    return f'    source: {c["where"] or c["doc"]} (dated {c["version"] or "unknown"}){paper}\n    quote:  "{c["quote"][:200]}{" [...]" if len(c["quote"]) > 200 else ""}"'


def passages(n):
    return f"{n} passage{' was' if n == 1 else 's were'} read"


def show_note(r):
    """The headings and their order come from the code, never from the model."""
    note, lines = r["note"], r["answer"] or []
    whose = (
        f"in the form of the {TEAM_STYLES[note['team']].split(':')[0]} team, approved by {note['partner']}"
        if note["team"]
        else "in the form of the firm. There is no form of the team that may be used here"
    )
    print(f"  {note['title']}, {whose}")
    if note["job"] == "chronology":
        print(
            f"  {len(lines)} events from {note['dated']} of {note['papers']} current papers"
            + (f". No full date in: {', '.join(note['undated'])}" if note["undated"] else "")
        )
        names = dict(note["parts"])
        for n, c in enumerate(lines, 1):
            marks = "".join(
                f"  [{m}]"
                for m in (c["scan"], "warning: this paper holds invisible text or an order to the AI" if c["flagged"] else None)
                if m
            )
            print(
                f"\n  {n}. {names.get('date', 'Date')}: {c['date']}\n     {names['event']}: {c['text']}\n     {names.get('paper', 'Paper')}: {c['where'].removeprefix('Document: ')}{marks}"
            )
        return
    print(f"  {passages(note['read'])}, and {note['left']} did not fit")
    for row in sorted({c["row"] for c in lines}) or [0]:
        for key, heading in note["parts"]:
            here = [c for c in lines if (c["row"], c["part"]) == (row, key)]
            number = f"{row + 1}. " if note["job"] == "issues" and key == note["parts"][0][0] else ""
            print(f"\n  {number}{heading.upper()}" + (f" ({jobs.say('decide', note['lang'])})" if key in note["decide"] else ""))
            for c in here:
                print(f"  {c['text']}\n{source_of(c)}")
            if not here:
                print(f"  {note['absent'].get(key) or jobs.say('empty', note['lang'])}")
    print()


def show(r):
    if r.get("note"):
        show_note(r)
    elif not r["answer"]:
        print("  " + r["message"])
    if near := r.get("nearby"):
        print("  Law that may fit, not used for an answer:")
        for n in near:
            print(f"    Cap. {n['cap']}, {n['section']}: {n['heading']}")
        print("  Name the section in your question, or ask with /advice.")
    for c in (r["answer"] or []) if not r.get("note") else []:
        print(f"  {c['text']}{'  [OLD DRAFT, NOT CURRENT]' if c['superseded'] else ''}\n{source_of(c)}")
    if fixed := r.get("repair"):
        print(
            f"  {fixed['removed']} claim{'' if fixed['removed'] == 1 else 's'} failed the citation check: {fixed['repaired']} corrected by the model, {fixed['lost']} left out ({fixed['seconds']:.1f} s)"
            if fixed["removed"]
            else f"  the model was asked again for the language of the question ({fixed['seconds']:.1f} s)"
        )
    for d in r["dropped"]:
        print(f"  removed by the citation check: {d['why']}")
    for w in r["warnings"]:
        print(f"  warning: {w}")
    print(f"  audit: {r['audit_hash'][:12]}")


def audit(app, user, code):
    r = app.reconstruct(code, user)
    st = r.get("state", {})
    print(f"  {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['ts']))}  {r['user']} on {r['matter']}: {r['outcome']}")
    print(
        f"  model {st.get('model')}, prompt {st.get('prompt')}, embedder {st.get('embedder')}, reranker {st.get('reranker')}, team {st.get('team')}"
    )
    print(f"  index version {str(st.get('index'))[:12]}, law version {str(st.get('law'))[:12]}, read with {st.get('reader')}")
    print(f"  log unbroken: {r['chain_valid']}, this record unchanged: {r['record_valid']}, matter erased later: {r['matter_revoked']}")
    if r.get("job"):
        print(
            f"  job: {r['job']}{', in the form of ' + st['form'] if 'form' in st else ''}{', passages that did not fit: ' + str(r['left_out']) if 'left_out' in r else ''}"
        )
    if "repairs" in r:
        c = r["claims"]
        print(
            f"  repairs: {r['repairs']}{' (' + str(r['repair_seconds']) + ' s)' if r['repairs'] else ''}, claims removed {c['removed']}, repaired {c['repaired']}, lost {c['lost']}"
        )
    print(f"  style notes used: {', '.join(r['style_notes']) or 'none'}")
    if "pack" in r:
        print(f"  practice pack: {'still the same' if r['pack'] == 'the same' else 'not the same any more'}, fingerprint {st['pack'][:12]}")
    if r.get("request"):
        seen = (
            f"sources shown at {time.strftime('%H:%M:%S', time.localtime(r['sources_seen']))}"
            if r["sources_seen"]
            else "the sources were not shown"
        )
        print(
            f"  request {r['request']}: {seen}{', and then the answer was withheld' if r['sources_seen'] and r['outcome'] == 'withheld' else ''}"
        )
    for s in r.get("sources", []):
        what = (
            s["chunk"]
            if s["kind"] == "authority"
            else f"document {s['document']}, {clause_name(s['clause'])}{' (' + s['name'] + ')' if 'name' in s else ''}"
        )
        what += f", named by {s['named_by']}" if s.get("named_by") else f", talks about {s['about']}" if s.get("about") else ""
        print(
            f"    {'cited ' if s['cited'] else 'read  '}{what}, dated {s['version'] or 'unknown'}, fingerprint {s['fp'][:12]}: {s['check']}"
        )
    if r.get("nearby"):
        print(f"  no answer. Shown as law that may fit: {'; '.join(r['nearby'])}")
    if "q" in r:
        print(f"  question: fingerprint {r['q'][:12]}")
    if r.get("sealed") and r["matter_revoked"]:
        print("  sealed question and answer: erased")
    elif r.get("sealed"):
        try:
            sealed = app.open_sealed(user, code)
            print(f"  sealed question: {sealed['question']}")
            for c in sealed["answer"]:
                print(f"  sealed answer: {c['date'] + ': ' if 'date' in c else c['part'] + ': ' if 'part' in c else ''}{c['text'][:300]}")
        except PermissionError as e:
            print(f"  sealed question and answer: {e}")


def compare(app, user, code, file):
    try:
        doc = read_doc(file.strip('"'))
        text = doc.text
    except Exception as e:  # a broken PDF can raise anything. The message could hold the file name
        print(f"  cannot read this file: {type(e).__name__}")
        return
    if doc.unread:
        print(f"  {doc.unread}")
    if not text.strip():
        return
    r = app.compare(user, code, text)
    print("  MATCH: the text that was read then is in this file" if r["match"] else "  NO MATCH")
    for d in r["documents"]:
        print(
            f"    document {d['document']}: same text in {', '.join(d['same'])}"
            + (f"; DIFFERENT TEXT in {', '.join(d['different'])}" if d["different"] else "")
        )
    if not r["match"] and not r["same_reader"]:
        print("    Another version of the text reader was used then. It can read the same file slightly differently.")


FOLDERS = {"key_dir": "legal-ai-keys", "run_dir": "legal-ai-demo", "backup_dir": "legal-ai-backup"}


def port_number(words):
    if not words.isdigit() or int(words) > 65535:
        raise argparse.ArgumentTypeError("a port is a number up to 65535")
    return int(words)


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", default=str(DATASET), help="default: %(default)s")
    p.add_argument("--embedder", default="BAAI/bge-m3")
    p.add_argument(
        "--reranker",
        default="none",
        help="such as BAAI/bge-reranker-v2-m3, for a server with a graphics card. On a processor one search then takes a minute (default: none)",
    )
    p.add_argument("--llm", choices=["ollama", "none"], default="ollama")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--host", default=HOST)
    p.add_argument("--no-repair", action="store_true", help="do not ask the model a second time when the citation check removes a claim")
    p.add_argument(
        "--run-dir", default=str(Path.home() / "legal-ai-demo"), help="encrypted matters and the audit log (default: %(default)s)"
    )
    p.add_argument("--key-dir", default=str(Path.home() / "legal-ai-keys"), help="the keys, never in the run folder (default: %(default)s)")
    p.add_argument(
        "--backup-dir", default=str(Path.home() / "legal-ai-backup"), help="gets a new backup after each withdrawal (default: %(default)s)"
    )
    p.add_argument(
        "--overnight",
        action="store_true",
        help="the model shortens the long sentences in the table of events of each open matter, one matter after the other. Then the program ends",
    )
    p.add_argument("--web", action="store_true", help="opens the page in the browser. The commands of the terminal work at the same time")
    p.add_argument(
        "--port", type=port_number, default=8000, help="of the page. If it is in use, a free one is taken (default: %(default)s)"
    )
    p.add_argument("--no-browser", action="store_true", help="only print the address of the page")
    p.add_argument("--fresh", action="store_true", help="start from zero: first deletes the three default folders above")
    return p.parse_args(argv)


class Demo:
    """One screen: who is signed in, on which matter, and what each command does."""

    def __init__(self, app):
        self.app, self.user, self.matter = app, "amy.wong", "M-2025-014"
        self.last = None  # (lawyer, matter, answer) for /show
        self.server = None  # sends the pages of /show. It starts with the first one
        self.pack_shown = None  # (partner, fingerprint) of the pack that was last on the screen

    def prompt(self):
        return f"{self.user} @ {self.matter}> " if self.matter else f"{self.user or 'signed out'}> "

    def sign_out(self, user):
        if user == self.user:
            self.end_pages()
            self.user = self.matter = None
            print(f"  {user} is signed out. Sign in with /as <lawyer> <matter>")

    def end_pages(self):
        """The open pages of /show go blank, and the last answer cannot be opened any more."""
        self.app.close_views()
        self.last = None

    def close(self):
        self.end_pages()
        if self.server:
            self.server.close()  # an open page gets no reply any more, and goes blank
            self.server = None

    def show_pages(self, what):
        if not self.last:
            raise ValueError("there is no answer to show. Ask a question first")
        user, matter, r = self.last
        if what and not (what.isdigit() and 0 < int(what) <= len(r["answer"])):
            raise ValueError(f"name a claim of this answer, 1 to {len(r['answer'])}: /show 1")
        token = self.app.open_view(user, matter, r, cards(r), int(what or 1) - 1)
        self.server = self.server or PageServer(self.app)
        address = self.server.address(token)
        print(f"  {address}\n  only on this computer, and only until the access ends")
        webbrowser.open(address)

    def do(self, line):
        """Runs one line. True means stop."""
        line = line.strip()
        cmd, _, rest = line.partition(" ")
        if cmd == "/quit":
            self.close()
            return True
        if cmd == "/during":
            self.during(rest)
        elif cmd[1:] in jobs.JOBS and cmd[0] == "/":
            self.guard(lambda: self.question(rest.strip(), job=cmd[1:]))
        elif cmd == "/old" or cmd and not cmd.startswith("/"):
            self.guard(lambda: self.question(rest if cmd == "/old" else line, old=cmd == "/old"))
        elif cmd:
            self.guard(lambda: self.wait(lambda: self.command(cmd, rest.strip())))

    @staticmethod
    def guard(run):
        """No error ends the demo. The message never holds text of a paper."""
        try:
            run()
        except PermissionError as e:
            print(f"  REFUSED: {e}")
        except (KeyError, ValueError, TypeError, IndexError) as e:
            print(f"  cannot do that: {e}")
        except Exception as e:
            print(f"  cannot do that: {type(e).__name__}")

    @staticmethod
    def wait(run, stop=None):
        """Runs it in a second thread, because Ctrl+C reaches only the first one. So it never cuts a withdrawal in half."""
        got, done = {}, threading.Event()  # not join(): before Python 3.13, Ctrl+C in it makes the thread look finished

        def work():
            try:
                got["value"] = run()
            except Exception as e:
                got["error"] = e
            finally:
                done.set()

        threading.Thread(target=work, daemon=True).start()
        while not done.is_set():
            try:
                done.wait(0.1)
            except KeyboardInterrupt:
                if stop:
                    stop.set()
                else:
                    print("  This cannot be stopped halfway. Please wait ...")
        if "error" in got:
            raise got["error"]
        return got.get("value")

    def during(self, rest):
        """/during <command> | <question>: runs the command while the answer to the question is being written."""
        command, bar, question = (x.strip() for x in rest.rpartition("|"))
        cmd, _, args = command.partition(" ")
        if not bar or not question or cmd not in MEANWHILE:
            print(f"  /during <command> | <question>. The command is one of {', '.join(MEANWHILE)}")
            return
        job, _, rest = question.partition(" ")
        job, question = (job[1:], rest.strip()) if job.startswith("/") and job[1:] in jobs.JOBS else (None, question)
        self.guard(
            lambda: self.question(
                question, job=job, meanwhile=lambda: self.guard(lambda: self.wait(lambda: self.command(cmd, args.strip())))
            )
        )

    def question(self, question, old=False, meanwhile=None, job=None):
        if not self.matter:
            print(
                f"  {self.user} opens audit records with /audit <code>. For a question, sign in with /as <lawyer> <matter>"
                if self.user
                else "  Nobody is signed in. Use /as <lawyer> <matter>"
            )
            return
        if job in ("risk", "advice") and not question:
            raise ValueError(
                "name the clause or the topic: /risk clause 9.2"
                if job == "risk"
                else "write the question: /advice Can a contract limit liability for negligence?"
            )
        user, matter, start, shown, stop = self.user, self.matter, time.perf_counter(), threading.Event(), threading.Event()

        def show_sources(lines):
            print(f"  Sources, after {time.perf_counter() - start:.1f} s:")
            for x in lines:
                what = f"document {x['document']}, {x['name']}" if x["kind"] == "matter" else x["name"]
                how = (
                    describe(x["version"], x["author"], x["standing"], x["binding"], x["scan"])
                    if x["kind"] == "matter"
                    else f"{x['standing']}: {'BINDING' if x['binding'] else 'not binding'}"
                )
                print(
                    f"    {what}: {('; ' if any('named by' in c or 'talks about' in c for c in x['clauses']) else ', ').join(x['clauses'])}. Dated {x['date'] or 'unknown'}, {how}"
                )
            print("  The answer is being written ..." if job != "chronology" else "")
            shown.set()

        def ask():
            return self.app.ask(user, matter, question, include_superseded=old, show=show_sources, stop=stop, job=job)

        quote_only.wait = WAIT if meanwhile else 0
        try:
            if meanwhile:
                asked = Future()

                def answer():
                    try:
                        asked.set_result(ask())
                    except Exception as e:
                        asked.set_exception(e)

                threading.Thread(target=answer, daemon=True).start()

                def until_shown():
                    while not (shown.wait(0.05) or asked.done()):
                        pass

                self.wait(until_shown, stop)
                if shown.is_set():  # refused at once: then there is no answer to interrupt
                    meanwhile()
                r = self.wait(asked.result, stop)
            else:
                r = self.wait(ask, stop)
        except PermissionError as e:
            print(f"  REFUSED: {e}")
            if shown.is_set():
                print("  The sources above were seen before that, and the log says so")
        except Stopped:
            print("  Stopped. The answer will not be shown. The sources above stay" if shown.is_set() else "  Stopped")
        except Exception as e:
            if not shown.is_set():
                raise
            print(f"  {e if isinstance(e, TooLittleMemory) else f'The model did not answer ({type(e).__name__})'}. The sources above stay")
        else:
            show(r)
            self.last = (user, matter, r) if r["answer"] and (user, matter) == (self.user, self.matter) else None
            print(f"  {time.perf_counter() - start:.1f} s")
        finally:
            quote_only.wait = 0

    def pack(self, what):
        app, seen = self.app, self.app.pack_seen(self.user)
        if what == "approve" and self.pack_shown == (self.user, seen):
            print(f"  approved: {app.approve_pack(self.user, seen)} items. The team uses them from the next question on")
        elif what == "approve":
            print("  The pack was not shown yet, or it has changed. Look at it first: /pack")
        elif what:
            raise ValueError("/pack shows the pack, and /pack approve approves it")
        else:
            items, titles = (
                app.pack(self.user),
                {
                    "headings": "headings of the notes, for /risk, /advice and /chronology",
                    "term": "terms",
                    "party": "words for the parties",
                    "dates": "form of a date",
                    "amounts": "form of an amount",
                },
            )
            for part, title in titles.items():
                print(f"  {title}:" + ("" if any(i["what"] == part for i in items) else " none"))
                for i in (i for i in items if i["what"] == part):
                    slot = f"{i['slot']}: " if part in ("headings", "dates", "amounts") else ""
                    print(
                        f"    {slot}{i['value']}   ({i['matters']} matters){'' if i['approved'] else '   WAITS for your approval, not used yet'}"
                    )
            print(f"  pack: fingerprint {seen[:12]}. {sum(not i['approved'] for i in items)} of {len(items)} items wait for /pack approve")
            self.pack_shown = self.user, seen

    def command(self, cmd, rest):
        app, args = self.app, rest.split()
        if cmd == "/as":
            partner = args[:1] and (args[0] in PARTNERS or args[0] == RISK_PARTNER)
            if len(args) != (1 if partner else 2):
                raise ValueError(
                    "a partner needs no matter: /as partner.ma" if partner else "name the lawyer and the matter: /as amy.wong M-2025-014"
                )
            self.end_pages()
            self.user, self.matter = (args + [None])[:2]
        elif cmd == "/move":
            app.move_team(*args, by=RISK_PARTNER)
            print(f"  {args[0]} is now in {args[1]} and keeps no access to the old team's matters")
            self.sign_out(args[0])
        elif cmd == "/grant":
            app.grant(*args, by=RISK_PARTNER)
            print(f"  {args[0]} may now open {args[1]}")
        elif cmd == "/conflict":
            both = app.add_conflict(*args, by=RISK_PARTNER)
            print(
                f"  {args[0]} and {args[1]} conflict. "
                + (f"Both are closed to {', '.join(both)} until {RISK_PARTNER} decides" if both else "No lawyer had opened both")
            )
        elif cmd == "/decide":
            closed = app.decide(self.user, *args)
            print(f"  {args[0]} gets {args[1]} back. {', '.join(closed)} stays closed to {args[0]}")
        elif cmd == "/leave":
            app.offboard(args[0], by=RISK_PARTNER)
            print(f"  {args[0]} has no access")
            self.sign_out(args[0])
        elif cmd == "/revoke":
            if app.forget_model:
                print("  The running answers finish first, then the model server empties its memory. This can take a moment ...")
            app.revoke(args[0], by=RISK_PARTNER)
            if self.last and self.last[1] in app.gate.withdrawn:
                self.last = None
            print("  " + app.certificate(args[0]).replace("\n", "\n  "))
            print(
                f"  new backup: {app.last_backup}. Older ones do not open any more"
                if app.last_backup
                else "  WARNING: no new backup was made, and older ones do not open any more. Use /backup <folder>"
            )
        elif cmd == "/backup":
            print(f"  backup made: {app.backup(rest)}" if rest else "  /backup <new folder>")
        elif cmd == "/note" and self.user:
            matter, _, text = rest.partition(" ")
            if not text.strip():
                raise ValueError("write the closed matter and the note: /note C-2021-008 <text>")
            try:
                print(f"  approved: this note now belongs to the style of the team and to {app.note(self.user, matter, text.strip())}")
            except NoteRefused as e:  # only the partner who typed the note sees these words
                print(
                    "  REFUSED: a style note may hold no fact of a client\n" + "\n".join(f"    {rule}: {words}" for rule, words in e.found)
                )
        elif cmd == "/pack" and self.user:
            self.pack(rest.strip())
        elif cmd in ("/who", "/log", "/note", "/pack") and not self.user:
            print("  Nobody is signed in. Use /as <lawyer> <matter>")
        elif cmd == "/who":
            for u, team in app.who(self.user).items():
                has, closed = app.open_to(u)
                print(f"  {u:14} {team:4} {', '.join(has) or '-'}{'   closed by a conflict: ' + ', '.join(closed) if closed else ''}")
        elif cmd == "/log":
            for r in app.log_for(self.user)[-15:]:
                by = f", recorded by {r['by']}" if r.get("by") else ""
                others = f"{' and not' if r['outcome'] == 'decided' else ' and'} {', '.join(r['others'])}" if r.get("others") else ""
                request = f"  request {r['request']}" if r.get("request") else ""
                print(f"  {r['hash'][:12]} {r['outcome']:15} {(r['user'] + ' ' + (r['matter'] or '')).strip()}{others}{by}{request}")
            print(f"  log unbroken: {app.audit.verify()}")
            warn(app)
        elif cmd.startswith("/") and cmd not in ("/audit", "/compare", "/check", "/papers", "/show"):
            print(__doc__)
        elif not self.user:
            print("  Nobody is signed in. Use /as <lawyer> <matter>")
        elif cmd == "/audit":
            audit(app, self.user, args[0])
        elif cmd == "/compare":
            code, _, file = rest.partition(" ")
            compare(app, self.user, code, file.strip())
        elif not self.matter:
            print(f"  {self.user} opens audit records with /audit <code>. For a question, sign in with /as <lawyer> <matter>")
        elif cmd == "/show":
            self.show_pages(rest)
        elif cmd == "/check":
            why = app.check(self.user, self.matter, *(s.strip() for s in rest.split("|", 1)))
            print(f"  removed: {why}" if why else "  kept")
        else:
            for d in app.papers(self.user, self.matter):
                print(
                    f"  document {d['number']}: {d['doc']}\n      dated {d['date'] or 'unknown'}, {describe(d['version'], d['author'], d['standing'], d['binding'], d['scan'])}"
                    + (f"\n      {d['unread']}" if d["unread"] else "")
                )


def overnight(app):
    """Ahead of time, so that /chronology needs no model."""
    stop, start = threading.Event(), time.perf_counter()

    def say(matter, todo, passed):
        print(
            f"  {matter}: nothing is too long"
            if not todo
            else f"  {matter}: {passed} of {todo} long sentences are shorter now"
            + (f". {todo - passed} did not pass the check and stay as they are" if passed < todo else "")
        )

    try:
        Demo.wait(lambda: app.overnight(say, stop), stop)
        print(
            "Stopped. What was done stays"
            if stop.is_set()
            else f"Ready after {time.perf_counter() - start:.0f} s. Every sentence with a date is in the table, short or not"
        )
    except Exception as e:
        print(f"The model did not answer ({type(e).__name__}). What was done stays, and the other sentences stay as they are")


def main():
    sys.stdout.reconfigure(errors="replace")  # Chinese in a window or a file that cannot show it, also in the text of --help
    a = options()
    if a.overnight and a.llm == "none":
        sys.exit("REFUSED: --overnight needs the model. Without one, every sentence stays as it is, and /chronology works")
    if a.fresh:
        start_again(a)
    app = build(a)
    if a.overnight:
        overnight(app)
        app.close()
    elif a.web:
        in_the_browser(app, a)
    else:
        loop(Demo(app))


def in_the_browser(app, a):
    """The page and the terminal, side by side on the same App: a command typed here shows on the page at once."""
    try:
        from legal_ai.web import Web
    except ImportError:
        sys.exit('The packages of the page are not installed. Get them with: uv sync --extra web, or pip install ".[web]"')
    if a.llm == "none":  # so that there is something to interrupt. /during waits by itself
        app.generate = lambda *x: time.sleep(0 if quote_only.wait else WAIT) or quote_only(*x)
    web = Web(app, "none" if a.llm == "none" else a.model)
    address = web.start(a.port)
    if not address.endswith(f":{a.port}/"):
        print(f"Another program uses port {a.port}, so the page has another one. What is open at the old address is not this page")
    print(f"The page is open at {address} and only on this computer. The commands work here at the same time")
    if not a.no_browser:
        webbrowser.open(address)
    try:
        loop(Demo(app))
    finally:
        web.close()


def loop(demo, read=input):
    while True:
        try:
            if demo.do(read(f"\n{demo.prompt()}")):
                break
        except EOFError:
            demo.close()
            break
        except KeyboardInterrupt:
            print("\n  Type /quit to stop")


if __name__ == "__main__":
    main()
