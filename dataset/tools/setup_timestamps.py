"""Gives the files with a false date their false date back. `git clone` and `unzip` reset it.
Run once after cloning or unzipping: python3 tools/setup_timestamps.py

The dates come from the column file_metadata_date in synthetic/manifest.csv.
"""

import csv
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    with (ROOT / "synthetic" / "manifest.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["file_metadata_date"]:
                path = ROOT / "synthetic" / "matters" / r["matter"] / r["file"]
                noon = datetime.fromisoformat(r["file_metadata_date"]).replace(hour=12, tzinfo=timezone.utc).timestamp()
                os.utime(path, (noon, noon))
                print(f"{path.relative_to(ROOT)}: {r['file_metadata_date']}")


if __name__ == "__main__":
    main()
