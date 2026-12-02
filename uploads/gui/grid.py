"""Thumbnail tiles shared by the Clips, Edit (filmstrip) and Upload pages.

ClipStore   a Gio.ListStore of ClipItem with a stem -> position map; refresh(stem) redraws one
            tile (when its thumbnail is ready or its state changed)
tile_factory(...)
            a list item factory: the thumbnail (raw middle frame or the post frame), a check mark
            or a status badge, the title and a second line. Thumbnails come from app.thumbs and
            are loaded once into textures.
"""

from gi.repository import Gdk, Gio, GObject, Gtk, Pango


class ClipItem(GObject.Object):
    def __init__(self, clip):
        super().__init__()
        self.clip = clip


class ClipStore:
    def __init__(self):
        self.store = Gio.ListStore(item_type=ClipItem)
        self.pos = {}
        self.tiles = {}             # stem -> tile widgets bound to it now (filled by tile_factory)

    def set(self, clips):
        self.store.splice(0, self.store.get_n_items(), [ClipItem(c) for c in clips])
        self.pos = {c.stem: i for i, c in enumerate(clips)}

    def refresh(self, stem):
        """Redraw the tile(s) of one clip now. (items_changed with the same item does not make
        GTK bind the tile again, so a click showed nothing until the tile was scrolled away.)"""
        for box in list(self.tiles.get(stem, ())):
            box.fill(box.clip)

    def refresh_all(self):
        for boxes in list(self.tiles.values()):
            for box in list(boxes):
                box.fill(box.clip)

    def clip_at(self, i):
        item = self.store.get_item(i)
        return item.clip if item else None


class Textures:
    """Thumbnail files as textures, loaded once."""

    def __init__(self):
        self.cache = {}

    def get(self, path):
        if path is None:
            return None
        key = str(path)
        if key not in self.cache:
            try:
                self.cache[key] = Gdk.Texture.new_from_filename(key)
            except Exception:
                return None
        return self.cache[key]


def tile_factory(app, kind="raw", width=150, height=266, badge=None, subtitle=None, on_click=None, check=None,
                 store=None):
    """kind: "raw" or "post" thumbnails. badge(clip) -> short text over the top-right corner;
    subtitle(clip) -> second line; check(clip) -> True/False draws a check mark (picked);
    on_click(clip, gesture, n_press) for clicks on the tile."""
    f = Gtk.SignalListItemFactory()

    def setup(_f, li):
        # posts show their whole frame (a 4:5 or 1:1 crop must look like one); raw frames fill the tile
        fit = Gtk.ContentFit.CONTAIN if kind == "post" else Gtk.ContentFit.COVER
        pic = Gtk.Picture(content_fit=fit, width_request=width, height_request=height,
                          can_shrink=True, css_classes=["thumb"])
        ov = Gtk.Overlay(child=pic)
        mark = Gtk.Image(icon_name="object-select-symbolic", css_classes=["pick-mark"],
                         halign=Gtk.Align.START, valign=Gtk.Align.START, margin_start=6, margin_top=6)
        ov.add_overlay(mark)
        tag = Gtk.Label(css_classes=["thumb-badge"], halign=Gtk.Align.END, valign=Gtk.Align.START,
                        margin_end=6, margin_top=6)
        ov.add_overlay(tag)
        title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True,
                          css_classes=["caption-heading"])
        sub = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True,
                        css_classes=["caption", "dim-label"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, width_request=width, css_classes=["tile"])
        box.append(ov)
        box.append(title)
        box.append(sub)
        box.parts = (pic, mark, tag, title, sub)
        box.clip = None
        box.fill = lambda clip: fill(box, clip)
        if on_click:
            g = Gtk.GestureClick(button=0)
            g.connect("pressed", lambda gst, n, x, y: box.clip and on_click(box.clip, gst, n))
            box.add_controller(g)
        li.set_child(box)

    def bind(_f, li):
        box = li.get_child()
        clip = li.get_item().clip
        box.clip = clip
        if store is not None:
            store.tiles.setdefault(clip.stem, set()).add(box)
        fill(box, clip)

    def unbind(_f, li):
        box = li.get_child()
        if store is not None and box.clip is not None:
            store.tiles.get(box.clip.stem, set()).discard(box)

    def fill(box, clip):
        pic, mark, tag, title, sub = box.parts
        path = app.thumbs.get(clip, kind)
        if path is None and kind == "post":
            path = app.thumbs.get(clip, "raw")          # the plain frame until the post frame is ready
        pic.set_paintable(app.textures.get(path))
        picked = check(clip) if check else None
        mark.set_visible(bool(picked))
        b = badge(clip) if badge else ""
        tag.set_text(b or "")
        tag.set_visible(bool(b))
        title.set_text(" & ".join(clip.people) or clip.stem)
        sub.set_text(subtitle(clip) if subtitle else (clip.section or ""))
        box.set_tooltip_text(f"{clip.title()}\n{clip.stem} · {clip.duration:.0f} s")
        if picked is not None:
            (box.add_css_class if picked else box.remove_css_class)("picked")

    f.connect("setup", setup)
    f.connect("bind", bind)
    f.connect("unbind", unbind)
    return f
