#!/usr/bin/env python3
"""Make an Instagram Reels upload copy of a video, then check it against Meta's specs.

    tools/make_copy.py VIDEO [VIDEO ...] [--out work/copies]

The encode and the checks are in uploads/copies.py (also used by uploader.py). The source is
only read. Copies are named after the real file (links are resolved), so the same clip always
gives the same copy.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from uploads import copies          # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("videos", nargs="+", type=Path)
    p.add_argument("--out", type=Path, default=copies.COPIES)
    a = p.parse_args()
    failed = 0
    for v in a.videos:
        dst, bad, summary = copies.make(v, out=a.out)
        print(f"{dst.name}: {summary}" + ("" if not bad else "  PROBLEMS: " + "; ".join(bad)))
        failed += bool(bad)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
