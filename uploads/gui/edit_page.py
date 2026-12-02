"""Edit page (2nd tab): the picked clips one by one, like a photo editor's filmstrip.

    Viewer (middle)    the open clip with its picture settings live (viewer.Stage); trim, cover
    Picture (right)    the settings (picture_panel.PicturePanel)
    Filmstrip (bottom) every picked clip as it will be posted (settings, crop, cover frame).
                       Click opens a clip. Ctrl+click and Shift+click select several; the open
                       clip stays open. Right-click (or the buttons above the strip):
                         Copy settings          the open/selected clip's picture settings (1 clip)
                         Paste to selected      the copied settings onto every selected clip
                         Apply open clip's settings to selected
                         Reset selected / Selected use the project default
    Keys               PageUp / PageDown previous / next clip, Ctrl+C / Ctrl+V copy / paste,
                       Ctrl+Z / Ctrl+Shift+Z undo / redo, and the viewer's keys
"""

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import doctor
from .grid import ClipStore, tile_factory


class EditPage(Gtk.Stack):
    def __init__(self, app, stage, picture):
        super().__init__(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.app = app
        self.clipboard = None
        self.thumb_timer = None
        self.quiet = False

        empty = Adw.StatusPage(icon_name="view-grid-symbolic", title="No clips picked",
                               description="Pick the clips to work on in the Clips tab")
        go = Gtk.Button(label="Go to Clips", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        go.connect("clicked", lambda *_: app.pages.set_visible_child_name("clips"))
        empty.set_child(go)
        self.add_named(empty, "empty")

        self.stage_holder = Gtk.Stack(vexpand=True)
        self.stage_holder.add_named(stage, "stage")
        away = Adw.StatusPage(icon_name="window-new-symbolic", title="The preview is in its own window")
        back = Gtk.Button(label="Bring it back", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        back.connect("clicked", lambda *_: app.toggle_popout())
        away.set_child(back)
        self.stage_holder.add_named(away, "away")
        for m in ("start", "end", "top"):
            getattr(stage, f"set_margin_{m}")(8)

        bar = Gtk.Box(spacing=6, margin_start=8, margin_end=8)
        def btn(label, tip, cb, icon=None):
            b = Gtk.Button(label=label, tooltip_text=tip, css_classes=["flat"]) if label else \
                Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat"])
            b.connect("clicked", lambda *_: cb())
            bar.append(b)
            return b
        btn(None, "Previous clip (Page Up)", lambda: self.step(-1), "go-previous-symbolic")
        self.where = Gtk.Label(css_classes=["dim-label", "numeric"])
        bar.append(self.where)
        btn(None, "Next clip (Page Down)", lambda: self.step(1), "go-next-symbolic")
        bar.append(Gtk.Box(hexpand=True))
        self.sel_label = Gtk.Label(css_classes=["dim-label"])
        bar.append(self.sel_label)
        self.copy_btn = btn("Copy", "Copy the picture settings of the open clip (Ctrl+C)", self.copy)
        self.paste_btn = btn("Paste to selected", "Paste the copied settings on the selected clips (Ctrl+V)", self.paste)
        self.apply_btn = btn("Apply to selected", "Give the selected clips the open clip's settings", self.apply_open)

        self.store = ClipStore()
        self.selection = Gtk.MultiSelection(model=self.store.store)
        self.selection.connect("selection-changed", lambda *_: self.on_selection())
        factory = tile_factory(app, "post", 96, 170, badge=self.badge, subtitle=lambda c: c.section or "",
                               store=self.store)
        self.strip = Gtk.ListView(model=self.selection, factory=factory, orientation=Gtk.Orientation.HORIZONTAL,
                                  css_classes=["filmstrip"])
        menu_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        menu_click.connect("pressed", self.on_menu)
        self.strip.add_controller(menu_click)
        strip_box = Gtk.ScrolledWindow(child=self.strip, vscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=226)

        actions = Gio.SimpleActionGroup()
        for name, cb in (("copy", self.copy), ("paste", self.paste), ("apply", self.apply_open),
                         ("reset", self.reset_selected), ("default", self.default_selected)):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_a, cb=cb: cb())
            actions.add_action(a)
        self.actions = actions
        self.insert_action_group("edit", actions)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        left.append(self.stage_holder)
        left.append(bar)
        left.append(strip_box)
        work = Gtk.Paned(start_child=left, end_child=picture, resize_end_child=False, shrink_end_child=False,
                         shrink_start_child=False)
        picture.set_size_request(400, -1)
        self.add_named(work, "work")

    def badge(self, clip):
        own = self.app.project.picture(clip)[1]
        return "own" if own else ""

    # -- clips --
    def load(self):
        clips = self.app.project.picked()
        self.quiet = True
        self.store.set(clips)
        self.quiet = False
        self.set_visible_child_name("work" if clips else "empty")
        if clips:
            cur = self.app.cur if self.app.cur and self.app.cur.stem in self.store.pos else None
            if cur is None:
                ui = self.app.project.data.get("ui", {}).get("clip")
                cur = self.app.project.by_stem.get(ui) if ui in self.store.pos else clips[0]
            self.show_clip(cur)
        self.update_bar()

    def show_clip(self, clip):
        """Select clip alone in the strip, which opens it."""
        i = self.store.pos.get(clip.stem)
        if i is None:
            return
        self.selection.select_item(i, True)
        self.strip.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
        if self.app.cur is not clip:
            self.app.open_clip(clip)

    def on_selection(self):
        if self.quiet:
            return
        sel = self.selected()
        if len(sel) == 1 and sel[0] is not self.app.cur:
            self.app.open_clip(sel[0])
        self.update_bar()

    def selected(self):
        bits = self.selection.get_selection()
        return [self.store.clip_at(bits.get_nth(k)) for k in range(bits.get_size())]

    def step(self, d):
        if not self.app.cur or self.app.cur.stem not in self.store.pos:
            return
        i = self.store.pos[self.app.cur.stem] + d
        if 0 <= i < self.store.store.get_n_items():
            self.show_clip(self.store.clip_at(i))

    def update_bar(self):
        n = self.store.store.get_n_items()
        i = self.store.pos.get(self.app.cur.stem, -1) + 1 if self.app.cur else 0
        self.where.set_text(f"{i} / {n}")
        sel = len(self.selected())
        self.sel_label.set_text(f"{sel} selected" if sel > 1 else "")
        self.paste_btn.set_sensitive(self.clipboard is not None and sel >= 1)
        self.apply_btn.set_sensitive(sel > 1)
        self.paste_btn.set_label(f"Paste to {sel}" if sel > 1 else "Paste")
        for name, on in (("copy", sel <= 1), ("paste", self.clipboard is not None and sel >= 1),
                         ("apply", sel > 1), ("reset", sel >= 1), ("default", sel >= 1)):
            self.actions.lookup_action(name).set_enabled(on)

    # -- right-click menu --
    def on_menu(self, gesture, _n, x, y):
        w = self.strip.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None and getattr(w, "clip", None) is None:
            w = w.get_parent()
        if w is not None and w.clip:
            i = self.store.pos.get(w.clip.stem)
            if i is not None and not self.selection.is_selected(i):
                self.selection.select_item(i, True)
        self.update_bar()
        sel = len(self.selected())
        m = Gio.Menu()
        m.append("Copy picture settings", "edit.copy")
        m.append(f"Paste picture settings to {sel} clip{'s' if sel != 1 else ''}", "edit.paste")
        m.append(f"Apply the open clip's settings to {sel} selected", "edit.apply")
        sec = Gio.Menu()
        sec.append(f"Reset the picture of {sel} clip{'s' if sel != 1 else ''}", "edit.reset")
        sec.append(f"{sel} clip{'s' if sel != 1 else ''} use the project default", "edit.default")
        m.append_section(None, sec)
        pop = Gtk.PopoverMenu(menu_model=m, has_arrow=False)
        pop.set_parent(self.strip)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    # -- settings on many clips --
    def copy(self):
        sel = self.selected()
        clip = sel[0] if len(sel) == 1 else self.app.cur
        if clip:
            self.clipboard = self.app.project.picture(clip)[0]
            self.app.toast(f"Copied: {doctor.describe(self.clipboard) or 'no changes'}")
            self.update_bar()

    def paste(self):
        if self.clipboard is not None:
            self.set_many(self.selected(), self.clipboard, "Pasted")

    def apply_open(self):
        if self.app.cur:
            self.set_many([c for c in self.selected() if c is not self.app.cur],
                          self.app.project.picture(self.app.cur)[0], "Applied")

    def reset_selected(self):
        self.set_many(self.selected(), doctor.neutral(), "Reset")

    def default_selected(self):
        self.set_many(self.selected(), None, "Project default for")

    def set_many(self, clips, settings, verb):
        for c in clips:
            self.app.project.set_picture(c, settings)
            self.store.refresh(c.stem)
        if self.app.cur in clips:
            self.app.picture.load(self.app.cur)
            self.app.picture_changed(self.app.project.picture(self.app.cur)[0], save=False)
        self.app.toast(f"{verb} {len(clips)} clip{'s' if len(clips) != 1 else ''}")
        self.app.posts_changed([c.stem for c in clips])

    # -- thumbnails --
    def picture_edited(self, clip):
        """The open clip's settings changed: redraw its tile once the sliders rest."""
        if self.thumb_timer:
            GLib.source_remove(self.thumb_timer)

        def go():
            self.thumb_timer = None
            self.store.refresh(clip.stem)
            return False
        self.thumb_timer = GLib.timeout_add(1200, go)

    def thumb_ready(self, stem):
        self.store.refresh(stem)

    def key(self, keyval, state):
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        k = Gdk.keyval_name(keyval)
        if k in ("Page_Up", "Page_Down") and not ctrl:
            self.step(-1 if k == "Page_Up" else 1)
            return True
        if ctrl and k in ("c", "C"):
            self.copy()
            return True
        if ctrl and k in ("v", "V"):
            self.paste()
            return True
        if ctrl and k in ("z", "Z"):
            self.app.picture.undo(1 if shift else -1)
            return True
        if ctrl and k in ("y", "Y"):
            self.app.picture.undo(1)
            return True
        return False
