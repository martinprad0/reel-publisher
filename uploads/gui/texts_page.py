"""Tags & text page (3rd tab): the caption template, its @words, and how tags are written.

    Caption template   the project's one text, saved as you type; the buttons insert @words
    Preview            the template filled for one of the picked clips (choose which)
    @ words            every fill-in word of the project (caption.py kinds): change its name,
                       kind and settings, delete it, add new ones, or go back to the defaults.
                       Renaming a word also renames it in the template.
    Names of the tags  one row per tag used in the clips (prelims -> Filtros …): used by every
                       "tag" and "section" word, and by the export when relinking
    Relink             rebuilds the People/ and Moments/ links on this computer and the server with the tag
                       names (dance_tagger/tools/sync_server.py); videos and tags don't change
"""

import copy
import re
import subprocess
import sys

from gi.repository import Adw, GLib, Gtk

from .. import caption as cap
from .post_panel import text_box, text_of

FORMAT_HELP = "{name}  {handle}  {at_handle}  {at_handle_or_name}"


class TextsPage(Gtk.ScrolledWindow):
    def __init__(self, app):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.app = app
        self.timers = {}
        self.open_token = None
        clamp = Adw.Clamp(maximum_size=960)
        self.page = Adw.PreferencesPage()
        clamp.set_child(self.page)
        self.set_child(clamp)

        g = Adw.PreferencesGroup(title="Caption template",
                                 description="One text for every clip of the project; saved as you type")
        self.template, sw = text_box(130)
        self.template.add_css_class("monospace")
        self.template.get_buffer().connect("changed", lambda *_: self.later("template", self.save_template))
        g.add(sw)
        self.tokens_box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=8,
                                      column_spacing=6, row_spacing=6, margin_top=8)
        g.add(self.tokens_box)
        g.add(Gtk.Label(label="Any other @word stays a real mention. Right after # a filled word loses its "
                              "spaces: #@round → #Top8.", wrap=True, xalign=0,
                        css_classes=["caption", "dim-label"], margin_top=6))
        self.page.add(g)

        self.preview_group = Adw.PreferencesGroup(title="Preview")
        self.preview_pick = Gtk.DropDown(valign=Gtk.Align.CENTER)
        self.preview_pick.connect("notify::selected", lambda *_: self.update_preview())
        self.preview_group.set_header_suffix(self.preview_pick)
        box = Gtk.Box(css_classes=["card"])
        self.preview = Gtk.Label(wrap=True, xalign=0, selectable=True, hexpand=True,
                                 margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        box.append(self.preview)
        self.preview_group.add(box)
        self.page.add(self.preview_group)

        self.tok_group = Adw.PreferencesGroup(title="@ words",
                                              description="What each @word writes. Click one to change it.")
        hdr = Gtk.Box(spacing=6)
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add an @word", css_classes=["flat"])
        add.connect("clicked", lambda *_: self.add_token())
        defaults = Gtk.Button(label="Defaults", tooltip_text="Go back to the standard @words", css_classes=["flat"])
        defaults.connect("clicked", lambda *_: self.restore_tokens())
        hdr.append(add)
        hdr.append(defaults)
        self.tok_group.set_header_suffix(hdr)
        self.page.add(self.tok_group)
        self.tok_rows = []

        self.label_groups = []
        self.relink_group = Adw.PreferencesGroup(
            title="Relink the event folders",
            description="Renames the People and Moments links on this computer and the server with the tag names. The videos "
                        "and the tags stay as they are. Addresses people saved to a renamed Moments folder stop working.")
        row = Adw.ActionRow(title="Relink on this computer and the server", subtitle="Runs dance_tagger/tools/sync_server.py")
        self.relink_btn = Gtk.Button(label="Relink", valign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        self.relink_btn.connect("clicked", lambda *_: self.relink())
        row.add_suffix(self.relink_btn)
        self.relink_group.add(row)
        self.relink_log, sw = text_box(100, editable=False)
        self.relink_log.add_css_class("monospace")
        sw.set_margin_top(8)
        self.relink_group.add(sw)

    # -- project --
    def load(self):
        p = self.app.project
        buf = self.template.get_buffer()
        if text_of(self.template) != p.data["caption"]:
            buf.set_text(p.data["caption"])
        clips = p.picked() or p.clips
        self.preview_clips = clips
        self.preview_pick.set_model(Gtk.StringList.new([c.title() for c in clips] or ["(no clips)"]))
        if self.app.cur in clips:
            self.preview_pick.set_selected(clips.index(self.app.cur))
        self.build_tokens()
        self.build_labels()
        self.update_preview()

    def later(self, key, fn, ms=400):
        if key in self.timers:
            GLib.source_remove(self.timers[key])

        def go():
            self.timers.pop(key, None)
            fn()
            return False
        self.timers[key] = GLib.timeout_add(ms, go)

    def save_template(self):
        self.app.project.data["caption"] = text_of(self.template)
        self.app.project.save()
        self.update_preview()
        self.app.captions_changed()

    def preview_clip(self):
        clips = getattr(self, "preview_clips", [])
        i = self.preview_pick.get_selected()
        return clips[i] if 0 <= i < len(clips) else None

    def update_preview(self):
        clip = self.preview_clip()
        if not clip:
            self.preview.set_text("(no clips)")
            return
        p = self.app.project
        text = cap.fill(p.data["caption"], p.data["tokens"], clip, p.labels())
        bad, counts = cap.check(text, p.data["tokens"])
        self.preview.set_text(text or "(empty)")
        self.preview_group.set_description(GLib.markup_escape_text(
            f"{counts['chars']} characters, {counts['hashtags']} hashtags, {counts['mentions']} mentions"
            + (" — " + "; ".join(bad) if bad else "")))
        for row, tok in self.tok_rows:
            row.set_subtitle(f"{cap.describe(tok)}  →  “{cap.value(tok, clip, p.labels())}”")

    # -- @ words --
    def build_tokens(self):
        for row, _t in self.tok_rows:
            self.tok_group.remove(row)
        self.tok_rows = []
        child = self.tokens_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.tokens_box.remove(child)
            child = nxt
        for tok in self.app.project.data["tokens"]:
            b = Gtk.Button(label="@" + tok["name"], css_classes=["pill", "small"])
            b.connect("clicked", lambda _b, n=tok["name"]: self.insert("@" + n))
            self.tokens_box.append(b)
            row = self.token_row(tok)
            self.tok_group.add(row)
            self.tok_rows.append((row, tok))

    def insert(self, text):
        self.template.get_buffer().insert_at_cursor(text)
        self.template.grab_focus()

    def token_row(self, tok):
        row = Adw.ExpanderRow(title="@" + tok["name"], use_markup=False)
        row.set_expanded(self.open_token == tok["name"])
        row.connect("notify::expanded", lambda r, _p: r.get_expanded() and setattr(self, "open_token", tok["name"]))
        delete = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete this @word",
                            valign=Gtk.Align.CENTER, css_classes=["flat"])
        delete.connect("clicked", lambda *_: self.delete_token(tok))
        row.add_suffix(delete)

        name = Adw.EntryRow(title="Name (letters, digits, _)", text=tok["name"])
        name.connect("changed", lambda e: self.later(f"name{id(tok)}", lambda: self.rename(tok, e), 700))
        row.add_row(name)
        kinds = list(cap.KINDS)
        kind = Adw.ComboRow(title="Kind", model=Gtk.StringList.new(list(cap.KINDS.values())))
        kind.set_selected(kinds.index(tok.get("kind", "text")) if tok.get("kind") in kinds else 0)
        kind.connect("notify::selected", lambda c, _p: self.set_kind(tok, kinds[c.get_selected()]))
        row.add_row(kind)

        def entry(title, key, default=""):
            e = Adw.EntryRow(title=title, text=str(tok.get(key, default)), use_markup=False)
            e.connect("changed", lambda w: self.set_field(tok, key, w.get_text()))
            row.add_row(e)

        k = tok.get("kind")
        if k == "text":
            entry("Text", "text")
        elif k in ("dancers", "dancer"):
            if k == "dancer":
                spin = Adw.SpinRow.new_with_range(1, 10, 1)
                spin.set_title("Dancer number")
                spin.set_value(int(tok.get("index", 1)))
                spin.connect("notify::value", lambda s, _p: self.set_field(tok, "index", int(s.get_value())))
                row.add_row(spin)
            entry("Each dancer written as", "format", "{name}")
            if k == "dancers":
                entry("Between dancers", "sep", " ")
            row.add_row(Adw.ActionRow(title="You can use", subtitle=GLib.markup_escape_text(FORMAT_HELP),
                                      css_classes=["property"]))
        elif k == "tag":
            cats = sorted(self.app.project.tag_values()) or ["Round", "Style"]
            cat = tok.get("category") or cats[0]
            if cat not in cats:
                cats.append(cat)
            combo = Adw.ComboRow(title="Category", model=Gtk.StringList.new(cats))
            combo.set_selected(cats.index(cat))
            combo.connect("notify::selected", lambda c, _p: (self.set_field(tok, "category", cats[c.get_selected()]),
                                                             self.rebuild_later()))
            row.add_row(combo)
            entry("When the clip has no tag", "default")
            labels = self.app.project.labels().get(cat, {})
            for t in sorted(self.app.project.tag_values().get(cat, {}), key=str.lower):
                e = Adw.EntryRow(title=f"{t}  (else: {labels.get(t, t)})", text=(tok.get("map") or {}).get(t, ""),
                                 use_markup=False)
                e.connect("changed", lambda w, t=t: self.set_map(tok, t, w.get_text()))
                row.add_row(e)
        elif k == "date":
            entry("Format (%d day, %m month, %Y year, %B month name)", "format", "%Y-%m-%d")
        elif k == "count":
            entry("Format ({n} is the number of dancers)", "format", "{n}")
        return row

    def save_tokens(self):
        self.app.project.save()
        self.update_preview()
        self.app.captions_changed()

    def set_field(self, tok, key, val):
        tok[key] = val
        self.later("tokens", self.save_tokens)

    def set_map(self, tok, tag, text):
        m = tok.setdefault("map", {})
        if text.strip():
            m[tag] = text.strip()
        else:
            m.pop(tag, None)
        self.later("tokens", self.save_tokens)

    def set_kind(self, tok, kind):
        if tok.get("kind") == kind:
            return
        keep = {"name": tok["name"], "kind": kind}
        defaults = {"text": {"text": ""}, "dancers": {"format": "{name}", "sep": " & "},
                    "dancer": {"index": 1, "format": "{name}"},
                    "tag": {"category": "Style", "map": {}, "default": ""}, "section": {},
                    "date": {"format": "%Y-%m-%d"}, "count": {"format": "{n}"}}[kind]
        tok.clear()
        tok.update(keep, **defaults)
        self.open_token = tok["name"]
        self.save_tokens()
        self.rebuild_later()

    def rebuild_later(self):
        GLib.idle_add(lambda: (self.build_tokens(), self.update_preview(), False)[2])

    def rename(self, tok, entry):
        new = entry.get_text().strip().lstrip("@")
        names = {t["name"] for t in self.app.project.data["tokens"] if t is not tok}
        if not cap.NAME_OK.match(new) or new in names:
            entry.add_css_class("error")
            return
        entry.remove_css_class("error")
        old = tok["name"]
        if new == old:
            return
        tok["name"] = new
        self.open_token = new
        p = self.app.project
        p.data["caption"] = re.sub(r"@" + old + r"(?![\w.])", "@" + new, text_of(self.template))
        self.template.get_buffer().set_text(p.data["caption"])
        self.save_tokens()
        self.rebuild_later()

    def add_token(self):
        names = {t["name"] for t in self.app.project.data["tokens"]}
        n, name = 1, "word"
        while name in names:
            n, name = n + 1, f"word{n}"
        self.app.project.data["tokens"].append({"name": name, "kind": "text", "text": ""})
        self.open_token = name
        self.save_tokens()
        self.build_tokens()

    def delete_token(self, tok):
        self.app.project.data["tokens"] = [t for t in self.app.project.data["tokens"] if t is not tok]
        self.save_tokens()
        self.rebuild_later()
        self.app.toast(f"@{tok['name']} deleted; in the template it now stays as written")

    def restore_tokens(self):
        p = self.app.project
        p.data["tokens"] = copy.deepcopy(cap.default_tokens(p.data.get("event", p.name)))
        self.save_tokens()
        self.build_tokens()

    # -- tag names --
    def build_labels(self):
        for g in self.label_groups:
            self.page.remove(g)
        self.label_groups = []
        if self.relink_group.get_parent():
            self.page.remove(self.relink_group)
        labels = self.app.project.labels()
        for cat, tags in sorted(self.app.project.tag_values().items()):
            g = Adw.PreferencesGroup(title=GLib.markup_escape_text(f"Names of the tags: {cat}"),
                                     description="Empty = write the tag as it is")
            for tag, n in sorted(tags.items(), key=lambda kv: kv[0].lower()):
                row = Adw.EntryRow(title=f"{tag}  ·  {n} clips", use_markup=False)
                row.set_text(labels.get(cat, {}).get(tag, ""))
                row.connect("changed", lambda r, c=cat, t=tag: self.later(f"{c}/{t}", lambda: self.save_label(c, t, r.get_text())))
                g.add(row)
            self.page.add(g)
            self.label_groups.append(g)
        if self.app.project.events_path():
            self.page.add(self.relink_group)

    def save_label(self, cat, tag, text):
        self.app.project.set_label(cat, tag, text)
        self.update_preview()
        self.app.captions_changed()

    def relink(self):
        script = self.app.project.events_path().parent / "sync_server.py"
        key = self.app.project.data.get("event_key", self.app.project.name)
        self.relink_btn.set_sensitive(False)
        self.relink_log.get_buffer().set_text(f"$ {script.name} {key}\n")
        from .widgets import background

        def job():
            r = subprocess.run([sys.executable, str(script), key], capture_output=True, text=True)
            return r.returncode, (r.stdout + r.stderr)

        def done(res):
            code, out = res
            lines = [ln for ln in out.splitlines() if not ln.startswith("$ ")]
            b = self.relink_log.get_buffer()
            b.insert(b.get_end_iter(), "\n".join(lines[-40:]) + ("\nDONE" if code == 0 else f"\nFAILED ({code})"))
            self.relink_btn.set_sensitive(True)
            self.app.toast("Relinked on this computer and the server" if code == 0 else "Relink failed: see the log")

        def failed(e):
            self.relink_log.get_buffer().set_text(f"failed: {e}")
            self.relink_btn.set_sensitive(True)
        background(job, done, failed)
