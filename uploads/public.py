"""The public place: files Meta fetches from a URL (upload copies as video_url, cover images).

a small server serves the folder at a public URL (server/public_server.py, only exact
file names, no listing). The place is set in ~/.config/instagram_uploads/secrets.env, per kind:

    VIDEO_SCP=myserver:ig_public            where scp puts the file
    VIDEO_URL=https://ig.example.com      the same folder on the web
    COVER_SCP=… / COVER_URL=…               the same for cover images

A file gets a random name, is there only while its container is made, and is deleted after it.
"""

import secrets
import subprocess

from . import api


def place(kind):
    """(scp target folder, public URL folder) for "VIDEO" or "COVER", or None when not set up."""
    try:
        s = api.load_secrets()
    except api.ApiError:
        return None
    if s.get(f"{kind}_SCP") and s.get(f"{kind}_URL"):
        return s[f"{kind}_SCP"].rstrip("/"), s[f"{kind}_URL"].rstrip("/")
    return None


def put(path, kind, timeout=120):
    """Copy the file to the public place under a random name; -> (url, remote path)."""
    target, url = place(kind)
    name = f"{secrets.token_urlsafe(18)}{path.suffix.lower()}"
    subprocess.run(["scp", "-q", "-o", "BatchMode=yes", str(path), f"{target}/{name}"], check=True,
                   capture_output=True, timeout=timeout)
    return f"{url}/{name}", f"{target}/{name}"


def remove(remote):
    host, _, folder = remote.partition(":")
    subprocess.run(["ssh", "-o", "BatchMode=yes", host, "rm", "-f", "--", folder], capture_output=True, timeout=60)
