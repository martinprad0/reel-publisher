#!/usr/bin/env python3
"""Instagram uploader: preview, picture doctor, cover picker, caption template and publishing
for the clips of one project (projects/<name>.json).

    ./uploader.py [PROJECT]          default: the first project in projects/

Nothing is published without the confirmation dialog of the Publish… button.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from uploads.gui.app import main   # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
