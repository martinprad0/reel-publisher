"""GStreamer on the GPU: NVDEC decoding, the doctor shader in OpenGL, NVENC encoding.

    gl_chain(...)        the GL part shared by the preview and the export
    still(src, t, ...)   one frame through the shader, as RGBA bytes (tests, scopes)
    encode(...)          the upload copy (see copies.py)

GStreamer ignores the MP4 rotation flag here, so the rotation comes from ffprobe and is applied
with glvideoflip; the flag is then dropped so players don't rotate the copy a second time.
"""

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst          # noqa: E402

from . import doctor, ff               # noqa: E402

Gst.init(None)
FLIP = {0: "identity", 90: "90l", 180: "180", 270: "90r"}


def upright_size(path):
    """(width, height, rotation) of the picture as it is shown."""
    w, h, rot, _dur = ff.video_info(path)
    return (h, w, rot) if rot in (90, 270) else (w, h, rot)


def gl_chain(rotation, size=None, shader=True):
    """glupload … glshader: upright RGBA in GL memory, scaled to size=(w, h) when given."""
    parts = ["glupload", "glcolorconvert", "video/x-raw(memory:GLMemory),format=RGBA",
             f"glvideoflip video-direction={FLIP.get(rotation, 'identity')}"]
    if size:
        parts += ["glcolorscale", f"video/x-raw(memory:GLMemory),format=RGBA,width={size[0]},height={size[1]}"]
    if shader:
        parts.append("glshader name=doctor")
    return " ! ".join(parts)


def set_shader(el, settings, long_side):
    el.set_property("fragment", doctor.SHADER)
    el.set_property("uniforms", Gst.Structure.new_from_string(doctor.uniforms(settings, long_side)))


def drop_tags(pad):
    """Stop tag events (the source's rotation) at this pad."""
    pad.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM,
                  lambda _p, info: Gst.PadProbeReturn.DROP if info.get_event().type == Gst.EventType.TAG
                  else Gst.PadProbeReturn.OK)


def wait(pipe, timeout_s=None):
    """Run to EOS; raise on error."""
    bus = pipe.get_bus()
    msg = bus.timed_pop_filtered(Gst.CLOCK_TIME_NONE if timeout_s is None else int(timeout_s * Gst.SECOND),
                                 Gst.MessageType.EOS | Gst.MessageType.ERROR)
    if msg is None:
        raise RuntimeError("timed out")
    if msg.type == Gst.MessageType.ERROR:
        err, dbg = msg.parse_error()
        raise RuntimeError(f"{err.message} ({(dbg or '').splitlines()[-1][:200] if dbg else ''})")


def still(src, t, settings=None, long_side=None, height=None):
    """(width, height, RGBA bytes) of the frame at t seconds with the doctor settings applied,
    cropped as they say and scaled to `height` when given."""
    sw, sh, rot = upright_size(src)
    box = doctor.crop_box(settings, sw, sh)
    crop = ""
    w, h = sw, sh
    if box:
        from .copies import _stored_crop
        l, r, tp, b = _stored_crop(box, rot)
        crop = f"videoconvert ! video/x-raw,format=NV12 ! videocrop left={l} right={r} top={tp} bottom={b} ! "
        w, h = sw - box[0] - box[1], sh - box[2] - box[3]
    size = (int(w * height / h) // 2 * 2, height) if height else None
    pipe = Gst.parse_launch(
        f'filesrc location="{src}" ! decodebin ! {crop}{gl_chain(rot, size, shader=True)} ! gldownload ! '
        'video/x-raw,format=RGBA ! appsink name=out max-buffers=1')
    set_shader(pipe.get_by_name("doctor"), settings, long_side or max(sw, sh))
    sink = pipe.get_by_name("out")
    try:
        pipe.set_state(Gst.State.PAUSED)
        if pipe.get_state(10 * Gst.SECOND)[0] == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError(f"can't open {src}")
        pipe.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, int(t * Gst.SECOND))
        pipe.get_state(10 * Gst.SECOND)
        sample = sink.emit("try-pull-preroll", 5 * Gst.SECOND)
        if sample is None:
            raise RuntimeError("no frame")
        s = sample.get_caps().get_structure(0)
        buf = sample.get_buffer()
        return s.get_value("width"), s.get_value("height"), buf.extract_dup(0, buf.get_size())
    finally:
        pipe.set_state(Gst.State.NULL)
