"""Upload copies: what is actually sent to Instagram, made on the GPU.

    NVDEC (decode) -> [crop] -> OpenGL: rotate, scale to at most 1920 px, doctor shader
    -> NVENC H.264 High, closed GOP of 60, VBR 14 Mbps (20 peak), AAC 128k 48 kHz stereo

then ffmpeg rewrites the MP4 without re-encoding: moov atom at the front, no edit lists, no
rotation flag. A trim is a frame-accurate seek in the same pipeline. "Even out the loudness"
measures the clip with ffmpeg's EBU R128 meter and applies one gain to reach −14 LUFS (never
above −1 dBTP). A clip over 300 MB gets a lower bitrate that fits.

The copy is work/copies/<stem>.mp4 when nothing is changed, else <stem>-<key>.mp4 where the key
is a hash of the changes, so a changed setting never reuses an old copy. The source is only read.
"""

import hashlib
import json
import re
import subprocess
from pathlib import Path

from . import doctor, gpu
from .ff import FFMPEG, probe, run, video_info
from .gpu import Gst

HERE = Path(__file__).resolve().parent.parent
COPIES = HERE / "work" / "copies"
MAX_BYTES = 300 * 1000 * 1000
MAX_RATE = 25_000_000
LONG_SIDE = 1920
RATE = 14_000              # kbit/s, VBR target
PEAK = 20_000


def copy_path(stem, picture=None, trim=None, loudnorm=False, out=None):
    out = out or COPIES
    changes = {"v": 2}           # v2: GPU encode
    if picture and not doctor.is_neutral(picture):
        changes["picture"] = doctor.clean(picture)
    if trim:
        changes["trim"] = [round(float(t), 3) for t in trim]
    if loudnorm:
        changes["loudnorm"] = True
    key = hashlib.sha1(json.dumps(changes, sort_keys=True).encode()).hexdigest()[:8]
    return out / f"{stem}-{key}.mp4"


def loudness_gain(src, trim=None):
    """dB to bring the clip to −14 LUFS integrated, limited so the true peak stays under −1 dBTP."""
    cut = ["-ss", f"{trim[0]:.3f}", "-to", f"{trim[1]:.3f}"] if trim else []
    err = subprocess.run([FFMPEG, "-hide_banner", "-nostats", *cut, "-i", str(src), "-map", "0:a:0",
                          "-af", "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stderr
    summary = err[err.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
    tp = re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary)
    if not i:
        raise RuntimeError("could not measure the loudness")
    gain = -14.0 - float(i.group(1))
    if tp:
        gain = min(gain, -1.0 - float(tp.group(1)))
    return round(gain, 2)


def _stored_crop(box, rot):
    """A crop (left, right, top, bottom) of the upright picture, as videocrop values on the
    stored (unrotated) frames."""
    left, right, top, bottom = box
    if rot == 90:          # shown = stored turned 90° counter-clockwise
        return bottom, top, left, right
    if rot == 270:
        return top, bottom, right, left
    if rot == 180:
        return right, left, bottom, top
    return box


def encode(src, dst, picture=None, trim=None, gain_db=0.0, log=print):
    """The GPU encode into dst (an MP4 that still needs the ffmpeg remux)."""
    sw, sh, rot, dur = video_info(src)
    w, h = (sh, sw) if rot in (90, 270) else (sw, sh)
    box = doctor.crop_box(picture, w, h)
    crop = ""
    if box:
        l, r, t, b = _stored_crop(box, rot)
        crop = f"videoconvert ! video/x-raw,format=NV12 ! videocrop left={l} right={r} top={t} bottom={b} ! "
        w, h = w - box[0] - box[1], h - box[2] - box[3]
    k = min(1.0, LONG_SIDE / max(w, h))
    ow, oh = int(w * k) // 2 * 2, int(h * k) // 2 * 2
    length = (trim[1] - trim[0]) if trim else dur
    rate = min(RATE, int(MAX_BYTES * 8 * 0.9 / max(length, 1) / 1000) - 128)
    peak = min(PEAK, max(rate, int(rate * 1.4)))
    video = (f"d.video_0 ! queue max-size-time=0 max-size-buffers=0 max-size-bytes=0 ! decodebin ! {crop}"
             f"{gpu.gl_chain(rot, (ow, oh))} ! glcolorconvert ! "
             "video/x-raw(memory:GLMemory),format=NV12,colorimetry=bt709 ! "
             f"nvh264enc name=enc bitrate={rate} max-bitrate={peak} gop-size=60 bframes=2 "
             "spatial-aq=true rc-lookahead=20 strict-gop=true ! video/x-h264,profile=high ! h264parse ! m. ")
    audio = (f"d.audio_0 ! queue max-size-time=0 max-size-buffers=0 max-size-bytes=0 ! decodebin ! "
             f"audioconvert ! volume volume={10 ** (gain_db / 20):.5f} ! audioconvert ! audioresample ! "
             "audio/x-raw,rate=48000,channels=2 ! fdkaacenc bitrate=128000 ! m. ")
    has_audio = any(s["codec_type"] == "audio" for s in probe(src)["streams"])
    pipe = Gst.parse_launch(f'filesrc location="{src}" ! qtdemux name=d mp4mux name=m faststart=true ! '
                            f'filesink location="{dst}" ' + video + (audio if has_audio else ""))
    enc = pipe.get_by_name("enc")
    Gst.util_set_object_arg(enc, "preset", "p5")
    Gst.util_set_object_arg(enc, "tune", "high-quality")
    Gst.util_set_object_arg(enc, "rc-mode", "vbr")
    gpu.set_shader(pipe.get_by_name("doctor"), picture, max(ow, oh))
    gpu.drop_tags(enc.get_static_pad("sink"))
    log(f"GPU encode {ow}x{oh}, {rate / 1000:.1f} Mbps" + (f", trim {trim[0]:.2f}–{trim[1]:.2f} s" if trim else "")
        + (f", gain {gain_db:+.1f} dB" if gain_db else ""))
    try:
        if trim:
            # preroll, then a frame-accurate flushing seek with a stop: only the trimmed part
            # reaches the encoders
            pipe.set_state(Gst.State.PAUSED)
            if pipe.get_state(30 * Gst.SECOND)[0] == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError("the pipeline did not start")
            pipe.seek(1.0, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                      Gst.SeekType.SET, int(trim[0] * Gst.SECOND), Gst.SeekType.SET, int(trim[1] * Gst.SECOND))
        pipe.set_state(Gst.State.PLAYING)
        gpu.wait(pipe)
    finally:
        pipe.set_state(Gst.State.NULL)


def remux(src, dst):
    """Stream copy: moov at the front, no edit lists, no metadata or rotation flag."""
    run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-i", str(src), "-map", "0", "-c", "copy",
         "-map_metadata", "-1", "-movflags", "+faststart", "-use_editlist", "0", str(dst)])


def check(path):
    """Problems of an upload copy against the Reels specs (empty when fine), and a summary."""
    info = probe(path)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = [s for s in info["streams"] if s["codec_type"] == "audio"]
    dur = float(info["format"]["duration"])
    size = Path(path).stat().st_size
    num, _, den = v["r_frame_rate"].partition("/")
    fps = float(num) / float(den or 1)
    rate = int(v.get("bit_rate") or 0)
    rot = [sd for sd in v.get("side_data_list", []) if sd.get("rotation")]
    bad = []
    if v["codec_name"] not in ("h264", "hevc"):
        bad.append(f"video codec {v['codec_name']}")
    if v.get("pix_fmt") != "yuv420p":
        bad.append(f"pixel format {v.get('pix_fmt')}")
    if v["width"] > 1920:
        bad.append(f"{v['width']}x{v['height']} is over 1920 px wide")
    if rot:
        bad.append("has a rotation flag")
    if not 23 <= fps <= 60:
        bad.append(f"{fps:.2f} fps")
    if rate > MAX_RATE:
        bad.append(f"video {rate / 1e6:.1f} Mbps")
    if size > MAX_BYTES:
        bad.append(f"{size / 1e6:.0f} MB")
    if not 3 <= dur <= 15 * 60:
        bad.append(f"{dur:.1f} s long")
    if a and (a[0]["codec_name"] != "aac" or int(a[0]["sample_rate"]) > 48000):
        bad.append(f"audio {a[0]['codec_name']} {a[0]['sample_rate']} Hz")
    with open(path, "rb") as f:            # moov before mdat (faststart)
        head = f.read(1 << 20)
    if head.find(b"moov") < 0 or 0 <= head.find(b"mdat") < head.find(b"moov"):
        bad.append("moov atom is not at the front")
    return bad, f"{v['width']}x{v['height']} {fps:.2f} fps, {rate / 1e6:.1f} Mbps, {dur:.1f} s, {size / 1e6:.0f} MB"


def make(src, stem=None, picture=None, trim=None, loudnorm=False, out=None, log=print):
    """The upload copy of src with these changes: (path, problems, summary). Made once."""
    out = out or COPIES
    real = Path(src).resolve()
    dst = copy_path(stem or real.stem, picture, trim, loudnorm, out)
    if not dst.exists():
        out.mkdir(parents=True, exist_ok=True)
        gain = 0.0
        if loudnorm:
            gain = loudness_gain(real, trim)
            log(f"loudness: {gain:+.1f} dB to reach −14 LUFS")
        raw = dst.with_name(f".{dst.stem}.gpu.mp4")
        tmp = dst.with_name(f".{dst.stem}.part.mp4")
        try:
            encode(real, raw, picture, trim, gain, log)
            remux(raw, tmp)
            tmp.rename(dst)
        finally:
            raw.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
    bad, summary = check(dst)
    return dst, bad, summary
