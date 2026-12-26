"""Live demo. Runs offline once the models are on the machine.

  python3 demo.py --dataset ../dataset                                   # real models
  python3 demo.py --dataset ../dataset --embedder hash --llm none        # no models: quotes only
  Add --fresh to start again from zero. It deletes the three folders of the demo in your home folder.

Then type a question, or a command:
  /as amy.wong M-2025-014     work as this lawyer on this matter
  /as partner.ma              a partner needs no matter: partner.ma, partner.dr, partner.emp, partner.ip or risk.partner
  /old <question>             the same, with superseded drafts included and marked
  /papers                     the papers of this matter: version, date, author and status
  /check <claim> | <quote>    put a claim through the citation check: kept, or the reason why it is removed
  /move edward.tam dr         a lawyer changes team
  /grant edward.tam M-2025-022   open a matter to a lawyer (refused across a conflict)
  /leave edward.tam           a lawyer leaves the firm
  /conflict M-2025-014 M-2025-033   a conflict found later: closes both to every lawyer who had opened both
  /decide amy.wong M-2025-014       risk.partner gives one of them back. Only after /as risk.partner
  /revoke M-2025-014          the client withdraws the matter: shows the deletion certificate
  /backup <new folder>        copy the run folder, without the keys. Start with --run-dir <folder> to use it
  /audit <first characters>   reconstruct an earlier request. Only for risk.partner and the partner of that team
  /compare <code> <file>      is the firm's own copy of a paper the text that was read then?
  /who   /log   /help   /quit
"""
import argparse
import os
import re
import shutil
import sys
import time
from pathlib import Path

from legal_ai.app import App, clause_name
from legal_ai.crypto_store import FolderInUse, KeyFolder, OldBackup, UnfinishedElsewhere, UnsafeFolder, safe_folders
from legal_ai.gate import PARTNERS, RISK_PARTNER
from legal_ai.llm import HOST, MODEL, forget, ollama_generate
from legal_ai.retrieve import BGEEmbedder, CrossEncoderReranker, HashEmbedder, tok
from legal_ai.seed import DiskCache, load_core, read_doc


STOP = set("what which who whom when where how is are was were the a an of in on to for and or under does do did can has have it this that".split())


def quote_only(question, hits, style=""):
    """Stand-in when no LLM is running: quotes the clause or the sentence that covers most of the question, or nothing."""
    want, best = {t for t in tok(question) if t not in STOP}, (0.45, None)
    for i, h in enumerate(hits, 1):
        text, start = h["parent"][len(h["label"]):], 0
        for m in re.finditer("$" if h.get("clause") and len(text) < 800 and not h["flagged"] else r"[.;](?=\s+[A-Z(\d])|[。；]|$", text):
            if m.end() - start < 40 and m.end() < len(text):
                continue                        # a clause heading stays with the sentence after it
            s, start = text[start:m.end()].strip(), m.end()
            cover = len(want & set(tok(f"clause {h['clause']} {s}" if h.get("clause") else s))) / max(len(want), 1) - len(s) / 20000
            if len(s) > 24 and cover > best[0]:
                best = (cover, {"text": s, "source": f"S{i}", "quote": s})
    return {"claims": [best[1]] if best[1] else []}


def start_again(a):
    """--fresh: deletes the demo's own three folders and nothing else. The keys go first: without them the rest cannot be opened."""
    own = {what: Path.home() / name for what, name in FOLDERS.items()}
    if any(Path(getattr(a, what)).expanduser().resolve() != folder.resolve() for what, folder in own.items()):
        sys.exit(f"REFUSED: --fresh deletes only {', '.join(FOLDERS.values())} in {Path.home()}. Leave the other folder options out, or delete that folder yourself")
    try:
        if own["key_dir"].exists():
            KeyFolder(own["key_dir"]).close()           # is another demo still using them?
        for folder in own.values():
            if folder.exists():
                shutil.rmtree(folder)
    except (FolderInUse, OSError) as e:
        sys.exit(f"REFUSED: {e if isinstance(e, FolderInUse) else 'could not delete everything (' + type(e).__name__ + '). Close other programs and use --fresh again'}")


def build(a):
    try:
        safe_folders(a.run_dir, a.key_dir)      # before the models, which take a while to load
    except UnsafeFolder as e:
        sys.exit(f"REFUSED: {e}")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    emb = HashEmbedder() if a.embedder == "hash" else DiskCache(BGEEmbedder(a.embedder), Path(__file__).parent / "cache")     # public law only
    rer = None if a.reranker == "none" or a.embedder == "hash" else CrossEncoderReranker(a.reranker)
    gen = quote_only if a.llm == "none" else lambda q, h, s: ollama_generate(q, h, s, a.model, a.host)
    try:
        app = App(a.run_dir, a.key_dir, emb, gen, "quote-only" if a.llm == "none" else a.model, rer,
                  None if a.llm == "none" else lambda: forget(a.model, a.host), a.backup_dir)
    except (FolderInUse, OldBackup, UnfinishedElsewhere, UnsafeFolder) as e:
        sys.exit(f"REFUSED: {e}")
    print("Loading the dataset ...")
    kept = []

    def say(s):
        if "REFUSED" in s:
            print(s)
        elif "from the run folder" in s:
            kept.append(s)
    scans = load_core(app, a.dataset, say)
    if hasattr(emb, "save"):
        emb.only_law()
        emb.save()
    for note in app.audit.notes:
        print(f"Note: {note}")
    warn(app)
    print(f"Ready: {len(app.gate.team_of)} matters ({len(kept)} of them from the run folder), {len(app.authority['chunks'])} law passages, scans read now: {scans}")
    return app


def warn(app):
    if said := app.audit.warning():
        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        if color and os.name == "nt":
            os.system("")                       # switches colours on in the Windows console
        print(f"{chr(27) + '[91m' if color else ''}WARNING: {said}{chr(27) + '[0m' if color else ''}")


def describe(version, author, standing, binding):
    who = {"ours": "our side", "neither": "both sides or a third party"}.get(author, "THE OTHER SIDE")
    return f"version {version}, from {who}, {standing}: {'BINDING' if binding else 'not binding'}"


def show(r):
    if not r["answer"]:
        print("  " + r["message"])
    for c in r["answer"] or []:
        old = "  [OLD DRAFT, NOT CURRENT]" if c["superseded"] else ""
        paper = f"\n    paper:  {describe(c['paper_version'], c['author'], c['standing'], c['binding'])}" if c["standing"] else ""
        print(f"  {c['text']}{old}\n    source: {c['where'] or c['doc']} (dated {c['version'] or 'unknown'}){paper}\n    quote:  \"{c['quote'][:200]}\"")
    for d in r["dropped"]:
        print(f"  removed by the citation check: {d['why']}")
    for w in r["warnings"]:
        print(f"  warning: {w}")
    print(f"  audit: {r['audit_hash'][:12]}")


def audit(app, user, code):
    r = app.reconstruct(code, user)
    st = r.get("state", {})
    print(f"  {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['ts']))}  {r['user']} on {r['matter']}: {r['outcome']}")
    print(f"  model {st.get('model')}, prompt {st.get('prompt')}, embedder {st.get('embedder')}, reranker {st.get('reranker')}, team {st.get('team')}")
    print(f"  index version {str(st.get('index'))[:12]}, law version {str(st.get('law'))[:12]}, read with {st.get('reader')}")
    print(f"  log unbroken: {r['chain_valid']}, this record unchanged: {r['record_valid']}, matter erased later: {r['matter_revoked']}")
    print(f"  style notes used: {', '.join(r['style_notes']) or 'none'}")
    for s in r.get("sources", []):
        what = s["chunk"] if s["kind"] == "authority" else f"document {s['document']}, {clause_name(s['clause'])}{' (' + s['name'] + ')' if 'name' in s else ''}"
        print(f"    {'cited ' if s['cited'] else 'read  '}{what}, dated {s['version'] or 'unknown'}, fingerprint {s['fp'][:12]}: {s['check']}")
    if "q" in r:
        print(f"  question: fingerprint {r['q'][:12]}")
    if r.get("sealed") and r["matter_revoked"]:
        print("  sealed question and answer: erased")
    elif r.get("sealed"):
        try:
            sealed = app.open_sealed(user, code)
            print(f"  sealed question: {sealed['question']}")
            for c in sealed["answer"]:
                print(f"  sealed answer: {c['text'][:300]}")
        except PermissionError as e:
            print(f"  sealed question and answer: {e}")


def compare(app, user, code, file):
    try:
        text = read_doc(file.strip('"')).text
    except Exception as e:                      # a broken PDF can raise anything. The message could hold the file name
        print(f"  cannot read this file: {type(e).__name__}")
        return
    r = app.compare(user, code, text)
    print("  MATCH: the text that was read then is in this file" if r["match"] else "  NO MATCH")
    for d in r["documents"]:
        print(f"    document {d['document']}: same text in {', '.join(d['same'])}" + (f"; DIFFERENT TEXT in {', '.join(d['different'])}" if d["different"] else ""))
    if not r["match"] and not r["same_reader"]:
        print("    Another version of the text reader was used then. It can read the same file slightly differently.")


FOLDERS = {"key_dir": "legal-ai-keys", "run_dir": "legal-ai-demo", "backup_dir": "legal-ai-backup"}


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", required=True)
    p.add_argument("--embedder", default="BAAI/bge-m3")
    p.add_argument("--reranker", default="BAAI/bge-reranker-v2-m3")
    p.add_argument("--llm", choices=["ollama", "none"], default="ollama")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--host", default=HOST)
    p.add_argument("--run-dir", default=str(Path.home() / "legal-ai-demo"), help="encrypted matters and the audit log (default: %(default)s)")
    p.add_argument("--key-dir", default=str(Path.home() / "legal-ai-keys"), help="the keys, never in the run folder (default: %(default)s)")
    p.add_argument("--backup-dir", default=str(Path.home() / "legal-ai-backup"), help="gets a new backup after each withdrawal (default: %(default)s)")
    p.add_argument("--fresh", action="store_true", help="start from zero: first deletes the three default folders above")
    return p.parse_args(argv)


class Demo:
    """One screen: who is signed in, on which matter, and what each command does."""

    def __init__(self, app):
        self.app, self.user, self.matter = app, "amy.wong", "M-2025-014"

    def prompt(self):
        return f"{self.user} @ {self.matter}> " if self.matter else f"{self.user or 'signed out'}> "

    def sign_out(self, user):
        if user == self.user:
            self.user = self.matter = None
            print(f"  {user} is signed out. Sign in with /as <lawyer> <matter>")

    def do(self, line):
        """Runs one line. True means stop."""
        cmd, _, rest = line.strip().partition(" ")
        try:
            if cmd == "/quit":
                return True
            if cmd:
                self.command(cmd, rest.strip(), line.strip())
        except PermissionError as e:
            print(f"  REFUSED: {e}")
        except (KeyError, ValueError, TypeError, IndexError) as e:
            print(f"  cannot do that: {e}")
        except OSError as e:
            print(f"  cannot do that: {type(e).__name__}")

    def command(self, cmd, rest, line):
        app, args = self.app, rest.split()
        if cmd == "/as":
            partner = args[:1] and (args[0] in PARTNERS or args[0] == RISK_PARTNER)
            if len(args) != (1 if partner else 2):
                raise ValueError("a partner needs no matter: /as partner.ma" if partner else "name the lawyer and the matter: /as amy.wong M-2025-014")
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
            print(f"  {args[0]} and {args[1]} conflict. " + (f"Both are closed to {', '.join(both)} until {RISK_PARTNER} decides" if both else "No lawyer had opened both"))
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
            print("  " + app.certificate(args[0]).replace("\n", "\n  "))
            print(f"  new backup: {app.last_backup}. Older ones do not open any more" if app.last_backup else
                  "  WARNING: no new backup was made, and older ones do not open any more. Use /backup <folder>")
        elif cmd == "/backup":
            print(f"  backup made: {app.backup(rest)}" if rest else "  /backup <new folder>")
        elif cmd == "/who":
            for u, d in app.gate.users.items():
                has, closed = app.open_to(u)
                print(f"  {u:14} {d['team']:4} {', '.join(has) or '-'}{'   closed by a conflict: ' + ', '.join(closed) if closed else ''}")
        elif cmd == "/log":
            for r in app.audit.records()[-15:]:
                by = f", recorded by {r['by']}" if r.get("by") else ""
                print(f"  {r['hash'][:12]} {r['outcome']:15} {r['user']} {' and '.join([r['matter'] or '', *r.get('others', [])])}{by}")
            print(f"  log unbroken: {app.audit.verify()}")
            warn(app)
        elif cmd.startswith("/") and cmd not in ("/audit", "/compare", "/check", "/papers", "/old"):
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
        elif cmd == "/check":
            why = app.check(self.user, self.matter, *(s.strip() for s in rest.split("|", 1)))
            print(f"  removed: {why}" if why else "  kept")
        elif cmd == "/papers":
            for d in app.papers(self.user, self.matter):
                print(f"  document {d['number']}: {d['doc']}\n      dated {d['date'] or 'unknown'}, {describe(d['version'], d['author'], d['standing'], d['binding'])}")
        else:
            t = time.perf_counter()
            show(app.ask(self.user, self.matter, rest if cmd == "/old" else line, include_superseded=cmd == "/old"))
            print(f"  {time.perf_counter() - t:.1f} s")


def main():
    a = options()
    if a.fresh:
        start_again(a)
    demo = Demo(build(a))
    while True:
        try:
            line = input(f"\n{demo.prompt()}")
        except EOFError:
            break
        if demo.do(line):
            break


if __name__ == "__main__":
    main()
