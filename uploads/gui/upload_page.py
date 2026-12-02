"""Upload page (4th tab): the posts that will go out, and the upload queue.

    Grid       every picked clip as its post: the cover frame (or the middle of the trim) with
               the picture settings and crop. The badge says ✓ posted, queued, uploading or
               failed, else ✎ edited for a Resolve edit; the second line is the caption's first line.
    Preview    click a post: it plays as it will be posted (trimmed part in a loop, settings,
               crop), with its caption and options (post_panel.PostPanel) to change.
    Cover      "Choose…" in the options (or right-click > Choose the cover…) opens the cover
               window (cover_window.py)
    Queue      "Queue N posts" (every picked clip not posted yet) or "Queue this post" shows
               every post that will be sent and, after "Queue and start", publishes them one
               after another (queue.py) with the chosen pause between posts. Editing a post that
               is waiting in the queue updates what it will send. Pause stops after
               the current post. Failed posts can be queued again. "Remove queued" takes the
               waiting posts out (to change them and queue them again). "Clear queue" (after a
               confirmation) stops the queue and empties it; a post uploading right now finishes.
    Many posts Ctrl+click / Shift+click select several. Right-click (or Ctrl+C / Ctrl+V):
                 Copy post settings          everything about the shown post: kind, main grid,
                                             tag the dancers, loudness, "Let Instagram pick the
                                             cover", location, audio name,
                                             whether its dancers are collaborators, the other
                                             collaborators, and its own caption if it has one
                 Paste post settings to N    onto the selected posts (dancers = each post's own)
                 Paste without the caption
                 N posts use the project default
                 Queue N selected / Remove N from the queue
                 Mark N as not posted…       after deleting a post in the Instagram app (also
                                             the "Not posted…" button on a posted post). The
                                             dialog checks the account's posts and says which are
                                             really gone; a post still on Instagram is marked only
                                             when asked twice. The ledger then lists the post as
                                             deleted, and the clip can be queued again.
"""

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import api, caption as cap, plan as plans
from ..queue import UploadQueue
from .grid import ClipStore, tile_factory
from .post_panel import text_box
from .viewer import MiniPlayer
from .widgets import background

STATE = {"queued": "queued", "working": "uploading…", "failed": "⚠ failed", "done": "✓ posted"}


class UploadPage(Gtk.Stack):
    def __init__(self, app):
        super().__init__(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.app = app
        self.clip = None
        empty = Adw.StatusPage(icon_name="mail-send-symbolic", title="Nothing to post yet",
                               description="Pick clips in the Clips tab")
        self.add_named(empty, "empty")

        self.queue = UploadQueue(app.project, self.queue_changed,
                                 lambda t: GLib.idle_add(lambda: (self.log(t), False)[1]))
        # plans saved by an older version, or before an edit, follow the posts as they are now
        n = self.replan_now(it["stem"] for it in self.queue.items if it["status"] == "queued")
        if n:
            GLib.idle_add(lambda: (app.toast(f"Updated {n} waiting post{'s' if n != 1 else ''} in the queue to their current edits"), False)[1])

        # left: controls + posts grid
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=12, margin_top=12, margin_end=6)
        bar = Gtk.Box(spacing=8)
        self.queue_all = Gtk.Button(css_classes=["pill", "suggested-action"])
        self.queue_all.connect("clicked", lambda *_: self.ask_queue(self.unposted()))
        bar.append(self.queue_all)
        self.pause_btn = Gtk.Button(css_classes=["pill"])
        self.pause_btn.connect("clicked", lambda *_: self.toggle_run())
        bar.append(self.pause_btn)
        bar.append(Gtk.Label(label="every", css_classes=["dim-label"], tooltip_text="Minutes to wait after each post"))
        self.gap = Gtk.SpinButton.new_with_range(0, 120, 1)
        self.gap.set_value(self.queue.gap_min)
        self.gap.set_tooltip_text("Minutes to wait after each post")
        self.gap.connect("value-changed", lambda s: self.queue.set_gap(s.get_value()))
        bar.append(self.gap)
        bar.append(Gtk.Label(label="min", css_classes=["dim-label"]))
        bar.append(Gtk.Box(hexpand=True))
        self.clear_btn = Gtk.Button(label="Clear queue", css_classes=["pill", "destructive-action"],
                                    tooltip_text="Stop the queue and take every post out of it")
        self.clear_btn.connect("clicked", lambda *_: self.ask_clear())
        bar.append(self.clear_btn)
        more = Gio.Menu()
        more.append("Remove the waiting posts", "post.unqueue_all")
        more.append("Clear finished and failed", "post.clear_finished")
        bar.append(Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=more, css_classes=["flat"],
                                  tooltip_text="More queue actions"))
        left.append(bar)
        self.status = Gtk.Label(xalign=0, css_classes=["dim-label"])
        left.append(self.status)

        self.store = ClipStore()
        self.selection = Gtk.MultiSelection(model=self.store.store)
        self.selection.connect("selection-changed", lambda *_: self.on_select())
        self.clipboard = None
        factory = tile_factory(app, "post", 150, 266, badge=self.badge, subtitle=self.first_line, store=self.store)
        self.grid = Gtk.GridView(model=self.selection, factory=factory, max_columns=30, min_columns=2,
                                 css_classes=["clip-grid"])
        menu_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        menu_click.connect("pressed", self.on_menu)
        self.grid.add_controller(menu_click)
        actions = Gio.SimpleActionGroup()
        for name, cb in (("copy", self.copy), ("paste", lambda: self.paste(True)), ("paste_nocap", lambda: self.paste(False)),
                         ("default", self.default_selected), ("queue", lambda: self.ask_queue(self.selected())),
                         ("cover", lambda: self.selected() and self.open_cover(self.selected()[0])),
                         ("unqueue", lambda: self.remove_queued(self.selected())),
                         ("unqueue_all", lambda: self.remove_queued(None)),
                         ("clear_finished", lambda: self.queue.clear_finished()),
                         ("unpost", lambda: self.ask_unpost(self.selected()))):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_a, cb=cb: cb())
            actions.add_action(a)
        self.actions = actions
        self.insert_action_group("post", actions)
        left.append(Gtk.ScrolledWindow(child=self.grid, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.logview, sw = text_box(90, editable=False)
        self.logview.add_css_class("monospace")
        left.append(sw)

        # right: the post
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=460)
        # one line each: with the buttons beside it the row is narrow, and wrapped text stacked
        # a few letters per line
        self.head = Adw.ActionRow(title="", subtitle="", use_markup=False, title_lines=1, subtitle_lines=1)
        self.link = Gtk.LinkButton(label="Open", valign=Gtk.Align.CENTER, visible=False)
        self.head.add_suffix(self.link)
        self.unpost_btn = Gtk.Button(label="Not posted…", valign=Gtk.Align.CENTER, visible=False,
                                     css_classes=["pill"],
                                     tooltip_text="The post was deleted on Instagram: mark this clip as not posted")
        self.unpost_btn.connect("clicked", lambda *_: self.clip and self.ask_unpost([self.clip]))
        self.head.add_suffix(self.unpost_btn)
        self.queue_one = Gtk.Button(label="Queue this post", valign=Gtk.Align.CENTER, css_classes=["pill"])
        self.queue_one.connect("clicked", lambda *_: self.clip and self.ask_queue([self.clip]))
        self.head.add_suffix(self.queue_one)
        hb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE,
                         margin_start=12, margin_end=12, margin_top=12)
        hb.append(self.head)
        right.append(hb)
        self.mini = MiniPlayer()
        for m in ("start", "end"):
            getattr(self.mini, f"set_margin_{m}")(12)
        right.append(self.mini)
        from .post_panel import PostPanel
        self.post = PostPanel(app, self.post_changed)
        self.post.set_vexpand(True)
        right.append(self.post)
        self.right = right
        work = Gtk.Paned(start_child=left, end_child=right, resize_end_child=False, shrink_end_child=False,
                         shrink_start_child=False)
        self.add_named(work, "work")

    # -- data --
    def load(self):
        clips = self.app.project.picked()
        self.store.set(clips)
        self.set_visible_child_name("work" if clips else "empty")
        self.queue.project = self.app.project
        if clips:
            sel = self.clip if self.clip and self.clip.stem in self.store.pos else clips[0]
            self.selection.select_item(self.store.pos[sel.stem], True)
            self.on_select(force=True)
        self.update_bar()

    def unposted(self):
        busy = {it["stem"] for it in self.queue.pending()}
        return [c for c in self.app.project.picked() if c.stem not in self.app.published and c.stem not in busy]

    def badge(self, clip):
        if clip.stem in self.app.published:
            return "✓ posted"
        it = self.queue.status(clip.stem)
        if it and it["status"] != "done":
            return STATE.get(it["status"], "")
        return "✎ edited" if clip.edited else ""

    def first_line(self, clip):
        return self.app.project.caption(clip).split("\n", 1)[0]

    # -- selection and preview --
    def selected(self):
        bits = self.selection.get_selection()
        return [self.store.clip_at(bits.get_nth(k)) for k in range(bits.get_size())]

    def on_select(self, force=False):
        """One post selected: show it. Several (Ctrl/Shift+click): the shown post stays."""
        sel = self.selected()
        clip = sel[0] if len(sel) == 1 else None
        if clip is None or (clip is self.clip and not force):
            return
        self.clip = clip
        self.post.load(clip)
        self.update_head()
        self.play_preview()

    def play_preview(self):
        clip = self.clip
        if not clip or self.app.pages.get_visible_child_name() != "upload":
            return
        proxy = self.app.proxies.ready(clip)
        if not proxy:
            self.app.proxies.want(clip)
            return
        st = self.app.project.state(clip)
        self.mini.load(proxy, self.app.project.picture(clip)[0], st.get("trim"), self.app.project.cover_time(clip),
                       clip.duration)

    def proxy_done(self, clip):
        if clip is self.clip:
            self.play_preview()

    def leave(self):
        self.mini.stop()

    def update_head(self):
        clip = self.clip
        if not clip:
            return
        self.head.set_title(clip.title())
        pub = self.app.published.get(clip.stem)
        it = self.queue.status(clip.stem)
        if pub:
            self.head.set_subtitle(f"{clip.stem} · ✓ posted")
            self.link.set_uri(pub.get("permalink") or "")
        else:
            state = STATE.get(it["status"], "") if it else "not posted"
            self.head.set_subtitle(f"{clip.stem} · {state}" + (f": {it.get('error', '')}" if it and it["status"] == "failed" else ""))
        self.link.set_visible(bool(pub))
        self.unpost_btn.set_visible(bool(pub))
        busy = it and it["status"] in ("queued", "working")
        self.queue_one.set_visible(not pub)          # a posted post shows "Not posted…" instead
        self.queue_one.set_sensitive(not busy)

    def post_changed(self, clip):
        self.store.refresh(clip.stem)
        self.update_head()
        self.replan([clip.stem])

    def replan_now(self, stems):
        p = self.app.project
        plan_list = [plans.make_plan(p, p.by_stem[s]) for s in stems
                     if s in p.by_stem and (self.queue.status(s) or {}).get("status") == "queued"]
        return len(self.queue.update_plans(plan_list))

    def replan(self, stems=None):
        """Waiting posts that were edited get their new plan, once the edits rest (stems None:
        every waiting post, e.g. after the caption template changed)."""
        if stems is None:
            stems = [it["stem"] for it in self.queue.items if it["status"] == "queued"]
        self.replan_stems = getattr(self, "replan_stems", set()) | set(stems)
        if getattr(self, "replan_id", None):
            GLib.source_remove(self.replan_id)

        def go():
            self.replan_id = None
            stems, self.replan_stems = self.replan_stems, set()
            n = self.replan_now(stems)
            if n:
                self.app.toast(f"Updated {n} waiting post{'s' if n != 1 else ''} in the queue")
            return False
        self.replan_id = GLib.timeout_add(700, go)

    # -- cover --
    def open_cover(self, clip):
        from .cover_window import CoverWindow
        self.mini.engine.pause()
        if getattr(self, "cover_win", None):
            self.cover_win.close()

        def done(c):
            self.app.posts_changed([c.stem])
            if c is self.clip:
                self.post.load(c)
                self.play_preview()
        self.cover_win = CoverWindow(self.app, clip, done)
        self.cover_win.present()

    # -- many posts --
    def on_menu(self, _g, _n, x, y):
        w = self.grid.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None and getattr(w, "clip", None) is None:
            w = w.get_parent()
        if w is not None and w.clip:
            i = self.store.pos.get(w.clip.stem)
            if i is not None and not self.selection.is_selected(i):
                self.selection.select_item(i, True)
        sel = self.selected()
        n = len(sel)
        s = "s" if n != 1 else ""
        busy = [c for c in sel if (self.queue.status(c.stem) or {}).get("status") == "queued"]
        self.actions.lookup_action("copy").set_enabled(n == 1)
        self.actions.lookup_action("cover").set_enabled(n == 1)
        for a in ("paste", "paste_nocap"):
            self.actions.lookup_action(a).set_enabled(self.clipboard is not None and n >= 1)
        self.actions.lookup_action("unqueue").set_enabled(bool(busy))
        posted = [c for c in sel if c.stem in self.app.published]
        self.actions.lookup_action("unpost").set_enabled(bool(posted))
        m = Gio.Menu()
        m.append("Copy post settings", "post.copy")
        m.append(f"Paste post settings to {n} post{s}", "post.paste")
        m.append(f"Paste to {n} post{s}, keeping their captions", "post.paste_nocap")
        m.append(f"{n} post{s} use the project default", "post.default")
        m.append("Choose the cover…", "post.cover")
        q = Gio.Menu()
        q.append(f"Queue {n} selected", "post.queue")
        q.append(f"Remove {len(busy)} from the queue", "post.unqueue")
        m.append_section(None, q)
        d = Gio.Menu()
        d.append(f"Mark {len(posted)} as not posted…", "post.unpost")
        m.append_section(None, d)
        pop = Gtk.PopoverMenu(menu_model=m, has_arrow=False)
        pop.set_parent(self.grid)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    def copy(self):
        sel = self.selected()
        clip = sel[0] if len(sel) == 1 else self.clip
        if clip:
            self.clipboard = self.app.project.post_settings(clip)
            up = self.clipboard["upload"]
            self.app.toast(f"Copied: {plans.TRIALS[up['trial'] or '']}, dancers "
                           f"{'on' if up['collab_dancers'] else 'off'}"
                           + (f", +{', '.join('@' + h for h in up['extra_collaborators'])}" if up["extra_collaborators"] else "")
                           + (", own caption" if self.clipboard["caption"] is not None else ""))

    def paste(self, caption=True):
        if self.clipboard is None:
            return
        sel = [c for c in self.selected() if c.stem not in self.app.published]
        for c in sel:
            self.app.project.set_post_settings(c, self.clipboard, caption)
            self.store.refresh(c.stem)
        if self.clip in sel:
            self.post.load(self.clip)
        self.app.toast(f"Pasted on {len(sel)} post{'s' if len(sel) != 1 else ''}")
        self.replan([c.stem for c in sel])

    def default_selected(self):
        sel = self.selected()
        for c in sel:
            self.app.project.post_default(c)
            self.store.refresh(c.stem)
        if self.clip in sel:
            self.post.load(self.clip)
        self.app.toast(f"{len(sel)} post{'s' if len(sel) != 1 else ''} use the project default")
        self.replan([c.stem for c in sel])

    def ask_clear(self):
        items = self.queue.items
        if not items:
            self.app.toast("The queue is already empty")
            return
        working = [it for it in items if it["status"] == "working"]
        waiting = sum(1 for it in items if it["status"] == "queued")
        body = (f"{waiting} waiting post{'s' if waiting != 1 else ''} will not be published, and the list of "
                "finished and failed posts is emptied. Published reels stay on Instagram.")
        if working:
            body += f"\n\n{working[0]['plan']['title']} is uploading right now: it finishes, then the queue stops."
        dlg = Adw.AlertDialog(heading="Clear the queue?", body=body)
        dlg.set_body_use_markup(False)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("clear", "Clear queue")
        dlg.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def answered(_d, r):
            if r == "clear":
                n = self.queue.clear()
                self.log(f"queue cleared ({n} removed)")
                self.app.toast(f"Queue cleared: {n} post{'s' if n != 1 else ''} removed")
        dlg.connect("response", answered)
        dlg.present(self.app.win)

    def remove_queued(self, clips):
        stems = None if clips is None else {c.stem for c in clips}
        n = self.queue.remove_waiting(stems)
        self.app.toast(f"Removed {n} waiting post{'s' if n != 1 else ''} from the queue")

    def key(self, keyval, state):
        k = Gdk.keyval_name(keyval)
        if state & Gdk.ModifierType.CONTROL_MASK and k in ("c", "C"):
            self.copy()
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and k in ("v", "V"):
            self.paste(True)
            return True
        if k == "space":
            self.mini.engine.toggle()
            return True
        return False

    # -- queue --
    def ask_queue(self, clips):
        clips = [c for c in clips if c.stem not in self.app.published]
        if not clips:
            self.app.toast("Nothing to queue: every picked clip is posted or queued")
            return
        problems = []
        for c in clips:
            bad, _counts = cap.check(self.app.project.caption(c), self.app.project.data["tokens"])
            if len(self.app.project.collaborators(c)) > 3:
                bad.append("more than 3 collaborators")
            if bad:
                problems.append(f"{c.title()}: {'; '.join(bad)}")
        if problems:
            dlg = Adw.AlertDialog(heading="Some posts can't go out yet", body="\n".join(problems[:12]))
            dlg.set_body_use_markup(False)
            dlg.add_response("ok", "OK")
            dlg.present(self.app.win)
            return
        ps = [plans.make_plan(self.app.project, c) for c in clips]
        if len(ps) == 1:
            body = "\n".join([ps[0]["title"], ""] + plans.summary(ps[0]))
        else:
            lines = [f"• {p['title']} — {p['caption'].splitlines()[0] if p['caption'] else '(no caption)'}"
                     + (f"  [+{', '.join('@' + h for h in p['collaborators'])}]" if p["collaborators"] else "")
                     for p in ps]
            body = "\n".join(lines[:20] + ([f"… and {len(lines) - 20} more"] if len(lines) > 20 else []))
            p0 = ps[0]
            body += (f"\n\nAll: {plans.TRIALS[p0['trial'] or '']}, main grid {'yes' if p0['grid'] else 'no'}"
                     f" (as each post's options say); one post every {self.queue.gap_min:g} min.")
        dlg = Adw.AlertDialog(heading=f"Publish {len(ps)} reel{'s' if len(ps) != 1 else ''} on @{ps[0]['account']}?",
                              body=body)
        dlg.set_body_use_markup(False)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("queue", "Queue and start")
        dlg.set_response_appearance("queue", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def answered(_d, r):
            if r == "queue":
                self.queue.add(ps)
                self.log(f"queued {len(ps)} post(s), confirmed")
                self.queue.start()
        dlg.connect("response", answered)
        dlg.present(self.app.win)

    # -- deleted posts --
    def ask_unpost(self, clips):
        """Mark posts deleted on Instagram as not posted. Checks the account's posts first."""
        clips = [c for c in clips if c.stem in self.app.published]
        if not clips:
            return
        account = self.app.project.data["account"]
        self.app.toast("Checking the posts on Instagram…")
        background(lambda: api.account_media(account),
                   lambda ids: self.confirm_unpost(clips, ids, None),
                   lambda e: self.confirm_unpost(clips, None, e))

    def confirm_unpost(self, clips, live_ids, error):
        clips = [c for c in clips if c.stem in self.app.published]      # may have changed meanwhile
        if not clips:
            return
        live = [c for c in clips if live_ids is not None and self.app.published[c.stem]["media_id"] in live_ids]
        lines = []
        for c in clips:
            pub = self.app.published[c.stem]
            state = ("couldn't check" if live_ids is None else
                     "⚠ STILL ON INSTAGRAM" if c in live else "deleted on Instagram")
            lines.append(f"• {c.title()} — {pub.get('permalink') or pub['media_id']} — {state}")
        body = "\n".join(lines[:20] + ([f"… and {len(lines) - 20} more"] if len(lines) > 20 else []))
        body += "\n\nThe ledger will list these posts as deleted, and the clips can be queued and published again."
        if error is not None:
            body += f"\n\nInstagram couldn't be checked ({error}). Only go on if you deleted them in the app."
        if live:
            body += (f"\n\n{len(live)} {'is' if len(live) == 1 else 'are'} still on Instagram. Delete "
                     f"{'it' if len(live) == 1 else 'them'} in the app first, or the clip will be posted twice.")
        n = len(clips)
        dlg = Adw.AlertDialog(heading=f"Mark {n} post{'s' if n != 1 else ''} as not posted?", body=body)
        dlg.set_body_use_markup(False)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("mark", "Mark anyway" if live else "Mark as not posted")
        dlg.set_response_appearance("mark", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def answered(_d, r):
            if r != "mark":
                return
            done = []
            for c in clips:
                try:
                    api.mark_not_posted(c.stem, "deleted by the owner, marked as not posted in the uploader"
                                        + (" (it was still listed on the account)" if c in live else ""))
                    done.append(c.stem)
                except api.ApiError as e:
                    self.log(f"{c.stem}: {e}")
            self.app.published_changed()
            self.queue.forget_done(set(done))      # -> queue_changed refreshes the grid and the head
            self.log(f"marked as not posted: {', '.join(done)}")
            self.app.toast(f"{len(done)} post{'s' if len(done) != 1 else ''} marked as not posted")
        dlg.connect("response", answered)
        dlg.present(self.app.win)

    def toggle_run(self):
        if self.queue.running:
            self.queue.pause()
            self.log("pausing after the current post")
        elif self.queue.pending():
            self.queue.start()

    def queue_changed(self):
        self.app.published_changed()
        self.store.refresh_all()
        self.update_head()
        self.update_bar()

    def update_bar(self):
        n = len(self.unposted())
        self.queue_all.set_label(f"Queue {n} post{'s' if n != 1 else ''}")
        self.queue_all.set_sensitive(n > 0)
        pend = self.queue.pending()
        done = sum(1 for it in self.queue.items if it["status"] == "done")
        failed = sum(1 for it in self.queue.items if it["status"] == "failed")
        self.clear_btn.set_sensitive(bool(self.queue.items))
        if self.queue.running:
            self.pause_btn.set_label("Pause")
            self.pause_btn.set_sensitive(True)
        else:
            self.pause_btn.set_label(f"Resume ({len(pend)})" if pend else "Queue idle")
            self.pause_btn.set_sensitive(bool(pend))
        picked = self.app.project.picked()
        posted = sum(1 for c in picked if c.stem in self.app.published)
        self.status.set_text(f"{len(picked)} picked · {posted} posted · {len(pend)} in the queue"
                             + (f" · {done} done" if done else "") + (f" · {failed} failed" if failed else "")
                             + (" · running" if self.queue.running else ""))

    def log(self, text):
        b = self.logview.get_buffer()
        b.insert(b.get_end_iter(), text.rstrip() + "\n")
        self.logview.scroll_mark_onscreen(b.create_mark(None, b.get_end_iter(), False))

    def thumb_ready(self, stem):
        self.store.refresh(stem)

    def ask_resume(self):
        pend = self.queue.pending()
        if not pend or self.queue.running:
            return
        dlg = Adw.AlertDialog(heading=f"{len(pend)} post{'s' if len(pend) != 1 else ''} still in the queue",
                              body="They were confirmed before the app closed. Resume publishing them now?")
        dlg.add_response("later", "Not now")
        dlg.add_response("resume", "Resume")
        dlg.set_response_appearance("resume", Adw.ResponseAppearance.SUGGESTED)
        dlg.connect("response", lambda _d, r: r == "resume" and self.queue.start())
        dlg.present(self.app.win)
