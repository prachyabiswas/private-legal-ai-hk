"""What is checked and written after a withdrawal: the search for leftovers and the deletion certificate (R2)."""

import json
import mmap
import re
import time

from .audit import sha

WINDOW = 40  # characters. Long enough that another text does not hold them by chance


def _pieces(text):
    """Start, middle and end of a text, as they are and as JSON writes them."""
    mid = max(0, len(text) // 2 - WINDOW // 2)
    for cut in {text[:WINDOW], text[mid : mid + WINDOW], text[-WINDOW:]}:
        if len(cut.encode()) >= 16:
            yield from (cut, json.dumps(cut, ensure_ascii=False)[1:-1], json.dumps(cut)[1:-1])


def traces(chunks, vecs, sealed=(), key=b"", names=()):
    """Everything that could show that this matter was here: its key, names of papers, passages, questions and answers, their plain
    hashes, and vectors. `names` are papers without any text, because they could not be read."""
    out = {key} if key else set()
    for t in (t for s in sealed for t in (s["question"], *(a["text"] for a in s["answer"]))):
        out |= {p.encode() for p in _pieces(t)} | {sha(t).encode()}
    for c in chunks:
        texts = [c["note"]] if "note" in c else [json.dumps(c["habit"], ensure_ascii=False)] if "habit" in c else [c["text"], c["parent"]]
        label = c.get("label", "")
        for t in texts:
            out |= {p.encode() for p in _pieces(t[len(label) :])} | {sha(t).encode(), sha(t[len(label) :]).encode()}
        title = re.search(r"Document: (.+?)(?:, (?:clause|\w+, para\.)|\] $)", label)
        names = {*names, c.get("doc"), title and title[1]}
    for name in filter(None, names):  # a short name could be part of any random text
        out.add((name if len(name) >= 8 else f'"{name}"').encode())
    return out | {v.tobytes() for v in vecs if v.any()}


def search(places, matter, needles, own):
    """Reads every file in these folders. `own` gives, for a file name, a function that takes out the lines that may stay.
    Returns (files read, names of the files that still hold something)."""
    number = re.compile(rb"(?<![A-Za-z0-9])" + re.escape(matter.encode()) + rb"(?![A-Za-z0-9])", re.I)
    looked, found = 0, []
    for place in places:
        for p in sorted(p for p in place.rglob("*") if p.is_file()):
            name = p.relative_to(place)
            looked += 1
            if number.search(str(name).encode()):
                found.append(f"{place.name}/{name}")
            elif p.stat().st_size:
                with p.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:  # a cache can be large
                    keep = own.get(p.name)
                    if any(data.find(n) >= 0 for n in needles) or number.search(keep(data[:]) if keep else data):
                        found.append(f"{place.name}/{name}")
    return looked, found


def certificate(matter, line, r):
    """Short, for the client. It holds no client text, no client name and no name of a paper."""

    def day(t):
        return time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(t))

    def many(n, what):
        return f"{n} {what}{'' if n == 1 else 's'}"

    m = r["model_server"]
    server = (
        "no model server was in use"
        if not m
        else f"the model server {m['why']}: RESTART IT, so that its memory is empty"
        if not m["cleared"]
        else f"the model server cleared its memory: the model was unloaded and {'loaded again' if m['loaded'] else 'could not be loaded again. The next question tries it'}"
    )
    lines = [
        "DELETION CERTIFICATE",
        "",
        f"Matter:      {matter}",
        f"Withdrawn:   {day(line['time'])}",
        f"Recorded by: {line.get('by', 'not known')}",
        f"Finished:    {day(r['finished'])}",
        f"Time taken:  {r['seconds']:.2f} seconds"
        + (". The program had stopped, and the withdrawal was finished at the next start" if r["stopped"] else ""),
        "",
        "Deleted:",
        f"- its key, and the master key that locked it. A new master key now locks the keys of {many(r['others'], 'other matter')}.",
        "  Backups from before this time cannot be opened any more",
        f"- its encrypted files: {many(line['papers'], 'paper')} in {many(line['passages'], 'passage')}, and {many(line['style_notes'], 'style note')} learned from it",
        *(
            [f"- {many(line['pack_items'], 'item')} of the practice pack of the team. The pack was made again without this matter"]
            if "pack_items" in line
            else []
        ),
        f"- {many(line['questions'], 'sealed question')} with the answers",
        f"- its search index and its vectors, in memory and in the cache; {server}",
        "",
        f"Search afterwards: {many(r['looked'], 'file')} in the run folder, the key folder and the cache, and the open files of {many(r['others'], 'other matter')}."
        + ("" if r["traces"] else " Only for the matter number, because the text could no longer be read."),
    ]
    lines += (
        ["Nothing of this matter was found, except its records in the audit log and its line in the withdrawn list."]
        if not r["found"]
        else ["SOMETHING IS LEFT. Delete these by hand and search again:", *(f"- {f}" for f in r["found"])]
    )
    if n := line.get("exports"):
        lines += [
            "",
            f"STILL OUTSIDE THIS SYSTEM: {many(n, 'Word file')} with answers from this matter. This program cannot delete a file that a lawyer saved.",
            "The audit log names who saved each one, and when. The firm has to ask for them.",
        ]
    return "\n".join([*lines, "", f"Audit record: {r['hash']}", ""])
