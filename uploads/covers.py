"""Cover images: the chosen frame, zoomed in, uploaded as the reel's cover (cover_url).

A cover zoom (per clip "cover_crop" = [x, y, size], fractions of the post frame; the part keeps
the post's shape) is chosen in the cover window. When the post is sent, the frame is taken from
the original at full size with the picture settings and the crop (gpu.still, the same shader as
the upload copy), cut to that part and saved as a JPEG of the post's size (work/covers/).

Instagram only takes a cover image as a URL it fetches from a public server (no file upload):
the public place (public.py), set by COVER_SCP and COVER_URL in the secrets file. The JPEG gets
a random name, is there only while the post is created, and is deleted after it. Without these
two keys the post uses the frame without the zoom (thumb_offset).
"""

from pathlib import Path

from . import gpu, public
from .copies import LONG_SIDE
from .ff import FFMPEG, run

HERE = Path(__file__).resolve().parent.parent
COVERS = HERE / "work" / "covers"


def crop_rgba(w, h, data, crop):
    """(w, h, bytes) of the [x, y, size] part of an RGBA picture (the part keeps its shape)."""
    x, y, size = crop
    cw, ch = max(2, int(w * size)), max(2, int(h * size))
    left, top = min(w - cw, max(0, int(x * w))), min(h - ch, max(0, int(y * h)))
    mv = memoryview(data)
    rows = [mv[((top + r) * w + left) * 4:((top + r) * w + left + cw) * 4] for r in range(ch)]
    return cw, ch, b"".join(rows)


def make(src, stem, picture, t, crop, out=COVERS):
    """The cover JPEG for this frame and zoom; -> its path."""
    w, h, data = gpu.still(src, t, picture)
    if crop:
        w, h, data = crop_rgba(w, h, data, crop)
    k = LONG_SIDE / max(w, h)
    ow, oh = int(w * k) // 2 * 2, int(h * k) // 2 * 2
    out.mkdir(parents=True, exist_ok=True)
    dst = out / f"{stem}.jpg"
    run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
         "-i", "-", "-vf", f"scale={ow}:{oh}:flags=lanczos,format=yuvj420p", "-frames:v", "1", "-q:v", "2",
         str(dst)], data=data)
    if dst.stat().st_size > 8e6:
        raise RuntimeError(f"the cover image is {dst.stat().st_size / 1e6:.1f} MB, Instagram takes 8 MB")
    return dst


def place():
    """(scp target folder, public URL folder) or None when no public place is set up."""
    return public.place("COVER")


def put(path):
    """Copy the JPEG to the public place under a random name; -> (url, remote path)."""
    return public.put(path, "COVER")


def remove(remote):
    public.remove(remote)
