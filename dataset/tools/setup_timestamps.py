"""Restores intentional misleading file timestamps (mtime) that `git clone` or `unzip` reset.
Run once after cloning or extracting the repository:
    python3 tools/setup_timestamps.py
"""
import datetime
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "synthetic" / "matters" / "M-2025-014" / "side_letter_final_2019.txt"
# 2019-01-01 06:00:00 UTC (matches manifest.csv misleading file_metadata_date)
TS_2019 = datetime.datetime(2019, 1, 1, 6, 0, 0, tzinfo=datetime.timezone.utc).timestamp()

def main():
    if not TARGET.exists():
        raise FileNotFoundError(f"Missing target file: {TARGET}")
    os.utime(TARGET, (TS_2019, TS_2019))
    print(f"Set mtime of {TARGET.relative_to(ROOT)} to 2019-01-01T06:00:00Z")

if __name__ == "__main__":
    main()
