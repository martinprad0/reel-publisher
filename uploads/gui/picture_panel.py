"""Picture panel (right, "Picture"): the doctor settings, applied live in the viewer.

    Scopes                histogram, waveform or vectorscope of the adjusted frame
    Project default       switch: while on, the settings are the project's, and every clip
                          without its own settings follows them; off, a change is this clip's
    Auto light            black/white points and gamma measured from five frames
    Reset                 every setting to neutral (for this clip)
    Use project default   drop this clip's own settings
    ↶ ↷                   undo / redo (Ctrl+Z, Ctrl+Shift+Z): every clip keeps its own history in
                          work/history/, saved on every change like the settings themselves
    Light / Color / Detail / Frame
                          one row per setting; ↺ resets one. Scrolling over a slider scrolls
                          the panel, it never moves the slider.
"""

from gi.repository import Adw, GLib, Gtk

from .. import doctor, ff
from .scopes import KINDS, Scopes
from .widgets import background


def no_wheel(widget, scrolled):
    """The mouse wheel over widget scrolls `scrolled` instead of changing the widget."""
    ctl = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
    ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def on(_c, _dx, dy):
        adj = scrolled.get_vadjustment()
        adj.set_value(adj.get_value() + dy * 40)
        return True
    ctl.connect("scroll", on)
    widget.add_controller(ctl)


class PicturePanel(Gtk.ScrolledWindow):
    def __init__(self, app):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.app = app
        self.s = doctor.neutral()
        self.quiet = False
        self.remember_id = None
        page = Adw.PreferencesPage()
        self.set_child(page)

        g = Adw.PreferencesGroup(title="Scopes")
        self.scope_kind = Gtk.DropDown.new_from_strings(KINDS)
        self.scope_kind.set_valign(Gtk.Align.CENTER)
        self.scope_kind.connect("notify::selected", lambda *_: self.on_scope_kind())
        g.set_header_suffix(self.scope_kind)
        self.scopes = Scopes()
        frame = Gtk.Frame(child=self.scopes)
        g.add(frame)
        page.add(g)

        g = Adw.PreferencesGroup(title="Settings of this clip")
        self.default = Adw.SwitchRow(title="Make these the project default",
                                     subtitle="Every clip without its own settings uses them")
        self.default.connect("notify::active", lambda *_: self.on_default())
        g.add(self.default)
        self.whose = Adw.ActionRow(title="", css_classes=["property"], use_markup=False)
        g.add(self.whose)
        btns = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, margin_top=8)
        for icon, tip, cb in (("edit-undo-symbolic", "Undo (Ctrl+Z)", lambda: self.undo(-1)),
                              ("edit-redo-symbolic", "Redo (Ctrl+Shift+Z)", lambda: self.undo(1))):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["circular"])
            b.connect("clicked", lambda *_, cb=cb: cb())
            btns.append(b)
        for text, tip, cb in (("Auto light", "Black/white points and gamma from five frames", self.auto),
                              ("Reset", "Every setting back to neutral", self.reset),
                              ("Use project default", "Drop this clip's own settings", self.follow_default)):
            b = Gtk.Button(label=text, tooltip_text=tip, css_classes=["pill"])
            b.connect("clicked", lambda *_, cb=cb: cb())
            btns.append(b)
        g.add(btns)
        page.add(g)

        self.rows = {}
        groups = {}
        for key, (grp, text, lo, hi, step, neutral, digits, tip) in doctor.CONTROLS.items():
            if grp not in groups:
                groups[grp] = Adw.PreferencesGroup(title=grp)
                page.add(groups[grp])
            groups[grp].add(self.slider_row(key, text, tip, lo, hi, step, neutral, digits))

        g = Adw.PreferencesGroup(title="Frame",
                                 description="Landscape clips fill the phone screen only when cropped to 9:16")
        self.crop = Adw.ComboRow(title="Crop", model=Gtk.StringList.new(list(doctor.CROPS.values())))
        self.crop.connect("notify::selected", lambda *_: self.on_crop())
        g.add(self.crop)
        g.add(self.slider_row("pan", "Crop position", "Left (−1) to right (+1)", -1, 1, 0.02, 0.0, 2))
        page.add(g)

    def slider_row(self, key, text, tip, lo, hi, step, neutral, digits):
        row = Adw.ActionRow(title=text, tooltip_text=tip)
        sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        sc.set_size_request(190, -1)
        sc.set_digits(digits)
        sc.set_draw_value(False)
        sc.set_valign(Gtk.Align.CENTER)
        sc.add_mark(neutral, Gtk.PositionType.BOTTOM, None)
        no_wheel(sc, self)
        val = Gtk.Label(width_chars=6, xalign=1, css_classes=["numeric", "dim-label"])
        undo = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Reset this one",
                          css_classes=["flat", "circular"], valign=Gtk.Align.CENTER)
        undo.connect("clicked", lambda *_: sc.set_value(neutral))
        sc.connect("value-changed", self.on_scale, key, val, undo, digits, neutral)
        for w in (sc, val, undo):
            row.add_suffix(w)
        self.rows[key] = (sc, val, undo, digits, neutral)
        return row

    # -- loading --
    def load(self, clip):
        self.quiet = True
        self.s, own = self.app.project.picture(clip)
        self.default.set_active(False)
        self.put_values()
        self.quiet = False
        self.update_whose(own)

    def put_values(self):
        was, self.quiet = self.quiet, True
        for key, (sc, val, undo, digits, neutral) in self.rows.items():
            sc.set_value(self.s[key])
            self.show_value(key)
        self.crop.set_selected(list(doctor.CROPS).index(self.s["crop"]))
        self.quiet = was

    def show_value(self, key):
        sc, val, undo, digits, neutral = self.rows[key]
        v = sc.get_value()
        val.set_text(f"{v:+.{digits}f}" if neutral == 0 else f"{v:.{digits}f}")
        undo.set_opacity(1.0 if abs(v - neutral) > 1e-9 else 0.0)
        undo.set_sensitive(abs(v - neutral) > 1e-9)

    def update_whose(self, own=None):
        clip = self.app.cur
        if own is None and clip:
            own = self.app.project.picture(clip)[1]
        if self.default.get_active():
            text = "Editing the project default"
        else:
            text = "This clip has its own settings" if own else "This clip follows the project default"
        self.whose.set_title(text)
        self.whose.set_subtitle(doctor.describe(self.s) or "No changes: the picture is as filmed")

    # -- edits --
    def on_scale(self, sc, key, val, undo, digits, neutral):
        self.show_value(key)
        if not self.quiet:
            self.s[key] = round(sc.get_value(), 4)
            self.changed()

    def on_crop(self):
        if not self.quiet:
            self.s["crop"] = list(doctor.CROPS)[self.crop.get_selected()]
            self.changed()

    def changed(self):
        """Saved at once (work/clips/<stem>.json); the undo history gets the settings once
        the sliders rest for 0.6 s, so one drag is one undo step."""
        clip = self.app.cur
        if not clip:
            return
        p = self.app.project
        if self.default.get_active():
            p.data["doctor"] = doctor.clean(self.s)
            p.save()
            p.set_state(clip, doctor=None)      # the clip follows the default it just set
        else:
            p.set_state(clip, doctor=doctor.clean(self.s))
        if self.remember_id:
            GLib.source_remove(self.remember_id)
        self.remember_id = GLib.timeout_add(600, self.remember, clip)
        self.update_whose()
        self.app.picture_changed(self.s)

    def remember(self, clip):
        self.remember_id = None
        self.app.project.remember(clip)
        return False

    def undo(self, step=-1):
        """Back (−1) or forward (+1) in the open clip's picture history (Ctrl+Z, Ctrl+Shift+Z)."""
        clip = self.app.cur
        if not clip:
            return
        if self.remember_id:                     # a change still waiting counts first
            GLib.source_remove(self.remember_id)
            self.remember(clip)
        if self.app.project.undo(clip, step):
            self.load(clip)
            self.app.picture_changed(self.s)
            self.app.toast("Undone" if step < 0 else "Redone")
        else:
            self.app.toast("Nothing to undo" if step < 0 else "Nothing to redo")

    def on_default(self):
        if not self.quiet and self.default.get_active():
            self.changed()
        self.update_whose()

    def reset(self):
        self.s = doctor.neutral()
        self.put_values()
        self.changed()

    def follow_default(self):
        clip = self.app.cur
        if clip:
            self.default.set_active(False)
            self.app.project.set_picture(clip, None)
            self.load(clip)
            self.app.picture_changed(self.s)

    def auto(self):
        clip, proxy = self.app.cur, self.app.proxy_path()
        if not (clip and proxy):
            return
        lo, hi = self.app.trim(clip)
        times = [lo + (hi - lo) * k for k in (0.1, 0.3, 0.5, 0.7, 0.9)]
        self.app.toast("Measuring the light…")

        def done(st):
            self.s.update(doctor.auto_light(st))
            self.put_values()
            self.changed()
        background(lambda: ff.stats(proxy, times), done, lambda e: self.app.toast(f"Auto light failed: {e}"))

    def on_scope_kind(self):
        self.scopes.kind = self.scope_kind.get_selected()
        self.scopes.queue_draw()
