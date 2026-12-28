"""Picks the local model, then runs the baseline with it. Made to run overnight on Windows.

  python tools/select_model.py --models-dir E:\\legal-ai-models       the long run
  python tools/select_model.py --dry-run                             two minutes, with a pretended model server on its own port

What it does:
  1. downloads the embedder and the models into --models-dir. If the connection drops, it tries that model
     again until it is complete. A model that is complete on the disk is not downloaded again
  2. asks each model one question. A model that gives no valid answer, or that cuts a long prompt, is out
  3. runs all core questions with each model that is left
  4. only a model that fits fully on the graphics card can win, the others are there to compare. If none fits, only the
     one with the largest share on the card can win. Of these, the most correct answers win. Models within 2 answers of
     the best: the faster one with six requests wins
  5. runs the winner again next to plain RAG and the model alone (the baseline)

It starts its own Ollama server, so an Ollama that is already open is not touched. The embedder runs on the
processor. After a stop, the same command goes on where it was. For a new measurement use a new --run-dir.
Results: summary.md in --run-dir.
"""

import argparse
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parent.parent / "prototype"))
from legal_ai.llm import NUM_CTX, SCHEMA, PromptTooLong, build_messages, chat, post  # noqa: E402

MODELS = ["qwen3.5:4b", "qwen3.5:2b", "qwen2.5:7b-instruct"]
EMBEDDER = "BAAI/bge-m3"
PARALLEL, PORT, CLOSE = 6, 11435, 2
BROKEN = (OSError, HTTPException, ValueError)  # what a dropped connection looks like. ValueError: half a line of JSON
HOST = f"http://127.0.0.1:{PORT}"
SIMPLIFIED = set("们这来对时会国说为产务该约赔责证书买卖额违条让与从义应项据权")
CLAUSE = {"parent": "9.2 Indemnity cap. The Sellers' total liability under the indemnities is capped at HK$41,250,000."}


def use_free_port():
    """For --dry-run, so that it never meets a long run that is using PORT at that moment."""
    global PORT, HOST
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        PORT = s.getsockname()[1]
    HOST = f"http://127.0.0.1:{PORT}"


def call(path, body=None, timeout=30):
    req = urllib.request.Request(HOST + path, json.dumps(body).encode() if body else None, {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def answers():
    try:
        with call("/api/version", timeout=3) as r:
            return json.loads(r.read())["version"]
    except OSError:
        return None


def wait_until(up, seconds):
    end = time.time() + seconds
    while bool(answers()) != up:
        if time.time() > end:
            return False
        time.sleep(1)
    return True


class Server:
    """Our own Ollama, one per model, so that every model starts with an empty graphics card."""

    def __init__(self, exe, models_dir, run_dir):
        self.exe, self.models_dir, self.pid_file, self.log = exe, models_dir, run_dir / "ollama.pid", run_dir / "logs" / "ollama.log"

    def _kill(self, pid, ours=False):
        if os.name == "nt":  # with its children, and only if this number still belongs to Ollama
            name = (
                '"ollama'
                if ours
                else subprocess.run(
                    ["tasklist", "/FO", "CSV", "/NH", "/FI", f"PID eq {pid}"], capture_output=True, text=True, errors="replace"
                ).stdout
            )
            if name.lower().lstrip().startswith('"ollama'):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        else:
            subprocess.run(["kill", str(pid)], capture_output=True)

    def __enter__(self):
        if answers() and self.pid_file.exists():  # left over from a run whose window was closed
            self._kill(self.pid_file.read_text())
            wait_until(False, 20)
        if answers():
            sys.exit(f"Something else already answers at {HOST}. Close it and start again.")
        env = {
            **os.environ,
            "OLLAMA_HOST": f"127.0.0.1:{PORT}",
            "OLLAMA_MODELS": str(self.models_dir / "ollama"),
            "OLLAMA_CONTEXT_LENGTH": str(NUM_CTX),
            "OLLAMA_NUM_PARALLEL": str(PARALLEL),
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_KEEP_ALIVE": "30m",
            "OLLAMA_NOPRUNE": "1",
        }  # or Ollama deletes unfinished downloads older than an hour at each start
        with self.log.open("a", encoding="utf-8") as log:
            self.process = subprocess.Popen([self.exe, "serve"], env=env, stdout=log, stderr=log)
        self.pid_file.write_text(str(self.process.pid))
        if not wait_until(True, 90):
            self.__exit__()
            sys.exit(f"Ollama did not start. See {self.log}")
        return self

    def __exit__(self, *_):
        self._kill(self.process.pid, ours=True)
        self.process.wait(30)
        self.pid_file.unlink(missing_ok=True)
        wait_until(False, 20)


class PretendServer:
    """For --dry-run: the first model is right and slow, the second is right and fast but does not fit on the graphics card,
    the third gives no JSON. So the first one must win. The third is on the disk already. The first download fails twice."""

    disk, drops, loaded = {MODELS[2]}, ["error", "cut"], set()

    def __init__(self, *_):
        pass

    def __enter__(self):
        class Handler(BaseHTTPRequestHandler):
            def reply(self, body, code=200):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode() + b"\n")

            def do_GET(self):
                self.reply(
                    {
                        "version": "pretended",
                        "models": [
                            {"name": m, "size": 1000, "size_vram": 999 if m == MODELS[1] else 1000}
                            for m in MODELS
                            if m in (PretendServer.loaded if self.path == "/api/ps" else PretendServer.disk)
                        ],
                    }
                )

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/pull":
                    self.reply({"status": "pulling pretended", "digest": "sha256:pretended", "total": 3 * 10**9, "completed": 10**9})
                    drop = PretendServer.drops.pop(0) if PretendServer.drops else None
                    if not drop:
                        PretendServer.disk.add(body["model"])
                    if drop != "cut":
                        self.wfile.write(
                            json.dumps({"error": "pretended: no internet"} if drop else {"status": "success"}).encode() + b"\n"
                        )
                    return
                if body["model"] not in PretendServer.disk:
                    return self.reply({"error": "model not found"}, 404)
                if not body["messages"]:  # after a withdrawal: unload, then load again
                    unload = body.get("keep_alive") == 0
                    (PretendServer.loaded.discard if unload else PretendServer.loaded.add)(body["model"])
                    return self.reply({"message": {"content": ""}, "done": True, "done_reason": "unload" if unload else "load"})
                PretendServer.loaded.add(body["model"])
                text = body["messages"][-1]["content"]
                if len(text) > 4 * NUM_CTX:
                    return self.reply({"error": "the request exceeds the available context size"}, 400)
                time.sleep(0.02 if body["model"] == MODELS[0] else 0.005)
                quote = text.partition('current">')[2].partition("</source>")[0].partition("] ")[2][:300] or CLAUSE["parent"]
                said = (
                    json.dumps({"claims": [{"text": "As quoted.", "source": "S1", "quote": quote}]})
                    if body["model"] != MODELS[2]
                    else "I think"
                )
                self.reply(
                    {"message": {"content": said}, "done": True, "done_reason": "stop", "eval_count": 9, "prompt_eval_duration": 10**9}
                )

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()


def on_disk():
    """The models that are complete. Ollama lists a model only after all its files are downloaded and checked."""
    with call("/api/tags") as r:
        return {m["name"] for m in json.loads(r.read())["models"]}


def pull(model):
    """Downloads one model and prints how far it is. A model has one or two large files, the small ones are not shown."""
    last = None
    with call("/api/pull", {"model": model}, timeout=1800) as r:
        for line in r:
            s = json.loads(line)
            if "error" in s:
                raise OSError(s["error"])
            if s["status"] == "success":
                return
            if s.get("total", 0) > 10**7:
                now = f"file {s['digest'][7:19]}, {s.get('completed', 0) * 20 // s['total'] * 5}% of {s['total'] / 1e9:.1f} GB"
                if now != last:
                    print(f"    {model}: {now}", flush=True)
                    last = now
    raise OSError("the download ended early")


def download(server, wait=30):
    """Returns when all models are complete on the disk. A failed download is tried again, as many times as it takes."""
    while True:
        with server():
            while answers():  # if Ollama itself has stopped, it is started again
                try:
                    missing = [m for m in MODELS if m not in on_disk()]
                    if not missing:
                        return
                    print(f"Downloading {missing[0]}", flush=True)
                    pull(missing[0])
                    print(f"    {missing[0]} is complete", flush=True)
                except BROKEN as e:  # without the web addresses, they are very long
                    print(
                        f"    The download stopped: {re.sub(r'https?://[^ ]+', '...', str(e))}\n    Next try in {wait} seconds", flush=True
                    )
                    time.sleep(wait)


def six_together(model):
    """True if all six requests are being written before the first one is finished."""

    def one(i):
        body = {
            "model": model,
            "think": False,
            "options": {"num_ctx": NUM_CTX, "num_predict": 80, "temperature": 0},
            "messages": [{"role": "user", "content": f"Count from {i} to {i + 60}, separated by commas."}],
        }
        first = None
        with call("/api/chat", body, 600) as r:
            for _ in r:
                first = first or time.time()
        return first, time.time()

    with ThreadPoolExecutor(PARALLEL) as ex:
        times = list(ex.map(one, range(PARALLEL)))
    return max(t[0] for t in times) < min(t[1] for t in times)


def check(model):
    """One question and one prompt that is too long. Returns what was measured, with `failed` if the model is out."""
    found = {"model": model, "ollama": answers()}
    try:
        raw = chat(build_messages("What is the indemnity cap?", [CLAUSE]), model, HOST, SCHEMA)
        try:
            claims = json.loads(raw)["claims"]
            if not claims or not all(c["text"] and c["quote"] for c in claims):
                return {**found, "failed": "valid JSON, but without a claim"}
        except (ValueError, KeyError, TypeError):
            return {**found, "failed": f"the answer is not the JSON that was asked for. It starts with: {raw[:80]!r}"}
        try:
            chat([{"role": "user", "content": "word " * (NUM_CTX + 1300)}], model, HOST)
            return {**found, "failed": "a prompt that is too long was cut without an error. Update Ollama"}
        except PromptTooLong:
            pass
        with call("/api/ps") as r:
            m = next(m for m in json.loads(r.read())["models"] if m["name"] == model)
        found["gpu"] = 100 * m["size_vram"] // m["size"]  # rounded down: 100 only if all of it is on the card
        found["together"] = six_together(model)
        start = [{"role": "user", "content": "Here is a list. " + " ".join(f"item {i}," for i in range(900)) + " Say yes."}]
        a = post(start, model, HOST)  # a repair (F13) sends the same start again. Is it read from the cache?
        b = post([*start, {"role": "assistant", "content": a["message"]["content"]}, {"role": "user", "content": "Say no."}], model, HOST)
        found["read_again"] = [round(x.get("prompt_eval_duration", 0) / 1e9, 2) for x in (a, b)]
    except (OSError, PromptTooLong, KeyError, StopIteration) as e:
        found["failed"] = f"{type(e).__name__}: {e}. The Ollama log may say more"
    return found


def rows(out):
    path = next((p for p in (out / "raw_results.jsonl", out / "smoke_raw.jsonl") if p.exists()), None)
    lines = path.read_text(encoding="utf-8").splitlines() if path else []
    try:
        return [json.loads(line) for line in lines]
    except ValueError:  # stopped in the middle of a line
        return []


def totals(out, model):
    """The result of a finished run, or None."""
    done = rows(out)
    return done[-1] if done and done[-1]["part"] == "totals" and done[-1]["model"] == model else None


def pick(results, checks):
    """Only models that fit fully on the graphics card can win, or, if none does, the largest share on it. Of these, the
    most correct answers win. Within CLOSE answers of the best, the faster model with six requests wins."""
    share = max(checks[m]["gpu"] for m in results)
    results = {m: r for m, r in results.items() if checks[m]["gpu"] == share}
    right = {m: r["scores"]["system"]["answers"][0] for m, r in results.items()}
    near = [m for m in results if max(right.values()) - right[m] <= CLOSE]
    return max(near, key=lambda m: results[m]["load"]["per_minute"])


def run(a, model, out, server, env, extra):
    """run_full_benchmark.py in its own process. A crash of the model server gets two more tries, and each goes on where it was."""
    command = [
        sys.executable,
        str(TOOLS / "run_full_benchmark.py"),
        "--model",
        model,
        "--host",
        HOST,
        "--concurrency",
        str(PARALLEL),
        "--skip-scale",
        "--out-dir",
        str(out),
        "--cache-dir",
        str(a.run_dir / "cache"),
        *extra,
    ]
    command += ["--embedder", "hash", "--per-type", "1"] if a.dry_run else ["--embedder", EMBEDDER]
    for attempt in range(1, 4):
        if totals(out, model):
            break
        with server(), (a.run_dir / "logs" / "benchmark.log").open("a", encoding="utf-8") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M')} {model} -> {out}, try {attempt}\n")
            p = subprocess.Popen(
                command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace"
            )
            try:
                for line in p.stdout:
                    log.write(line)
                    log.flush()
                    if line.startswith(("[", "      ")) and "%|" not in line:
                        print("    " + line.strip())
            finally:
                p.kill()
                p.wait()
    return totals(out, model)


def summary(a, checks, results, winner=None, baseline=None):
    state = "finished" if baseline else "NOT finished. If nothing is running, start the same command again"
    md = [
        f"# Model selection and baseline{' (DRY RUN, the numbers mean nothing)' if a.dry_run else ''}",
        "",
        f"{time.strftime('%Y-%m-%d %H:%M')}, {state}. Ollama {next((c['ollama'] for c in checks.values() if c), '?')}, {NUM_CTX} tokens, {PARALLEL} requests at once.",
        "",
        "| Model | Correct | English | Chinese | Answers per minute, six at once | Slowest 5% | On the graphics card | Six together | Not JSON | Simplified Chinese | Did not fit |",
        "| --- |" + " --- |" * 10,
    ]
    for m, c in checks.items():
        r = results.get(m)
        if not r:
            md.append(f"| {m} | " + (f"out: {c['failed']}".replace("|", "/") if c.get("failed") else "not run yet") + " |" + " |" * 9)
            continue
        s, out = r["scores"]["system"], a.run_dir / "selection" / m.replace(":", "_")
        said = []
        for line in (out / "replies.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                said.append(json.loads(line)[1])
            except ValueError:
                pass
        broken = 0
        for x in said:
            try:
                json.loads(x["text"]) if x["text"] is not None else None
            except ValueError:
                broken += 1
        simplified = sum(
            any(SIMPLIFIED & set(c["text"]) for c in q["system"]["answer"]) for q in rows(out) if q["part"] == "core" and q["lang"] == "zh"
        )

        def score(k, s=s):
            return "/".join(map(str, s.get(k, ["-"])))

        md.append(
            f"| {'**' + m + '**' if m == winner else m} | {score('answers')} | {score('en')} | {score('zh')} | {r['load']['per_minute']:.1f} | {r['load']['p95']:.0f} s "
            f"| {c['gpu']}%{', only to compare' if winner and c['gpu'] < checks[winner]['gpu'] else ''} | {'yes' if c.get('together') else 'NO'} | {broken} | {simplified} | {s.get('too_long', [0, 0])[1]} |"
        )
    if winner:
        md += [
            "",
            f"**Winner: {winner}.** Rule: only a model that fits fully on the graphics card can win. Of these, the most correct answers. Within {CLOSE} answers of the best, the faster one with six requests.",
        ]
        if checks[winner]["gpu"] < 100:
            md += [
                "",
                f"WARNING: no model that finished fits fully on the graphics card. The winner has the largest share on it, {checks[winner]['gpu']}%.",
            ]
    for m, c in checks.items():
        if c.get("read_again"):
            md += [
                "",
                f"{m}: reading a long prompt took {c['read_again'][0]} s, and {c['read_again'][1]} s when it was sent again with a new last line.",
            ]
    if baseline:
        report = a.run_dir / "baseline" / ("smoke_report.md" if a.dry_run else "report.md")
        md += ["", f"## Baseline with {winner}", "", *report.read_text(encoding="utf-8").splitlines()[1:]]
    (a.run_dir / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def on_battery():
    if os.name != "nt":
        return False
    status = (ctypes.c_byte * 12)()  # SYSTEM_POWER_STATUS. The first byte is 0 without mains power
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(status)) and status[0] == 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--models-dir", type=Path, help="where all models are kept. Needs about 16 GB")
    p.add_argument("--run-dir", type=Path, default=None, help="results and caches (default: legal-ai-run in your home folder)")
    p.add_argument("--ollama", help="path of ollama.exe, if it is not found")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    if a.dry_run:
        use_free_port()
    a.run_dir = (a.run_dir or (Path(tempfile.mkdtemp(prefix="legal_ai_dry_")) if a.dry_run else Path.home() / "legal-ai-run")).resolve()
    exe = a.ollama or shutil.which("ollama") or shutil.which(str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"))
    if not a.dry_run and not a.models_dir:
        p.error("--models-dir is missing")
    if not a.dry_run and not exe:
        sys.exit("Ollama is not installed. If it is, open a new window, or give its path with --ollama")
    (a.run_dir / "logs").mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "CUDA_VISIBLE_DEVICES": "-1"}  # the graphics card is for Ollama
    if not a.dry_run:
        a.models_dir = a.models_dir.resolve()
        (a.models_dir / "ollama").mkdir(parents=True, exist_ok=True)
        env |= {"HF_HOME": str(a.models_dir / "huggingface"), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
        print("Embedder")
        load = f"from sentence_transformers import SentenceTransformer; SentenceTransformer('{EMBEDDER}')"
        for offline in ("1", "0"):  # the network is used only if they are not on the disk yet
            r = subprocess.run([sys.executable, "-c", load], env={**env, "HF_HUB_OFFLINE": offline}, capture_output=offline == "1")
            if r.returncode == 0:
                break
        else:
            sys.exit("The embedder could not be loaded. See the error above.")
        env["HF_HUB_OFFLINE"] = "1"

    def server():
        return PretendServer() if a.dry_run else Server(exe, a.models_dir, a.run_dir)

    if os.name == "nt":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # stay awake until this program ends
    if on_battery():
        print("WARNING: the laptop runs on battery. That is much slower, and it may go to sleep. Plug it in.")
    checks, results = {m: {} for m in MODELS}, {}
    summary(a, checks, results)
    download(server, *[1] * a.dry_run)
    print("All models are complete on the disk")
    for m in MODELS:  # all checks first: problems show up while you are still here
        print(f"Checking {m}")
        kept = a.run_dir / "selection" / m.replace(":", "_") / "check.json"
        old = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
        if old and not old.get("failed"):
            checks[m] = old
        else:
            with server():
                checks[m] = check(m)
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text(json.dumps(checks[m], ensure_ascii=False, indent=1), encoding="utf-8")
        print(
            "    "
            + (
                f"OUT: {checks[m]['failed']}"
                if checks[m].get("failed")
                else f"fine, {checks[m]['gpu']}% on the graphics card, six together: {checks[m]['together']}"
            )
        )
        summary(a, checks, results)
    if all(c.get("failed") for c in checks.values()):
        sys.exit(f"No model passed the check. See {a.run_dir / 'summary.md'}")
    print("The checks are done. You can leave it running now.")
    for m in [m for m in MODELS if not checks[m].get("failed")]:
        print(f"All core questions with {m}")
        r = run(a, m, a.run_dir / "selection" / m.replace(":", "_"), server, env, ["--no-baseline"])
        if r:
            results[m] = r
        else:
            checks[m]["failed"] = "the benchmark stopped three times. See logs/benchmark.log"
        summary(a, checks, results)
    if not results:
        sys.exit(f"No model finished. See {a.run_dir / 'summary.md'}")
    winner = pick(results, checks)
    print(f"The winner is {winner}. Baseline")
    summary(a, checks, results, winner)
    baseline = run(a, winner, a.run_dir / "baseline", server, env, [])
    summary(a, checks, results, winner, baseline)
    print(f"{'Finished' if baseline else 'The baseline stopped three times'}. See {a.run_dir / 'summary.md'}")
    return 0 if baseline else 1


if __name__ == "__main__":
    sys.exit(main())
