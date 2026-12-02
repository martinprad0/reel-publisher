#!/usr/bin/env python3
"""Upload one upload copy as a Reel and, only with --publish, publish it.

    tools/publish.py COPY --clip C20261004_1252 --caption "..." [--collab USER ...]
                     [--trial MANUAL|SS_PERFORMANCE] [--no-grid] [--thumb-ms N] [--publish]

The API steps, the ledger (work/ledger.jsonl, nothing is posted twice) and the rules are in
uploads/api.py, shared with uploader.py. Without --publish it stops after the upload: nothing
becomes public and the container expires. The token is never printed.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from uploads import api             # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("copy", type=Path)
    p.add_argument("--clip", required=True, help="clip name (file stem) for the ledger")
    p.add_argument("--caption", default="")
    p.add_argument("--collab", action="append", default=[], help="Instagram username, up to 3")
    p.add_argument("--trial", choices=["MANUAL", "SS_PERFORMANCE"])
    p.add_argument("--no-grid", action="store_true",
                   help="share_to_feed=false: only in the Reels tab, not on the main profile grid")
    p.add_argument("--thumb-ms", type=int, help="cover frame, ms from the start of the copy")
    p.add_argument("--account", required=True, help="Instagram username that posts")
    p.add_argument("--publish", action="store_true", help="really publish (otherwise upload only)")
    a = p.parse_args()
    try:
        api.publish_reel(a.copy, a.clip, a.caption, a.collab, a.trial, grid=not a.no_grid,
                         thumb_offset_ms=a.thumb_ms, account=a.account, publish=a.publish)
    except api.ApiError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
