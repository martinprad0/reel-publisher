"""A project (one event folder) and its clips.

projects/<name>.json holds what is shared by every clip of the project:

    name, event            the project and the event name
    folder                 the folder the project was opened from (Clips page)
    tag_folders            dance_tagger folders whose tags/ say who and what each clip is
    tag_dirs               folders with tag files directly (an export's Metadata/tags)
    video_dirs             where the videos are, first match wins
    people                 people.json (Instagram handles)
    export_root            the event export on this machine (People/, Moments/, Files/), used to
                           resolve dropped links; its Metadata/tags also gives the edited videos
                           (Files/<stem>_edit.MP4, "edited" in additional), which no camera
                           folder has
    events_file, event_key dance_tagger's events.json and this event's key in it: its "labels"
                           (prelims -> Filtros …) name the tags in captions and in the export
    account                the Instagram account that posts
    caption                the caption template; tokens: its fill-in words (caption.py)
    picked                 the clips picked in the Clips page, in recording order
    upload                 upload defaults (UPLOAD_DEFAULTS)
    doctor                 picture defaults (doctor.py)

work/clips/<stem>.json holds what was changed for one clip: its own caption, upload options,
picture settings, collaborators, trim, cover and cover zoom (cover_crop). A key that is missing there means "use the
project's". work/history/<stem>.json keeps the clip's picture settings after every change
(undo / redo). Both are written at once on every change. Tags and people.json are only read.
"""

import json
import os
import re
import threading
from pathlib import Path

from . import caption, doctor

HERE = Path(__file__).resolve().parent.parent
PROJECTS = HERE / "projects"
CLIPS = HERE / "work" / "clips"
HISTORY = HERE / "work" / "history"
VIDEO_EXTS = {".mp4", ".mov", ".m4v"}
PEOPLE = os.path.join(os.environ.get("DANCE_TAGGER_VIDEOS", "~/Videos/ZV-E10"), "people.json")
EVENTS = os.environ.get("DANCE_TAGGER_EVENTS", "~/dance-tagger/tools/events.json")
HISTORY_MAX = 200

# safe defaults: a MANUAL trial reel (shown to non-followers first), hidden from the main grid,
# no collaborators, nobody tagged
UPLOAD_DEFAULTS = {
    "trial": "MANUAL",              # "" (normal reel), "MANUAL", "SS_PERFORMANCE"
    "grid": False,                  # share_to_feed: also on the main profile grid
    "collab_dancers": False,        # the clip's dancers (people.json handles) as collaborators
    "extra_collaborators": [],
    "tag_dancers": False,           # user_tags: tag the dancers in the reel
    "location_id": "",
    "audio_name": "",
    "loudnorm": False,              # even out the loudness (EBU R128, -14 LUFS)
    "auto_cover": True,             # Instagram picks the cover; off: the chosen frame (thumb_offset)
}


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.part")   # threads write too
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def handle_of(value):
    """A people.json Instagram value ("@x", "x", "instagram.com/x/") as a bare handle."""
    v = (value or "").strip()
    if "instagram.com/" in v:
        v = v.split("instagram.com/", 1)[1].split("?")[0].strip("/").split("/")[0]
    return v.lstrip("@").strip() or None


class Clip:
    def __init__(self, path, rec, handles):
        self.path = path
        self.stem = path.stem
        self.rec = rec
        self.people = rec.get("people", [])
        self.section = rec.get("time")
        self.recorded = rec.get("recorded") or ""
        self.duration = float(rec.get("duration_s") or 0)
        self.flags = rec.get("additional", [])
        self.edited = "edited" in self.flags        # an edit (Resolve), not the camera clip
        self.handles = {n: handles.get(n.lower()) for n in self.people}

    def tag(self, cat, labels=None):
        v = (self.rec.get("time_tags") or {}).get(cat)
        names = (labels or {}).get(cat, {})
        vals = v if isinstance(v, list) else [v] if v else []
        return " ".join(names.get(t, t) for t in vals)

    def section_label(self, labels=None):
        """The section name with the tag labels: "Filtros Popping" for prelims popping."""
        tt = self.rec.get("time_tags") or {}
        if not labels or not any(t in labels.get(cat, {}) for cat, v in tt.items()
                                 for t in (v if isinstance(v, list) else [v])):
            return self.section or ""
        return " ".join(x for x in (self.tag(cat, labels) for cat in tt) if x) or self.section or ""

    def title(self):
        return f"{' & '.join(self.people) or 'Unknown'} · {self.section or 'no section'}"


class Project:
    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text())
        self.data["upload"] = {**UPLOAD_DEFAULTS, **self.data.get("upload", {})}
        self.data["doctor"] = doctor.clean(self.data.get("doctor"))
        self.data.setdefault("tokens", caption.default_tokens(self.data.get("event", self.data["name"])))
        self.data.setdefault("picked", [])
        self.clips = []
        self.load_clips()

    @property
    def name(self):
        return self.data["name"]

    def save(self):
        write_atomic(self.path, self.data)

    def people(self):
        """{lower-case name or other name: handle}"""
        f = Path(self.data.get("people", PEOPLE)).expanduser()
        if not f.exists():
            return {}
        out = {}
        for name, info in json.loads(f.read_text()).get("people", {}).items():
            h = handle_of(info.get("instagram"))
            if h:
                out[name.lower()] = h
                for other in info.get("other_names") or []:
                    out.setdefault(str(other).lower(), h)
        return out

    # -- tag labels (shared with dance_tagger's export through events.json) --
    def events_path(self):
        f = self.data.get("events_file")
        return Path(f).expanduser() if f else None

    def labels(self):
        """{category: {tag: label}}"""
        f = self.events_path()
        if not f or not f.exists():
            return self.data.get("labels", {})
        return json.loads(f.read_text()).get(self.data.get("event_key", self.name), {}).get("labels", {})

    def set_label(self, cat, tag, text):
        """Without an events.json (a folder dance_tagger doesn't export) the names stay in the
        project file."""
        f = self.events_path()
        if f and f.exists():
            events = json.loads(f.read_text())
            cats = events.setdefault(self.data.get("event_key", self.name), {}).setdefault("labels", {})
        else:
            events, cats = None, self.data.setdefault("labels", {})
        text = " ".join(text.split())
        if text and text != tag:
            cats.setdefault(cat, {})[tag] = text
        else:
            cats.get(cat, {}).pop(tag, None)
            if cat in cats and not cats[cat]:
                del cats[cat]
        if events is not None:
            write_atomic(f, events)
        else:
            self.save()

    def tag_values(self):
        """{category: {tag: number of clips}} of every section tag in the clips."""
        out = {}
        for c in self.clips:
            for cat, v in (c.rec.get("time_tags") or {}).items():
                for t in (v if isinstance(v, list) else [v]):
                    if t:
                        out.setdefault(cat, {}).setdefault(t, 0)
                        out[cat][t] += 1
        return out

    # -- clips --
    def find_video(self, name):
        for d in self.data["video_dirs"]:
            p = Path(d).expanduser() / name
            if p.exists():
                return p
        return None

    def load_clips(self):
        """Every clip that is not discarded, in recording order."""
        handles = self.people()
        tags, names = {}, set()
        for folder in self.data.get("tag_folders", []):
            folder = Path(folder).expanduser()
            self._read_tags(folder / "tags", tags)
            if folder.is_dir():
                names |= {v.name for v in folder.iterdir()
                          if v.suffix.lower() in VIDEO_EXTS and not v.name.startswith(".")}
        for d in self.data.get("tag_dirs", []):
            self._read_tags(Path(d).expanduser(), tags)
        if self.data.get("export_root"):               # edited videos: tag files only in the export
            export_tags = {}
            self._read_tags(Path(self.data["export_root"]).expanduser() / "Metadata" / "tags", export_tags)
            for stem, r in export_tags.items():
                if stem not in tags and "edited" in r.get("additional", []):
                    tags[stem] = r
        names |={r["video"] for r in tags.values() if r.get("video")}
        if not names:                                  # a plain folder of videos, no tags
            for d in self.data["video_dirs"]:
                d = Path(d).expanduser()
                if d.is_dir():
                    names |= {v.name for v in d.iterdir()
                              if v.suffix.lower() in VIDEO_EXTS and not v.name.startswith(".")}
        clips = []
        for name in sorted(names):
            rec = tags.get(Path(name).stem, {})
            if "discarded" in rec.get("additional", []):
                continue
            path = self.find_video(name)
            if path:
                if not rec.get("duration_s"):
                    rec = {**rec, "duration_s": _duration(path)}
                clips.append(Clip(path, rec, handles))
        clips.sort(key=lambda c: (c.recorded, c.stem))
        self.clips = clips
        self.by_stem = {c.stem: c for c in clips}

    @staticmethod
    def _read_tags(d, out):
        for f in d.glob("*.json"):
            if f.name != "_sections.json":
                try:
                    out[f.stem] = json.loads(f.read_text())
                except ValueError:
                    pass

    def picked(self):
        """The picked clips, in recording order."""
        chosen = set(self.data["picked"])
        return [c for c in self.clips if c.stem in chosen]

    def set_picked(self, stems):
        order = {c.stem: i for i, c in enumerate(self.clips)}
        self.data["picked"] = sorted(set(stems) & set(order), key=order.get)
        self.save()

    # -- per clip state --
    def state(self, clip):
        f = CLIPS / f"{clip.stem}.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def set_state(self, clip, **changes):
        st = self.state(clip)
        for k, v in changes.items():
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
        f = CLIPS / f"{clip.stem}.json"
        if st:
            write_atomic(f, st)
        else:
            f.unlink(missing_ok=True)

    def upload(self, clip):
        return {**self.data["upload"], **self.state(clip).get("upload", {})}

    def cover_time(self, clip):
        """The cover frame in seconds of the clip, or None when Instagram picks it (the tick).
        Without a chosen frame it is the middle of the trimmed part."""
        if self.upload(clip)["auto_cover"]:
            return None
        st = self.state(clip)
        if st.get("cover") is not None:
            return st["cover"]
        lo, hi = st.get("trim") or (0.0, clip.duration)
        return round((lo + hi) / 2, 3)

    def cover_crop(self, clip):
        """The cover's zoom, [x, y, size] of the post frame (covers.py), or None: the whole frame."""
        if self.upload(clip)["auto_cover"]:
            return None
        return self.state(clip).get("cover_crop")

    def set_cover(self, clip, t, crop=None):
        """Choose a cover frame (and zoom): it is used from now on (the tick goes off for this clip)."""
        self.set_state(clip, cover=t, cover_crop=crop)
        up = dict(self.state(clip).get("upload", {}))
        if self.data["upload"]["auto_cover"]:
            up["auto_cover"] = False
        else:
            up.pop("auto_cover", None)
        self.set_state(clip, upload=up or None)

    def picture(self, clip):
        """(doctor settings, True when the clip has its own)"""
        own = self.state(clip).get("doctor")
        return doctor.clean(own if own is not None else self.data["doctor"]), own is not None

    def set_picture(self, clip, settings):
        """The clip's own picture settings (None: follow the project default), recorded in its
        undo history."""
        self.set_state(clip, doctor=None if settings is None else doctor.clean(settings))
        self.remember(clip)

    # -- undo history of the picture settings --
    def _history(self, clip):
        f = HISTORY / f"{clip.stem}.json"
        if f.exists():
            return json.loads(f.read_text())
        return {"items": [], "pos": -1}

    def remember(self, clip):
        h = self._history(clip)
        now = self.picture(clip)[0]
        if h["items"] and 0 <= h["pos"] < len(h["items"]) and h["items"][h["pos"]] == now:
            return
        h["items"] = h["items"][:h["pos"] + 1] + [now]
        h["items"] = h["items"][-HISTORY_MAX:]
        h["pos"] = len(h["items"]) - 1
        write_atomic(HISTORY / f"{clip.stem}.json", h)

    def undo(self, clip, step=-1):
        """Go back (step=-1) or forward (+1) in the picture history; True when it moved."""
        h = self._history(clip)
        if not h["items"]:
            h = {"items": [doctor.neutral()], "pos": 0}
        pos = h["pos"] + step
        if not 0 <= pos < len(h["items"]):
            return False
        h["pos"] = pos
        write_atomic(HISTORY / f"{clip.stem}.json", h)
        self.set_state(clip, doctor=h["items"][pos])
        return True

    def collaborators(self, clip):
        st = self.state(clip)
        if "collaborators" in st:
            return st["collaborators"]
        return self.default_collaborators(clip)

    def default_collaborators(self, clip):
        """The collaborators the options give (dancers on/off + others), without a hand-made list."""
        up = self.upload(clip)
        out = [clip.handles[n] for n in clip.people if clip.handles.get(n)] if up["collab_dancers"] else []
        out += [h for h in up["extra_collaborators"] if h not in out]
        return out[:3]

    def set_collaborators(self, clip, handles):
        """A hand-made list, kept only when it differs from what the options give."""
        self.set_state(clip, collaborators=None if handles == self.default_collaborators(clip) else handles)

    # -- copy / paste of everything about a post (Upload tab) --
    def post_settings(self, clip):
        """The clip's post options as a rule that fits any clip: the upload options, whether its
        dancers are collaborators, the other collaborators, and its own caption (or None)."""
        chosen = self.collaborators(clip)
        dancers = [clip.handles[n] for n in clip.people if clip.handles.get(n)]
        up = dict(self.upload(clip))
        up["collab_dancers"] = all(h in chosen for h in dancers) if dancers else up["collab_dancers"]
        up["extra_collaborators"] = [h for h in chosen if h not in dancers]
        return {"upload": up, "caption": self.state(clip).get("caption")}

    def set_post_settings(self, clip, settings, caption=True):
        up = settings["upload"]
        diff = {k: v for k, v in up.items() if self.data["upload"].get(k) != v}
        self.set_state(clip, upload=diff or None, collaborators=None)
        if caption:
            self.set_state(clip, caption=settings.get("caption"))

    def post_default(self, clip):
        self.set_state(clip, upload=None, collaborators=None, caption=None)

    def caption(self, clip):
        own = self.state(clip).get("caption")
        if own is not None:
            return own
        return caption.fill(self.data["caption"], self.data["tokens"], clip, self.labels())


def _duration(path):
    from .ff import video_info
    try:
        return video_info(path)[3]
    except Exception:
        return 0.0


def project_files():
    return sorted(PROJECTS.glob("*.json"))


def open_project(name=None):
    files = project_files()
    if name:
        files = [f for f in files if f.stem == name]
    if not files:
        raise SystemExit(f"no project {name or ''} in {PROJECTS}")
    return Project(files[0])


def for_folder(folder):
    """The project of a folder: the existing one, or a new one shaped by what is inside.

    - an event export (Files/, Metadata/tags/) that dance_tagger's events.json knows: tags from
      the camera folders (the live ones), videos from Files/ then the camera folders
    - any other export: tags from Metadata/tags, videos from Files/
    - a dance_tagger camera folder (tags/ next to the videos)
    - a plain folder of videos: no tags
    """
    folder = Path(folder).expanduser().resolve()
    for f in project_files():
        data = json.loads(f.read_text())
        if data.get("folder") and Path(data["folder"]).expanduser().resolve() == folder:
            return Project(f)
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", folder.name).strip("_") or "project"
    while (PROJECTS / f"{name}.json").exists():
        name += "_2"
    data = {"name": name, "event": folder.name, "folder": str(folder), "people": PEOPLE,
            "account": "", "caption": "@name · @round @style\n\n@instagram_users",
            "picked": []}
    events_file = Path(EVENTS).expanduser()
    events = json.loads(events_file.read_text()) if events_file.exists() else {}
    known = next((k for k, ev in events.items()
                  if Path(ev.get("local_out", "")).expanduser().resolve() == folder), None)
    if known:
        cams = [str(Path(os.environ.get("DANCE_TAGGER_VIDEOS", "~/Videos/ZV-E10")) / f) for f in events[known]["folders"]]
        data.update(tag_folders=cams, video_dirs=[str(folder / "Files"), *cams], export_root=str(folder),
                    events_file=EVENTS, event_key=known)
    elif (folder / "Files").is_dir():
        data.update(tag_dirs=[str(folder / "Metadata" / "tags")], video_dirs=[str(folder / "Files")],
                    export_root=str(folder))
    elif (folder / "tags").is_dir():
        data.update(tag_folders=[str(folder)], video_dirs=[str(folder)])
    else:
        data.update(video_dirs=[str(folder)])
    PROJECTS.mkdir(parents=True, exist_ok=True)
    write_atomic(PROJECTS / f"{name}.json", data)
    return Project(PROJECTS / f"{name}.json")
