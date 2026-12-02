#!/usr/bin/env python3
"""End-to-end test of uploader.py on throwaway state. Nothing is ever published.

    tools/smoke_test.py [--shots DIR]

- The project file, dance_tagger's events.json (tag names), the per-clip state, the undo
  history, the queue, the upload copies and the last-project file go to a temporary folder; the
  real ones are not written. The ledger is only read.
- The queue's publishing (api.publish_reel, api.quota, copies.make) is replaced by fakes that
  record what would be sent; anything else calling publish_reel fails the test.
- Opens the real window for ~1.5 min and drives the four tabs through their methods:
  Clips (pick, Shift range, pick shown, opening another folder), Edit (GPU viewer, live picture,
  undo/redo, crop shown as a crop, multi-select copy/paste/apply, right-click menu, trim, cover,
  pop-out, drop), Tags & text (template, adding/renaming/deleting @words, tag names), Upload
  (post grid, preview, post options, queue run with the fakes).
- With --shots, saves PNGs of each tab.
Prints PASS/FAIL per check and exits 1 if any fails.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import gi                                    # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk    # noqa: E402

from uploads import api, copies, project, queue   # noqa: E402

results = []
PICK = []        # set from --pick: three clip stems of the project, at least 2 of them not yet published
SEARCH = ""      # set from --search: a dancer name that matches some of the clips


def check(name, ok, info=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({info})" if info else ""), flush=True)


def no_publish(*a, **k):
    check("publish_reel is never called outside the faked queue", False)
    raise api.ApiError("blocked by the smoke test")


class FakeGesture:
    def __init__(self, shift=False):
        self.shift = shift

    def get_current_button(self):
        return Gdk.BUTTON_PRIMARY

    def get_current_event_state(self):
        return Gdk.ModifierType.SHIFT_MASK if self.shift else 0


def shot(win, path, tries=10):
    paint = Gtk.WidgetPaintable.new(win)
    snap = Gtk.Snapshot()
    paint.snapshot(snap, win.get_width(), win.get_height())
    node = snap.to_node()
    if node is None:
        if tries:
            GLib.timeout_add(300, lambda: (shot(win, path, tries - 1), False)[1])
        return
    win.get_native().get_renderer().render_texture(node, None).save_to_png(str(path))


def private_collaborator():
    """A collaborator Instagram can't load is tagged instead, then left out (api._create)."""
    err = api.ApiError('HTTP 400: {"error":{"code":110,"error_subcode":2207018,"error_user_msg":'
                       '"The following user(s) cannot be accessed: sm_mari._","fbtrace_id":"x"}}')
    sent = []

    def fake_call(method, url, token, params=None, **kw):
        sent.append(dict(params))
        if "sm_mari._" in params.get("collaborators", "") + params.get("user_tags", ""):
            raise err
        return {"id": "1"}
    real, api.call = api.call, fake_call
    try:
        params = {"collaborators": json.dumps(["a", "sm_mari._"])}
        entry = {}
        api._create("u", "t", params, entry, lambda m: None)
    finally:
        api.call = real
    check("a private collaborator is tagged instead, then left out; the post goes on",
          len(sent) == 3 and json.loads(sent[1]["user_tags"]) == [{"username": "sm_mari._"}]
          and params == {"collaborators": '["a"]'} and entry["left_out"] == ["sm_mari._"], str(sent))


def unpost(u):
    """Mark as not posted, on a temporary copy of the ledger; Instagram's answer and the dialog
    clicks are faked."""
    from gi.repository import Adw
    app = u.app
    real_ledger, real_media, real_present = api.LEDGER, api.account_media, Adw.AlertDialog.present
    api.LEDGER = Path(tempfile.mkdtemp(prefix="uploader-ledger-")) / "ledger.jsonl"
    shutil.copy(real_ledger, api.LEDGER)
    try:
        app.published_changed()
        stems = [s for s in app.published if s in app.project.by_stem][:2]
        gone, live = (app.project.by_stem[s] for s in stems)
        seen = []

        def click(answer):
            def present(dlg, _parent=None):
                seen.append((dlg.get_body(), dlg.get_response_label("mark")))
                dlg.emit("response", answer)
            Adw.AlertDialog.present = present

        click("cancel")
        u.confirm_unpost([live], {app.published[live.stem]["media_id"]}, None)
        check("a post still on Instagram is flagged, and Cancel marks nothing",
              "STILL ON INSTAGRAM" in seen[-1][0] and seen[-1][1] == "Mark anyway" and live.stem in app.published,
              seen[-1][1])
        click("mark")
        gone_id = app.published[gone.stem]["media_id"]
        u.confirm_unpost([gone], set(), None)
        last = json.loads(api.LEDGER.read_text().splitlines()[-1])
        check("Mark as not posted writes the deleted line and the clip can be queued again",
              "deleted on Instagram" in seen[-1][0] and gone.stem not in app.published
              and last["deleted_media_id"] == gone_id and u.badge(gone) != "✓ posted"
              and app.clips.badge(gone) != "✓ posted", str(last))
    finally:
        api.LEDGER, api.account_media, Adw.AlertDialog.present = real_ledger, real_media, real_present
        app.published_changed()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--shots", type=Path)
    p.add_argument("--project", required=True, help="a project in projects/ with 100+ tagged clips")
    p.add_argument("--pick", required=True, help="three clip stems, comma-separated")
    p.add_argument("--search", required=True, help="a dancer name that some clips have")
    a = p.parse_args()
    global SEARCH
    PICK[:] = a.pick.split(",")
    SEARCH = a.search
    if a.shots:
        a.shots.mkdir(parents=True, exist_ok=True)

    tmp = Path(tempfile.mkdtemp(prefix="uploader-test-"))
    real_project = HERE / "projects" / f"{a.project}.json"
    data = json.loads(real_project.read_text())
    real_events = Path(data["events_file"]).expanduser()
    shutil.copy(real_events, tmp / "events.json")
    data.update(events_file=str(tmp / "events.json"), picked=[], ui={})
    (tmp / "projects").mkdir()
    (tmp / "projects" / real_project.name).write_text(json.dumps(data))
    project.PROJECTS, project.CLIPS, project.HISTORY = tmp / "projects", tmp / "clips", tmp / "history"
    copies.COPIES, queue.QUEUE = tmp / "copies", tmp / "queue.json"
    api.publish_reel = no_publish
    private_collaborator()
    watched = [real_project, real_events, HERE / "work" / "queue.json", HERE / "work" / "ledger.jsonl"]
    before = {f: f.read_text() if f.exists() else None for f in watched}
    real_clips = sorted((HERE / "work" / "clips").glob("*.json")) if (HERE / "work" / "clips").exists() else []
    real_clip_text = {f: f.read_text() for f in real_clips}

    from uploads.gui import app as appmod
    appmod.UI = tmp / "ui.json"
    app = appmod.App(a.project)
    steps = []
    frames = {"n": 0}

    def step(delay):
        def deco(fn):
            steps.append((delay, fn))
            return fn
        return deco

    def st(clip=None):
        return app.project.state(clip or app.cur)

    # ---- Clips ----
    @step(2.0)
    def clips_page():
        c = app.clips
        check("the Clips tab lists the project", c.clips.store.get_n_items() == len(app.project.clips) > 100,
              f"{c.clips.store.get_n_items()} clips")
        for stem in PICK:
            c.on_click(app.project.by_stem[stem], FakeGesture(), 1)
        check("clicking picks clips", app.picked_set == set(PICK) and app.project.data["picked"] == sorted(PICK))
        shown = [b for b in c.clips.tiles.get(PICK[0], ())]
        check("a click shows on the tile at once (check mark, frame)",
              shown and all(b.has_css_class("picked") and b.parts[1].get_visible() for b in shown),
              f"{len(shown)} tile(s) on screen")
        c.on_click(app.project.by_stem[PICK[0]], FakeGesture(), 1)
        check("clicking again unpicks", PICK[0] not in app.picked_set)
        check("and the tile shows it at once", all(not b.has_css_class("picked") for b in c.clips.tiles.get(PICK[0], ())))
        c.on_click(app.project.by_stem[PICK[0]], FakeGesture(), 1)
        c.search.set_text(SEARCH)

    @step(1.0)
    def shift_and_filters():
        c = app.clips
        n = c.clips.store.get_n_items()
        check("the search filters the grid", 0 < n < 30, f"{n} shown")
        i0 = next(i for i in range(n) if c.clips.clip_at(i).stem not in app.picked_set)
        i1 = min(i0 + 3, n - 1)
        c.on_click(c.clips.clip_at(i0), FakeGesture(), 1)
        c.on_click(c.clips.clip_at(i1), FakeGesture(shift=True), 1)
        rng = {c.clips.clip_at(i).stem for i in range(i0, i1 + 1)}
        check("Shift+click picks a range", rng <= app.picked_set, f"{len(rng)} in the range")
        c.pick_shown(False)
        check("Unpick shown", not (rng & app.picked_set))
        c.search.set_text("")
        frames["thumbs_raw"] = sum(1 for cl in app.project.clips if (HERE / "work" / "thumbs" / "raw" / f"{cl.stem}.jpg").exists())

    @step(1.0)
    def thumbs_made():
        check("middle-frame thumbnails are cached", frames["thumbs_raw"] > 5, f"{frames['thumbs_raw']} on disk")
        if a.shots:
            shot(app.win, a.shots / "1_clips.png")
        app.set_picked(set(PICK))
        app.clips.refresh()
        app.pages.set_visible_child_name("edit")
        real_shown = app.frame_shown

        def counting(w, h, d):
            frames["n"] += 1
            real_shown(w, h, d)
        app.frame_shown = counting

    # ---- Edit ----
    @step(4.0)
    def edit_open():
        check("the filmstrip has the picked clips", app.edit.store.store.get_n_items() == 3)
        check("the first picked clip is open", app.cur is not None and app.cur.stem == PICK[0], app.cur and app.cur.stem)
        check("the viewer shows a frame", app.stage.canvas.adj is not None and frames["n"] > 0, f"{frames['n']} frames")
        frames["paused"] = frames["n"]
        app.picture.rows["exposure"][0].set_value(0.4)

    @step(1.0)
    def edit_live():
        check("a picture change is saved at once", st().get("doctor", {}).get("exposure") == 0.4)
        check("the paused frame is redrawn", frames["n"] > frames["paused"])
        app.picture.rows["vibrance"][0].set_value(0.3)

    @step(1.0)
    def edit_undo():
        hist = json.loads((tmp / "history" / f"{app.cur.stem}.json").read_text())
        check("the undo history is saved", len(hist["items"]) >= 2, f"{len(hist['items'])} steps")
        app.picture.undo(-1)
        check("undo goes back one step", st()["doctor"]["vibrance"] == 0.0 and st()["doctor"]["exposure"] == 0.4)
        app.picture.undo(1)
        check("redo goes forward", st()["doctor"]["vibrance"] == 0.3)
        app.picture.crop.set_selected(3)          # 1:1

    @step(1.0)
    def edit_crop():
        vw, vh = app.stage.canvas.vsize()
        check("the crop shows only the cropped part", vw and abs(vw - vh) <= 2, f"{vw}x{vh} of {app.stage.canvas.size}")
        if a.shots:
            shot(app.win, a.shots / "2_edit.png")
        app.picture.crop.set_selected(0)
        e = app.edit
        e.copy()
        e.selection.select_item(1, False)
        e.selection.select_item(2, False)
        check("Ctrl/Shift selection keeps the open clip", len(e.selected()) == 3 and app.cur.stem == PICK[0])
        e.paste()
        others = [e.store.clip_at(1), e.store.clip_at(2)]          # strip order = recording order
        check("paste puts the settings on the selected clips",
              all(st(c).get("doctor", {}).get("exposure") == 0.4 for c in others))
        e.selection.select_item(0, True)
        app.picture.rows["vibrance"][0].set_value(0.5)
        e.selection.select_item(2, False)
        e.apply_open()
        check("apply gives the open clip's settings to the selected ones",
              st(others[1]).get("doctor", {}).get("vibrance") == 0.5
              and st(others[0]).get("doctor", {}).get("vibrance") == 0.3)
        e.selection.select_item(1, True)
        e.selection.select_item(2, False)
        e.reset_selected()
        check("reset clears the selected clips", all(st(c).get("doctor", {}).get("exposure") == 0.0 for c in others)
              and st(app.project.by_stem[PICK[0]]).get("doctor", {}).get("vibrance") == 0.5)
        e.on_menu(None, 1, 40, 60)
        check("the right-click menu opens", e.actions.lookup_action("paste").get_enabled())
        e.selection.select_item(0, True)

    @step(1.5)
    def seek_10():
        app.stage.engine.seek(10.0)

    @step(0.8)
    def trim_start():
        app.set_trim(0)
        app.stage.engine.seek(30.0)

    @step(0.8)
    def trim_end():
        app.set_trim(1)
        app.stage.engine.seek(12.5)

    @step(0.8)
    def cover():
        app.set_cover(app.stage.engine.position())
        t, c = st().get("trim"), st().get("cover")
        check("trim and cover from the playhead", t and abs(t[0] - 10) < .1 and abs(t[1] - 30) < .1 and abs(c - 12.5) < .1,
              f"{t} {c}")
        app.edit.step(1)

    @step(1.5)
    def next_clip():
        check("next clip", app.cur is app.edit.store.clip_at(1), app.cur.stem)
        app.toggle_popout()

    @step(1.0)
    def popout():
        check("the preview pops out and back", app.popout is not None)
        app.toggle_popout()
        other = next(c for c in app.project.clips if c.stem not in PICK and c.people)
        root = Path(app.project.data["export_root"]).expanduser()
        link = next(pth for pth in (root / "People" / other.people[0]).iterdir()
                    if os.path.realpath(pth).endswith(other.path.name))
        frames["dropped"] = other
        app.on_drop(None, f"smb://nas/storage/{app.project.data['name']}/People/{other.people[0]}/{link.name}", 0, 0)

    @step(2.0)
    def dropped():
        o = frames["dropped"]
        check("dropping a link picks and opens its clip", app.cur is o and o.stem in app.picked_set)
        app.set_picked(set(PICK))
        app.pages.set_visible_child_name("texts")

    # ---- Tags & text ----
    @step(1.0)
    def texts():
        t = app.texts
        t.template.get_buffer().set_text("@name_1 · @round #@round @vs")
        t.add_token()
        tok = app.project.data["tokens"][-1]
        t.set_kind(tok, "dancers")
        tok.update(format="{name} ({at_handle})", sep=" vs ")
        t.rename(tok, type("E", (), {"get_text": lambda s: "vs", "add_css_class": lambda s, c: 0,
                                     "remove_css_class": lambda s, c: 0})())

    @step(1.0)
    def texts_check():
        p = app.project
        clip = p.by_stem[PICK[1]]
        p.set_label("Round", clip.tag("Round"), "Mi Ronda")
        cap = p.caption(clip)
        h = clip.handles.get(clip.people[0])
        check("@words, a new one and tag names fill the caption",
              cap.startswith(f"{clip.people[0]} · Mi Ronda #MiRonda {clip.people[0]} (@{h})"), repr(cap))
        before_t = p.data["caption"]
        tok = next(t for t in p.data["tokens"] if t["name"] == "vs")
        app.texts.rename(tok, type("E", (), {"get_text": lambda s: "versus", "add_css_class": lambda s, c: 0,
                                             "remove_css_class": lambda s, c: 0})())
        check("renaming an @word renames it in the template", "@versus" in p.data["caption"] and "@vs" in before_t)
        app.texts.delete_token(tok)
        check("deleting an @word", all(t["name"] != "versus" for t in p.data["tokens"]))
        check("tag names went to the test events.json",
              "Mi Ronda" in (tmp / "events.json").read_text())
        if a.shots:
            app.texts.load()
            GLib.timeout_add(600, lambda: (shot(app.win, a.shots / "3_texts.png"), False)[1])
        app.texts.template.get_buffer().set_text("@name_1 · @round")

    # ---- Upload ----
    @step(1.5)
    def upload_page():
        app.pages.set_visible_child_name("upload")

    @step(4.0)
    def upload_check():
        u = app.upload
        check("the Upload tab lists the posts", u.store.store.get_n_items() == 3)
        check("a post is shown with its options", u.clip is not None and u.post.clip is u.clip)
        check("the post preview plays its frame", u.mini.canvas.adj is not None)
        free = next(i for i in range(3) if u.store.clip_at(i).stem not in app.published)
        u.selection.select_item(free, True)
        u.post.extra.set_text("someone_else, someone")
        check("post options are saved", "someone" in app.project.collaborators(u.clip)
              and app.project.collaborators(u.clip) == u.post.collabs_now(), str(app.project.collaborators(u.clip)))
        if a.shots:
            shot(app.win, a.shots / "4_upload.png")
        u.open_cover(u.clip)
        frames["cover_clip"] = u.clip

    @step(3.0)
    def cover_window():
        w, c = app.upload.cover_win, frames["cover_clip"]
        check("the cover window shows the post's frame", w.canvas.adj is not None)
        check("the tick starts on (Instagram picks)", w.auto.get_active() and app.project.cover_time(c) is None)
        lo, hi = app.trim(c)
        w.auto.set_active(False)
        w.scale.set_value(lo + 2.0)
        w.use_frame()
        pl = __import__("uploads.plan", fromlist=["make_plan"]).make_plan(app.project, c)
        check("Use this frame sets the cover and the tick goes off",
              abs(app.project.state(c)["cover"] - (lo + 2.0)) < 0.02 and not w.auto.get_active()
              and abs(pl["thumb_offset_ms"] - 2000) < 30, str(pl["thumb_offset_ms"]))
        check("the cover window is in the post's shape", abs(w.frame.get_ratio() - (lambda v: v[0] / v[1])(w.canvas.vsize())) < 1e-3)
        w.canvas.zoom_to(2.0)
        w.use_frame()
        crop = app.project.state(c).get("cover_crop")
        pl = __import__("uploads.plan", fromlist=["make_plan"]).make_plan(app.project, c)
        check("zoom in the cover window saves the cover's part",
              crop and abs(crop[2] - 0.5) < 0.01 and 0 <= crop[0] <= 0.5 and pl["cover_crop"] == crop
              and app.thumbs.post_args(c)[2] == crop and abs(w.zoom.get_value() - 2.0) < 0.01, str(crop))
        q = app.upload.queue
        old_place = queue.covers.place
        queue.covers.place = lambda: None
        check("no public place: the zoomed cover falls back to the frame", q.cover(c, pl) == (None, None))
        queue.covers.place = old_place
        w.auto.set_active(True)
        pl = __import__("uploads.plan", fromlist=["make_plan"]).make_plan(app.project, c)
        check("the tick on: Instagram picks (no thumb_offset)", pl["thumb_offset_ms"] is None and pl["cover_crop"] is None)
        w.auto.set_active(False)
        if a.shots:
            shot(w, a.shots / "5_cover.png")
        GLib.timeout_add(2000, lambda: (w.close(), False)[1])

    @step(2.5)
    def after_cover():
        u = app.upload
        # copy / paste of post settings on several posts
        order = [u.store.clip_at(i) for i in range(3)]
        src, targets = order[0], order[1:]
        app.project.set_state(src, upload={"trial": "SS_PERFORMANCE", "grid": True, "collab_dancers": False,
                                           "extra_collaborators": ["guest"], "auto_cover": False}, collaborators=None)
        u.selection.select_item(0, True)
        u.copy()
        u.selection.select_item(1, False)
        u.selection.select_item(2, False)
        check("Ctrl/Shift selection in Upload keeps the shown post", u.clip is src and len(u.selected()) == 3)
        u.on_menu(None, 1, 40, 60)
        u.paste(False)
        free = [c for c in targets if c.stem not in app.published]
        ok = all(app.project.upload(c)["trial"] == "SS_PERFORMANCE" and app.project.upload(c)["grid"]
                 and app.project.upload(c)["auto_cover"] is False
                 and app.project.collaborators(c) == ["guest"] for c in free)
        check("paste gives the selected posts every option and the collaborator rule", ok and free, f"{len(free)} posts")
        u.default_selected()
        check("project default for the selected posts",
              all(app.project.collaborators(c) == app.project.default_collaborators(c) and "upload" not in st(c) for c in free))
        u.selection.select_item(free[0] and u.store.pos[free[0].stem], True)
        u.post.extra.set_text("someone_else, someone")
        sent = []

        def fake_make(src, stem, picture, trim, loudnorm, log=print):
            return Path(src), [], "fake copy"

        def fake_publish(copy, clip, caption, collaborators, trial, **kw):
            sent.append(dict(clip=clip, caption=caption, collaborators=collaborators, trial=trial, **kw))
            return {"permalink": f"https://example.invalid/{clip}", "media_id": "1"}
        queue.copies.make, queue.api.publish_reel, queue.api.quota = fake_make, fake_publish, lambda acct: (0, 100)
        queue.covers.place = lambda: None          # never copy a cover image anywhere in a test
        frames["sent"] = sent
        u.queue.set_gap(0)
        from uploads import plan
        u.queue.add([plan.make_plan(app.project, c) for c in app.project.picked() if c.stem not in app.published])
        # an edit while the post waits in the queue reaches its plan
        w = u.queue.items[0]
        c = app.project.by_stem[w["stem"]]
        frames["edited"] = (w["stem"], app.trim(c)[0] + 1.0)
        app.project.set_cover(c, frames["edited"][1])
        app.posts_changed([c.stem])

    @step(1.5)
    def replanned():
        u = app.upload
        stem, t = frames["edited"]
        it = u.queue.status(stem)
        check("editing a waiting post updates its queued plan", it["plan"]["cover"] == t
              and it["plan"]["thumb_offset_ms"] is not None, str(it["plan"]["cover"]))
        u.queue.start()

    @step(3.0)
    def queue_ran():
        u, sent = app.upload, frames["sent"]
        done = [it for it in u.queue.items if it["status"] == "done"]
        check("the queue publishes every queued post (faked)", len(done) == len(sent) >= 2,
              f"{len(done)} done, {len(sent)} sent")
        check("what was sent is the confirmed plan", any("someone" in s.get("collaborators", []) for s in sent))
        check("the queue is saved", json.loads((tmp / "queue.json").read_text())["items"][0]["status"] == "done")
        unpost(u)
        u.queue.add([{**u.queue.items[0]["plan"], "stem": "X1"}])
        n = u.queue.clear()
        check("Clear queue empties it", n >= 2 and u.queue.items == [] and not u.queue.running
              and json.loads((tmp / "queue.json").read_text())["items"] == [], f"{n} removed")
        # another folder becomes its own project
        vids = tmp / "other"
        vids.mkdir()
        os.symlink(app.project.by_stem[PICK[0]].path, vids / "clip1.MP4")
        app.open_folder(str(vids))
        check("opening a plain folder makes a project", app.project.name == "other" and len(app.project.clips) == 1)
        app.set_project(project.open_project(a.project))
        after = {f: f.read_text() if f.exists() else None for f in watched}
        check("real project, events.json, queue and ledger untouched", after == before)
        check("real per-clip state untouched",
              {f: f.read_text() for f in real_clips} == real_clip_text)
        app.quit()

    def run_steps(i=0):
        if i < len(steps):
            delay, fn = steps[i]

            def go():
                try:
                    fn()
                except Exception as e:
                    traceback.print_exc()
                    check(f"{fn.__name__} raised", False, repr(e))
                run_steps(i + 1)
                return False
            GLib.timeout_add(int(delay * 1000), go)

    app.connect("activate", lambda *_: run_steps())
    status = app.run([sys.argv[0]])
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{sum(results)}/{len(results)} checks passed")
    sys.exit(1 if status or not all(results) else 0)


if __name__ == "__main__":
    main()
