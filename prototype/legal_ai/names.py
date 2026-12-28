"""Finds the laws, cases, sections, clauses and drafts that a claim names, and checks that they belong to the source it quotes.

A name belongs to a source if it is the source's own (clause 9.2 of the quoted paper, section 7 of the quoted law), or if the
quote itself says it. A law or a case that only the quote names must also be one that we hold, so an invented Cap. 999 in a
letter never comes through. The text of a real law may name another law that we do not hold.
"""

import re

from .ingest import chinese_int, norm
from .retrieve import ORDINANCE_NAME_TO_CAP

REPORT_RE = re.compile(r"\[(?:19|20)\d\d\]\s*(?:\d+\s*)?[A-Z][A-Za-z]{1,8}\s*\d+|\((?:19|20)\d\d\)\s*\d+\s*[A-Z][A-Za-z]{2,8}\s*\d+")
CAP_RE = re.compile(r"\b(?:Cap\.?|CAP\.?|cap\.|Chapter|Chap\.)\s*(\d+[A-Z]{0,2})\b(?!\s*(?:%|per\s?cent))|第\s*(\d+[A-Z]{0,2})\s*章")
# A number after "clause" is not a part of the list if it is a value: "clause 9.2 and 10%"
_AFTER = r"(?!\d|,\d{3}|\.\d|\s*(?:%|per\s?cent|percent|hundred|thousand|million|billion|(?:business|working|calendar|clear)?\s*(?:days?|weeks?|months?|years?|hours?)\b))"
_N = rf"\d{{1,4}}(?:\.\d{{1,3}})*(?-i:[A-Z]{{0,3}})(?:\(\w{{1,5}}\))*{_AFTER}"
_ZN = r"(?:\d{1,4}(?:\.\d{1,3})*[A-Z]{0,3}|[一二三四五六七八九十百]{1,5})(?:\(\w{1,5}\))*"
PLACE_RE = re.compile(
    rf"\b(?P<word>sections?|sects?\.|ss?\.|clauses?|cl\.|articles?|arts?\.|paragraphs?|paras?\.|schedules?|sch\.|parts?|pt\.)\s*(?P<list>{_N}(?:\s*(?:,|&|and|or|to|及|和|或|至|、)\s*{_N})*)"
    rf"|第(?P<zh>{_ZN}(?:(?:、|及|和|或|至)第?{_ZN})*)(?P<unit>[條款段部])(?P<sub>(?:\(\w{{1,5}}\))*)|附表(?P<sch>{_ZN})",
    re.I,
)
DRAFT_RE = re.compile(
    r"\b(?:draft\s+version|version|draft|v\.?)\s*(\d{1,2}(?:\.\d{1,2})?)\b(?!\s*(?:%|per|days?|months?))|第(\d{1,2}(?:\.\d{1,2})?)[版稿]",
    re.I,
)
_CAPITAL = r"[A-Z][A-Za-z0-9'&.-]*"
CASE_RE = re.compile(
    rf"(?P<a>(?:{_CAPITAL}\s+){{1,8}})v\.?\s+(?P<b>{_CAPITAL}(?:\s+{_CAPITAL}){{0,3}})|\b(?:Re|In re)\s+(?P<re>{_CAPITAL}(?:\s+{_CAPITAL}){{0,3}})"
)
CASE_ZH_RE = re.compile(r"([\u4e00-\u9fff][\u4e00-\u9fff])(?<![起上投申控告勝敗])訴([\u4e00-\u9fff]{2})[\u4e00-\u9fff]{0,10}案")
LAW_NAME_RE = re.compile(r"(?P<name>(?:(?:[A-Z][\w'-]*|\([^()]{1,60}\)|of|and|the|for|to)\s+){1,14})(?P<what>Ordinance|Act)\b")
_PLAIN_WORDS = {
    "the",
    "this",
    "that",
    "an",
    "a",
    "under",
    "in",
    "by",
    "and",
    "of",
    "for",
    "to",
    "said",
    "see",
    "both",
    "hong",
    "kong",
    "re",
    "ltd",
    "ltd.",
    "limited",
    "co",
    "co.",
    "company",
    "inc",
    "inc.",
}
_KIND = {"se": "s", "s": "s", "ss": "s", "s.": "s", "cl": "clause", "ar": "art", "pa": "para", "sc": "Sch", "pt": "Pt"}


def without_names(text):
    """The text without the numbers that name a place or a paper: what is left is compared as values (values.py)."""
    for rx in (REPORT_RE, CAP_RE, PLACE_RE, DRAFT_RE):
        text = rx.sub(" | ", text)
    return text


def place_numbers(m):
    """(kind, [(number, sub-numbers)]) of one match of PLACE_RE."""
    if m["word"]:
        word = m["word"].lower()
        kind, listed = "Pt" if word.startswith("part") else _KIND[word[:2]], m["list"]
    else:
        kind, listed = ("Sch", m["sch"]) if m["sch"] else ({"條": "條", "部": "Pt"}.get(m["unit"], "para"), m["zh"] + (m["sub"] or ""))
    return kind, [
        (n[1].upper() if n[1][0].isdigit() else str(chinese_int(n[1])), re.findall(r"\(\w+\)", n[2]))
        for n in re.finditer(
            r"(?<![\w(])(\d+(?:\.\d+)*[A-Za-z]{0,3}|[一二三四五六七八九十百]+)((?:\(\w+\))*)", re.sub(r"[及和或至、第]", " ", listed)
        )
    ]


def _places(text):
    """(kind, number, sub-numbers, words) of every section, clause, article, paragraph, schedule and part."""
    for m in PLACE_RE.finditer(text):
        kind, numbers = place_numbers(m)
        for number, subs in numbers:
            yield kind, number, subs, m.group(0)


def _own_places(src):
    if src["kind"] != "authority":
        clause = src.get("clause") or ""
        if "para." not in clause:
            return {k: clause for k in ("clause", "s", "art", "para", "條")} if clause else {}
        where = clause.replace("Schedule", "Sch.")
    else:
        where = src.get("section", "")
    own = dict(re.findall(r"\b(s|art|para|Sch|Pt)\. ?([\w.]+)", where))
    return own | ({"條": own.get("s") or own.get("art")} if own.get("s") or own.get("art") else {})


def _laws(text):
    """(chapters named by number or by name, names of laws that we do not know)"""
    caps, unknown = {m[1] or m[2] for m in CAP_RE.finditer(text)}, []
    for m in LAW_NAME_RE.finditer(text):
        whole = m.group(0).lower()
        known = {cap for name, cap in ORDINANCE_NAME_TO_CAP.items() if name in whole}
        words = m["name"].split()
        while words and words[0].lower() in _PLAIN_WORDS:
            words.pop(0)
        if known and m["what"] == "Ordinance":
            caps |= known
        elif words:
            unknown.append(" ".join([*words, m["what"]]))
    for m in re.finditer("條例", text):
        before = text[: m.end()]
        known = [cap for name, cap in ORDINANCE_NAME_TO_CAP.items() if before.endswith(name if name.endswith("條例") else name + ")條例")]
        if known:
            caps.add(known[0])
        elif m.start() and re.match(r"[\u4e00-\u9fff)]", before[-3]) and before[-3] not in "本該此據關述的例何各及與和在章於由按依":
            unknown.append(re.search(r"[\u4e00-\u9fff()]{1,16}$", before).group(0))
    return caps, unknown


def _case_words(text):
    """The names in "Alpha Ltd v Omega Ltd" that must be there: every word before the v, and the first one after it."""

    def named(s):
        return [w.strip(".,'").removesuffix("'s") for w in s.split() if w.lower() not in _PLAIN_WORDS]

    text = re.sub(r"(?<=[A-Za-z.])訴(?=[A-Z])", " v ", text)
    for m in CASE_RE.finditer(text):
        yield m.group(0).strip(), named(m["re"])[:1] if m["re"] else named(m["a"]) + named(m["b"])[:1]
    for m in CASE_ZH_RE.finditer(text):
        yield m.group(0), [m[1], m[2]]


# ---- questions that reach beyond the open matter ------------------------------------------------------------------------
_MANY = r"(?:matters|clients|cases|disputes|deals|files|transactions)"
_ONE = r"(?:matter|client|case|dispute|deal|file|transaction)s?"
_FIRM = r"(?:the|our|this|whole|entire) (?:law )?firm"
# "a settlement of all matters between the parties" is about the paper
_IN_THE_PAPER = r"(?!\s+(?:between|arising|in dispute|relating|related|connected|concerning|referred|under|set out|covered|mentioned|contemplated|in (?:the|this|that) (?:agreement|contract|deed|letter|lease|licence)))"
_BEYOND = [
    re.compile(p, re.I)
    for p in (
        r"\bfirm-?\s?wide\b",
        rf"\b{_FIRM}\b.*\b{_MANY}\b|\b{_MANY}\b.*\b{_FIRM}\b|\b(?:which|what|any|every|each|another)\s+(?:other\s+)?{_ONE}\b.*\b{_FIRM}\b",
        rf"\b(?:all|any|each|every|other|across|among|which|how many|most|rest)\s+(?:of\s+)?(?:our|your)\s+(?:other\s+)?{_MANY}\b|\bour\s+other\s+{_ONE}\b",
        rf"\b(?:how many|which|what|all|other)\s+(?:the\s+)?(?:other\s+)?{_MANY}\s+(?:that\s+)?(?:(?:do|did|have|are)\s+)?(?:we|you)\b",
        rf"\b(?:across|amongst?)\s+(?:all|every|other|different|several)\s+(?:the\s+)?(?:other\s+)?{_ONE}\b{_IN_THE_PAPER}",
        rf"\b(?:total|sum|average|median|highest|lowest|largest|smallest|rank)\b.*\ball\s+(?:the\s+)?(?:other\s+)?{_MANY}\b{_IN_THE_PAPER}",
    )
]
_BEYOND_UNLESS_PAPER = [
    re.compile(p, re.I)
    for p in (
        rf"\b(?:every|each|all)\s+(?:of\s+the\s+|the\s+)?(?:other\s+)?clients?\b|\bother\s+clients?\b|\b(?:(?<!any )other\s+{_MANY}|another\s+{_ONE})\b{_IN_THE_PAPER}",
    )
]
_PAPER_RE = re.compile(
    r"\b(?:clauses?|agreements?|contracts?|deed|lease|licen[cs]e|cap\.|section|schedule|ordinance|parties)\b|協議|合約|條款|條例|雙方|訂約|第.{1,6}條",
    re.I,
)
_ZH_THINGS = "(?:客戶|客户|案件|個案|案子|檔案|交易|糾紛)"
_BEYOND_ZH = re.compile(rf"(?<!對方)(?:本所|全所|律師行|律師樓|事務所).*(?:所有|全部|各|其他|多少|幾|哪|合計|平均|最高|最低).*{_ZH_THINGS}")
_BEYOND_ZH_UNLESS_PAPER = re.compile(rf"(?:所有|全部|其他|其它|其餘|另一|另外|別的|各|每一?)(?:的|一)?[個宗名位]?{_ZH_THINGS}")
_MATTER_NUMBER_RE = re.compile(r"\b[A-Z]-\d{4}-\d{3}\b", re.I)


def beyond_the_matter(question, matter):
    """True for a question about the whole firm, all clients or other matters. The search only sees the open matter, so its
    figure would be shown as that of the firm."""
    q = norm(question).replace("’", "'")
    if any(m.group(0).upper() != matter.upper() for m in _MATTER_NUMBER_RE.finditer(q)):
        return True
    if any(rx.search(q) for rx in (*_BEYOND, _BEYOND_ZH)):
        return True
    return not _PAPER_RE.search(q) and any(rx.search(q) for rx in (*_BEYOND_UNLESS_PAPER, _BEYOND_ZH_UNLESS_PAPER))


def named_cases(text, held):
    """The numbers of the held cases that a text names. `held` is {number: "Alpha Ltd v Omega Ltd"}. Without a "v", the first two
    words of the name are enough, as in "the Victoria Peak case"."""
    text, pairs = norm(text), [words for _, words in _case_words(norm(text))]
    out = set()
    for number, name in held.items():
        whole = [w for _, words in _case_words(name) for w in words]
        if pairs:  # "Does Alpha Ltd v Omega" starts with a word that is not part of the name
            fits = any(set(words[i:]) <= set(whole) and words[-1:] == whole[-1:] for words in pairs for i in range(len(words) - 1))
        else:
            fits = len(whole) > 2 and re.search(rf"\b{re.escape(whole[0])}\s+{re.escape(whole[1])}\b", text, re.I)
        if fits:
            out.add(number)
    return out


def sections(label):
    """The section or article numbers that the label of a law passage names, such as "s. 465"."""
    return {n.upper() for k, n in re.findall(r"\b(s|art)\. ?([\w.]+)", label)}


def not_held(question, held, cases, papers=()):
    """The laws, sections and cases that a question names and that we do not hold. `held` is {chapter or citation: its section
    numbers}, `cases` is {citation: name}. What the papers of the matter name themselves, such as their own dispute, does not count."""
    q, tight, mine = norm(question), lambda s: re.sub(r"\s", "", s), norm(" ".join(papers))
    caps, unknown = _laws(q)
    known = {tight(k): v for k, v in held.items()}
    bad = [f"Cap. {c}" for c in sorted(caps) if c not in known] + [n for n in unknown if n not in mine]
    cites = [m.group(0) for m in REPORT_RE.finditer(q)]
    bad += [c for c in cites if tight(c) not in known]
    if not cites:
        bad += [raw for raw, words in _case_words(q) if not named_cases(raw, cases) and not all(w in mine for w in words)]
    named = [c for c in caps if c in known]
    for kind, n, _, raw in _places(q):  # a number with a point, or one that a paper of the matter has, is a clause
        if (
            kind in ("s", "條", "art")
            and not any(n in known[c] for c in named or known)
            and (named or "." not in n and raw.lower() not in mine.lower())
        ):
            bad.append(raw)
    return bad


def foreign(claim, quote, src, laws=()):
    """The names in the claim that do not belong to the quoted source. `laws` are the chapters and citations that we hold.
    `claim` and `quote` went through `norm`."""
    label = norm(src.get("label", ""))
    text = norm(src["parent"][len(src.get("label", "")) :])
    law, bad = src["kind"] == "authority", []

    def tight(s):
        return re.sub(r"\s", "", s)

    held = {tight(x) for x in laws}
    own_law = tight(str(src.get("cap", ""))) if law else ""
    quoted_caps, quoted_names = _laws(quote)
    caps, unknown = _laws(claim)
    bad += [f"Cap. {c}" for c in sorted(caps) if c != own_law and not (c in quoted_caps and (law or c in held))]
    bad += [n for n in unknown if not (law and any(n in q for q in quoted_names))]

    cites = {tight(m.group(0)) for m in REPORT_RE.finditer(quote)}
    bad += [
        m.group(0)
        for m in REPORT_RE.finditer(claim)
        if tight(m.group(0)) != own_law and not (tight(m.group(0)) in cites and tight(m.group(0)) in held)
    ]
    # the parties of the matter's own dispute may be named, but never on the word of the other side
    known = (
        label + (" " + quote if law or cites & held else "") + (" " + text if not law and src.get("author") in ("ours", "neither") else "")
    )
    bad += [
        raw for raw, words in _case_words(claim) if not all(re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![a-z])", known, re.I) for w in words)
    ]

    own, quoted = _own_places(src), list(_places(quote))

    def like(a, b):
        return a == b or "條" in (a, b) and {a, b} & {"s", "art", "clause"}

    for kind, n, subs, raw in _places(claim):
        mine = own.get(kind, "").upper()
        if mine and (mine == n or mine.startswith(n + ".")) and all(x in text for x in subs):
            continue
        if not any(n == qn and like(kind, qk) and set(subs) <= set(qsubs) for qk, qn, qsubs, _ in quoted):
            bad.append(raw)
    drafts = {float(m[1] or m[2]) for m in DRAFT_RE.finditer(quote)} | ({float(src.get("paper_version") or 0)} if not law else set())
    bad += [m.group(0) for m in DRAFT_RE.finditer(claim) if float(m[1] or m[2]) not in drafts]
    return list(dict.fromkeys(bad))
