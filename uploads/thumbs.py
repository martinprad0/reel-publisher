"""Thumbnails, cached on disk under work/thumbs/.

    raw/<stem>.jpg            the keyframe nearest the middle of the clip (ffmpeg, only
                              keyframes are decoded: ~0.7 s for a 4K clip)
    post/<stem>-<key>.png     the frame as it will be posted: the doctor settings and the crop
                              applied, at the cover frame (the middle of the trimmed part when
                              Instagram picks the cover), zoomed like the cover;
                              the key is a hash of settings + time, so a change makes a new one

Thumbs.get(clip, kind) answers at once: the cached file's path, or None after asking a worker
thread to make it; on_ready(stem, kind) is then called on the GTK thread.
"""

import hashlib
import json
import threading
from collections import deque
from pathlib import Path

from gi.repository import GLib

from . import covers, doctor, gpu
from .ff import FFMPEG, run

HERE = Path(__file__).resolve().parent.parent
THUMBS = HERE / "work" / "thumbs"
HEIGHT = 320


def raw_path(clip):
    return THUMBS / "raw" / f"{clip.stem}.jpg"


def make_raw(clip):
    dst = raw_path(clip)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.part.jpg")
    mid = max(0.0, clip.duration / 2) if clip.duration else 0.0
    common = ["-frames:v", "1", "-vf", f"scale=-2:{HEIGHT}", "-q:v", "3", str(tmp)]
    try:      # keyframes only: fast, the keyframe nearest after the middle
        run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-skip_frame", "nokey", "-ss", f"{mid:.2f}",
             "-i", str(clip.path), *common])
    except Exception:
        pass
    if not tmp.exists() or tmp.stat().st_size == 0:   # no keyframe after the middle: decode it
        run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-ss", f"{mid:.2f}", "-i", str(clip.path), *common])
    tmp.rename(dst)
    return dst


def post_key(settings, t, crop=None):
    return hashlib.sha1(json.dumps([doctor.clean(settings), round(t, 2)] + ([crop] if crop else []),
                                   sort_keys=True).encode()).hexdigest()[:10]


def make_post(clip, src, settings, t, long_side, crop=None):
    from gi.repository import Gdk
    dst = THUMBS / "post" / f"{clip.stem}-{post_key(settings, t, crop)}.png"
    if dst.exists():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    if crop:      # the cover's zoom: a bigger frame, then its part
        w, h, data = covers.crop_rgba(*gpu.still(src, t, settings, long_side, height=int(HEIGHT / crop[2]) // 2 * 2), crop)
    else:
        w, h, data = gpu.still(src, t, settings, long_side, height=HEIGHT)
    tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
    tmp = dst.with_name(f".{dst.name}.part.png")
    tex.save_to_png(str(tmp))
    tmp.rename(dst)
    for old in dst.parent.glob(f"{clip.stem}-*.png"):      # one post thumbnail per clip
        if old != dst:
            old.unlink(missing_ok=True)
    return dst


class Thumbs:
    def __init__(self, project, proxy_of, on_ready, workers=3):
        self.project = project
        self.proxy_of = proxy_of           # clip -> proxy path or None
        self.on_ready = on_ready
        self.queue = deque()
        self.queued = set()
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.alive = True
        self.threads = [threading.Thread(target=self.work, daemon=True) for _ in range(workers)]
        for t in self.threads:
            t.start()

    def stop(self, wait=0.0):
        """Stop the workers; with wait, give a running GStreamer still time to finish (a
        pipeline torn down at interpreter exit crashes)."""
        with self.lock:
            self.alive = False
            self.queue.clear()
            self.cond.notify_all()
        for t in self.threads:
            t.join(wait)

    def post_args(self, clip):
        settings = self.project.picture(clip)[0]
        st = self.project.state(clip)
        trim = st.get("trim") or [0.0, clip.duration]
        t = self.project.cover_time(clip)
        if t is None:
            t = (trim[0] + trim[1]) / 2
        return settings, t, self.project.cover_crop(clip)

    def get(self, clip, kind="raw", front=False):
        if kind == "raw":
            p = raw_path(clip)
            if p.exists():
                return p
        else:
            settings, t, crop = self.post_args(clip)
            p = THUMBS / "post" / f"{clip.stem}-{post_key(settings, t, crop)}.png"
            if p.exists():
                return p
        self.want(clip, kind, front)
        return None

    def want(self, clip, kind, front=False):
        key = (clip.stem, kind)
        with self.lock:
            if key in self.queued:
                if front:
                    self.queue.remove((clip, kind))
                    self.queue.appendleft((clip, kind))
                return
            self.queued.add(key)
            (self.queue.appendleft if front else self.queue.append)((clip, kind))
            self.cond.notify()

    def work(self):
        while True:
            with self.lock:
                while self.alive and not self.queue:
                    self.cond.wait()
                if not self.alive:
                    return
                clip, kind = self.queue.popleft()
                self.queued.discard((clip.stem, kind))
            try:
                if kind == "raw":
                    if not raw_path(clip).exists():
                        make_raw(clip)
                else:
                    settings, t, crop = self.post_args(clip)
                    proxy = self.proxy_of(clip)
                    src, long_side = (proxy, 1280) if proxy else (clip.path, None)
                    make_post(clip, src, settings, t, long_side, crop)
                GLib.idle_add(lambda s=clip.stem, k=kind: (self.on_ready(s, k), False)[1])
            except Exception as e:                   # a bad clip must not stop the others
                print(f"thumbnail {clip.stem} {kind}: {e}", flush=True)
