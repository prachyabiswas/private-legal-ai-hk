"""Links between clauses (F22). Code finds them at intake, never the model. They are kept with the papers, under the key of the matter.

named   a clause names another clause of the same paper: "subject to Section 5.2". The search follows these.
about   a letter of either side talks about a clause of the current agreement, never of an old draft. A plain question does not use
        these: the other side can state a clause wrongly, and a small model may believe it. They are for the fixed jobs.
A link only brings a passage. It proves nothing by itself.
"""

import re

from .ingest import norm
from .names import PLACE_RE, place_numbers

# "Subject to" and "except as provided in" change what the clause says, so what they name comes first
_FIRST_RE = re.compile(
    r"(?:\bsubject(?:,? however,?)? to|\bexcept (?:as|to the extent|where)\b[\w\s,]{0,40}?\b(?:in|under|by|pursuant to))(?:\s+(?:and|the|all|any|other|terms?|provisions?|conditions?|limitations?|of|to|in)){0,8}\s*$"
    r"|(?:除|受限於|受|在|按照?)$",
    re.I,
)
_FIRST_ZH_AFTER_RE = re.compile(r"^\s*(?:另有|規限|所規限|的規限|限制|的限制|的規定下|規定外|所述者?外|外)")
_LIST_RE = re.compile(r"^[\s,、]*(?:and|or|及|和|或)?[\s,、]*$", re.I)
# "Section 9 of the Lease" and "《僱傭條例》第9條" are not clauses of this paper
_OF_ANOTHER_RE = re.compile(
    r"^\s*(?:\(\w{1,5}\)\s*)*,?\s*(?:of|to|in|under)\s+(?!this\b|these\b|the\s+(?:present\s+)?(?:agreement|contract)\b)(?:the\b|that\b|such\b|any\b|an?\b|its\b|each\b|[A-Z])"
)
_OF_A_LAW_RE = re.compile(
    r"^\s*(?:\(\w{1,5}\)\s*)*,?\s*(?:of|to|in|under)\s+(?:the\s+)?[^.;]{0,80}?\b(?:Ordinance|Act|Code|Rules?|Regulations?|Law|Cap\.)"
)
_AFTER_A_LAW_RE = re.compile(r"(?:Ordinance|\bAct|Cap\.\s*\w+|條例|規則|章|法)[\s,，)）》」]*$")
CLAUSE_KINDS = ("s", "clause", "art", "條")


def _names(text):
    """(number, first, True if it says "of the" something else) of every clause that a text names."""
    before = None  # end of the last one, if it came after "subject to"
    for m in PLACE_RE.finditer(text):
        kind, numbers = place_numbers(m)
        ahead, after = text[max(0, m.start() - 90) : m.start()], text[m.end() : m.end() + 100]
        first = (
            bool(_FIRST_RE.search(ahead))
            and (not re.search(r"[除受在按照限於]$", ahead) or bool(_FIRST_ZH_AFTER_RE.search(after)))
            or before is not None
            and bool(_LIST_RE.match(text[before : m.start()]))
        )
        before = m.end() if first else None
        if kind not in CLAUSE_KINDS or _AFTER_A_LAW_RE.search(ahead) or _OF_A_LAW_RE.match(after):
            continue
        for n, _ in numbers:
            yield n, first, bool(_OF_ANOTHER_RE.match(after))


def by_clause(chunks):
    """{paper: [(clause, [its passages])]}, in the order of the paper."""
    out, seen = {}, set()
    for c in chunks:
        if c["pid"] in seen:
            continue
        seen.add(c["pid"])
        blocks = out.setdefault(c["doc"], [])
        if blocks and c.get("clause") and blocks[-1][0] == c["clause"]:
            blocks[-1][1].append(c)
        else:
            blocks.append((c.get("clause"), [c]))
    return out


def place(blocks, number, near=0):
    """The place of the clause with this number. "Section 10" is 10.1 if the paper has only 10.1, 10.2 and so on. An exhibit can count from
    one again, so the closest one counts."""
    for fits in (lambda c: c == number, lambda c: c.startswith(number + ".")):
        places = [i for i, (c, _) in enumerate(blocks) if c and fits(c.upper())]
        if places:
            return min(places, key=lambda i: (abs(i - near), i))
    return None


def find(chunks):
    """{"named": {passage: [[passage, first]]}, "about": {passage: [[passage, please check]]}} for all papers of one matter."""
    papers, named, about = by_clause(chunks), {}, {}
    current = [
        blocks
        for blocks in papers.values()
        if (c := blocks[0][1][0]).get("author") == "neither" and not c["superseded"] and any(n for n, _ in blocks)
    ]
    for blocks in papers.values():
        letter = blocks[0][1][0].get("author") != "neither"
        for i, (clause, passages) in enumerate(blocks):
            weak, first = {p["pid"]: {} for p in passages}, {}
            for p in passages:
                for number, strong, of_another in _names(norm(p["parent"][len(p["label"]) :])):
                    if letter:
                        meant = [(b, at) for b in current if (at := place(b, number)) is not None]
                        for b, at in meant:
                            row = [b[at][1][0]["pid"], len(meant) > 1]
                            if row not in about.setdefault(p["pid"], []):
                                about[p["pid"]].append(row)
                    at = None if of_another else place(blocks, number, i)
                    if (
                        at is None or at == i or clause and (clause.upper() + ".").startswith(number + ".")
                    ):  # itself, or the article it stands in
                        continue
                    (first if strong else weak[p["pid"]])[blocks[at][1][0]["pid"]] = True
            for p in passages:  # a condition counts for the whole clause, a mention only for its own passage
                if rows := [[t, True] for t in first] + [[t, False] for t in weak[p["pid"]] if t not in first]:
                    named[p["pid"]] = rows
    return {"named": named, "about": {p: rows for p, rows in about.items() if rows}}


MORE = 4  # passages that links may add to one question


def follow(hits, named, passages, room, most):
    """Puts the clause that a found clause names straight after it. One step only. `passages` is {pid: passage} of what the lawyer may see
    here, so an old draft stays out. The text stays within `room` characters and `most` passages: the last ones make room."""
    rank, after, more = {h["pid"]: i for i, h in enumerate(hits)}, {}, 0
    wanted = [(h, target, first) for want in (True, False) for h in hits for target, first in named.get(h["pid"], ()) if first is want]
    placed = set()
    for h, target, first in wanted:
        if target in placed or target not in passages:
            continue
        if target in rank:  # found by itself. "Subject to" brings it forward, so that it does not have to make room
            if first and rank[target] > rank[h["pid"]]:
                after.setdefault(h["pid"], []).append(hits[rank[target]])
                placed.add(target)
        elif more < MORE:
            more += 1
            after.setdefault(h["pid"], []).append(
                {**passages[target], "named_by": f"clause {h['clause']}" if h.get("clause") else "the paper itself"}
            )
            placed.add(target)

    def with_named(h):
        yield h
        for x in after.get(h["pid"], ()):
            yield from with_named(x) if x["pid"] in rank else [x]

    out = [x for h in hits if h["pid"] not in placed for x in with_named(h)]
    room = max(room, sum(len(h["parent"]) for h in hits))
    while more and len(out) > 1 and (sum(len(h["parent"]) for h in out) > room or len(out) > most):
        out.pop()
    return out
