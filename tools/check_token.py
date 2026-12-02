#!/usr/bin/env python3
"""Check the Instagram access token. Read-only: nothing is posted or changed.

    tools/check_token.py

The token is read from ~/.config/instagram_uploads/secrets.env (outside this project, mode 600):

    IG_ACCESS_TOKEN=IGAA...

It prints the account (user id, username, type) and the publishing quota for the last 24 h.
The token itself is never printed.
"""

import json
import os
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://graph.instagram.com/v25.0"
SECRETS = Path(os.environ.get("REEL_PUBLISHER_SECRETS") or Path.home() / ".config" / "instagram_uploads" / "secrets.env")


def load_secrets(path=SECRETS):
    if not path.exists():
        sys.exit(f"missing {path}: put IG_ACCESS_TOKEN=... in it (chmod 600)")
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        print(f"warning: {path} is readable by others, run: chmod 600 {path}")
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def get(path, token, **params):
    url = f"{API}/{path}?" + urllib.parse.urlencode({**params, "access_token": token})
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").replace(token, "<token>")
        sys.exit(f"HTTP {e.code} for /{path}: {body}")


def main():
    token = load_secrets().get("IG_ACCESS_TOKEN") or sys.exit("IG_ACCESS_TOKEN is empty")
    me = get("me", token, fields="user_id,username,account_type,media_count")
    me = me["data"][0] if "data" in me else me
    print(f"account   @{me.get('username')}  user_id {me.get('user_id')}  "
          f"type {me.get('account_type')}  posts {me.get('media_count')}")
    quota = get(f"{me['user_id']}/content_publishing_limit", token, fields="config,quota_usage")
    for q in quota.get("data", []):
        cfg = q.get("config", {})
        print(f"publishing used {q.get('quota_usage')} of {cfg.get('quota_total')} "
              f"in {cfg.get('quota_duration', 0) // 3600} h")


if __name__ == "__main__":
    main()
