"""Small shared widgets, the style sheet and the background-job helpers."""

import threading

from gi.repository import Gdk, GLib, Gtk

CSS = b"""
.frame-pick { padding: 2px; border-radius: 6px; }
.frame-pick:hover { background: alpha(@accent_color, 0.35); }
.toolbar { padding: 2px 4px; }
.view-osd { border-radius: 10px; padding: 3px; }
.small { padding: 2px 12px; min-height: 26px; }
.clip-grid, .filmstrip { background: transparent; }
.clip-grid > child, .filmstrip > row { padding: 6px; border-radius: 12px; }
.tile { padding: 4px; border-radius: 10px; }
.tile .thumb { border-radius: 8px; background: alpha(white, 0.04); }
.tile { transition: background 120ms, box-shadow 120ms; }
.tile:hover { background: alpha(white, 0.07); }
.tile:active { background: alpha(@accent_bg_color, 0.45); }
.tile.picked { background: alpha(@accent_bg_color, 0.30); box-shadow: inset 0 0 0 3px @accent_bg_color; }
.tile.picked .thumb { opacity: 1; }
.clip-grid .tile:not(.picked) .thumb { opacity: 0.55; }
.pick-mark { background: @accent_bg_color; color: white; border-radius: 99px; padding: 6px; -gtk-icon-size: 20px; box-shadow: 0 1px 4px alpha(black, 0.6); }
.thumb-badge { background: alpha(black, 0.65); color: white; border-radius: 99px; padding: 1px 8px; font-size: 11px; font-weight: bold; }
"""


def install_css():
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def button(text, cb=None, tip=None, css=()):
    b = Gtk.Button(label=text)
    if tip:
        b.set_tooltip_text(tip)
    for c in css:
        b.add_css_class(c)
    if cb:
        b.connect("clicked", lambda *_: cb())
    return b


def label(text="", css=(), **kw):
    kw.setdefault("xalign", 0)
    lb = Gtk.Label(label=text, **kw)
    for c in css:
        lb.add_css_class(c)
    return lb


def margins(w, n=6, sides=("top", "bottom", "start", "end")):
    for s in sides:
        getattr(w, f"set_margin_{s}")(n)
    return w


def vbox(spacing=6, *children):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for c in children:
        b.append(c)
    return b


def hbox(spacing=6, *children):
    b = Gtk.Box(spacing=spacing)
    for c in children:
        b.append(c)
    return b


def texture(png):
    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(png)) if png else None


def fmt_time(s):
    s = max(0.0, s or 0.0)
    return f"{int(s // 60)}:{s % 60:05.2f}"


def background(fn, done=None, failed=None):
    """Run fn() in a thread; done(result) or failed(exception) run on the GTK main loop."""
    def work():
        try:
            r = fn()
        except Exception as e:          # shown to the user, never lost
            err = e
            if failed:
                GLib.idle_add(lambda: (failed(err), False)[1])
            return
        if done:
            GLib.idle_add(lambda: (done(r), False)[1])
    threading.Thread(target=work, daemon=True).start()


class Latest:
    """Runs one job at a time in a thread. While one runs, only the newest request waits; older
    ones are dropped (slider drags make many requests, only the last frame matters)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.busy = False
        self.waiting = None

    def submit(self, fn, done, failed=None):
        with self.lock:
            if self.busy:
                self.waiting = (fn, done, failed)
                return
            self.busy = True
        self._start(fn, done, failed)

    def _start(self, fn, done, failed):
        def work():
            try:
                r, err = fn(), None
            except Exception as e:
                r, err = None, e
            with self.lock:
                nxt, self.waiting = self.waiting, None
            if nxt is None:                    # only the newest result is shown
                if err is None:
                    GLib.idle_add(lambda: (done(r), False)[1])
                elif failed:
                    GLib.idle_add(lambda: (failed(err), False)[1])
                with self.lock:
                    self.busy = False
                    nxt, self.waiting = self.waiting, None
                    if nxt is not None:
                        self.busy = True
            if nxt is not None:
                self._start(*nxt)
        threading.Thread(target=work, daemon=True).start()
