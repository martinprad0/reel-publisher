"""The upload queue: posts confirmed in the Upload page, published one after another.

work/queue.json keeps every queued post with its plan (plan.py) and its state. A change to a
post that is still waiting (cover, caption, options, picture…) replaces its plan (update_plans),
so what goes out is what the Upload page shows; the post being uploaded keeps its plan:
    queued -> working -> done (permalink) | failed (error)
It is written on every change. After a restart nothing starts by itself: the Upload page asks
whether to resume. One post at a time: GPU upload copy, upload, publish (api.publish_reel, which
also refuses a clip the ledger lists as published), then the chosen pause before the next one.
A failure, or the 24 h publishing limit, pauses the queue.
"""

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from gi.repository import GLib

from . import api, copies, covers
from .project import write_atomic

HERE = Path(__file__).resolve().parent.parent
QUEUE = HERE / "work" / "queue.json"


class UploadQueue:
    def __init__(self, project, on_change, log):
        self.project = project
        self.on_change = on_change
        self.log = log
        self.lock = threading.Lock()
        self.save_lock = threading.Lock()
        self.wake = threading.Event()
        self.running = False
        self.thread = None
        data = json.loads(QUEUE.read_text()) if QUEUE.exists() else {}
        self.items = data.get("items", [])
        self.gap_min = data.get("gap_min", 2.0)
        for it in self.items:
            if it["status"] == "working":         # interrupted by a restart
                it["status"] = "queued"

    # -- state --
    def save(self):
        with self.save_lock:
            write_atomic(QUEUE, {"items": self.items, "gap_min": self.gap_min})

    def changed(self):
        self.save()
        GLib.idle_add(lambda: (self.on_change(), False)[1])

    def status(self, stem):
        for it in reversed(self.items):
            if it["stem"] == stem:
                return it
        return None

    def pending(self):
        return [it for it in self.items if it["status"] in ("queued", "working")]

    def add(self, plans):
        with self.lock:
            stems = {p["stem"] for p in plans}
            self.items = [it for it in self.items if not (it["stem"] in stems and it["status"] in ("queued", "failed"))]
            for p in plans:
                self.items.append({"stem": p["stem"], "plan": p, "status": "queued",
                                   "queued_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        self.changed()

    def update_plans(self, plans):
        """Give waiting posts their new plans; -> the stems whose plan changed."""
        by = {p["stem"]: p for p in plans}
        changed = []
        with self.lock:
            for it in self.items:
                new = by.get(it["stem"])
                if it["status"] == "queued" and new is not None and new != it["plan"]:
                    it["plan"] = new
                    changed.append(it["stem"])
        if changed:
            self.changed()
        return changed

    def remove(self, stem):
        with self.lock:
            self.items = [it for it in self.items if not (it["stem"] == stem and it["status"] in ("queued", "failed"))]
        self.changed()

    def remove_waiting(self, stems=None):
        """Take queued posts (all, or these stems) out; the one being uploaded stays. -> how many"""
        with self.lock:
            before = len(self.items)
            self.items = [it for it in self.items
                          if not (it["status"] == "queued" and (stems is None or it["stem"] in stems))]
            n = before - len(self.items)
        self.changed()
        return n

    def clear(self):
        """Empty the queue and stop it. A post being uploaded right now can't be stopped half
        way: it stays and finishes, then nothing follows. -> how many were removed"""
        self.running = False
        self.wake.set()
        with self.lock:
            before = len(self.items)
            self.items = [it for it in self.items if it["status"] == "working"]
            n = before - len(self.items)
        self.changed()
        return n

    def forget_done(self, stems):
        """Drop the finished items of these clips (their post was deleted and marked as not
        posted), so they don't show as posted."""
        with self.lock:
            self.items = [it for it in self.items if not (it["stem"] in stems and it["status"] == "done")]
        self.changed()

    def clear_finished(self):
        with self.lock:
            self.items = [it for it in self.items if it["status"] in ("queued", "working")]
        self.changed()

    def set_gap(self, minutes):
        self.gap_min = max(0.0, float(minutes))
        self.save()

    # -- running --
    def start(self):
        with self.lock:
            if self.running:
                return
            self.running = True
            self.wake.clear()
            # a thread still finishing a post after Clear or Pause carries on with the queue,
            # so two posts are never uploaded at once (it only stops under the lock)
            if not self.thread:
                self.thread = threading.Thread(target=self.work, daemon=True)
                self.thread.start()
        self.changed()

    def pause(self):
        self.running = False
        self.wake.set()
        self.changed()

    def cover(self, clip, p):
        """(cover_url, its remote path) for a zoomed cover, or (None, None): the plain frame."""
        if not p.get("cover_crop") or p.get("cover") is None:
            return None, None
        if not covers.place():
            self.log(f"{p['stem']}: no public place for cover images (COVER_URL), the frame is used without the zoom")
            return None, None
        try:
            jpg = covers.make(clip.path, clip.stem, p["picture"], p["cover"], p["cover_crop"])
            url, remote = covers.put(jpg)
            self.log(f"{p['stem']}: cover image {jpg.stat().st_size / 1e3:.0f} kB")
            return url, remote
        except Exception as e:
            self.log(f"{p['stem']}: cover image failed ({e}), the frame is used without the zoom")
            return None, None

    def work(self):
        while True:
            with self.lock:
                it = None
                if self.running:
                    it = next((x for x in self.items if x["status"] == "queued"), None)
                    if it:
                        it["status"] = "working"
                    else:
                        self.log("queue finished")
                if not it:
                    self.running = False
                    self.thread = None
                    break
            self.changed()
            p = it["plan"]
            clip = self.project.by_stem.get(p["stem"])
            try:
                if clip is None:
                    raise RuntimeError("the clip is not in the project any more")
                used, total = api.quota(p["account"])
                if total and used >= total:
                    raise api.ApiError(f"publishing limit reached ({used} of {total} in 24 h)")
                self.log(f"{p['stem']}: making the upload copy")
                path, bad, summary = copies.make(clip.path, clip.stem, p["picture"], p["trim"], p["loudnorm"], log=self.log)
                if bad:
                    raise RuntimeError("copy out of spec: " + "; ".join(bad))
                self.log(f"{p['stem']}: {summary}; uploading")
                cover_url, remote = self.cover(clip, p)
                try:
                    entry = api.publish_reel(path, clip.stem, p["caption"], p["collaborators"], p["trial"],
                                             grid=p["grid"], thumb_offset_ms=p["thumb_offset_ms"], user_tags=p["user_tags"],
                                             cover_url=cover_url,
                                             location_id=p["location_id"], audio_name=p["audio_name"],
                                             account=p["account"], publish=True, log=self.log,
                                             extra={"source": "queue", "trim": p["trim"], "loudnorm": p["loudnorm"]})
                finally:
                    if remote:
                        covers.remove(remote)
                it.update(status="done", permalink=entry.get("permalink"), media_id=entry.get("media_id"))
                self.log(f"{p['stem']}: published {entry.get('permalink')}")
            except Exception as e:
                it.update(status="failed", error=str(e))
                self.log(f"{p['stem']}: FAILED: {e}; the queue is paused")
                self.running = False
            self.changed()
            if self.running and any(x["status"] == "queued" for x in self.items) and self.gap_min > 0:
                self.log(f"next post in {self.gap_min:g} min")
                self.wake.wait(self.gap_min * 60)
                self.wake.clear()
        self.changed()
