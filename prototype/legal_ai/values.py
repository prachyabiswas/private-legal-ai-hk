"""Reads the amounts, percentages, dates, time limits and other numbers in a text, in English and in Chinese, and compares
their values. HK$88 million, HK$88,000,000 and 港幣八千八百萬元 are one amount. 十九日 and 19 days are one time limit.

A number that the code cannot read never matches, so a claim that holds one is dropped (PRD section 3, rule 2).
The model may not calculate either: 10% of a price is not in a quote that says 10%.
"""

import difflib
import re
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from .ingest import DIGIT_VALUE, MONTHS, SMALL_UNIT, chinese_int


class Value(NamedTuple):
    kind: str  # money, percent, date, time, days, workdays, months, hours, minutes, number, year, or ? if it cannot be read
    value: object
    raw: str


_WORDS = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
_WORDS |= {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALE = {"hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9, "mn": 10**6, "bn": 10**9, "m": 10**6, "k": 10**3}
_BIG = {"萬": 10**4, "万": 10**4, "億": 10**8, "亿": 10**8}

_W = "|".join(sorted([*_WORDS, "hundred", "thousand", "million", "billion"], key=len, reverse=True))
_ENGLISH = rf"\b(?:{_W})(?:(?:[\s-]+|(?<=hundred)\s+and\s+|(?<=thousand)\s+and\s+|(?<=million)\s+and\s+)(?:{_W})){{0,15}}\b"
_C = "".join([*DIGIT_VALUE, *SMALL_UNIT, *_BIG])
_DIGITS = rf"[{_C}\d](?:[{_C}\d]|[,.點](?=[{_C}\d])){{0,30}}"  # a limit, or a hostile text of 4,000 digits takes half a minute
NUM = rf"(?:{_ENGLISH}|{_DIGITS}(?:\s*(?:hundred|thousand|million|billion|mn|bn)\b)?)"
PAIR = rf"(?P<a>{NUM})(?:\s*\(\s*(?P<b>{NUM})\s*\))?"  # "two (2)"

_ABBR = {m[:3]: i for m, i in MONTHS.items()} | {"Sept": 9}
_MONTH = "(?:" + "|".join([*MONTHS, *sorted(_ABBR, key=len, reverse=True)]) + r")\b\.?"
_TITLE = "(?:" + "|".join(x for m in [*MONTHS, *sorted(_ABBR, key=len, reverse=True)] for x in (m, m.upper())) + r")\b\.?"
_CD = f"[{''.join(DIGIT_VALUE)}\\d]"
_CN = f"[{''.join(DIGIT_VALUE)}十\\d]"
_DAY = r"(?P<d>\d{1,2})(?:st|nd|rd|th)?"

DATES = [
    re.compile(p, f)
    for p, f in [
        (rf"\b{_DAY}(?:\s+day)?(?:\s+of)?\s+(?P<m>{_MONTH}),?\s+(?P<y>\d{{4}})\b", re.I),
        (rf"\b(?P<m>{_MONTH})\s+{_DAY},?\s+(?P<y>\d{{4}})\b", re.I),
        (rf"(?P<y>{_CD}{{4}})年(?P<m>{_CN}{{1,3}})月(?P<d>{_CN}{{1,3}})[日號号]", 0),
        (r"\b(?P<y>(?:19|20)\d\d)[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})\b", 0),
        (r"\b(?P<d>\d{1,2})[-/.](?P<m>\d{1,2})[-/.](?P<y>(?:19|20)\d\d)\b", 0),
        (rf"\b(?P<m>{_MONTH}),?\s+(?P<y>(?:19|20)\d\d)\b", re.I),
        (rf"(?P<y>{_CD}{{4}})年(?P<m>{_CN}{{1,3}})月", 0),
        (rf"\b{_DAY}(?:\s+of)?\s+(?P<m>{_TITLE})", 0),
        (rf"\b(?P<m>{_TITLE})\s+{_DAY}\b(?![,.]?\d)", 0),
        (rf"(?P<m>{_CN}{{1,3}})月(?P<d>{_CN}{{1,3}})[日號号]", 0),
        (rf"(?P<y>{_CD}{{4}})年", 0),
        (rf"(?<![{_C}\d個])(?P<m>{_CN}{{1,2}})月", 0),
        (rf"\b(?P<m>(?!May\b){_TITLE})", 0),
    ]
]
SCANNED_DATE_RE = re.compile(r"\b(?P<d>\d{1,2})\s+(?P<m>[A-Za-z0-9]{6,10})\s+(?P<y>\d{4})\b")  # "30 Septernber 2025"
TIMES = [
    re.compile(p, re.I)
    for p in [
        r"\b(?P<h>\d{1,2})(?:[:.](?P<min>\d\d))?\s*(?P<half>[ap])\.?m\b\.?",
        r"\b(?P<h>\d{1,2}):(?P<min>\d\d)\b(?!:)",
        rf"(?P<half>上午|下午|晚上)(?P<h>{_CN}{{1,3}})[時点點](?:(?P<min>{_CN}{{1,3}})分)?",
        rf"(?P<half>)(?P<h>{_CN}{{1,3}})[時点點](?P<min>{_CN}{{1,3}})分",
    ]
]
PERCENTS = [re.compile(rf"百分之(?P<a>{NUM})(?P<b>)"), re.compile(rf"{PAIR}\s*(?:%|per\s?cent\b|percent\b)", re.I)]
_UNITS = [
    ("workdays", 1, r"(?:business|working)[\s-]+days?\b|個?(?:工作|營業)[日天]"),
    ("days", 1, r"days?\b|[日天]"),
    ("days", 7, r"weeks?\b|個?(?:星期|禮拜)|[週周]"),
    ("months", 1, r"months?\b|個(?:曆|公曆)?月"),
    ("months", 12, r"years?\b|年"),
    ("hours", 1, r"hours?\b|個?小時"),
    ("minutes", 1, r"minutes?\b|分鐘"),
]
DURATIONS = [
    (k, f, re.compile(rf"{PAIR}[\s-]*(?:(?:full|clear|calendar|consecutive|further|additional|more)\s+)*(?:{u})", re.I))
    for k, f, u in _UNITS
]
_CURRENCY = {
    "HKD": r"HK\$|HKD|港幣|港币|港元|Hong Kong dollars?|HK dollars?",
    "USD": r"US\$|USD|美元|美金|US dollars?",
    "CNY": r"RMB|CNY|人民幣|¥",
    "GBP": r"£|GBP|英鎊",
    "EUR": r"€|EUR|歐元",
    None: r"\$|dollars?|元|圓",
}
_CUR = "|".join(c for c in _CURRENCY.values())
MONEY = [
    re.compile(rf"(?P<cur>{_CUR})\s*(?P<a>{NUM})(?P<short>(?:m|k|bn)\b)?(?:\s*(?:{_CUR}))?", re.I),
    re.compile(rf"(?P<a>{NUM})(?P<short>)\s*(?P<cur>{_CUR})", re.I),
]
# a half, a dozen and so on cannot be read. They match only the same words
STRANGE_RE = re.compile(
    rf"(?:{NUM}\s+)?(?:\band a half\b|\bhalf an?\b|\bdozens?\b|\bfortnights?\b|\bdecades?\b)(?:\s+\w+)?|(?:{_DIGITS})?(?:年半|個月半|個半|半[年個天日])",
    re.I,
)
CLASSIFIER = "[個间間套名人次項项宗類类份封號号倍頁页股輛架幅盒箱件張张歲岁位階成艘]"
PLAIN_RE = re.compile(rf"(?P<c>{_DIGITS})(?={CLASSIFIER})|(?P<a>{NUM})", re.I)


def _chinese(s):
    for unit, size in (("億", 10**8), ("亿", 10**8), ("萬", 10**4), ("万", 10**4)):
        if unit in s:
            left, _, right = s.partition(unit)
            a, b = _chinese(left), _chinese(right.lstrip("零〇")) if right else 0
            if a is None or b is None or right and right[0] in DIGIT_VALUE and len(right) == 1:  # 三萬五 means 35,000 or 30,005
                return None
            return a * size + b
    if "點" in s:
        a, _, b = s.partition("點")
        a, b = chinese_int(a), "".join(str(DIGIT_VALUE.get(c, c)) for c in b)
        return Decimal(f"{a}.{b}") if a is not None and b.isdigit() else None
    if s[:1].isdigit():
        m = re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?([百千佰仟]?)", s)
        return Decimal(m[1].replace(",", "") + (m[2] or "")) * SMALL_UNIT.get(m[3], 1) if m else None
    n = chinese_int(s)
    return None if n is None else Decimal(n)


def read_number(s):
    """The value of a number in digits, English words or Chinese numerals. None if it cannot be read."""
    s = s.strip().lower()
    if not re.search(r"[a-z]", s):
        return _chinese(s)
    m = re.fullmatch(r"(\S*?)\s*(hundred|thousand|million|billion|mn|bn|m|k)", s)
    if m and m[1] and not re.search(r"[a-z]", m[1]):
        n = _chinese(m[1])
        return None if n is None else n * _SCALE[m[2]]
    total, part, last = 0, 0, None
    for w in re.findall(r"[a-z]+", s):
        if w == "and":
            continue
        if w == "hundred":
            part = (part or 1) * 100
        elif w in _SCALE:
            total, part = total + (part or 1) * _SCALE[w], 0
        else:
            n = _WORDS[w]
            if last in _WORDS and not (_WORDS[last] >= 20 and 0 < n < 10):
                return None  # "two three" is not a number
            part += n
        last = w
    return Decimal(total + part)


def _month(s):
    s = s.strip(".")
    return MONTHS.get(s.capitalize()) or _ABBR.get(s.capitalize())


def _scanned_month(s):
    """The month that a badly scanned word means, if only one is close. The digits of a date are never guessed."""
    near = sorted(((difflib.SequenceMatcher(None, s.lower(), m.lower()).ratio(), i) for m, i in MONTHS.items()), reverse=True)
    return near[0][1] if near[0][0] >= 0.8 and near[0][0] - near[1][0] > 0.1 else None


def read(text):
    """Every value in a text that went through `norm`."""
    out = []

    def take(rx, make):
        nonlocal text

        def one(m):
            found = make(m)
            if found is None:
                return m.group(0)
            out.extend(
                Value(k, v, m.group(0).strip()) if v is not None else Value("?", re.sub(r"\s", "", m.group(0)), m.group(0).strip())
                for k, v in found
            )
            return " | "  # so that what is left does not grow together

        text = rx.sub(one, text)

    def date(m):
        g = m.groupdict()

        def num(s):
            return None if s is None else int(x) if (x := _chinese(s)) is not None else -1

        return [("date", (num(g.get("y")), _month(g["m"]) or num(g["m"]) if g.get("m") else None, num(g.get("d"))))]

    def scanned_date(m):
        month = _scanned_month(m["m"])
        return [("date", (int(m["y"]), month, int(m["d"])))] if month else None

    def clock(m):
        h, minute = int(_chinese(m["h"])), int(_chinese(m["min"])) if m["min"] else 0
        half = (m.groupdict().get("half") or "").lower()
        return [("time", (h % 12 + (12 if half in ("p", "下午", "晚上") else 0) if half else h, minute))]

    def pair(kind, factor=1):
        def make(m):
            ns = [read_number(m[g]) for g in ("a", "b") if m[g]]
            return [(kind, None if n is None else n * factor) for n in ns]

        return make

    def money(m):
        n, cur = read_number(m["a"] + (m["short"] or "")), next(k for k, p in _CURRENCY.items() if re.fullmatch(p, m["cur"], re.I))
        return [("money", None if n is None else (cur, n))]

    def plain(m):
        s = m["c"] or m["a"]
        if (
            m["a"]
            and not re.search(r"[A-Za-z\d]", s)
            and not (len(s) > 1 and re.search(r"[十百千萬億]", s) and len(re.sub(r"[百千萬億]", "", s)) > 0)
        ):
            return None  # 一般, 九龍: not a number
        n = read_number(s)
        return None if n == 1 and not s.isdigit() else [("number", n)]  # "one party"

    take(STRANGE_RE, lambda m: [("?", None)])
    for rx in DATES[:5]:
        take(rx, date)
    take(SCANNED_DATE_RE, scanned_date)
    for rx in TIMES:
        take(rx, clock)
    for rx in PERCENTS:
        take(rx, pair("percent"))
    for rx in DATES[5:11]:
        take(rx, date)
    for kind, factor, rx in DURATIONS:
        take(rx, pair(kind, factor))
    for rx in MONEY:
        take(rx, money)
    for rx in DATES[11:]:
        take(rx, date)
    take(PLAIN_RE, plain)
    return out


def full_dates(text):
    """[(date, words)] of each date with a day, a month and a year, in the order of the text. Much faster than `read`."""
    found = []
    for rx in (*DATES[:5], SCANNED_DATE_RE):
        for m in rx.finditer(text):
            month = _month(m["m"]) or (_scanned_month(m["m"]) if rx is SCANNED_DATE_RE else _chinese(m["m"]))
            try:
                found.append((m.start(), m.end(), date(int(_chinese(m["y"])), int(month), int(_chinese(m["d"]))).isoformat(), m.group(0)))
            except (KeyError, TypeError, ValueError, IndexError):  # there is no such day
                pass
        text = rx.sub(lambda m: " " * len(m.group(0)) if any(m.start() == f[0] for f in found) else m.group(0), text)
    return [(day, words) for _, _, day, words in sorted(found)]


def _same(a, b):
    if a.kind == "date":
        return (
            b.kind == "date"
            and all(x is None or x == y for x, y in zip(a.value, b.value, strict=False))
            or b.kind == "number"
            and a.value[1:] == (None, None)
            and b.value == a.value[0]
        )
    if a.kind == "money" and b.kind == "money":
        return a.value[1] == b.value[1] and (a.value[0] == b.value[0] or None in (a.value[0], b.value[0]))
    if a.kind == "money" and b.kind == "number":  # a table says once that all its figures are in Hong Kong dollars
        return a.value[1] == b.value and b.value >= 1000
    if a.kind == "number" and b.kind == "money":
        return a.value == b.value[1] and a.value >= 1000
    if a.kind == "number" and b.kind == "date":
        return b.value[0] == a.value and a.value >= 1900
    return a.kind == b.kind and a.value == b.value


def holds(text, wanted):
    """True if `wanted` is nothing but amounts, percentages, dates and time limits, and the text has each of them, by value.
    A small plain number is not enough: it can count anything."""
    values, left = read(wanted), wanted
    for v in values:
        left = left.replace(v.raw, " ")
    if (
        not values
        or re.search(r"[A-Za-z\u4e00-\u9fff]{2}", left)
        or any(v.kind in ("?", "year") or v.kind == "number" and v.value < 1000 for v in values)
    ):
        return False
    held = read(text)
    return all(any(_same(v, h) for h in held) for v in values)


def missing(claim, quote):
    """The values of the claim that are not in the quote, as they are written in the claim."""
    held = read(quote)
    return [v.raw for v in read(claim) if not any(_same(v, h) for h in held)]
