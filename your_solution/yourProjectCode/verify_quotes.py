"""Checks that every quote in failure-log.md appears verbatim in the file it cites.

A quote is a marker line `<!-- quote: s2_run1 -->` (or `s2_run1/validation.txt`)
followed by a fenced block.
"""
import re
import sys
from pathlib import Path

STAGE1 = Path(__file__).resolve().parents[1] / "stage1-single-agent"


def main():
    log = (STAGE1 / "failure-log.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    quotes = re.findall(r"<!-- quote: (\S+) -->\n```[a-z]*\n(.*?)\n```", log, re.S)
    bad = 0
    for source, quote in quotes:
        path = STAGE1 / "runs" / source
        if path.is_dir():
            path = path / "raw.txt"
        ok = path.exists() and quote in path.read_text(encoding="utf-8").replace("\r\n", "\n")
        bad += not ok
        print("ok     " if ok else "MISSING", source, quote.splitlines()[0][:60])
    markers = log.count("<!-- quote:")
    print(f"{len(quotes) - bad}/{markers} quotes verified")
    sys.exit(0 if quotes and not bad and markers == len(quotes) else 1)


if __name__ == "__main__":
    main()
