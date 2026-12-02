"""What clip is a dropped thing? Drag a video, a People/ or Moments/ link, an smb:// or NAS
path, or a media.example.com address onto the window: a link counts as its target.

    1. a local file or symlink: its real target's name (C20261004_1233.MP4)
    2. a clip name anywhere in the text (C20261004_1233)
    3. a path inside the event (…/MyJam2026/People/nova/01 - prelims popping_1.MP4, also
       after "#/" in a site address): resolved in the export on this machine
"""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

STEM = re.compile(r"C\d{8}_\d{4}")


def clip_stem(item, export_root=None, event_dir_name=None):
    """The clip stem a dropped path/URI/text points to, or None."""
    text = unquote(str(item).strip().splitlines()[0] if str(item).strip() else "")
    if text.startswith("file://"):
        text = unquote(urlparse(text).path)
    p = Path(text)
    if text.startswith("/") and (p.exists() or p.is_symlink()):
        m = STEM.search(Path(os.path.realpath(p)).name)
        if m:
            return m.group(0)
    m = STEM.search(text)
    if m:
        return m.group(0)
    if not export_root:
        return None
    root = Path(export_root).expanduser()
    rel = text.split("#/", 1)[1] if "#/" in text else text
    name = event_dir_name or root.name
    if f"/{name}/" in rel:
        rel = rel.split(f"/{name}/", 1)[1]
    rel = rel.lstrip("/")
    for top in ("People/", "Moments/", "Files/"):
        if top in rel:
            rel = top + rel.split(top, 1)[1]
            break
    target = root / rel
    if target.exists():
        m = STEM.search(Path(os.path.realpath(target)).name)
        if m:
            return m.group(0)
    return None
