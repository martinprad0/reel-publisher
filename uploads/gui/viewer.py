"""The viewer: plays a clip with the doctor shader live on the GPU, with zoom and compare.

Engine   playbin3 whose video sink is GL: upload -> rotate -> tee -> [doctor shader -> appsink]
         and [-> appsink of the untouched picture, copied out only while comparing]. Picture settings
         change the shader's uniforms; while paused the frame is decoded again so the change
         shows at once. Frames reach GTK as textures (gtk4paintablesink is not on this system).
Canvas   draws the frame(s): fit or zoomed, panned with the mouse. Compare modes: off,
         side by side (both panes share the zoom and position), split (drag the line).
         With a crop in the picture settings only the cropped part is drawn, as it is posted.
Timeline the clip, the playhead, the trimmed part and the cover; click or drag to seek.
Stage    canvas + toolbar + timeline + cover strip; it can pop out into its own window.

Keys (when the stage has focus or from the main window): Space play/pause, ←/→ one frame,
Shift+←/→ one second, I/O trim start/end, B compare, +/− zoom, 0 fit, 1 100 %.
The cover is chosen in the Upload tab (cover_window.py).
"""

import threading

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, GObject, Graphene, Gsk, Gtk    # noqa: E402

from .. import doctor, gpu               # noqa: E402
from ..gpu import Gst                    # noqa: E402
from .widgets import fmt_time            # noqa: E402

COMPARE = ["Compare: off", "Side by side", "Split"]


class Engine:
    """playbin3 with the GL doctor sink. on_frame(kind, w, h, data) runs on the GTK thread."""

    def __init__(self, on_frame):
        self.on_frame = on_frame
        self.play = None
        self.settings = doctor.neutral()
        self.long_side = 1920
        self.compare = False
        self.fps = 29.97
        self.refresh_id = None
        self.running = False        # PLAYING was asked for (read by the streaming thread)
        self.pending = {}
        self.lock = threading.Lock()

    def load(self, path, rotation=0, long_side=1280):
        self.stop()
        self.long_side = long_side
        sink = Gst.parse_bin_from_description(
            f"{gpu.gl_chain(rotation, shader=False)} ! tee name=t "
            "t. ! queue max-size-buffers=2 ! glshader name=doctor ! gldownload ! video/x-raw,format=RGBA ! "
            "appsink name=adj max-buffers=1 drop=true emit-signals=true "
            "t. ! queue max-size-buffers=2 ! gldownload ! "
            "video/x-raw,format=RGBA ! appsink name=orig max-buffers=1 drop=true emit-signals=true async=false", True)
        gpu.set_shader(sink.get_by_name("doctor"), self.settings, long_side)
        self.shader = sink.get_by_name("doctor")
        # both branches always get every frame: dropping in one (valve, probe) stalls the
        # preroll after a pause; the untouched frames are just not copied unless comparing
        sink.get_by_name("adj").connect("new-sample", self.sample, "adj")
        sink.get_by_name("orig").connect("new-sample", self.sample, "orig")
        sink.get_by_name("adj").connect("new-preroll", self.sample, "adj", True)
        sink.get_by_name("orig").connect("new-preroll", self.sample, "orig", True)
        self.play = Gst.ElementFactory.make("playbin3")
        self.play.set_property("uri", Gst.filename_to_uri(str(path)))
        self.play.set_property("video-sink", sink)
        self.play.set_state(Gst.State.PAUSED)

    def sample(self, sink, kind, preroll=False):
        s = sink.emit("pull-preroll" if preroll else "pull-sample")
        if s is None or (kind == "orig" and not self.compare):
            return Gst.FlowReturn.OK
        st = s.get_caps().get_structure(0)
        ok, num, den = st.get_fraction("framerate")
        if ok and num:
            self.fps = num / den
        buf = s.get_buffer()
        frame = (st.get_value("width"), st.get_value("height"), buf.extract_dup(0, buf.get_size()))
        with self.lock:              # only the newest frame of each kind waits for GTK
            first = not self.pending
            self.pending[kind] = frame
        if first:
            GLib.idle_add(self.deliver)
        return Gst.FlowReturn.OK

    def deliver(self):
        with self.lock:
            frames, self.pending = self.pending, {}
        for kind, (w, h, data) in frames.items():
            self.on_frame(kind, w, h, data)
        return False

    def stop(self):
        self.running = False
        if self.play:
            self.play.set_state(Gst.State.NULL)
            self.play = None

    # -- control --
    def playing(self):
        return bool(self.play) and self.play.get_state(0)[1] == Gst.State.PLAYING

    def toggle(self):
        if self.play:
            self.running = not self.playing()
            self.play.set_state(Gst.State.PLAYING if self.running else Gst.State.PAUSED)

    def pause(self):
        if self.play:
            self.running = False
            self.play.set_state(Gst.State.PAUSED)

    def position(self):
        if not self.play:
            return 0.0
        ok, pos = self.play.query_position(Gst.Format.TIME)
        return pos / Gst.SECOND if ok and pos >= 0 else 0.0

    def duration(self):
        if not self.play:
            return 0.0
        ok, d = self.play.query_duration(Gst.Format.TIME)
        return d / Gst.SECOND if ok and d > 0 else 0.0

    def seek(self, t, accurate=True):
        if self.play:
            flags = Gst.SeekFlags.FLUSH | (Gst.SeekFlags.ACCURATE if accurate else Gst.SeekFlags.KEY_UNIT)
            self.play.seek_simple(Gst.Format.TIME, flags, int(max(0.0, t) * Gst.SECOND))

    def step(self, frames):
        self.pause()
        self.seek(self.position() + frames / (self.fps or 29.97))

    def set_muted(self, muted):
        if self.play:
            self.play.set_property("mute", muted)

    def set_settings(self, settings):
        self.settings = doctor.clean(settings)
        if self.play:
            self.shader.set_property("uniforms",
                                     Gst.Structure.new_from_string(doctor.uniforms(self.settings, self.long_side)))
            self.refresh()

    def set_compare(self, on):
        self.compare = on
        if self.play:
            self.refresh()

    def refresh(self):
        """While paused, decode the frame again so a change shows (at most ~30 times a second)."""
        if self.refresh_id or not self.play or self.playing():
            return
        def go():
            self.refresh_id = None
            if self.play and not self.playing():
                self.seek(self.position())
            return False
        self.refresh_id = GLib.timeout_add(33, go)


class Canvas(Gtk.Widget):
    """Draws the adjusted frame (and the original when comparing) with zoom and pan."""

    __gsignals__ = {"zoom-changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.adj = self.orig = None
        self.size = (0, 0)
        self.mode = 0             # COMPARE index
        self.zoom = 1.0           # relative to fit
        self.cx = self.cy = 0.5   # picture point in the middle of the pane (0..1)
        self.split = 0.5
        self.crop = None          # (left, right, top, bottom) on the frame
        self.set_overflow(Gtk.Overflow.HIDDEN)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self.on_scroll)
        self.add_controller(scroll)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: setattr(self, "pointer", (x, y)))
        self.add_controller(motion)
        self.pointer = (0, 0)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.drag_begin)
        drag.connect("drag-update", self.drag_update)
        self.add_controller(drag)
        click = Gtk.GestureClick()
        click.connect("pressed", lambda g, n, x, y: n == 2 and self.toggle_fit())
        self.add_controller(click)

    # -- frames --
    def set_frame(self, kind, w, h, data):
        tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
        if kind == "adj":
            self.adj = tex
            self.size = (w, h)
        else:
            self.orig = tex
        self.queue_draw()

    def clear(self):
        self.adj = self.orig = None
        self.queue_draw()

    # -- geometry: everything works on the visible part, the crop when there is one --
    def view(self):
        """(x, y, w, h) of the frame part that is shown: the crop, or the whole frame."""
        fw, fh = self.size
        if self.crop and fw:
            l, r, t, b = self.crop
            return l, t, fw - l - r, fh - t - b
        return 0, 0, fw, fh

    def vsize(self):
        return self.view()[2:]

    def panes(self):
        w, h = self.get_width(), self.get_height()
        if self.mode == 1:
            half = w / 2
            return [(0, 0, half - 2, h), (half + 2, 0, half - 2, h)]
        return [(0, 0, w, h)]

    def scale_for(self, pw, ph):
        fw, fh = self.vsize()
        if not fw:
            return 1.0
        return min(pw / fw, ph / fh) * self.zoom

    def actual_zoom(self):
        x, y, pw, ph = self.panes()[0]
        return self.scale_for(pw, ph)

    def origin(self, pane):
        x, y, pw, ph = pane
        s = self.scale_for(pw, ph)
        fw, fh = self.vsize()
        return x + pw / 2 - self.cx * fw * s, y + ph / 2 - self.cy * fh * s, s

    def clamp(self):
        fw, fh = self.vsize()
        x, y, pw, ph = self.panes()[0]
        s = self.scale_for(pw, ph)
        if not fw:
            return
        for attr, full, view in (("cx", fw * s, pw), ("cy", fh * s, ph)):
            if full <= view:
                setattr(self, attr, 0.5)
            else:
                m = view / 2 / full
                setattr(self, attr, min(1 - m, max(m, getattr(self, attr))))

    def zoom_to(self, z, at=None):
        z = max(1.0, min(32.0, z))
        if at and self.size[0]:
            pane = next((p for p in self.panes() if p[0] <= at[0] <= p[0] + p[2]), self.panes()[0])
            x, y, pw, ph = pane
            fw, fh = self.vsize()
            ox, oy, s = self.origin(pane)
            px, py = (at[0] - ox) / (s * fw), (at[1] - oy) / (s * fh)     # picture point under the pointer
            self.zoom = z
            s2 = self.scale_for(pw, ph)
            # keep that point under the pointer
            self.cx = px + (x + pw / 2 - at[0]) / (s2 * fw)
            self.cy = py + (y + ph / 2 - at[1]) / (s2 * fh)
        else:
            self.zoom = z
        self.clamp()
        self.queue_draw()
        self.emit("zoom-changed")

    def set_actual(self, pct):
        """Zoom so one frame pixel is pct/100 screen pixels."""
        x, y, pw, ph = self.panes()[0]
        fit = self.scale_for(pw, ph) / self.zoom
        self.zoom_to(pct / 100 / fit if fit else 1.0)

    def toggle_fit(self):
        if self.zoom > 1.01:
            self.zoom_to(1.0)
        else:
            self.set_actual(100)

    def on_scroll(self, ctl, _dx, dy):
        self.zoom_to(self.zoom * (0.85 if dy > 0 else 1 / 0.85), self.pointer)
        return True

    def drag_begin(self, g, x, y):
        self.drag_start = (x, y, self.cx, self.cy, self.split)
        w = self.get_width()
        self.dragging_split = self.mode == 2 and abs(x - self.split * w) < 12

    def drag_update(self, g, dx, dy):
        x0, y0, cx, cy, split = self.drag_start
        if self.dragging_split:
            self.split = min(1.0, max(0.0, split + dx / max(1, self.get_width())))
        else:
            x, y, pw, ph = self.panes()[0]
            s = self.scale_for(pw, ph)
            vw, vh = self.vsize()
            if vw:
                self.cx = cx - dx / (s * vw)
                self.cy = cy - dy / (s * vh)
            self.clamp()
        self.queue_draw()

    # -- drawing --
    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        snap.append_color(Gdk.RGBA(red=0.06, green=0.06, blue=0.07, alpha=1),
                          Graphene.Rect().init(0, 0, w, h))
        if not self.adj:
            return
        self.clamp()
        if self.mode == 1:
            left, right = self.panes()
            self.draw(snap, left, self.orig or self.adj)
            self.draw(snap, right, self.adj)
            self.label(snap, left, "Original")
            self.label(snap, right, "Adjusted")
        elif self.mode == 2:
            pane = self.panes()[0]
            self.draw(snap, pane, self.adj)
            if self.orig:
                cut = self.split * w
                snap.push_clip(Graphene.Rect().init(0, 0, cut, h))
                self.draw(snap, pane, self.orig)
                snap.pop()
                snap.append_color(Gdk.RGBA(red=1, green=1, blue=1, alpha=0.85),
                                  Graphene.Rect().init(cut - 1, 0, 2, h))
                self.label(snap, (0, 0, cut, h), "Original")
        else:
            self.draw(snap, self.panes()[0], self.adj)

    def draw(self, snap, pane, tex):
        """The frame in the pane; with a crop only the cropped part is drawn, as it is posted."""
        x, y, pw, ph = pane
        ox, oy, s = self.origin(pane)
        vx, vy, vw, vh = self.view()
        fw, fh = self.size
        left, top = max(x, ox), max(y, oy)
        right, bottom = min(x + pw, ox + vw * s), min(y + ph, oy + vh * s)
        if right <= left or bottom <= top:
            return
        snap.push_clip(Graphene.Rect().init(left, top, right - left, bottom - top))
        rect = Graphene.Rect().init(ox - vx * s, oy - vy * s, fw * s, fh * s)
        filt = Gsk.ScalingFilter.NEAREST if s >= 2 else Gsk.ScalingFilter.TRILINEAR
        snap.append_scaled_texture(tex, filt, rect)
        snap.pop()

    def label(self, snap, pane, text):
        layout = self.create_pango_layout(text)
        snap.save()
        snap.translate(Graphene.Point().init(pane[0] + 10, pane[1] + 8))
        snap.append_layout(layout, Gdk.RGBA(red=1, green=1, blue=1, alpha=0.8))
        snap.restore()


class Timeline(Gtk.DrawingArea):
    """The clip as a bar: playhead, trimmed part, cover marker. Click or drag to seek."""

    def __init__(self, on_seek):
        super().__init__(content_height=30, hexpand=True, width_request=120)
        self.on_seek = on_seek
        self.dur = 0.0
        self.pos = 0.0
        self.trim = None
        self.cover = None
        self.set_draw_func(self.paint)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda g, x, y: self.seek_x(x))
        drag.connect("drag-update", lambda g, dx, dy: self.seek_x(g.get_start_point()[1] + dx))
        self.add_controller(drag)

    def seek_x(self, x):
        if self.dur:
            self.on_seek(max(0.0, min(self.dur, x / max(1, self.get_width()) * self.dur)))

    def paint(self, _a, cr, w, h):
        cr.set_source_rgba(1, 1, 1, 0.08)
        cr.rectangle(0, 8, w, h - 16)
        cr.fill()
        if not self.dur:
            return
        X = lambda t: t / self.dur * w          # noqa: E731
        if self.trim:
            cr.set_source_rgba(0.21, 0.52, 0.89, 0.45)
            cr.rectangle(X(self.trim[0]), 8, X(self.trim[1]) - X(self.trim[0]), h - 16)
            cr.fill()
        else:
            cr.set_source_rgba(0.21, 0.52, 0.89, 0.25)
            cr.rectangle(0, 8, w, h - 16)
            cr.fill()
        if self.cover is not None:
            cr.set_source_rgb(0.95, 0.65, 0.15)
            x = X(self.cover)
            cr.move_to(x - 6, 0)
            cr.line_to(x + 6, 0)
            cr.line_to(x, 9)
            cr.fill()
            cr.rectangle(x - 1, 8, 2, h - 16)
            cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(X(self.pos) - 1, 2, 2, h - 4)
        cr.fill()


class Stage(Gtk.Box):
    """Canvas, its toolbar, the timeline and the cover strip; App owns the clip logic."""

    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.app = app
        self.engine = Engine(self.on_frame)
        self.canvas = Canvas()
        self.canvas.connect("zoom-changed", lambda *_: self.update_zoom())
        self.overlay = Gtk.Overlay(child=self.canvas, vexpand=True)
        self.message = Gtk.Label(css_classes=["title-3", "dim-label"], wrap=True)
        self.message.set_halign(Gtk.Align.CENTER)
        self.message.set_valign(Gtk.Align.CENTER)
        self.overlay.add_overlay(self.message)
        self.append(self.overlay)

        def ib(box, icon, tip, cb, toggle=False):
            b = (Gtk.ToggleButton if toggle else Gtk.Button)(icon_name=icon, tooltip_text=tip)
            b.add_css_class("flat")
            b.connect("toggled" if toggle else "clicked", lambda *_: cb())
            box.append(b)
            return b

        # view controls float over the picture (top right), so the stage stays narrow
        view = Gtk.Box(spacing=2, css_classes=["osd", "toolbar", "view-osd"], halign=Gtk.Align.END,
                       valign=Gtk.Align.START, margin_top=8, margin_end=8)
        self.compare = Gtk.DropDown.new_from_strings(COMPARE)
        self.compare.set_tooltip_text("Compare with the original (B); zoom and position are shared")
        self.compare.connect("notify::selected", lambda *_: self.on_compare())
        view.append(self.compare)
        ib(view, "zoom-out-symbolic", "Zoom out (−)", lambda: self.canvas.zoom_to(self.canvas.zoom / 1.25))
        self.zoom_btn = Gtk.Button(label="Fit", tooltip_text="Fit (0) / 100 % (1); double-click the picture too",
                                   css_classes=["flat", "numeric"])
        self.zoom_btn.connect("clicked", lambda *_: self.canvas.toggle_fit())
        view.append(self.zoom_btn)
        ib(view, "zoom-in-symbolic", "Zoom in (+); scrolling on the picture zooms there",
           lambda: self.canvas.zoom_to(self.canvas.zoom * 1.25))
        self.fullres = ib(view, "image-x-generic-symbolic",
                          "Full resolution: play the 4K original instead of the preview proxy (slower seeking)",
                          lambda: self.app.reload_viewer(keep=True), toggle=True)
        self.pop_btn = ib(view, "window-new-symbolic", "Open the preview in its own window",
                          lambda: self.app.toggle_popout())
        self.overlay.add_overlay(view)

        bar = Gtk.Box(spacing=4, css_classes=["toolbar"])
        ib(bar, "media-skip-backward-symbolic", "One frame back (←; Shift: one second)", lambda: self.engine.step(-1))
        self.play_btn = ib(bar, "media-playback-start-symbolic", "Play / pause (Space)", self.toggle)
        ib(bar, "media-skip-forward-symbolic", "One frame forward (→; Shift: one second)", lambda: self.engine.step(1))
        self.mute = ib(bar, "audio-volume-high-symbolic", "Mute", self.on_mute, toggle=True)
        self.time = Gtk.Label(css_classes=["numeric", "monospace", "dim-label"])
        bar.append(self.time)
        self.timeline = Timeline(lambda t: self.engine.seek(t))
        self.timeline.set_valign(Gtk.Align.CENTER)
        bar.append(self.timeline)
        self.append(bar)

        marks = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                            max_children_per_line=6, homogeneous=False)
        for text, tip, cb in (("Start here", "The upload starts here (I)", lambda: self.app.set_trim(0)),
                              ("End here", "The upload ends here (O)", lambda: self.app.set_trim(1)),
                              ("Full clip", "No trim", lambda: self.app.clear_trim()),
                              ):
            b = Gtk.Button(label=text, tooltip_text=tip, css_classes=["pill", "small"])
            b.connect("clicked", lambda *_, cb=cb: cb())
            marks.append(b)
        self.append(marks)
        self.marks_info = Gtk.Label(css_classes=["caption", "dim-label"], xalign=0, ellipsize=3)
        self.append(self.marks_info)
        self.strip = Gtk.Box(spacing=4)
        self.append(Gtk.ScrolledWindow(child=self.strip, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                       min_content_height=110, tooltip_text="Click a frame to go there"))
        GLib.timeout_add(50, self.tick)

    # -- frames and state --
    def on_frame(self, kind, w, h, data):
        self.canvas.set_frame(kind, w, h, data)
        if kind == "adj":
            self.app.frame_shown(w, h, data)

    def show_message(self, text):
        self.message.set_text(text or "")
        self.message.set_visible(bool(text))

    def toggle(self):
        self.engine.toggle()

    def on_mute(self):
        self.engine.set_muted(self.mute.get_active())
        self.mute.set_icon_name("audio-volume-muted-symbolic" if self.mute.get_active() else "audio-volume-high-symbolic")

    def on_compare(self):
        self.canvas.mode = self.compare.get_selected()
        self.engine.set_compare(self.canvas.mode != 0)
        self.canvas.queue_draw()

    def update_zoom(self):
        z = self.canvas.zoom
        self.zoom_btn.set_label("Fit" if z <= 1.001 else f"{self.canvas.actual_zoom() * 100:.0f} %")

    def tick(self):
        e = self.engine
        if e.play:
            pos, dur = e.position(), e.duration()
            self.timeline.pos, self.timeline.dur = pos, dur
            self.timeline.queue_draw()
            self.time.set_text(f"{fmt_time(pos)} / {fmt_time(dur)}")
            self.play_btn.set_icon_name("media-playback-pause-symbolic" if e.playing() else "media-playback-start-symbolic")
        return True

    def set_strip(self, frames, times):
        child = self.strip.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.strip.remove(child)
            child = nxt
        for (w, h, data), t in zip(frames, times):
            tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
            b = Gtk.Button(child=Gtk.Picture(paintable=tex, can_shrink=False), tooltip_text=fmt_time(t),
                           css_classes=["flat", "frame-pick"])
            b.connect("clicked", lambda _b, t=t: (self.engine.pause(), self.engine.seek(t)))
            self.strip.append(b)

    def key(self, keyval, state):
        """Shortcuts; True when handled."""
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        k = Gdk.keyval_name(keyval)
        e, c = self.engine, self.canvas
        actions = {
            "space": self.toggle,
            "Left": lambda: e.seek(e.position() - 1) if shift else e.step(-1),
            "Right": lambda: e.seek(e.position() + 1) if shift else e.step(1),
            "i": lambda: self.app.set_trim(0), "o": lambda: self.app.set_trim(1),
            "b": lambda: self.compare.set_selected((self.compare.get_selected() + 1) % len(COMPARE)),
            "plus": lambda: c.zoom_to(c.zoom * 1.25), "equal": lambda: c.zoom_to(c.zoom * 1.25),
            "KP_Add": lambda: c.zoom_to(c.zoom * 1.25),
            "minus": lambda: c.zoom_to(c.zoom / 1.25), "KP_Subtract": lambda: c.zoom_to(c.zoom / 1.25),
            "0": lambda: c.zoom_to(1.0), "1": lambda: c.set_actual(100),
        }
        if k in actions:
            actions[k]()
            return True
        return False


class MiniPlayer(Gtk.Box):
    """The post as it will look: picture settings and crop applied, playing the trimmed part in
    a loop from the cover frame. Used by the Upload page."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.engine = Engine(lambda kind, w, h, d: kind == "adj" and self.canvas.set_frame(kind, w, h, d))
        self.canvas = Canvas()
        self.canvas.set_size_request(-1, 360)
        self.append(self.canvas)
        bar = Gtk.Box(spacing=4)
        self.play_btn = Gtk.Button(icon_name="media-playback-start-symbolic", css_classes=["flat"],
                                   tooltip_text="Play / pause")
        self.play_btn.connect("clicked", lambda *_: self.engine.toggle())
        bar.append(self.play_btn)
        self.mute = Gtk.ToggleButton(icon_name="audio-volume-high-symbolic", css_classes=["flat"], tooltip_text="Mute")
        self.mute.connect("toggled", lambda b: self.engine.set_muted(b.get_active()))
        bar.append(self.mute)
        self.timeline = Timeline(lambda t: self.engine.seek(t))
        self.timeline.set_valign(Gtk.Align.CENTER)
        bar.append(self.timeline)
        self.append(bar)
        self.trim = None
        GLib.timeout_add(50, self.tick)

    def load(self, path, settings, trim, cover, duration):
        self.canvas.clear()
        self.engine.settings = doctor.clean(settings)
        self.engine.load(path, 0, 1280)
        self.trim = trim or (0.0, duration)
        self.timeline.trim, self.timeline.cover = trim, cover
        self.settings = settings
        start = cover if cover is not None else self.trim[0]
        GLib.timeout_add(150, lambda: (self.engine.seek(start), False)[1])

    def stop(self):
        self.engine.stop()

    def tick(self):
        e = self.engine
        if e.play:
            pos, dur = e.position(), e.duration()
            if self.trim and e.playing() and pos > self.trim[1]:
                e.seek(self.trim[0])
            if self.canvas.size[0] and getattr(self, "settings", None) is not None:
                self.canvas.crop = doctor.crop_box(self.settings, *self.canvas.size)
            self.timeline.pos, self.timeline.dur = pos, dur
            self.timeline.queue_draw()
            self.play_btn.set_icon_name("media-playback-pause-symbolic" if e.playing() else "media-playback-start-symbolic")
        return True
