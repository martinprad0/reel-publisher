"""Clips page (1st tab): the project folder and the clips to work on.

    Folder           Open folder… chooses the project's folder (an event export, a dance_tagger
                     camera folder or any folder of videos); the menu next to it reopens a
                     project. The folder's project is created on first use.
    Grid             every clip that is not discarded, as thumbnails of its middle frame.
                     Badges: ✓ posted, ✎ edited (a Resolve edit), mal grabado.
                     Click a clip to pick or unpick it; Shift+click picks or unpicks everything
                     from the last clicked clip. Picked clips have a check mark and go on to
                     Edit, Tags & text and Upload.
    Filters          search (dancer, section, file), section, and show all / picked / not picked
                     / not published; "Pick shown" and "Unpick shown" act on what is listed.
"""

import os

from gi.repository import Gdk, Gio, GLib, Gtk

from ..project import project_files
from .grid import ClipStore, tile_factory

SHOW = ["All clips", "Picked", "Not picked", "Not published", "Published"]


class ClipsPage(Gtk.Box):
    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.app = app
        self.last = None
        for m in ("start", "end", "top"):
            getattr(self, f"set_margin_{m}")(12)

        top = Gtk.Box(spacing=8)
        self.folder = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, css_classes=["heading"])
        top.append(Gtk.Image(icon_name="folder-videos-symbolic"))
        top.append(self.folder)
        open_btn = Gtk.Button(label="Open folder…", css_classes=["pill"])
        open_btn.connect("clicked", lambda *_: self.choose_folder())
        top.append(open_btn)
        self.recent = Gtk.MenuButton(icon_name="document-open-recent-symbolic", tooltip_text="Projects",
                                     css_classes=["flat"])
        top.append(self.recent)
        self.append(top)

        bar = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry(placeholder_text="Dancer, section or file", width_request=260)
        self.search.connect("search-changed", lambda *_: self.refresh())
        bar.append(self.search)
        self.section = Gtk.DropDown.new_from_strings(["All sections"])
        self.section.connect("notify::selected", lambda *_: self.refresh())
        bar.append(self.section)
        self.show = Gtk.DropDown.new_from_strings(SHOW)
        self.show.connect("notify::selected", lambda *_: self.refresh())
        bar.append(self.show)
        bar.append(Gtk.Box(hexpand=True))
        self.count = Gtk.Label(css_classes=["dim-label"])
        bar.append(self.count)
        for text, cb in (("Pick shown", lambda: self.pick_shown(True)), ("Unpick shown", lambda: self.pick_shown(False))):
            b = Gtk.Button(label=text, css_classes=["flat"])
            b.connect("clicked", lambda *_, cb=cb: cb())
            bar.append(b)
        go = Gtk.Button(label="Edit picked clips →", css_classes=["pill", "suggested-action"])
        go.connect("clicked", lambda *_: app.pages.set_visible_child_name("edit"))
        bar.append(go)
        self.append(bar)

        self.clips = ClipStore()
        factory = tile_factory(app, "raw", 150, 266, badge=self.badge,
                               subtitle=lambda c: f"{c.section or 'no section'} · {c.duration:.0f} s",
                               on_click=self.on_click, check=lambda c: c.stem in self.app.picked_set,
                               store=self.clips)
        self.grid = Gtk.GridView(model=Gtk.NoSelection(model=self.clips.store), factory=factory,
                                 max_columns=30, min_columns=2, css_classes=["clip-grid"])
        self.append(Gtk.ScrolledWindow(child=self.grid, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

    def badge(self, clip):
        if clip.stem in self.app.published:
            return "✓ posted"
        parts = (["✎ edited"] if clip.edited else []) + (["mal grabado"] if "unwanted" in clip.flags else [])
        return " · ".join(parts)

    # -- project --
    def load(self):
        p = self.app.project
        self.folder.set_text((p.data.get("folder") or p.name).replace(os.path.expanduser("~"), "~", 1))
        self.folder.set_tooltip_text(p.data.get("folder") or "")
        sections = sorted({c.section for c in p.clips if c.section})
        self.section.set_model(Gtk.StringList.new(["All sections", *sections]))
        menu = Gio.Menu()
        for f in project_files():
            menu.append(f.stem, f"app.project::{f.stem}")
        self.recent.set_menu_model(menu)
        self.refresh()

    def choose_folder(self):
        dlg = Gtk.FileDialog(title="The project folder (an event export or a folder of videos)", modal=True)
        start = self.app.project.data.get("folder")
        if start:
            dlg.set_initial_folder(Gio.File.new_for_path(os.path.expanduser(start)))

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            if f and f.get_path():
                self.app.open_folder(f.get_path())
        dlg.select_folder(self.app.win, None, done)

    # -- grid --
    def shown(self):
        text = self.search.get_text().strip().lower()
        sec = self.section.get_selected()
        sec_name = self.section.get_model().get_string(sec) if sec > 0 else None
        mode = self.show.get_selected()
        picked, pub = self.app.picked_set, self.app.published
        out = []
        for c in self.app.project.clips:
            if text and not any(text in s.lower() for s in (*c.people, c.section or "", c.stem)):
                continue
            if sec_name and c.section != sec_name:
                continue
            if (mode == 1 and c.stem not in picked) or (mode == 2 and c.stem in picked) \
                    or (mode == 3 and c.stem in pub) or (mode == 4 and c.stem not in pub):
                continue
            out.append(c)
        return out

    def refresh(self):
        clips = self.shown()
        self.clips.set(clips)
        self.update_count(len(clips))

    def update_count(self, shown=None):
        if shown is None:
            shown = self.clips.store.get_n_items()
        self.count.set_text(f"{len(self.app.picked_set)} picked · {shown} shown of {len(self.app.project.clips)}")

    def on_click(self, clip, gesture, n):
        if gesture.get_current_button() != Gdk.BUTTON_PRIMARY or n != 1:
            return
        shift = gesture.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK
        picked = set(self.app.picked_set)
        on = clip.stem not in picked
        if shift and self.last and self.last in self.clips.pos:
            a, b = sorted((self.clips.pos[self.last], self.clips.pos[clip.stem]))
            stems = [self.clips.clip_at(i).stem for i in range(a, b + 1)]
            on = self.last in picked                     # extend the last click's choice
        else:
            stems = [clip.stem]
        picked = picked | set(stems) if on else picked - set(stems)
        self.last = clip.stem
        self.app.set_picked(picked)
        for s in stems:
            self.clips.refresh(s)
        self.update_count()

    def pick_shown(self, on):
        stems = {c.stem for c in self.shown()}
        picked = set(self.app.picked_set)
        self.app.set_picked(picked | stems if on else picked - stems)
        self.clips.refresh_all()
        self.update_count()

    def thumb_ready(self, stem):
        self.clips.refresh(stem)
