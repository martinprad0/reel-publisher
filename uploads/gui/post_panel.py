"""Post panel (Upload page, right): what one clip's post says and how it is posted.

    Cover (on top)        "Let Instagram pick the cover"; off: the frame (and zoom) chosen in the
                          cover window ("Choose…")
    Caption               the project template filled for this clip (the template and its
                          @words are in the Tags & text page); "Own caption" makes this clip's
                          text editable
    Collaborators         the clip's dancers with a handle in people.json, plus others; max 3
    Options               trial reel, main grid, tag the dancers, loudness, location, audio name.
                          A change is this clip's; "Save as project default" makes the current
                          options and collaborator choice every clip's default
Every change is saved at once (work/clips/<stem>.json); on_change(clip) tells the page.
"""

from gi.repository import Adw, Gtk

from .. import caption as cap
from ..plan import TRIALS as TRIAL_NAMES

TRIALS = list(TRIAL_NAMES.items())


def text_of(view):
    b = view.get_buffer()
    return b.get_text(b.get_start_iter(), b.get_end_iter(), False)


def text_box(height, editable=True):
    v = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, editable=editable, cursor_visible=editable,
                     top_margin=8, bottom_margin=8, left_margin=10, right_margin=10)
    sw = Gtk.ScrolledWindow(child=v, min_content_height=height, hscrollbar_policy=Gtk.PolicyType.NEVER)
    sw.add_css_class("card")
    sw.set_overflow(Gtk.Overflow.HIDDEN)
    return v, sw


class PostPanel(Adw.PreferencesPage):
    def __init__(self, app, on_change):
        super().__init__()
        self.app = app
        self.on_change = on_change
        self.clip = None
        self.quiet = False
        self.dancer_rows = []

        g = Adw.PreferencesGroup(title="Cover")
        self.auto_cover = Adw.SwitchRow(title="Let Instagram pick the cover",
                                        subtitle="Off: the frame chosen in the cover window")
        self.auto_cover.connect("notify::active", lambda *_: self.on_option())
        g.add(self.auto_cover)
        self.cover_row = Adw.ActionRow(title="Frame", subtitle="", use_markup=False)
        choose = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER, css_classes=["pill"],
                            tooltip_text="Open the cover window: pick the frame and zoom")
        choose.connect("clicked", lambda *_: self.clip and self.app.upload.open_cover(self.clip))
        self.cover_row.add_suffix(choose)
        self.cover_row.set_activatable_widget(choose)
        g.add(self.cover_row)
        self.add(g)

        g = Adw.PreferencesGroup(title="Caption", description="The template and its @words: Tags &amp; text page")
        self.own = Adw.SwitchRow(title="Own caption for this clip")
        self.own.connect("notify::active", lambda *_: self.on_own())
        g.add(self.own)
        self.caption, sw = text_box(130, editable=False)
        self.caption.get_buffer().connect("changed", lambda *_: self.on_caption())
        sw.set_margin_top(8)
        g.add(sw)
        self.counts = Gtk.Label(xalign=0, wrap=True, css_classes=["caption", "dim-label"], margin_top=6)
        g.add(self.counts)
        self.add(g)

        self.collab_group = Adw.PreferencesGroup(title="Collaborators")
        self.extra = Adw.EntryRow(title="Others (comma separated)")
        self.extra.connect("changed", lambda *_: self.on_collab())
        self.collab_group.add(self.extra)
        reset = Gtk.Button(label="Project default", valign=Gtk.Align.CENTER, css_classes=["flat"])
        reset.connect("clicked", lambda *_: self.collab_default())
        self.collab_group.set_header_suffix(reset)
        self.add(self.collab_group)

        g = Adw.PreferencesGroup(title="Options")
        self.trial = Adw.ComboRow(title="Kind", model=Gtk.StringList.new([t for _k, t in TRIALS]))
        self.trial.connect("notify::selected", lambda *_: self.on_option())
        g.add(self.trial)
        self.grid = Adw.SwitchRow(title="Show on the main profile grid", subtitle="Off: only in the profile's Reels tab")
        self.tag = Adw.SwitchRow(title="Tag the dancers", subtitle="user_tags, besides any collaboration")
        self.loud = Adw.SwitchRow(title="Even out the loudness", subtitle="−14 LUFS, like Instagram plays it")
        for w in (self.grid, self.tag, self.loud):
            w.connect("notify::active", lambda *_: self.on_option())
            g.add(w)
        self.location = Adw.EntryRow(title="Location (Facebook Page id, optional)")
        self.audio = Adw.EntryRow(title="Audio name (optional, can be set once)")
        for w in (self.location, self.audio):
            w.connect("changed", lambda *_: self.on_option())
            g.add(w)
        self.edits = Adw.ActionRow(title="", css_classes=["property"], use_markup=False)
        g.add(self.edits)
        btns = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, margin_top=8)
        for text, tip, cb in (("Save as project default", "These options and the collaborator choice become every clip's default", self.save_default),
                              ("Use project default", "Drop this clip's own options", self.option_default)):
            b = Gtk.Button(label=text, tooltip_text=tip, css_classes=["pill"])
            b.connect("clicked", lambda *_, cb=cb: cb())
            btns.append(b)
        g.add(btns)
        self.add(g)

    # -- clip --
    def load(self, clip):
        self.clip = clip
        p = self.app.project
        self.quiet = True
        own = p.state(clip).get("caption") is not None
        self.own.set_active(own)
        self.caption.set_editable(own)
        self.caption.set_cursor_visible(own)
        self.caption.get_buffer().set_text(p.caption(clip))
        for r in self.dancer_rows:
            self.collab_group.remove(r)
        self.dancer_rows = []
        chosen = p.collaborators(clip)
        for n in clip.people:
            h = clip.handles.get(n)
            row = Adw.SwitchRow(title=f"@{h}" if h else n, subtitle=n if h else "no Instagram in people.json",
                                sensitive=bool(h), active=bool(h) and h in chosen, use_markup=False)
            row.handle = h
            row.connect("notify::active", lambda *_: self.on_collab())
            self.collab_group.add(row)
            self.dancer_rows.append(row)
        mine = {r.handle for r in self.dancer_rows if r.handle}
        self.extra.set_text(", ".join(h for h in chosen if h not in mine))
        up = p.upload(clip)
        self.trial.set_selected([k for k, _t in TRIALS].index(up["trial"] or ""))
        self.grid.set_active(up["grid"])
        self.tag.set_active(up["tag_dancers"])
        self.loud.set_active(up["loudnorm"])
        self.auto_cover.set_active(up["auto_cover"])
        self.location.set_text(up["location_id"])
        self.audio.set_text(up["audio_name"])
        self.quiet = False
        self.update()

    def refresh_caption(self):
        """The template, its @words or the tag names changed."""
        if self.clip and not self.own.get_active():
            self.quiet = True
            self.caption.get_buffer().set_text(self.app.project.caption(self.clip))
            self.quiet = False
            self.update()

    def collabs_now(self):
        out = [r.handle for r in self.dancer_rows if r.get_active() and r.handle]
        for h in self.extra.get_text().split(","):
            h = h.strip().lstrip("@")
            if h and h not in out:
                out.append(h)
        return out

    def on_own(self):
        if self.quiet or not self.clip:
            return
        own = self.own.get_active()
        self.caption.set_editable(own)
        self.caption.set_cursor_visible(own)
        self.app.project.set_state(self.clip, caption=text_of(self.caption) if own else None)
        self.refresh_caption()
        self.changed()

    def on_caption(self):
        if not self.quiet and self.clip and self.own.get_active():
            self.app.project.set_state(self.clip, caption=text_of(self.caption))
            self.changed()
        self.update()

    def on_collab(self):
        if not self.quiet and self.clip:
            self.app.project.set_collaborators(self.clip, self.collabs_now())
            self.changed()
        self.update()

    def collab_default(self):
        if self.clip:
            self.app.project.set_state(self.clip, collaborators=None)
            self.load(self.clip)
            self.changed()

    def options_now(self):
        return {"trial": TRIALS[self.trial.get_selected()][0], "grid": self.grid.get_active(),
                "tag_dancers": self.tag.get_active(), "loudnorm": self.loud.get_active(),
                "auto_cover": self.auto_cover.get_active(), "location_id": self.location.get_text().strip(), "audio_name": self.audio.get_text().strip()}

    def on_option(self):
        if self.quiet or not self.clip:
            return
        p = self.app.project
        diff = {k: v for k, v in self.options_now().items() if p.data["upload"].get(k) != v}
        p.set_state(self.clip, upload=diff or None)
        self.update()
        self.changed()

    def option_default(self):
        if self.clip:
            self.app.project.set_state(self.clip, upload=None)
            self.load(self.clip)
            self.changed()

    def save_default(self):
        p, clip = self.app.project, self.clip
        if not clip:
            return
        p.data["upload"].update(self.options_now())
        dancers = [r for r in self.dancer_rows if r.handle]
        if dancers:
            p.data["upload"]["collab_dancers"] = all(r.get_active() for r in dancers)
        mine = {r.handle for r in dancers}
        p.data["upload"]["extra_collaborators"] = [h for h in self.collabs_now() if h not in mine]
        p.save()
        p.set_state(clip, upload=None, collaborators=None)
        self.app.toast("Saved as the project default")
        self.load(clip)
        self.changed()

    def changed(self):
        if self.clip:
            self.on_change(self.clip)

    def update(self):
        clip = self.clip
        if not clip:
            return
        bad, counts = cap.check(text_of(self.caption), self.app.project.data["tokens"])
        self.counts.set_text(f"{counts['chars']}/2200 characters · {counts['hashtags']}/30 hashtags · "
                             f"{counts['mentions']}/20 mentions" + ("   ⚠ " + "; ".join(bad) if bad else ""))
        self.counts.set_css_classes(["caption", "warning"] if bad else ["caption", "dim-label"])
        n = len(self.collabs_now())
        self.collab_group.set_description(f"{n} of 3" + (" — too many, Instagram takes 3" if n > 3 else "")
                                          + ". Invites go out when the reel is published.")
        st = self.app.project.state(clip)
        parts = [w for k, w in (("caption", "caption"), ("collaborators", "collaborators"), ("upload", "options"),
                                ("doctor", "picture"), ("trim", "trim"), ("cover", "cover"), ("cover_crop", "cover zoom")) if k in st]
        self.edits.set_title("Own for this clip: " + ", ".join(parts) if parts else "Everything from the project defaults")
        t, crop = self.app.project.cover_time(clip), self.app.project.cover_crop(clip)
        self.cover_row.set_subtitle("Instagram picks it" if t is None else
                                    f"at {int(t // 60)}:{t % 60:05.2f}"
                                    + (f", zoomed {1 / crop[2]:.1f}×" if crop else "")
                                    + ("" if st.get("cover") is not None else " (middle, not chosen yet)"))

    def problems(self):
        """Why this clip can't be queued, or "" when it can."""
        bad, _counts = cap.check(text_of(self.caption), self.app.project.data["tokens"])
        if len(self.collabs_now()) > 3:
            bad.append("more than 3 collaborators")
        return "; ".join(bad)
