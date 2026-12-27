"""What a team learns from its closed matters, without any fact of a client (R1, R2)."""
import re

from .ingest import norm
from .values import read

# ---- the check of a style note (F16). A note or a habit may hold no fact of a client -------------------------------------
AMOUNT, PERCENT, DATE, PARTY, COMPANY, COPIED = "amount", "percentage", "date", "name of a party", "name of a company", "words copied from a file"
WORDS, CHARACTERS = 8, 15           # so many in a row that also stand in a file of the matter are a copy
_AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+|\d{5,}")
_BIG_RE = re.compile(r"hundred|thousand|million|billion|[百千萬万億亿]", re.I)
_COMPANY_RE = re.compile(r"(?:(?:[A-Z][\w&'’.-]*|&|and|of)\s+){0,5}[A-Z][\w&'’.-]*\s+(?:\(\w[\w\s.]*\)\s*)?(?:Co\.?,?\s+)?(?:Limited|LIMITED|Ltd\b\.?|LTD\b\.?)"
                         r"|[A-Za-z][\w&'’.-]*\s+ltd\b\.?|[\u4e00-\u9fff]{0,8}有限公司")
_TITLES = "mr mrs ms miss dr prof professor captain capt sir madam".split()
_GENERIC = set(_TITLES + "limited ltd co company holdings holding group international hong kong hk inc llp plc the and of for".split())
_GENERIC_ZH_RE = re.compile(r"股份有限公司|有限公司|公司|控股|集團|國際|香港|先生|女士|小姐|太太")
_SMALL = 3                          # a shorter word of a name, such as "Ka", is not looked for alone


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
    if core == zh and 2 <= len(zh) <= 4:        # a person
        chinese += [zh[1:]] * (len(zh) == 3) + [f"{first}{title}" for first in {zh[:1], zh[:2] if len(zh) == 4 else zh[:1]} for title in ("先生", "女士", "小姐", "太太", "生", "氏")]
    return english, [z for z in chinese if len(z) >= 2]


def _party_words(text, parties):
    for party in parties:
        english, chinese = _names(party)
        for form in english:      # one word of a name alone counts only with a capital letter: "Fern" but not "fern"
            alone = " " not in form
            for m in re.finditer(rf"(?<![A-Za-z]){re.escape(form)}(?![A-Za-z])", text, re.I):
                if not alone or m.group(0)[0].isupper():
                    yield m.group(0)
        for form in chinese:
            if form in text:
                yield form


def _runs(units, known, size):
    """The longest pieces of `units` in which every `size` in a row also stand in a file."""
    hit, i, out = [tuple(units[i:i + size]) in known for i in range(len(units) - size + 1)], 0, []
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
    return {tuple(units[i:i + size]) for i in range(len(units) - size + 1)}


_WORD_RE, _ZH_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?"), re.compile(r"[\u4e00-\u9fff]")


def _copied(text, files):
    """Line breaks, commas and capital letters do not hide a copy."""
    for rx, size in ((_WORD_RE, WORDS), (_ZH_RE, CHARACTERS)):
        known = set().union(*(_grams([w.lower() for w in rx.findall(norm(f))], size) for f in files)) if files else set()
        at = list(rx.finditer(text))
        for a, b in _runs([m.group(0).lower() for m in at], known, size):
            yield text[at[a].start():at[b - 1].end()]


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
