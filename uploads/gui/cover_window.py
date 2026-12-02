"""Cover window: choose the frame a post shows as its cover. Opened from the Upload tab.

The controls are on top; below, the picture exactly as posted (picture settings and crop, on the
GPU), in the post's shape. Only the trimmed part can be chosen.

    Let Instagram pick the cover   the tick: Instagram chooses; the frame picker rests
    strip                          16 frames across the trimmed part; click one to go there
    slider, ◀ ▶ (←/→)              the exact frame; Shift+←/→ one second
    zoom (scroll, drag, slider)    cut the cover out of the frame, keeping the post's shape; what
                                   the picture shows is the cover. Zoomed in, the cover is sent as
                                   an image made from the full-size frame (covers.py)
    Use this frame (Enter)         this frame (and zoom) becomes the cover and the tick goes off

The tick is an upload option ("auto_cover"), so it is copied and pasted with the others.
"""

from gi.repository import Adw, Gdk, GLib, Gtk

from .. import covers, doctor, ff
from .viewer import Canvas, Engine
from .widgets import background, fmt_time

FRAME = 1 / 29.97
MAX_ZOOM = 4.0


class CoverCanvas(Canvas):
    """The canvas in the post's shape: its zoom and pan are the cover's part (cut, not dimmed)."""

    def zoom_to(self, z, at=None):
        super().zoom_to(min(MAX_ZOOM, z), at)

    def toggle_fit(self):
        self.zoom_to(1.0)

    def part(self):
        """[x, y, size] of the post frame that is shown, or None for the whole frame."""
        if self.zoom < 1.01:
            return None
        self.clamp()
        size = 1 / self.zoom
        return [round(min(1 - size, max(0.0, self.cx - size / 2)), 4),
                round(min(1 - size, max(0.0, self.cy - size / 2)), 4), round(size, 4)]

    def set_part(self, crop):
        if crop:
            size = crop[2]
            self.zoom, self.cx, self.cy = 1 / size, crop[0] + size / 2, crop[1] + size / 2
        else:
            self.zoom, self.cx, self.cy = 1.0, 0.5, 0.5
        self.queue_draw()
        self.emit("zoom-changed")


class CoverWindow(Adw.Window):
    def __init__(self, app, clip, on_done):
        super().__init__(title=f"Cover · {clip.title()}", default_width=760, default_height=1000,
                         transient_for=app.win, modal=False)
        self.app, self.clip, self.on_done = app, clip, on_done
        p = app.project
        self.settings = p.picture(clip)[0]
        self.lo, self.hi = app.trim(clip)
        self.quiet = False
        self.seek_id = None

        self.canvas = CoverCanvas()
        self.engine = Engine(lambda kind, w, h, d: kind == "adj" and self.on_frame(w, h, d))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=12, margin_end=12,
                      margin_bottom=12, margin_top=6)
        self.auto = Adw.SwitchRow(title="Let Instagram pick the cover",
                                  subtitle="Off: the frame (and zoom) chosen here is the cover")
        self.auto.set_active(p.upload(clip)["auto_cover"])
        self.auto.connect("notify::active", lambda *_: self.on_auto())
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        lb.append(self.auto)
        box.append(lb)

        self.pick = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        self.strip = Gtk.Box(spacing=4)
        self.pick.append(Gtk.ScrolledWindow(child=self.strip, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                            min_content_height=110))
        row = Gtk.Box(spacing=6)
        back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="One frame back (←)", css_classes=["flat"])
        back.connect("clicked", lambda *_: self.step(-FRAME))
        row.append(back)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, self.lo, max(self.lo + 0.1, self.hi - 0.05), 0.01)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.scale.connect("value-changed", lambda *_: self.quiet or self.schedule_seek())
        row.append(self.scale)
        fwd = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="One frame forward (→)", css_classes=["flat"])
        fwd.connect("clicked", lambda *_: self.step(FRAME))
        row.append(fwd)
        self.time = Gtk.Label(css_classes=["numeric", "monospace", "dim-label"])
        row.append(self.time)
        self.pick.append(row)

        zrow = Gtk.Box(spacing=6)
        zrow.append(Gtk.Label(label="Zoom", css_classes=["dim-label"], tooltip_text="Scroll on the picture to zoom, drag it to move"))
        self.zoom = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1.0, MAX_ZOOM, 0.01)
        self.zoom.set_hexpand(True)
        self.zoom.set_draw_value(False)
        self.zoom.connect("value-changed", lambda *_: self.quiet or self.canvas.zoom_to(self.zoom.get_value()))
        zrow.append(self.zoom)
        self.zoom_label = Gtk.Label(css_classes=["numeric", "monospace", "dim-label"], width_chars=5)
        zrow.append(self.zoom_label)
        whole = Gtk.Button(label="Whole frame", css_classes=["flat"], tooltip_text="No zoom (double-click the picture)")
        whole.connect("clicked", lambda *_: self.canvas.zoom_to(1.0))
        zrow.append(whole)
        self.pick.append(zrow)
        self.canvas.connect("zoom-changed", lambda *_: self.on_zoom())

        btns = Gtk.Box(spacing=8)
        self.current = Gtk.Label(css_classes=["dim-label"], hexpand=True, xalign=0, wrap=True)
        btns.append(self.current)
        close = Gtk.Button(label="Close", css_classes=["pill"], valign=Gtk.Align.CENTER)
        close.connect("clicked", lambda *_: self.close())
        btns.append(close)
        self.use = Gtk.Button(label="Use this frame", css_classes=["pill", "suggested-action"], valign=Gtk.Align.CENTER)
        self.use.connect("clicked", lambda *_: self.use_frame())
        btns.append(self.use)
        self.pick.append(btns)

        self.frame = Gtk.AspectFrame(child=self.canvas, ratio=9 / 16, obey_child=False, vexpand=True)
        self.canvas.set_vexpand(True)
        self.pick.append(self.frame)
        box.append(self.pick)

        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.connect("close-request", lambda *_: (self.engine.stop(), False)[1])

        proxy = app.proxies.ready(clip)
        if not proxy:
            app.proxies.want(clip)
            self.current.set_text("Making the preview… try again in a few seconds")
        else:
            self.proxy = proxy
            self.engine.settings = self.settings
            self.engine.load(proxy, 0, ff.PROXY_SIDE)
            self.canvas.set_part(p.state(clip).get("cover_crop"))
            start = p.state(clip).get("cover")
            start = start if start is not None and self.lo <= start <= self.hi else (self.lo + self.hi) / 2
            self.quiet = True
            self.scale.set_value(start)
            self.quiet = False
            GLib.timeout_add(150, lambda: (self.engine.seek(start), False)[1])
            background(lambda: ff.strip(proxy, self.lo, self.hi, 16, height=96), self.set_strip,
                       lambda e: app.toast(f"Cover frames: {e}"))
        self.update()

    def on_frame(self, w, h, data):
        self.canvas.set_frame("adj", w, h, data)
        self.canvas.crop = doctor.crop_box(self.settings, w, h)
        vw, vh = self.canvas.vsize()
        if vh and abs(self.frame.get_ratio() - vw / vh) > 1e-3:
            self.frame.set_ratio(vw / vh)

    def on_zoom(self):
        z = self.canvas.zoom
        self.quiet = True
        self.zoom.set_value(z)
        self.quiet = False
        self.zoom_label.set_text(f"{z:.1f}×")
        self.update()

    def set_strip(self, r):
        frames, times = r
        for (w, h, data), t in zip(frames, times):
            tex = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
            b = Gtk.Button(child=Gtk.Picture(paintable=tex, can_shrink=False), tooltip_text=fmt_time(t),
                           css_classes=["flat", "frame-pick"])
            b.connect("clicked", lambda _b, t=t: self.scale.set_value(t))
            self.strip.append(b)

    def schedule_seek(self):
        self.time.set_text(fmt_time(self.scale.get_value()))
        if self.seek_id:
            return

        def go():
            self.seek_id = None
            self.engine.seek(self.scale.get_value())
            return False
        self.seek_id = GLib.timeout_add(40, go)

    def step(self, dt):
        self.scale.set_value(min(self.hi, max(self.lo, self.scale.get_value() + dt)))

    def on_auto(self):
        if self.quiet:
            return
        p = self.app.project
        up = dict(p.state(self.clip).get("upload", {}))
        val = self.auto.get_active()
        if p.data["upload"]["auto_cover"] == val:
            up.pop("auto_cover", None)
        else:
            up["auto_cover"] = val
        p.set_state(self.clip, upload=up or None)
        self.update()
        self.on_done(self.clip)

    def use_frame(self):
        t = round(self.scale.get_value(), 3)
        crop = self.canvas.part()
        self.app.project.set_cover(self.clip, t, crop)
        self.quiet = True
        self.auto.set_active(False)
        self.quiet = False
        self.update()
        self.on_done(self.clip)
        self.app.toast(f"Cover at {fmt_time(t)}" + (f", zoomed {1 / crop[2]:.1f}×" if crop else ""))

    def update(self):
        auto = self.auto.get_active()
        self.pick.set_sensitive(not auto)
        self.use.set_sensitive(not auto)
        self.pick.set_opacity(0.45 if auto else 1.0)
        p = self.app.project
        t, crop = p.cover_time(self.clip), p.cover_crop(self.clip)
        text = "Instagram picks the cover" if t is None else f"Cover: {fmt_time(t)}" + (f", zoomed {1 / crop[2]:.1f}×" if crop else "")
        if not auto and self.canvas.zoom >= 1.01 and not covers.place():
            text += "\nZoomed covers are sent as an image, which needs a public place (COVER_URL); until then the frame goes without the zoom"
        self.current.set_text(text)
        self.time.set_text(fmt_time(self.scale.get_value()))

    def on_key(self, _c, keyval, _code, state):
        k = Gdk.keyval_name(keyval)
        shift = state & Gdk.ModifierType.SHIFT_MASK
        if k in ("Left", "Right"):
            self.step((1 if k == "Right" else -1) * (1.0 if shift else FRAME))
            return True
        if k in ("Return", "KP_Enter") and not self.auto.get_active():
            self.use_frame()
            return True
        if k == "Escape":
            self.close()
            return True
        return False
