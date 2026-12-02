"""Scopes of the adjusted frame: histogram, waveform (luma), vectorscope.

They are computed from a grid of ~160 pixels across the frame shown in the viewer, at most
five times a second, so they follow the video while it plays.
"""

from gi.repository import GLib, Gtk

KINDS = ["Histogram", "Waveform", "Vectorscope"]
GRID = 160


class Scopes(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(content_height=150, hexpand=True)
        self.kind = 0
        self.latest = None
        self.busy = False
        self.data = None
        self.set_draw_func(self.paint)

    def update(self, w, h, rgba):
        self.latest = (w, h, rgba)
        if not self.busy:
            self.busy = True
            GLib.timeout_add(200, self.compute)

    def compute(self):
        self.busy = False
        if not self.latest:
            return False
        w, h, d = self.latest
        sx = max(1, w // GRID)
        sy = max(1, sx)
        hist = [[0] * 64 for _ in range(4)]
        wave = [[0] * 64 for _ in range(w // sx + 1)]
        vec = {}
        stride = w * 4
        for y in range(0, h, sy):
            row = d[y * stride:(y + 1) * stride]
            for col, (r, g, b) in enumerate(zip(row[0::4 * sx], row[1::4 * sx], row[2::4 * sx])):
                yl = (54 * r + 183 * g + 19 * b) >> 8
                hist[0][r >> 2] += 1
                hist[1][g >> 2] += 1
                hist[2][b >> 2] += 1
                hist[3][yl >> 2] += 1
                wave[col][yl >> 2] += 1
                u = (-29 * r - 99 * g + 128 * b) >> 8        # BT.709 Cb, Cr (−128…127)
                v = (128 * r - 116 * g - 12 * b) >> 8
                key = ((u + 128) >> 2, (v + 128) >> 2)
                vec[key] = vec.get(key, 0) + 1
        self.data = (hist, wave, vec)
        self.queue_draw()
        return False

    def paint(self, _a, cr, w, h):
        cr.set_source_rgb(0.09, 0.09, 0.1)
        cr.paint()
        if not self.data:
            return
        hist, wave, vec = self.data
        if self.kind == 0:
            top = max(max(c[1:-1] or [1]) for c in hist) or 1
            for ch, rgb in enumerate(((1, 0.3, 0.3), (0.3, 1, 0.3), (0.4, 0.5, 1), (0.9, 0.9, 0.9))):
                cr.set_source_rgba(*rgb, 0.35 if ch < 3 else 0.25)
                cr.move_to(0, h)
                for i, n in enumerate(hist[ch]):
                    cr.line_to(i / 63 * w, h - min(1.0, n / top) * (h - 4))
                cr.line_to(w, h)
                cr.close_path()
                cr.fill()
        elif self.kind == 1:
            cols = len(wave)
            top = max(max(c) for c in wave) or 1
            cw, ch = w / cols, h / 64
            for x, col in enumerate(wave):
                for lv, n in enumerate(col):
                    if n:
                        cr.set_source_rgba(0.4, 1, 0.5, min(1.0, 0.15 + n / top * 3))
                        cr.rectangle(x * cw, h - (lv + 1) * ch, cw + 0.5, ch + 0.5)
                        cr.fill()
            cr.set_source_rgba(1, 1, 1, 0.15)
            for f in (0.25, 0.5, 0.75):
                cr.rectangle(0, h * f, w, 1)
                cr.fill()
        else:
            side = min(w, h)
            ox, oy = (w - side) / 2, (h - side) / 2
            cr.set_source_rgba(1, 1, 1, 0.15)
            cr.arc(ox + side / 2, oy + side / 2, side / 2 - 1, 0, 6.2832)
            cr.stroke()
            # skin-tone line (about 123° in the Cb/Cr plane)
            cr.move_to(ox + side / 2, oy + side / 2)
            cr.line_to(ox + side / 2 - side * 0.27, oy + side / 2 - side * 0.42)
            cr.stroke()
            top = max(vec.values()) if vec else 1
            cell = side / 64
            for (u, v), n in vec.items():
                cr.set_source_rgba(0.5 + (v - 32) / 64, 0.8, 0.5 + (u - 32) / 64, min(1.0, 0.2 + n / top * 4))
                cr.rectangle(ox + u * cell, oy + side - (v + 1) * cell, cell, cell)
                cr.fill()
