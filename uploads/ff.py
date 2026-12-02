"""ffmpeg helpers: probing, the preview proxies and single frames.

ffmpeg is the one on PATH (for example a wrapper into a toolbox or container, which has
the HEVC decoder, libx264 and CUDA). The host's own /usr/bin/ffmpeg has neither.

The originals are 4K HEVC with a keyframe every ~8 s, so one frame costs ~3 s. Every clip gets
a small upright H.264 proxy (work/proxies/<stem>.mp4, long side 1280, keyframe every 0.5 s):
playback, frames, cover strips and the doctor preview all read the proxy.
"""

import json
import shutil
import subprocess

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
PROXY_SIDE = 1280
ROTATE = {90: "transpose=cclock", 270: "transpose=clock", 180: "hflip,vflip"}


class FFError(Exception):
    pass


def run(cmd, data=None):
    r = subprocess.run(cmd, input=data, capture_output=True,
                       stdin=None if data is not None else subprocess.DEVNULL)
    if r.returncode:
        raise FFError(r.stderr.decode(errors="replace").strip()[-400:])
    return r.stdout


def probe(path):
    return json.loads(run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))


def video_info(path):
    """(stored width, stored height, rotation in degrees, duration s)"""
    info = probe(path)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    rot = 0
    for sd in v.get("side_data_list", []):
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"]))) % 360
    return v["width"], v["height"], rot, float(info["format"].get("duration", 0))


def make_proxy(src, dst):
    """The preview proxy: upright, long side 1280, H.264 with a keyframe every 15 frames, AAC."""
    w, h, rot, _dur = video_info(src)
    k = PROXY_SIDE / max(w, h)
    sw, sh = int(w * k) // 2 * 2, int(h * k) // 2 * 2
    turn = [ROTATE[rot]] if rot in ROTATE else []
    tail = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-g", "15", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-metadata:s:v", "rotate=0"]
    part = dst.with_name(f".{dst.stem}.part.mp4")
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        try:     # decode and scale on the GPU: ~5 s for a minute of 4K, ~25 s on the CPU
            run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-noautorotate", "-hwaccel", "cuda",
                 "-hwaccel_output_format", "cuda", "-i", str(src),
                 "-vf", ",".join([f"scale_cuda={sw}:{sh}:format=yuv420p", "hwdownload", "format=yuv420p", *turn]),
                 *tail, str(part)])
        except FFError:
            run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-noautorotate", "-i", str(src),
                 "-vf", ",".join([f"scale={sw}:{sh}", *turn]), *tail, str(part)])
        part.rename(dst)
    finally:
        part.unlink(missing_ok=True)
    return dst


def frame(src, t, vf=None, height=None):
    """PNG bytes of the frame at t seconds, through the filter chain vf (rotation applied)."""
    chain = [c for c in (vf, f"scale=-2:{height}" if height else None) if c]
    return run([FFMPEG, "-hide_banner", "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", str(src),
                "-frames:v", "1", *(["-vf", ",".join(chain)] if chain else []),
                "-f", "image2pipe", "-c:v", "png", "-"])


def on_png(png, vf):
    """Run a filter (a scope) on one PNG image."""
    return run([FFMPEG, "-hide_banner", "-v", "error", "-f", "png_pipe", "-i", "-", "-frames:v", "1",
                "-vf", vf, "-f", "image2pipe", "-c:v", "png", "-"], data=png)


def stats(src, times, vf=None):
    """Mean signalstats over the frames at the given times: YMIN, YLOW, YAVG, YHIGH, YMAX, UAVG,
    VAVG … (8-bit values). One ffmpeg run per frame; proxies seek fast."""
    chain = ",".join(c for c in (vf, "format=yuv420p", "signalstats", "metadata=print:file=-") if c)
    total, n = {}, 0
    for t in times:
        out = run([FFMPEG, "-hide_banner", "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", str(src),
                   "-frames:v", "1", "-vf", chain, "-f", "null", "-"]).decode()
        n += 1
        one = {}           # the metadata of one frame can be printed more than once: keep the last
        for line in out.splitlines():
            if "lavfi.signalstats." in line:
                k, _, v = line.split("lavfi.signalstats.", 1)[1].partition("=")
                try:
                    one[k] = float(v)
                except ValueError:
                    pass
        for k, v in one.items():
            total[k] = total.get(k, 0) + v
    return {k: v / n for k, v in total.items()} if n else {}


def strip(src, lo, hi, n=16, height=96):
    """n small frames evenly over lo..hi seconds, in one ffmpeg run: ([(w, h, RGBA bytes)], times)."""
    w, h, rot, _dur = video_info(src)
    if rot in (90, 270):
        w, h = h, w
    ow = int(w * height / h) // 2 * 2
    span = max(0.5, hi - lo)
    rate = n / span
    data = run([FFMPEG, "-hide_banner", "-v", "error", "-ss", f"{lo:.3f}", "-t", f"{span:.3f}", "-i", str(src),
                "-vf", f"fps={rate:.5f},scale={ow}:{height}", "-frames:v", str(n),
                "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
    size = ow * height * 4
    frames = [(ow, height, data[i * size:(i + 1) * size]) for i in range(len(data) // size)]
    return frames, [lo + (k + 0.5) / rate for k in range(len(frames))]
