"""Parse Hong Kong e-Legislation (HKeL) DATA.GOV.HK bulk XML zips into clean plain-text files.

Every output file includes the mandatory DATA.GOV.HK attribution and "not official" notice.
Usage:
  python3 tools/parse_hkel.py --zip hkel_download/hkel_c_leg_cap_1_cap_300_en.zip --caps 71 57 26 --out real/authority
"""

import argparse
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ATTRIBUTION_EN = (
    "[Attribution: Hong Kong legislation: Department of Justice, Hong Kong e-Legislation, via DATA.GOV.HK. "
    "Copyright belongs to the Government of the Hong Kong Special Administrative Region. "
    "Reformatted from official bulk XML into plain text for software testing. "
    "THIS COPY IS NOT OFFICIAL. Only the version published on Hong Kong e-Legislation has legal status. See NOTICE.md.]"
)
ATTRIBUTION_ZH = (
    "[版權及來源聲明：香港法例來自律政司「電子版香港法例」（經 DATA.GOV.HK 取得），版權屬香港特別行政區政府所有。"
    "本純文字檔由官方批次 XML 重新排版，僅供軟件測試之用，並非官方版本。唯有「電子版香港法例」網站發布的版本具法律效力。詳見 NOTICE.md。]"
)


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def clean_ws(text: str) -> str:
    return re.sub(r"[ \t\r\n]+", " ", text).strip()


PARSER_TAG = "PARSER: v2 (every character of the XML body is kept; checked at parse time)"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
# Elements whose text stays on the current line. Every other element starts a new line.
INLINE = {
    "ref",
    "term",
    "inline",
    "b",
    "i",
    "u",
    "em",
    "strong",
    "sup",
    "sub",
    "span",
    "marker",
    "fillIn",
    "num",
    "heading",
    "content",
    "leadIn",
    "text",
    "sourceNote",
    "br",
    "td",
    "th",
    "a",
}
SPACED = {"part", "division", "subdivision", "section", "schedule", "crossHeading"}  # blank line before
CJK = "\u3000-\u303f\u4e00-\u9fff\uff00-\uffef"


def join_line(raw: str) -> str:
    raw = re.sub(rf"(?<=[{CJK}])[ \t]*[\r\n]\s*(?=[{CJK}])", "", raw)  # XML line wraps inside Chinese text
    return re.sub(r"(\s*\|\s*)+$", "", clean_ws(raw))


def english_date(iso: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso)
    return f"{int(m.group(3))} {MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m else iso


def body_lines(main) -> list[str]:
    """Walk the XML in document order and keep ALL text, including text that sits directly inside <def>."""
    lines, buf, only_num = [], [], True  # only_num: the line so far holds nothing but numbers such as "(1)"

    def flush():
        nonlocal buf, only_num
        t = join_line("".join(buf))
        if t:
            lines.append(t)
        buf, only_num = [], True

    def add(t, is_num=False):
        nonlocal only_num
        if t:
            buf.append(t)
            if t.strip() and not is_num:
                only_num = False

    def walk(el, in_num=False):
        tag = strip_ns(el.tag)
        block = tag not in INLINE
        if block:
            if not only_num or tag in SPACED:
                flush()
            if tag in SPACED and lines and lines[-1] != "":
                lines.append("")
        if tag in ("sourceNote", "br"):
            buf.append(" ")
        num = in_num or tag == "num"
        add(el.text, num)
        for ch in el:
            walk(ch, num)
            add(ch.tail, num)
        if tag == "num":
            buf.append(" ")
        elif tag in ("td", "th") and "".join(el.itertext()).strip():
            buf.append(" | ")
        if block or tag == "heading":
            flush()

    walk(main)
    flush()
    return lines


def squeeze(t: str) -> str:
    return re.sub(r"[\s|]+", "", t)


def parse_hkel_xml(xml_bytes: bytes) -> tuple[dict, str]:
    root = ET.fromstring(xml_bytes)
    meta = {}
    for el in root.iter():
        t = strip_ns(el.tag)
        if t in ("docName", "docNumber", "docStatus", "identifier", "date", "language", "publisher"):
            if t not in meta and el.text:
                meta[t] = clean_ws(el.text)

    main = next((c for c in root if strip_ns(c.tag) == "main"), root)
    body = body_lines(main)
    want, got = squeeze("".join(main.itertext())), squeeze("".join(body))
    if want != got:
        raise ValueError(
            f"{meta.get('identifier', '?')}: text lost or reordered while parsing ({len(want)} characters in the XML, {len(got)} written)"
        )

    lang = meta.get("language", "en")
    header = [
        ATTRIBUTION_ZH if lang.startswith("zh") else ATTRIBUTION_EN,
        f"SOURCE: Department of Justice, Hong Kong e-Legislation (DATA.GOV.HK bulk XML) — {meta.get('docName', '')}",
        # The version date is written as "16 November 2026" because the assistant takes the first such date as the
        # effective date. Without it, it would pick up the 1990 commencement date from the long title.
        f"IDENTIFIER: {meta.get('identifier', '')} | VERSION DATE: {english_date(meta.get('date', ''))} "
        f"| STATUS: {meta.get('docStatus', '')}",
        PARSER_TAG,
        "-" * 72,
        "",
    ]
    return meta, "\n".join(header + body).strip() + "\n"


def extract_caps_from_zip(zip_path: Path, caps: list[str], out_dir: Path) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted = []
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            norm_name = name.replace("\\", "/")
            if not norm_name.endswith(".xml"):
                continue
            folder = norm_name.split("/")[0]
            for cap in caps:
                if folder.startswith(f"cap_{cap}_en_c") or folder.startswith(f"cap_{cap}_zh-Hant_c"):
                    lang = "zh" if "zh-Hant" in folder else "en"
                    meta, txt = parse_hkel_xml(zf.read(name))
                    out_file = out_dir / f"cap{cap}_{lang}.txt"
                    out_file.write_text(txt, encoding="utf-8")
                    extracted.append(
                        {
                            "file": out_file.name,
                            "cap": f"Cap. {cap}",
                            "lang": lang,
                            "version_date": meta.get("date", ""),
                            "chars": len(txt),
                            "zip": zip_path.name,
                        }
                    )
    return extracted


def main():
    ap = argparse.ArgumentParser(description="Parse HKeL DATA.GOV.HK bulk XML zips to plain text.")
    ap.add_argument("--zip", required=True, nargs="+", help="Path(s) to HKeL zip files")
    ap.add_argument("--caps", required=True, nargs="+", help="Chapter numbers, e.g. 71 26 57 609 622 623")
    ap.add_argument("--out", default="real/authority", help="Output directory")
    args = ap.parse_args()
    out_dir = Path(args.out)
    for zp in args.zip:
        res = extract_caps_from_zip(Path(zp), args.caps, out_dir)
        for r in res:
            print(f"Wrote {r['file']} ({r['cap']} {r['lang']}, date={r['version_date']}, {r['chars']:,} chars)")


if __name__ == "__main__":
    main()
