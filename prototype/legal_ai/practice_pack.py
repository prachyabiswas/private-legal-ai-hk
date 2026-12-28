"""What a team learns from its closed matters, without any fact of a client (R1, R2)."""

import json
import re
import unicodedata

from .ingest import norm
from .values import read

# ---- the check of a style note (F16). A note or a habit may hold no fact of a client -------------------------------------
AMOUNT, PERCENT, DATE, PARTY, COMPANY, COPIED = (
    "amount",
    "percentage",
    "date",
    "name of a party",
    "name of a company",
    "words copied from a file",
)
WORDS, CHARACTERS = 8, 15  # so many in a row that also stand in a file of the matter are a copy
_AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+|\d{5,}")
_BIG_RE = re.compile(r"hundred|thousand|million|billion|[百千萬万億亿]", re.I)
_COMPANY_RE = re.compile(
    r"(?:(?:[A-Z][\w&'’.-]*|&|and|of)\s+){0,5}[A-Z][\w&'’.-]*\s+(?:\(\w[\w\s.]*\)\s*)?(?:Co\.?,?\s+)?(?:Limited|LIMITED|Ltd\b\.?|LTD\b\.?)"
    r"|[A-Za-z][\w&'’.-]*\s+ltd\b\.?|[\u4e00-\u9fff]{0,8}有限公司"
)
_TITLES = "mr mrs ms miss dr prof professor captain capt sir madam".split()
_GENERIC = set(_TITLES + "limited ltd co company holdings holding group international hong kong hk inc llp plc the and of for".split())
_GENERIC_ZH_RE = re.compile(r"股份有限公司|有限公司|公司|控股|集團|國際|香港|先生|女士|小姐|太太")
_SMALL = 3  # a shorter word of a name, such as "Ka", is not looked for alone


class NoteRefused(ValueError):
    """The message holds no text of the note. `found` has the words for the partner: [(rule, words)]."""

    def __init__(self, found):
        super().__init__(f"this note cannot be used: {', '.join(rules(found))}")
        self.found = found


def rules(found):
    return list(dict.fromkeys(rule for rule, _ in found))


def _names(party):
    """(English forms, Chinese forms) of one party, the short ones too: Acme for Acme Holdings Limited, 劉女士 for 劉小芳."""
    words = [w for w in re.findall(r"[A-Za-z][\w'’-]*", norm(party.get("name") or "")) if w.lower() not in _GENERIC]
    english = [norm(party["name"])] * bool(party.get("name")) + [" ".join(words)] * bool(words) + [w for w in words if len(w) >= _SMALL]
    zh = re.sub(r"[^\u4e00-\u9fff]", "", party.get("name_zh") or "")
    core = _GENERIC_ZH_RE.sub("", zh)
    chinese = [zh, core] + ([core[:2]] if len(core) >= 4 else [])
    if core == zh and 2 <= len(zh) <= 4:  # a person
        chinese += [zh[1:]] * (len(zh) == 3) + [
            f"{first}{title}"
            for first in {zh[:1], zh[:2] if len(zh) == 4 else zh[:1]}
            for title in ("先生", "女士", "小姐", "太太", "生", "氏")
        ]
    return english, [z for z in chinese if len(z) >= 2]


def _party_words(text, parties):
    for party in parties:
        english, chinese = _names(party)
        for form in english:  # one word of a name alone counts only with a capital letter: "Fern" but not "fern"
            alone = " " not in form
            for m in re.finditer(rf"(?<![A-Za-z]){re.escape(form)}(?![A-Za-z])", text, re.I):
                if not alone or m.group(0)[0].isupper():
                    yield m.group(0)
        for form in chinese:
            if form in text:
                yield form


def _runs(units, known, size):
    """The longest pieces of `units` in which every `size` in a row also stand in a file."""
    hit, i, out = [tuple(units[i : i + size]) in known for i in range(len(units) - size + 1)], 0, []
    while i < len(hit):
        if hit[i]:
            end = i
            while end + 1 < len(hit) and hit[end + 1]:
                end += 1
            out.append((i, end + size))
            i = end
        i += 1
    return out


def _grams(units, size):
    return {tuple(units[i : i + size]) for i in range(len(units) - size + 1)}


_WORD_RE, _ZH_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?"), re.compile(r"[\u4e00-\u9fff]")


def _copied(text, files):
    """Line breaks, commas and capital letters do not hide a copy."""
    for rx, size in ((_WORD_RE, WORDS), (_ZH_RE, CHARACTERS)):
        known = set().union(*(_grams([w.lower() for w in rx.findall(norm(f))], size) for f in files)) if files else set()
        at = list(rx.finditer(text))
        for a, b in _runs([m.group(0).lower() for m in at], known, size):
            yield text[at[a].start() : at[b - 1].end()]


def problems(text, parties=(), files=()):
    """[(rule, words)]: what in this text could be a fact of the client. Empty if it is about style only."""
    text, found = norm(text), []
    for v in read(text):
        year = v.kind == "number" and 1900 <= v.value <= 2100 and re.fullmatch(r"\d{4}", v.raw)
        if v.kind == "date" or year:
            found.append((DATE, v.raw))
        elif v.kind == "percent":
            found.append((PERCENT, v.raw))
        elif v.kind == "money" or v.kind == "number" and v.value >= 1000 or v.kind == "?" and _BIG_RE.search(v.raw):
            found.append((AMOUNT, v.raw))
    found += [(AMOUNT, m.group(0)) for m in _AMOUNT_RE.finditer(text) if not any(m.group(0) in w for _, w in found)]
    company = [(COMPANY, m.group(0).strip()) for m in _COMPANY_RE.finditer(text)]
    party = list(dict.fromkeys(_party_words(text, parties)))
    party = [w for w in party if not any(w != other and w in other for other in party)]
    return list(dict.fromkeys(found + [(PARTY, w) for w in party] + company + [(COPIED, w) for w in _copied(text, files)]))


# ---- the practice pack of a team (F23) ----------------------------------------------------------------------------------
# Code reads each closed matter once and keeps only its habits, under the key of that matter. The pack is worked out from the
# habits whenever it is needed, and never written to the disk. The model reads nothing of this.
LEARNER = "1"  # changes with the rules below. The closed files are then read again
TERMS = 6  # so many go into one prompt
_ZH = r"\u4e00-\u9fff"
_HEADING_RE = re.compile(rf"([A-Z][A-Za-z ]{{1,30}}|[{_ZH}]{{1,8}})[:：]")
_TERM_RE = re.compile(rf"([A-Za-z][A-Za-z'’ -]*?)\s*[(（]([{_ZH}]{{2,12}})[)）]")
_STOP = set(
    """a an the and or but nor if so as at by for from on to with under before after between until is are was were be been has have had holds hold
 gives give asks ask allows allow says say this that these those its their his her any every each only no not all some one two both into about against""".split()
)

ROLES = {  # the words for the parties come from this list only, so that no name can come in
    "buyer": ("Buyer Purchaser", "買方 買家"),
    "seller": ("Seller Sellers Vendor Vendors", "賣方 賣家"),
    "claimant": ("Claimant Plaintiff", "申索人 原告"),
    "respondent": ("Respondent Defendant", "答辯人 被告"),
    "applicant": ("Applicant", "申請人"),
    "opponent": ("Opponent", "反對人"),
    "employer": ("Employer", "僱主"),
    "employee": ("Employee", "僱員"),
    "licensor": ("Licensor", "特許人"),
    "licensee": ("Licensee", "獲特許人"),
    "landlord": ("Landlord Lessor", "業主"),
    "tenant": ("Tenant Lessee", "租客 租戶"),
    "lender": ("Lender", "貸款人"),
    "borrower": ("Borrower", "借款人"),
}
DATES = {
    "en": {
        "year-month-day in figures": r"\b\d{4}-\d{2}-\d{2}\b",
        "day, month as a word, year": r"\b\d{1,2} [A-Z][a-z]+ \d{4}\b",
        "month as a word, day, year": r"\b[A-Z][a-z]+ \d{1,2}, \d{4}\b",
        "day/month/year in figures": r"\b\d{1,2}/\d{1,2}/\d{4}\b",
    },
    "zh": {
        "年月日 with figures": r"\d{4}年\d{1,2}月\d{1,2}日",
        "年月日 with Chinese numerals": rf"[〇零一二三四五六七八九]{{4}}年[{_ZH}]{{1,3}}月[{_ZH}]{{1,3}}日",
        "year-month-day in figures": r"\d{4}-\d{2}-\d{2}",
    },
}
AMOUNTS = {
    "en": {
        "HK$ and all the figures, with commas": r"HK\$\d{1,3}(?:,\d{3})+(?! ?(?:million|m)\b)",
        "HK$ and a short number with a word": r"HK\$\d[\d.]* ?(?:million|billion|m)\b",
    },
    "zh": {
        "港幣 and 元 around all the figures, with commas": r"港幣\d{1,3}(?:,\d{3})+元",
        "港幣 and 元 around a short number with 萬 or 億": r"港幣[\d.,]+[萬億]元",
        "HK$ and all the figures, with commas": r"HK\$\d{1,3}(?:,\d{3})+",
    },
}


def _clients(parties):
    """Every form of the names of the clients. Two matters with one of them in common count as one client."""
    out = set()
    for p in parties:
        if "client" in p["role"].lower() or p is parties[0] and not any("client" in q["role"].lower() for q in parties):
            words = [w.lower() for w in re.findall(r"[A-Za-z][\w'’-]*", norm(p.get("name") or "")) if w.lower() not in _GENERIC]
            out |= {" ".join(words) or norm(p.get("name") or "").lower(), _GENERIC_ZH_RE.sub("", p.get("name_zh") or "")}
    return sorted(out - {""})


def _most(count):
    """The most frequent one. The first in the alphabet if two are equal, so that the same files always give the same habits."""
    return min(count, key=lambda v: (-count[v], v)) if any(count.values()) else None


def learn(parties, texts):
    """{"clients": [...], "habits": [[what, slot, value]]} of one closed matter. A habit that could hold a fact of the client is left out."""
    found, notes = set(), {"en": [], "zh": []}
    for text in texts:
        lines = [x.strip() for x in unicodedata.normalize("NFC", text).strip().splitlines()]
        kind, lang, body = (
            lines[0],
            "zh" if _ZH_RE.search(lines[0]) else "en",
            "\n".join(lines[2:]),
        )  # the second line is the stamp of the paper, with its date
        notes[lang].append(body)
        headings = list(dict.fromkeys(m[1] for x in lines[1:] if (m := _HEADING_RE.match(x))))
        if headings and len(kind) <= 40:
            found.add(("headings", kind, ", ".join(headings)))
        for m in _TERM_RE.finditer(body):
            words = []
            for w in reversed(m[1].split()):
                if w.lower() in _STOP or len(words) == 5:
                    break
                words.insert(0, w)
            while words and words[0].lower() in ("of", "in"):
                words.pop(0)
            if words:
                found.add(("term", m[2], " ".join(words)))
    for lang, bodies in notes.items():
        text = "\n".join(bodies)
        for role, forms in ROLES.items():
            count = (
                {f"the {w}": len(re.findall(rf"\b[Tt]he {w}\b", text)) for w in forms[0].split()}
                if lang == "en"
                else {w: text.count(w) for w in forms[1].split()}
            )
            if word := _most(count):
                found.add(("party", f"{role} {lang}", word))
        for what, forms in (("dates", DATES), ("amounts", AMOUNTS)):
            if form := _most({name: len(re.findall(rx, text)) for name, rx in forms[lang].items()}):
                found.add((what, lang, form))
    # the check of F16, with the words as they stand in the file. The other habits come from the fixed lists above
    kept = {
        h
        for h in found
        if h[0] not in ("headings", "term") or not problems(f"{h[1]}: {h[2]}" if h[0] == "headings" else f"{h[2]} ({h[1]})", parties, texts)
    }
    return {"clients": _clients(parties), "habits": sorted([a, b, c.lower() if a == "term" else c] for a, b, c in kept)}


def _enough(matters, clients):
    """Two matters without any client in common, so that nothing can come from one client alone."""
    groups = [set(clients[m]) for m in matters]
    return any(a.isdisjoint(b) for i, a in enumerate(groups) for b in groups[i + 1 :])


def _winners(shown, clients):
    """shown: {(slot, value): matters}. One value for each slot: the one that most matters show, then the longest, then by the alphabet."""
    best = {}
    for (slot, value), matters in shown.items():
        if _enough(matters, clients):
            rank = (-len(matters), -len(value), value)
            if slot not in best or rank < best[slot][0]:
                best[slot] = rank, matters
    return {slot: (rank[2], matters) for slot, (rank, matters) in best.items()}


def pack(matters):
    """matters: {number: what learn() gave}. The items of the pack, always in the same order. It depends on nothing else, so the pack
    after a withdrawal is the pack that was made without that matter."""
    shown, clients = {}, {m: h["clients"] for m, h in matters.items()}
    for m, h in matters.items():
        for what, slot, value in h["habits"]:
            words = value.split()  # "sole warranty" and "warranty" have "warranty" in common
            ends = [value] if what != "term" else [" ".join(words[i:]) for i in range(len(words)) if words[i] not in ("of", "in")]
            for end in ends:
                shown.setdefault(what, {}).setdefault((slot, end), set()).add(m)
    items = []
    for what, values in shown.items():
        won = _winners(values, clients)
        if what == "term":  # one Chinese term for each English one
            won = {
                en: (f"{en} ({zh})", who) for en, (zh, who) in _winners({(en, zh): who for zh, (en, who) in won.items()}, clients).items()
            }
        items += [{"what": what, "slot": slot, "value": value, "matters": len(who)} for slot, (value, who) in won.items()]
    return sorted(items, key=lambda i: (i["what"], i["slot"], i["value"]))


def pack_bytes(items):
    return json.dumps([{k: i[k] for k in ("what", "slot", "value", "matters")} for i in items], ensure_ascii=False, sort_keys=True).encode()


def key_of(item):
    """The item without the number of matters behind it. This is what a partner approves, and what the log can compare later."""
    return json.dumps([item["what"], item["slot"], item["value"]], ensure_ascii=False)


def fitting(items, question, texts, lang):
    """What of the pack goes into the prompt: the words for the parties that this question or its passages are about, in the language
    of the question, and the terms that stand there. First those of the question."""
    asked = norm(question).lower()
    there = asked + "\n" + "\n".join(norm(t) for t in texts).lower()

    def stands(word, text):
        return word in text if _ZH_RE.search(word) else re.search(rf"\b{re.escape(word)}s?\b", text) is not None

    party = [
        i
        for i in items
        if i["what"] == "party"
        and i["slot"].endswith(lang)
        and any(stands(w.lower(), there) for forms in ROLES[i["slot"].split()[0]] for w in forms.split())
    ]

    def halves(i):
        return re.fullmatch(r"(.+) \((.+)\)", i["value"]).groups()

    terms = [i for i in items if i["what"] == "term" and any(stands(w, there) for w in halves(i))]
    return party + sorted(terms, key=lambda i: not any(stands(w, asked) for w in halves(i)))[:TERMS]


NAMES = "If the question asks for a name, give the name."  # a note may say "never the party names"


def as_style(items):
    """The lines for the model."""
    party, terms = ([i["value"] for i in items if i["what"] == what] for what in ("party", "term"))
    return ([f"Words of the team for the parties: {', '.join(party)}."] if party else []) + (
        [f"Terms of the team: {'; '.join(terms)}."] if terms else []
    )
