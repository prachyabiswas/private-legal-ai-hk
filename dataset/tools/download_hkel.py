"""Downloads the Hong Kong e-Legislation bulk files from data.gov.hk, then lists what is inside each zip.
Sizes checked on 22 Dec 2026 (current version): English about 977 MB, Traditional Chinese about 949 MB.
Check the Department of Justice terms on the dataset page before reuse or redistribution.

Usage:
  python3 tools/download_hkel.py            # smallest useful set: English Cap 601-end + English instruments (about 180 MB)
  python3 tools/download_hkel.py --all-en   # all English files (about 977 MB)
  python3 tools/download_hkel.py --all      # English + Traditional Chinese (about 1.9 GB)
"""

import sys
import urllib.request
import zipfile
from pathlib import Path

BASE = "https://resource.data.one.gov.hk/doj/data/"
EN = [
    "hkel_c_leg_cap_1_cap_300_en.zip",
    "hkel_c_leg_cap_301_cap_600_en.zip",
    "hkel_c_leg_cap_601_cap_end_en.zip",
    "hkel_c_instruments_en.zip",
]
ZH = [f.replace("_en.zip", "_zh-Hant.zip") for f in EN]
SMALL = ["hkel_c_leg_cap_601_cap_end_en.zip", "hkel_c_instruments_en.zip"]

want = ZH + EN if "--all" in sys.argv else EN if "--all-en" in sys.argv else SMALL
out = Path("hkel_download")
out.mkdir(exist_ok=True)
for name in want:
    dest = out / name
    if not dest.exists():
        print("downloading", name, "...", flush=True)
        req = urllib.request.Request(BASE + name, headers={"User-Agent": "HK-Legal-AI-Dataset-Downloader/1.0"})
        with urllib.request.urlopen(req) as resp, open(dest, "wb") as out_f:
            out_f.write(resp.read())
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
        print(f"{name}: {dest.stat().st_size // 1_000_000} MB, {len(names)} entries")
        for n in names[:8]:
            print("   ", n)
print("\nNext: python3 tools/parse_hkel.py --zip hkel_download/*.zip --caps 26 32 57 71 609 622 623 --out real/authority")
print("(Caps. 26, 32, 57 and 71 are in the cap_1_cap_300 zips, so they need --all-en or --all.)")
