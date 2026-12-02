"""Instagram Graph API with Facebook Login: upload one copy as a Reel and publish it.

The token is FB_ACCESS_TOKEN in ~/.config/instagram_uploads/secrets.env and is never printed.
Only this flavour accepts the file bytes; Instagram Login tokens only take a public video_url.

    1. POST /<IG_USER_ID>/media  media_type=REELS, upload_type=resumable, caption, collaborators,
       trial_params, share_to_feed, thumb_offset, user_tags, location_id, audio_name
                                                   -> container (expires after 24 h)
    2. POST rupload.facebook.com/ig-api-upload/<v>/<container>  the file bytes (Page token)
       When that fails on the first container and the public place is set up (public.py, VIDEO_*),
       the copy goes there and a new container gets its video_url instead: Meta fetches it. A
       video_url container that ends as ERROR is tried again with a new one, 3 at most.
    3. GET /<container>?fields=status_code,video_status until FINISHED, with the bytes checked
    4. only when publish=True: POST /<IG_USER_ID>/media_publish -> media id

A collaborator Instagram can't load (a private profile or a wrong handle, error 2207018) is tagged
instead; when the tag fails too, the person is left out. The post goes on either way, and the
ledger entry says who was moved ("tagged_instead") or dropped ("left_out").
A cover image (cover_url) must be a JPEG on a public server: see covers.py.

Every run is written to work/ledger.jsonl. A clip that the ledger lists as published is refused,
so nothing is posted twice. A post deleted in the app gets a line {"clip", "deleted_media_id"}
(mark_not_posted, from the Upload page's "Mark as not posted…"), after which the clip can be
published again. account_media() lists the account's posts, to check that one is really gone.
"""

import json
import os
import re
import stat
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import public

VERSION = "v25.0"
API = f"https://graph.facebook.com/{VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{VERSION}"
HERE = Path(__file__).resolve().parent.parent
LEDGER = HERE / "work" / "ledger.jsonl"
SECRETS = Path(os.environ.get("REEL_PUBLISHER_SECRETS") or Path.home() / ".config" / "instagram_uploads" / "secrets.env")


class ApiError(Exception):
    pass


def load_secrets(path=SECRETS):
    if not path.exists():
        raise ApiError(f"missing {path}: put FB_ACCESS_TOKEN=... in it (chmod 600)")
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        print(f"warning: {path} is readable by others, run: chmod 600 {path}")
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def user_token():
    t = load_secrets().get("FB_ACCESS_TOKEN")
    if not t:
        raise ApiError("FB_ACCESS_TOKEN is missing in the secrets file")
    return t


def call(method, url, token, params=None, data=None, headers=None):
    params = dict(params or {})
    if data is None:
        params["access_token"] = token
        if method == "POST":                     # parameters go in a form body, not the URL
            data = urllib.parse.urlencode(params).encode()
            params = {}
            headers = {**(headers or {}), "Content-Type": "application/x-www-form-urlencoded"}
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise ApiError(f"HTTP {e.code}: " + e.read().decode(errors="replace").replace(token, "<token>"))
    except urllib.error.URLError as e:
        raise ApiError(f"network: {e.reason}")


def ig_account(token, username):
    """(Instagram account id, Page access token) for the Page linked to that account. Uploads
    only work with the Page token: with the user token rupload answers ProcessingFailedError and
    receives 0 bytes, while the container's status_code still says FINISHED."""
    pages = call("GET", f"{API}/me/accounts", token,
                 {"fields": "name,access_token,instagram_business_account{id,username}"})
    found = [{**pg["instagram_business_account"], "page_token": pg["access_token"]}
             for pg in pages.get("data", []) if pg.get("instagram_business_account")]
    for ig in found:
        if ig.get("username") == username:
            return ig["id"], ig["page_token"]
    raise ApiError(f"@{username} is not linked to a Page this token can see; found: "
                   + (", ".join("@" + ig.get("username", "?") for ig in found) or "none"))


def token_expiry():
    """When the user token expires (datetime, None = never), or raises ApiError."""
    t = user_token()
    d = call("GET", f"{API}/debug_token", t, {"input_token": t}).get("data", {})
    if not d.get("is_valid", False):
        raise ApiError("the token is not valid any more: " + d.get("error", {}).get("message", ""))
    exp = d.get("expires_at") or 0
    return datetime.fromtimestamp(exp).astimezone() if exp else None


def quota(account):
    """(posts published in the last 24 h, the limit) for the account; (0, 0) when unknown."""
    try:
        user, token = ig_account(user_token(), account)
        d = call("GET", f"{API}/{user}/content_publishing_limit", token, {"fields": "config,quota_usage"}).get("data", [])
    except ApiError:
        return 0, 0
    if not d:
        return 0, 0
    return int(d[0].get("quota_usage", 0)), int(d[0].get("config", {}).get("quota_total", 0))


def ledger():
    if not LEDGER.exists():
        return []
    return [json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()]


def published():
    """{clip: the ledger entry of its live post}"""
    entries = ledger()
    deleted = {e["deleted_media_id"] for e in entries if e.get("deleted_media_id")}
    return {e["clip"]: e for e in entries if e.get("media_id") and e["media_id"] not in deleted}


def record(entry):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    entry["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with LEDGER.open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def account_media(account):
    """The ids of every post on the account now (read only). Asking for one post by id doesn't
    work: Instagram answers "does not exist" for live posts too."""
    user, token = ig_account(user_token(), account)
    ids, url, params = set(), f"{API}/{user}/media", {"fields": "id", "limit": 100}
    while url:
        d = call("GET", url, token, params)
        ids |= {m["id"] for m in d.get("data", [])}
        url, _, query = (d.get("paging", {}).get("next") or "").partition("?")
        params = {k: v for k, v in urllib.parse.parse_qsl(query) if k != "access_token"}
    return ids


def mark_not_posted(clip, note="deleted by the owner, marked as not posted in the uploader"):
    """Record the clip's live post as deleted, so the clip can be published again.
    -> the ledger entry of that post"""
    entry = published().get(clip)
    if not entry:
        raise ApiError(f"{clip} is not posted")
    record({"clip": clip, "deleted_media_id": entry["media_id"], "permalink": entry.get("permalink"),
            "note": note})
    return entry


def inaccessible(err):
    """The usernames in "cannot be accessed: a, b" of a container error (private or unknown
    profiles), or []."""
    m = re.search(r"cannot be accessed: (.*?)(?:\"|$)", str(err))
    return [u.strip().lstrip("@") for u in m.group(1).split(",") if u.strip()] if m else []


def _create(user, token, params, entry, log):
    """POST the container; a collaborator Instagram can't load becomes a tag, a tag it can't
    load is left out, and the call is made again. params and entry are updated."""
    while True:
        try:
            return call("POST", f"{API}/{user}/media", token, params)
        except ApiError as e:
            bad = inaccessible(e)
            collabs = json.loads(params.get("collaborators", "[]"))
            tags = [t["username"] for t in json.loads(params.get("user_tags", "[]"))]
            moved = [u for u in collabs if u in bad]
            dropped = [u for u in tags if u in bad and u not in moved]
            if not moved and not dropped:
                raise
            collabs = [u for u in collabs if u not in moved]
            tags = [u for u in tags if u not in dropped] + [u for u in moved if u not in tags]
            for k, v in (("collaborators", collabs), ("user_tags", [{"username": u} for u in tags])):
                if v:
                    params[k] = json.dumps(v)
                else:
                    params.pop(k, None)
            entry["collaborators"], entry["user_tags"] = collabs, tags
            if moved:
                entry.setdefault("tagged_instead", []).extend(moved)
                log("can't be a collaborator (private or unknown), tagged instead: " + ", ".join("@" + u for u in moved))
            if dropped:
                entry["tagged_instead"] = [u for u in entry.get("tagged_instead", []) if u not in dropped]
                entry.setdefault("left_out", []).extend(dropped)
                log("can't be tagged either, left out: " + ", ".join("@" + u for u in dropped))


def _upload(c, container, token, body, size, log):
    """Send the file to a new container; False when the container is dead and a new one is needed."""
    for attempt in range(1, 5):
        # right after the container is created rupload answers ProcessingFailedError and keeps
        # 0 bytes; a few seconds later the same request works, so wait before every attempt
        time.sleep(20)
        try:
            up = call("POST", c.get("uri") or f"{RUPLOAD}/{container}", token, data=body,
                      headers={"Authorization": f"OAuth {token}", "offset": "0",
                               "file_size": str(size), "Content-Type": "application/octet-stream"})
            log(f"uploaded {size / 1e6:.0f} MB: {up.get('message', up)}")
            return True
        except ApiError as e:
            log(f"upload attempt {attempt}: {e}")
            if "not in the status to upload" in str(e):
                return False
    return False


def _wait(container, token, fields, tries, log):
    """Poll the container every 5 s until it is FINISHED, ERROR or EXPIRED; -> the last status."""
    for _ in range(tries):
        s = call("GET", f"{API}/{container}", token, {"fields": fields})
        log(f"status {s.get('status_code')}  {s.get('status', '')}")
        if s.get("status_code") in ("FINISHED", "ERROR", "EXPIRED"):
            break
        time.sleep(5)
    return s


def publish_reel(copy, clip, caption="", collaborators=(), trial=None, grid=True, thumb_offset_ms=None,
                 user_tags=(), cover_url=None, location_id="", audio_name="", account="",
                 publish=False, log=print, extra=None):
    """Upload COPY as a Reel and, with publish=True, publish it. Returns the ledger entry."""
    collaborators = [c.lstrip("@") for c in collaborators]
    if len(collaborators) > 3:
        raise ApiError("at most 3 collaborators")
    done = published().get(clip)
    if done:
        raise ApiError(f"{clip} is already published: {done.get('permalink')}")

    params = {"media_type": "REELS", "upload_type": "resumable", "caption": caption,
              "share_to_feed": "true" if grid else "false"}
    if collaborators:
        params["collaborators"] = json.dumps(collaborators)
    if trial:
        params["trial_params"] = json.dumps({"graduation_strategy": trial})
    if thumb_offset_ms is not None:
        params["thumb_offset"] = str(int(thumb_offset_ms))
    if cover_url:                         # Instagram then ignores thumb_offset
        params["cover_url"] = cover_url
    if user_tags:
        params["user_tags"] = json.dumps([{"username": u.lstrip("@")} for u in user_tags])
    if location_id:
        params["location_id"] = location_id
    if audio_name:
        params["audio_name"] = audio_name
    entry = {"clip": clip, "copy": Path(copy).name, "caption": caption, "collaborators": collaborators,
             "trial": trial, "grid": grid, "thumb_offset": thumb_offset_ms,
             "cover_image": bool(cover_url), "user_tags": list(user_tags),
             "location_id": location_id, "audio_name": audio_name, **(extra or {})}
    remote = None
    try:
        user, token = ig_account(user_token(), account)
        log(f"account @{account}")
        size = Path(copy).stat().st_size
        body = Path(copy).read_bytes()
        for fresh in range(3):
            c = _create(user, token, params, entry, log)
            container = entry["container"] = c["id"]
            log(f"container {container}")
            if _upload(c, container, token, body, size, log):
                break
            # a failed first upload can leave the container dead ("not in the status to upload
            # a video", FILE_NOT_FOUND): start again with a new one, the dead one expires in 24 h.
            # Since 2026-10-08 rupload has kept failing like that: let Meta fetch the copy instead
            if fresh == 0 and public.place("VIDEO"):
                log("the file upload failed; Meta fetches the copy from the public place instead")
                try:
                    url, remote = public.put(Path(copy), "VIDEO", timeout=900)
                except (OSError, subprocess.SubprocessError) as e:
                    raise ApiError(f"could not copy it to the public place: {e}")
                by_url = {k: v for k, v in params.items() if k != "upload_type"}
                entry["via"] = "video_url"
                # Meta's fetch sometimes stalls and the container ends as ERROR (2207077 on
                # 2026-10-08): try a new container, the file stays until the last one is done
                for again in range(3):
                    c = _create(user, token, {**by_url, "video_url": url}, entry, log)
                    container = entry["container"] = c["id"]
                    log(f"container {container} (video_url)")
                    # video_status exists only for resumable containers (error 2207065 here)
                    s = _wait(container, token, "status_code,status", 240, log)   # up to 20 min
                    if s.get("status_code") == "FINISHED" or again == 2:
                        break
                    log(f"Meta could not fetch or process it ({s.get('status')}); trying a new container")
                break
        else:
            raise ApiError("upload failed on 3 containers")

        if not remote:
            s = _wait(container, token, "status_code,status,video_status", 120, log)   # up to 10 min
            # status_code can say FINISHED for a container that never got the file: check the bytes
            vs = s.get("video_status", {})
            phase = vs.get("uploading_phase", {})
            if s.get("status_code") == "FINISHED" and (phase.get("status") != "complete"
                                                      or int(phase.get("bytes_transferred", 0)) != size):
                s = {"status_code": "ERROR", "status": f"file not received: {vs}"}
        entry["status"] = s.get("status_code")
        if s.get("status_code") != "FINISHED":
            entry["error"] = s.get("status")
            raise ApiError(f"container ended as {s.get('status_code')}: {s.get('status')}")
        if not publish:
            log("uploaded and processed, NOT published; the container expires in 24 h")
            return entry

        pub = call("POST", f"{API}/{user}/media_publish", token, {"creation_id": container})
        entry["media_id"] = pub["id"]
        info = call("GET", f"{API}/{pub['id']}", token, {"fields": "permalink,media_product_type,timestamp"})
        entry["permalink"] = info.get("permalink")
        log(f"PUBLISHED {info.get('permalink')}")
        return entry
    except ApiError as e:
        entry.setdefault("error", str(e))
        raise
    finally:
        if remote:
            public.remove(remote)
        record(entry)
