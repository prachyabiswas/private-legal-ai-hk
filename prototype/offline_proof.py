"""Proves that the system runs with the network off (F17). Run it yourself, with Ollama running:

    python offline_proof.py                         (in PowerShell: the lines are in README.md)

It asks you to switch Wi-Fi off and checks that nothing outside this computer can be reached. Then it runs the demo with the real models
on temporary folders of its own: it loads the papers, asks a question in English and one in Chinese, makes a risk note, withdraws the
matter and opens the audit record of a question from before the withdrawal. Meanwhile it notes every connection of this program and of
Ollama. Only 127.0.0.1 is allowed: this program cannot open anything else, and a connection of Ollama to any other address fails the proof.
The result is offline_proof.md. All papers in it are made up. The exit code is 0 only if the proof passed.
"""

import argparse
import contextlib
import errno
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import demo  # noqa: E402
from legal_ai import llm  # noqa: E402
from legal_ai.gate import PARTNERS  # noqa: E402

OWN = "127.0.0.1"
OUTSIDE = [
    ("1.1.1.1", 443),
    ("8.8.8.8", 53),
    ("9.9.9.9", 443),
    ("2606:4700:4700::1111", 443),
]  # public name servers, which answer from everywhere
NAMES = ["ollama.com", "huggingface.co"]  # where the models came from
LAWYER, MATTER = "cheryl.fong", "M-2025-022"
STEPS = [
    ("A question in English", "What is the Vendor's total liability for all claims?"),
    ("A question in Chinese", "賣方就本協議下所有申索的總責任上限是多少?"),
    ("A risk note", "/risk clause 9.2"),
]
LOOK = 0.25  # seconds between two looks at the connections


class Row(NamedTuple):
    who: str
    what: str
    address: str
    allowed: bool


def whose(pid):
    """The name of a process if it is Ollama or was started by Ollama, else None."""
    import psutil

    try:
        p = psutil.Process(pid)
        return p.name() if any("ollama" in q.name().lower() for q in [p, *p.parents()]) else None
    except psutil.Error:
        return None


class Guard:
    """Notes every connection while it is on. For this program it also refuses every address but 127.0.0.1, before a packet leaves.
    Python tells it about each connection, so none of them can be too short. The table of the operating system, four times a second,
    shows those of Ollama, and those of this program that do not go through Python."""

    CALLS = {
        "socket.connect": "connects to",
        "socket.sendto": "sends to",
        "socket.sendmsg": "sends to",
        "socket.bind": "listens on",
        "socket.getaddrinfo": "looks up",
        "socket.gethostbyname": "looks up",
        "socket.gethostbyaddr": "looks up",
    }

    def __init__(self):
        self.on, self.rows, self.looks, self._hooked, self._whose, self._seen = False, Counter(), 0, False, {}, set()

    def _hook(self, event, args):
        if not self.on or event not in self.CALLS:
            return
        name = event.split(".")[1]
        address = args[0] if name.startswith("get") else args[-1]
        if (
            address is None or name in ("connect", "sendto", "sendmsg", "bind") and not isinstance(address, tuple)
        ):  # not an internet address
            return
        address = address[0] if isinstance(address, tuple) else address
        address = address.decode("ascii", "replace") if isinstance(address, bytes) else str(address)
        allowed = address == OWN
        self.rows[Row("this program", self.CALLS[event] + ("" if allowed else ", refused"), address or "every address", allowed)] += 1
        if not allowed:
            raise PermissionError(errno.EACCES, f"refused by the offline proof: {address or 'every address'}")

    def look(self):
        """One look at the table of the operating system."""
        import psutil

        self.looks += 1
        for c in psutil.net_connections("inet"):
            if c.pid not in self._whose:
                self._whose[c.pid] = "this program" if c.pid == os.getpid() else whose(c.pid) if c.pid else None
            who, end = self._whose[c.pid], c.raddr or c.laddr
            if (
                not who
                or not end
                or (key := (c.pid, tuple(vars(c.laddr).values()) if hasattr(c.laddr, "__dict__") else tuple(c.laddr), end.ip, end.port))
                in self._seen
            ):
                continue
            self._seen.add(key)
            self.rows[Row(who, "is connected to" if c.raddr else "listens on", end.ip, end.ip == OWN)] += 1

    def _watch(self):
        while self.on:
            self.look()
            time.sleep(LOOK)

    def __enter__(self):
        if not self._hooked:
            sys.addaudithook(self._hook)  # Python cannot take it away again, so it has a switch
            self._hooked = True
        self.on, self.rows, self.looks, self._whose, self._seen = True, Counter(), 0, {}, set()
        with contextlib.suppress(ImportError):
            import psutil  # noqa: F401

            self._thread = threading.Thread(target=self._watch, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *_):
        self.on = False
        if getattr(self, "_thread", None):
            self._thread.join()


GUARD = Guard()


def outside():
    """The addresses outside this computer that can be reached now. The list must be empty."""
    found = []

    def reach(address, port):
        with contextlib.suppress(OSError), socket.create_connection((address, port), timeout=3):
            found.append(address)

    def look_up(name):
        with contextlib.suppress(OSError):
            for *_, (ip, *_) in socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM):
                reach(ip, 443)  # an old address can still stand in the memory of the computer

    threads = [threading.Thread(target=reach, args=a, daemon=True) for a in OUTSIDE] + [
        threading.Thread(target=look_up, args=(n,), daemon=True) for n in NAMES
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    return sorted(set(found))


def adapters():
    try:
        import psutil

        return ", ".join(f"{name}: {'on' if s.isup else 'off'}" for name, s in sorted(psutil.net_if_stats().items()))
    except ImportError:
        return "not known"


def commit():
    def git(*words):
        return subprocess.run(["git", *words], cwd=HERE, capture_output=True, text=True).stdout.strip()

    try:
        return (git("rev-parse", "--short", "HEAD") or "not known") + (
            ", with changes that are not committed" if git("status", "--porcelain", "--untracked-files=no") else ""
        )
    except OSError:
        return "not known"


def models(a):
    """What answers, with the fingerprint of the model. It stops the program if the model is not there, before Wi-Fi goes off."""
    if a.llm == "none":
        return "no model, only the stand-in that quotes", a.embedder
    how = "Start Ollama with the folder that holds the models, as README.md shows"
    try:
        with llm.connect(f"{llm.own_computer(a.host)}/api/tags", timeout=10) as r:
            have = {m["name"]: m for m in json.loads(r.read())["models"]}
    except ValueError as e:
        sys.exit(f"REFUSED: {e}")
    except OSError:
        sys.exit(f"Ollama does not answer at {a.host}. {how}")
    if not (m := have.get(a.model) or have.get(f"{a.model}:latest")):
        sys.exit(f"Ollama does not have {a.model}. {how}")
    return f"{a.model} ({m['digest'][:12]})", a.embedder


class Both(io.StringIO):
    """The screen, and a copy of it for the file."""

    def __init__(self, screen):
        super().__init__()
        self.screen = screen

    def write(self, s):
        self.screen.write(s)
        self.screen.flush()
        return super().write(s)


def run(a, home):
    """[(title, what was typed, what the screen showed, seconds, did it work)]"""
    steps, d = [], None

    def step(title, lines, right):
        out, start = Both(sys.stdout), time.perf_counter()
        print(f"\n=== {title}")
        try:
            with contextlib.redirect_stdout(out):
                lines()
            ok = bool(right())
        except (Exception, SystemExit) as e:
            out.write(f"\nThis step stopped: {type(e).__name__}\n")
            ok = False
        steps.append((title, out.getvalue(), time.perf_counter() - start, ok))
        return ok

    def load():
        nonlocal d
        d = demo.Demo(
            demo.build(
                demo.options(
                    [
                        "--dataset",
                        a.dataset,
                        "--embedder",
                        a.embedder,
                        "--llm",
                        a.llm,
                        "--model",
                        a.model,
                        "--host",
                        a.host,
                        "--run-dir",
                        str(home / "run"),
                        "--key-dir",
                        str(home / "keys"),
                        "--backup-dir",
                        str(home / "backup"),
                    ]
                )
            )
        )
        d.do(f"/as {LAWYER} {MATTER}")

    def typed(*lines):
        for line in lines:
            print(f"> {line}")
            d.do(line)

    try:
        if not step("Loading the papers, the law and the models", load, lambda: d and MATTER in d.app.gate.team_of):
            return steps
        codes = []
        for title, line in STEPS:
            step(title, lambda line=line: typed(line), lambda: d.last)  # `last` is the answer, and only if a claim passed the check
            codes.append(d.app.audit.records()[-1]["hash"][:12])
            d.last = None
        partner = next(p for p, team in PARTNERS.items() if team == d.app.gate.team_of[MATTER])
        step("The withdrawal of the matter", lambda: typed(f"/revoke {MATTER}"), lambda: MATTER in d.app.gate.withdrawn)
        step(
            "The audit of the first question, from before the withdrawal",
            lambda: typed(f"/as {partner}", f"/audit {codes[0]}", "/log"),
            lambda: d.app.audit.verify() and d.app.audit.reconstruct(codes[0]),
        )
    finally:
        if d:
            d.close()
            d.app.close()
    return steps


def report(a, facts, steps, rows, before, after, looks):
    wrong = (
        [f"{r.who} {r.what} {r.address}" for r in rows if not r.allowed]
        + [
            f"{address} could be reached {when}"
            for when, found in (("before the run", before), ("after the run", after))
            for address in found
        ]
        + [f"this step did not work: {title}" for title, _, _, ok in steps if not ok]
        + ([] if len(steps) == len(STEPS) + 3 else ["not all steps ran"])
        + ([] if looks or a.llm == "none" else ["the connections of Ollama were not watched: pip install psutil"])
    )
    lines = [
        "# Offline proof",
        "",
        f"**{'NOT PASSED' if wrong else 'PASSED'}**"
        + (":" if wrong else ". The network was off, every step worked, and only 127.0.0.1 was used."),
        *(f"- {w}" for w in wrong),
        "",
        "| | |",
        "| --- | --- |",
        *(f"| {k} | {v} |" for k, v in facts.items()),
        f"| Can be reached outside this computer, before and after the run | {', '.join(before) or 'nothing'} / {', '.join(after) or 'nothing'} |",
        "",
        "## Connections",
        "",
        f"Of this program and of Ollama with the processes that it started, while the steps below ran. {looks} looks at the table of the operating system, one every {LOOK} s. "
        "A connection of Ollama that was shorter than that can be missing here. Those of this program are all here.",
        "",
        "| Who | What | Address | Times | Allowed |",
        "| --- | --- | --- | --- | --- |",
        *(f"| {r.who} | {r.what} | {r.address} | {n} | {'yes' if r.allowed else 'NO'} |" for r, n in sorted(rows.items())),
        "",
        "## Steps",
        "",
        "| Step | Seconds | Worked |",
        "| --- | --- | --- |",
        *(f"| {title} | {secs:.1f} | {'yes' if ok else 'NO'} |" for title, _, secs, ok in steps),
        "",
    ]
    for title, text, *_ in steps:
        lines += [f"### {title}", "", "````text", text.strip("\n"), "````", ""]
    return "\n".join(lines), not wrong


def main(argv=None, ask=input, outside=outside):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", default=str(HERE.parent / "dataset"))
    p.add_argument("--embedder", default="BAAI/bge-m3")
    p.add_argument("--llm", choices=["ollama", "none"], default="ollama")
    p.add_argument("--model", default=llm.MODEL)
    p.add_argument("--host", default=llm.HOST)
    p.add_argument("--out", default=str(HERE / "offline_proof.md"), help="(default: %(default)s)")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    model, embedder = models(a)
    before = outside()
    while before:
        ask(
            f"This computer still reaches {', '.join(before)}. Switch Wi-Fi off, pull the network cable out, and press Enter. Ctrl+C stops "
        )
        before = outside()
    print("Nothing outside this computer can be reached. The proof starts.")
    facts = {
        "Date": time.strftime("%Y-%m-%d %H:%M %z"),
        "Commit": commit(),
        "Language model": model,
        "Search model": embedder,
        "Network adapters": adapters(),
    }
    home, ipv6 = Path(tempfile.mkdtemp(prefix="legal-ai-proof-")), socket.has_ipv6
    try:
        socket.has_ipv6 = False  # a library tries IPv6 with ::1, which is this computer too. Without it, 127.0.0.1 is the only address
        with GUARD:
            steps = run(a, home)
        text, passed = report(a, facts, steps, GUARD.rows, before, outside(), GUARD.looks)
    finally:
        socket.has_ipv6 = ipv6
        shutil.rmtree(home, ignore_errors=True)
    for private, word in ((str(home), "(temporary folder)"), (str(Path.home()), "~")):
        text = text.replace(private, word)
    Path(a.out).write_text(text, encoding="utf-8")
    print(f"\n{'PASSED' if passed else 'NOT PASSED'}. The proof is in {a.out}. You can switch the network on again.")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
