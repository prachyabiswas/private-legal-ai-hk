"""The table of events of one matter (F15). Code makes it at intake, never the model: every sentence with a full date in every
current paper. It is kept with the papers, under the key of the matter. The model may only make a sentence shorter, and a line
that does not pass the check is not used, so no event is ever lost."""

import re

from .ingest import injection_flag, lang_of, norm
from .values import full_dates
from .verify import body, verify, wrong_language

# no sentence ends after these: "lift No. 2", "Mr. Tse", "Cap. 57"
_SHORT = r"(?<!\bNo)(?<!\bNos)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bDr)(?<!\bCo)(?<!\bCap)(?<!\bSt)(?<!\bv)(?<!\bs)(?<!\bss)(?<!\bcl)(?<!\bart)(?<!\bpara)(?<!\bRe)(?<!\bEx)(?<!\b[A-Z])"
END_RE = re.compile(rf"{_SHORT}[.;!?](?:[\"”’)\]])*\s+(?=[A-Z\"“‘(\[\d\u4e00-\u9fff])|[。；！？][」』）]*")
NUMBER_RE = re.compile(r"[\d.()\s]*")
POINT_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3})*\.\s*(?=[A-Z\u4e00-\u9fff])")  # "3. Completion took place": the number is that of the point
# "on 30 April 2025" says when something happens. "Dated 30 April 2025" at the top is the date of the paper itself
WHEN_RE = re.compile(
    r"\b(?:on|by|until|till|from|before|after|since|for|of|to|and|between|than|is|was|於|在|由|至|到)\s*$|[於在由至到為]$", re.I
)
TITLE_RE = re.compile(r"\[Document: (.+?)(?:, (?:clause \S+|\w+, para\. \S+))?\] $")
NOT_RE = re.compile(r"\b(?:not|no|never|nor|neither|without|unless|except|cannot)\b|n't\b|[不非無未除]", re.I)
WORDS = 20  # of a short line. Two Chinese characters count as one word
BATCH = 8  # sentences in one request, always of one matter


def sentences(text):
    """The sentences of a text that went through `norm`. A number in front stays with its sentence."""
    out, start = [], 0
    for m in END_RE.finditer(text):
        if not NUMBER_RE.fullmatch(text[start : m.end()]):
            out.append(text[start : m.end()].strip())
            start = m.end()
    return [s for s in [*out, text[start:].strip()] if s]


def title(chunk):
    m = TITLE_RE.match(chunk["label"])
    return m[1] if m else chunk["doc"]


def find(chunks):
    """[{"date", "sentence", "pid", "doc_no", "clause", "paper", "also"}] of all current papers of one matter, by date. `paper` is the
    name of the paper if the sentence gives only the date of the paper itself. `also` is the same event in the other language."""
    rows, seen, dated = [], set(), {}  # dated: paper -> its own date, the first one in it
    for c in chunks:
        if c["superseded"] or c["pid"] in seen:
            continue
        seen.add(c["pid"])
        for s in (POINT_RE.sub("", s) for s in sentences(body(c))):
            for n, (day, words) in enumerate(full_dates(s)):
                own = not n and not c.get("clause") and dated.get(c["doc"], day) == day and not WHEN_RE.search(s[: s.index(words)])
                dated.setdefault(c["doc"], day)
                rows.append(
                    {
                        "date": day,
                        "sentence": s,
                        "pid": c["pid"],
                        "doc": c["doc"],
                        "doc_no": c.get("doc_no"),
                        "clause": c.get("clause"),
                        "paper": title(c) if own else None,
                        "also": [],
                    }
                )
    out = []
    for r in rows:
        for o in out:
            if (o["doc"], o["clause"], o["date"]) != (r["doc"], r["clause"], r["date"]):
                continue
            if (
                r["sentence"] in o["sentence"] or r["paper"] and o["paper"]
            ):  # passages overlap, and each page can repeat the date of the paper
                break
            if o["sentence"] in r["sentence"] and not o["paper"]:
                o.update(sentence=r["sentence"], pid=r["pid"])
                break
            if r["clause"] and not o["also"] and lang_of(o["sentence"]) != lang_of(r["sentence"]):
                o["also"] = [r["sentence"]]
                break
        else:
            out.append(r)
    return sorted(out, key=lambda r: r["date"])  # events of one day stay in the order of the papers


def length(text):
    """In words. Two Chinese characters count as one."""
    zh = len(re.findall(r"[\u4e00-\u9fff]", text))
    return len(re.findall(r"[^\s\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]+", text)) + (zh + 1) // 2


def long_ones(rows, short):
    """The sentences that the model may shorten: too long, not done yet, and without an order to an AI."""
    return list(
        dict.fromkeys(
            s
            for r in rows
            if not r["paper"]
            for s in (r["sentence"], *r["also"])
            if length(s) > WORDS and s not in short and not injection_flag(s)
        )
    )


def accept(reply, sources, laws=()):
    """{sentence: short line} for the lines of the model that pass. `sources` are the passages, each cut down to its one sentence."""
    lines, out = reply.get("lines") if isinstance(reply, dict) else None, {}
    for x in lines if isinstance(lines, list) else []:
        n = re.fullmatch(r"S(\d+)", str(x.get("source"))) if isinstance(x, dict) else None
        if not n or not 0 < int(n[1]) <= len(sources) or not isinstance(x.get("text"), str):
            continue
        src, text = sources[int(n[1]) - 1], norm(x["text"])
        whole = body(src)
        kept, _ = verify({"claims": [{"text": text, "source": "S1", "quote": whole}]}, [src], laws)
        if (
            kept
            and 0 < length(text) <= WORDS
            and {d for d, _ in full_dates(whole)} <= {d for d, _ in full_dates(text)}
            and bool(NOT_RE.search(text)) == bool(NOT_RE.search(whole))
            and not wrong_language(text, lang_of(whole))
            and not injection_flag(text)
        ):
            out.setdefault(whole, text)
    return out
