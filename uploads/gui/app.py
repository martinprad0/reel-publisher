"""The uploader window (libadwaita, dark): four tabs, in the order of the work.

    Clips        choose the project folder and pick the clips (clips_page.py)
    Edit         picture, trim and cover of the picked clips, one by one (edit_page.py)
    Tags & text  the caption template, its @words, the tag names (texts_page.py)
    Upload       the posts as they will look, their captions and options, the queue (upload_page.py)

Panels call App methods and never each other:
    open_folder(path) / set_project(project)
    set_picked(stems)           the picked clips changed
    open_clip(clip)             open a clip in the Edit tab (filmstrip, drop)
    picture_changed(settings)   the open clip's picture settings changed: the viewer follows live
    set_trim(end) / clear_trim() / set_cover(t)
    captions_changed()          the template, its @words or the tag names changed
    posts_changed(stems)        these clips' posts look different now
    published_changed()         the ledger or the queue changed
    frame_shown(w, h, rgba)     a frame reached the viewer (scopes)
    reload_viewer(keep)         proxy <-> 4K original
    toggle_popout()             the viewer in its own window or back
Dropping a video, a People/Moments link or a site address on the window picks that clip and
opens it in the Edit tab (links.py: a link counts as its target).
Thumbnails (thumbs.py), proxies, per-clip settings and their undo history are all on disk and
written on every change; work/ui.json remembers the last project.
"""

import json
import sys
import threading
from collections import deque

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk      # noqa: E402

from .. import api, doctor, ff, links                           # noqa: E402
from ..project import HERE, for_folder, open_project, project_files, write_atomic   # noqa: E402
from ..thumbs import Thumbs                                      # noqa: E402
from .clips_page import ClipsPage                                # noqa: E402
from .edit_page import EditPage                                  # noqa: E402
from .grid import Textures                                       # noqa: E402
from .picture_panel import PicturePanel                          # noqa: E402
from .texts_page import TextsPage                                # noqa: E402
from .upload_page import UploadPage                              # noqa: E402
from .viewer import Stage                                        # noqa: E402
from .widgets import background, install_css                     # noqa: E402

PROXIES = HERE / "work" / "proxies"
UI = HERE / "work" / "ui.json"


class Proxies:
    """Makes preview proxies one at a time in a thread; the open clip goes first."""

    def __init__(self, app):
        self.app = app
        self.queue = deque()
        self.lock = threading.Lock()
        self.running = False

    def path(self, clip):
        return PROXIES / f"{clip.stem}.mp4"

    def ready(self, clip):
        p = self.path(clip)
        return p if p.exists() else None

    def want(self, clip, front=True):
        if self.ready(clip):
            return
        with self.lock:
            if clip in self.queue:
                self.queue.remove(clip)
            (self.queue.appendleft if front else self.queue.append)(clip)
            if self.running:
                return
            self.running = True
        threading.Thread(target=self.work, daemon=True).start()

    def work(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.running = False
                    return
                clip = self.queue.popleft()
            if self.ready(clip):
                continue
            try:
                ff.make_proxy(clip.path, self.path(clip))
                GLib.idle_add(lambda c=clip: (self.app.proxy_done(c), False)[1])
            except Exception as e:
                err = e
                GLib.idle_add(lambda c=clip: (self.app.toast(f"Preview of {c.stem} failed: {err}"), False)[1])


class App(Adw.Application):
    def __init__(self, project_name=None):
        super().__init__(application_id="io.github.martinprad0.ReelPublisher", flags=Gio.ApplicationFlags.NON_UNIQUE)
        if project_name is None:
            last = json.loads(UI.read_text()).get("project") if UI.exists() else None
            if last and any(f.stem == last for f in project_files()):
                project_name = last
        self.project = open_project(project_name)
        self.cur = None
        self.published = {}
        self.picked_set = set()
        self.proxies = Proxies(self)
        self.textures = Textures()
        self.thumbs = None
        self.popout = None
        self.frame_size = None
        self.strip_for = None
        self.rotations = {}
        self.dirty = set()

    def do_activate(self):
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        install_css()
        self.win = Adw.ApplicationWindow(application=self, default_width=1800, default_height=1050)
        self.toasts = Adw.ToastOverlay()
        act = Gio.SimpleAction.new("project", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.set_project(open_project(v.get_string())))
        self.add_action(act)

        self.stage = Stage(self)
        self.picture = PicturePanel(self)
        self.pages = Adw.ViewStack()
        self.clips = ClipsPage(self)
        self.edit = EditPage(self, self.stage, self.picture)
        self.texts = TextsPage(self)
        self.upload = UploadPage(self)
        for widget, name, title, icon in ((self.clips, "clips", "Clips", "view-grid-symbolic"),
                                          (self.edit, "edit", "Edit", "applications-graphics-symbolic"),
                                          (self.texts, "texts", "Tags & text", "format-text-plaintext-symbolic"),
                                          (self.upload, "upload", "Upload", "mail-send-symbolic")):
            self.pages.add_titled_with_icon(widget, name, title, icon)
        self.pages.connect("notify::visible-child-name", lambda *_: self.on_page())
        header = Adw.HeaderBar(title_widget=Adw.ViewSwitcher(stack=self.pages, policy=Adw.ViewSwitcherPolicy.WIDE))
        self.project_label = Gtk.Label(css_classes=["heading"])
        header.pack_start(self.project_label)
        self.token = Gtk.Label(css_classes=["caption"])
        header.pack_end(self.token)
        view = Adw.ToolbarView(content=self.pages)
        view.add_top_bar(header)
        self.toasts.set_child(view)
        self.win.set_content(self.toasts)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.win.add_controller(keys)
        drop = Gtk.DropTarget.new(GObject.TYPE_NONE, Gdk.DragAction.COPY | Gdk.DragAction.LINK)
        drop.set_gtypes([Gdk.FileList, GObject.TYPE_STRING])
        drop.connect("drop", self.on_drop)
        self.win.add_controller(drop)

        self.set_project(self.project)
        self.win.present()
        self.check_token()
        GLib.timeout_add(800, lambda: (self.upload.ask_resume(), False)[1])

    def do_shutdown(self):
        # pipelines still decoding at exit can crash in GStreamer's GL thread
        if getattr(self, "stage", None):
            self.stage.engine.stop()
            self.upload.mini.stop()
        if self.thumbs:
            self.thumbs.stop(wait=3.0)
        Adw.Application.do_shutdown(self)

    # -- project --
    def set_project(self, project):
        if self.thumbs:
            self.thumbs.stop()
        self.stage.engine.stop()
        self.upload.mini.stop()
        self.project = project
        self.cur = None
        self.published = api.published()
        self.picked_set = set(project.data["picked"])
        self.thumbs = Thumbs(project, self.proxies.ready, self.thumb_ready)
        self.win.set_title(f"Instagram uploads · {project.name}")
        self.project_label.set_text(project.name)
        write_atomic(UI, {"project": project.name})
        self.clips.load()
        self.dirty = {"edit", "texts", "upload"}
        page = project.data.get("ui", {}).get("page")
        if page and page != self.pages.get_visible_child_name():
            self.pages.set_visible_child_name(page)
        else:
            self.on_page()
        for c in project.picked():
            self.proxies.want(c, front=False)

    def open_folder(self, path):
        try:
            self.set_project(for_folder(path))
            self.toast(f"Project {self.project.name}: {len(self.project.clips)} clips")
        except Exception as e:
            self.toast(f"Can't open that folder: {e}")

    def set_picked(self, stems):
        self.project.set_picked(stems)
        self.picked_set = set(self.project.data["picked"])
        self.dirty |= {"edit", "texts", "upload"}
        for c in self.project.picked():
            self.proxies.want(c, front=False)

    def on_page(self):
        name = self.pages.get_visible_child_name()
        self.project.data.setdefault("ui", {})["page"] = name
        if name != "edit":
            self.stage.engine.pause()
        if name != "upload":
            self.upload.leave()
        if name in self.dirty:
            self.dirty.discard(name)
            getattr(self, {"edit": "edit", "texts": "texts", "upload": "upload"}[name]).load()
        elif name == "upload":
            self.upload.play_preview()
        if name == "texts":
            self.texts.update_preview()
        self.project.save()

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def check_token(self):
        def done(exp):
            if exp is None:
                self.token.set_text("token does not expire")
                return
            hours = (exp - exp.now(exp.tzinfo)).total_seconds() / 3600
            self.token.set_text(f"token: {'EXPIRED' if hours < 0 else f'{hours:.0f} h left' if hours < 72 else f'until {exp:%b %d}'}")
            self.token.set_css_classes(["caption", "error" if hours < 0 else "warning" if hours < 72 else "dim-label"])
        background(api.token_expiry, done,
                   lambda e: (self.token.set_text("token problem"), self.token.set_css_classes(["caption", "error"]),
                              self.token.set_tooltip_text(str(e))))

    # -- keys and drops --
    def on_key(self, _ctl, keyval, _code, state):
        focus = self.win.get_focus()
        if isinstance(focus, (Gtk.Text, Gtk.TextView, Gtk.Editable)):
            return False
        page = self.pages.get_visible_child_name()
        if page == "edit" and self.edit.get_visible_child_name() == "work":
            if self.edit.key(keyval, state):
                return True
            if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
                return False
            return self.stage.key(keyval, state)
        if page == "upload" and self.upload.get_visible_child_name() == "work":
            return self.upload.key(keyval, state)
        return False

    def on_drop(self, _target, value, _x, _y):
        items = value.get_files() if isinstance(value, Gdk.FileList) else [value]
        for item in items:
            text = item if isinstance(item, str) else (item.get_path() or item.get_uri())
            stem = links.clip_stem(text, self.project.data.get("export_root"))
            clip = self.project.by_stem.get(stem)
            if clip:
                if clip.stem not in self.picked_set:
                    self.set_picked(self.picked_set | {clip.stem})
                    self.clips.refresh()
                self.pages.set_visible_child_name("edit")
                if "edit" in self.dirty:
                    self.dirty.discard("edit")
                    self.edit.load()
                self.edit.show_clip(clip)
                self.toast(f"Opened {clip.title()}")
                return True
        self.toast("That is not a clip of this project")
        return False

    # -- the open clip (Edit tab) --
    def open_clip(self, clip):
        self.cur = clip
        self.project.data.setdefault("ui", {})["clip"] = clip.stem
        self.picture.load(clip)
        self.strip_for = None
        self.update_marks()
        self.edit.update_bar()
        if self.proxies.ready(clip) or self.stage.fullres.get_active():
            self.reload_viewer()
        else:
            self.stage.engine.stop()
            self.stage.canvas.clear()
            self.stage.show_message("Making the preview… (about 5 s)")
            self.proxies.want(clip)

    def proxy_done(self, clip):
        if self.cur is clip and self.stage.engine.play is None:
            self.reload_viewer()
        self.upload.proxy_done(clip)

    def proxy_path(self):
        return self.proxies.ready(self.cur) if self.cur else None

    def reload_viewer(self, keep=False):
        """(Re)open the open clip in the viewer: the proxy, or the 4K original with Full
        resolution. keep=True stays at the same moment (switching resolution)."""
        clip = self.cur
        if not clip:
            return
        full = self.stage.fullres.get_active()
        path = clip.path if full else self.proxy_path()
        if not path:
            self.proxies.want(clip)
            return
        if full:
            if clip.stem not in self.rotations:
                w, h, rot, _d = ff.video_info(clip.path)
                self.rotations[clip.stem] = (rot, max(w, h))
            rot, long_side = self.rotations[clip.stem]
        else:
            rot, long_side = 0, ff.PROXY_SIDE
        pos = self.stage.engine.position() if keep and self.stage.engine.play else None
        self.stage.show_message(None)
        self.stage.engine.settings = self.project.picture(clip)[0]
        self.stage.engine.load(path, rot, long_side)
        lo, _hi = self.trim(clip)
        cover = self.project.state(clip).get("cover")
        start = pos if pos is not None else (cover if cover is not None else lo)
        GLib.timeout_add(150, lambda: (self.stage.engine.seek(start), False)[1])
        self.frame_size = None
        self.make_strip()

    def frame_shown(self, w, h, data):
        if self.frame_size != (w, h):
            self.frame_size = (w, h)
            self.update_crop()
        self.picture.scopes.update(w, h, data)

    def update_crop(self):
        if self.cur and self.frame_size:
            self.stage.canvas.crop = doctor.crop_box(self.project.picture(self.cur)[0], *self.frame_size)
            self.stage.canvas.clamp()
            self.stage.canvas.queue_draw()

    def picture_changed(self, settings, save=True):
        self.stage.engine.set_settings(settings)
        self.update_crop()
        if self.cur:
            self.edit.picture_edited(self.cur)
            self.posts_changed([self.cur.stem])

    def captions_changed(self):
        self.upload.post.refresh_caption()
        self.upload.store.refresh_all()
        self.upload.replan()

    def posts_changed(self, stems):
        for s in stems:
            self.upload.store.refresh(s)
        self.upload.replan(stems)

    def thumb_ready(self, stem, kind):
        if kind == "raw":
            self.clips.thumb_ready(stem)
        self.edit.thumb_ready(stem)
        self.upload.thumb_ready(stem)

    def make_strip(self):
        clip, proxy = self.cur, self.proxy_path()
        if not (clip and proxy):
            return
        lo, hi = self.trim(clip)
        key = (clip.stem, lo, hi)
        if self.strip_for == key:
            return
        self.strip_for = key

        def done(r):
            if self.strip_for == key:
                self.stage.set_strip(*r)
        background(lambda: ff.strip(proxy, lo, hi, 16), done, lambda e: self.toast(f"Frames strip: {e}"))

    # -- trim and cover --
    def trim(self, clip):
        t = self.project.state(clip).get("trim")
        return (t[0], t[1]) if t else (0.0, clip.duration)

    def set_trim(self, end):
        clip = self.cur
        if not clip:
            return
        t = round(self.stage.engine.position(), 3)
        trim = list(self.trim(clip))
        trim[end] = t
        if trim[1] - trim[0] < 3:
            self.toast("A reel must be at least 3 s long")
            return
        full = trim[0] <= 0.05 and trim[1] >= clip.duration - 0.05
        self.project.set_state(clip, trim=None if full else trim)
        self.marks_changed()

    def clear_trim(self):
        if self.cur:
            self.project.set_state(self.cur, trim=None)
            self.marks_changed()

    def set_cover(self, t):
        if not self.cur:
            return
        if t is not None:
            t = round(t, 3)
            lo, hi = self.trim(self.cur)
            if not lo <= t <= hi:
                self.toast("The cover must be inside the trimmed part")
                return
        if t is None:
            self.project.set_state(self.cur, cover=None)
        else:
            self.project.set_cover(self.cur, t)
        self.marks_changed()
        self.toast(f"Cover at {t:.2f} s" if t is not None else "Instagram picks the cover")

    def marks_changed(self):
        clip = self.cur
        lo, hi = self.trim(clip)
        cover = self.project.state(clip).get("cover")
        if cover is not None and not lo <= cover <= hi:
            self.project.set_state(clip, cover=None, cover_crop=None)
            self.toast("The cover was outside the new trim and was removed")
        self.update_marks()
        self.make_strip()
        self.edit.picture_edited(clip)
        self.posts_changed([clip.stem])

    def update_marks(self):
        clip = self.cur
        if not clip:
            return
        st = self.project.state(clip)
        trim, cover = st.get("trim"), self.project.cover_time(clip)
        self.stage.timeline.trim = trim
        self.stage.timeline.cover = cover
        self.stage.timeline.queue_draw()
        parts = [f"trim {trim[0]:.2f}–{trim[1]:.2f} s" if trim else "full clip",
                 f"cover {cover:.2f} s" if cover is not None else "Instagram picks the cover"]
        self.stage.marks_info.set_text(" · ".join(parts))

    def published_changed(self):
        self.published = api.published()
        self.clips.clips.refresh_all()          # the ✓ posted badges (a post can be unmarked)

    # -- pop-out --
    def toggle_popout(self):
        holder = self.edit.stage_holder
        if self.popout is None:
            holder.remove(self.stage)
            win = Adw.Window(title=f"Preview · {self.project.name}", default_width=900, default_height=1000)
            view = Adw.ToolbarView(content=self.stage)
            view.add_top_bar(Adw.HeaderBar())
            win.set_content(view)
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", lambda _c, kv, _k, st: self.edit.key(kv, st) or self.stage.key(kv, st))
            win.add_controller(keys)
            win.connect("close-request", lambda *_: (self.toggle_popout(), True)[1])
            self.popout = win
            holder.set_visible_child_name("away")
            self.stage.pop_btn.set_tooltip_text("Put the preview back in the main window")
            win.present()
        else:
            win, self.popout = self.popout, None
            win.get_content().set_content(None)
            win.destroy()
            holder.add_named(self.stage, "stage")
            holder.set_visible_child_name("stage")
            self.stage.pop_btn.set_tooltip_text("Open the preview in its own window")


def main(argv=None):
    argv = sys.argv if argv is None else argv
    name = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else None
    app = App(name)
    return app.run([argv[0]])


if __name__ == "__main__":
    sys.exit(main())

