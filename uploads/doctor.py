"""The video doctor: picture settings and the GPU shader that applies them.

One GLSL fragment shader (SHADER) does everything on the GPU, through GStreamer's glshader:
the live preview runs it on every frame while the video plays, and the upload copy runs the
same shader in its NVDEC -> GL -> NVENC pipeline (copies.py). So the preview is exactly the
upload. A setting at its neutral value changes nothing.

Order inside the shader:
    noise reduction -> sharpen, clarity -> exposure -> black/white points -> shadows/highlights
    -> brightness, contrast, gamma -> warmth, tint -> hue -> saturation -> vibrance

The crop (to 9:16, 4:5 or 1:1, with a left/right position) is not in the shader: the preview
draws it as a frame over the picture and the upload copy cuts it before scaling (crop_box()).
Sizes in the shader are in pixels of a 1920-px picture ("ref" scales them), so the preview
proxy (1280) and the upload (1920) look the same.
"""

import math

# key: (group, label, min, max, step, neutral, digits, tooltip)
CONTROLS = {
    "exposure":    ("Light", "Exposure", -2.0, 2.0, 0.05, 0.0, 2, "Like the camera's exposure, in stops: +1 doubles the light"),
    "black":       ("Light", "Black point", 0.0, 0.3, 0.005, 0.0, 3, "Everything this dark becomes black: deeper blacks, less haze"),
    "white":       ("Light", "White point", 0.7, 1.0, 0.005, 1.0, 3, "Everything this bright becomes white: a brighter picture"),
    "shadows":     ("Light", "Shadows", -1.0, 1.0, 0.05, 0.0, 2, "Lift (+) or deepen (−) the dark parts only"),
    "highlights":  ("Light", "Highlights", -1.0, 1.0, 0.05, 0.0, 2, "Recover (−) or push (+) the bright parts only"),
    "brightness":  ("Light", "Brightness", -0.3, 0.3, 0.01, 0.0, 2, "Shifts everything up or down"),
    "contrast":    ("Light", "Contrast", 0.5, 1.6, 0.01, 1.0, 2, "Distance between darks and brights"),
    "gamma":       ("Light", "Midtones (gamma)", 0.5, 2.0, 0.01, 1.0, 2, "Above 1 brightens the midtones, below 1 darkens them"),
    "warmth":      ("Color", "Warmth", -1.0, 1.0, 0.02, 0.0, 2, "+ warmer (orange), − cooler (blue): white balance"),
    "tint":        ("Color", "Tint", -1.0, 1.0, 0.02, 0.0, 2, "+ magenta, − green: fixes green venue lights"),
    "saturation":  ("Color", "Saturation", 0.0, 2.0, 0.01, 1.0, 2, "Strength of every color"),
    "vibrance":    ("Color", "Vibrance", -1.0, 1.0, 0.02, 0.0, 2, "Strength of the dull colors only; skin stays natural"),
    "hue":         ("Color", "Hue shift", -30, 30, 1, 0, 0, "Turns every color around the color wheel (degrees)"),
    "clarity":     ("Detail", "Clarity", 0.0, 1.0, 0.02, 0.0, 2, "Local contrast: more punch in textures and faces"),
    "sharpen":     ("Detail", "Sharpen", 0.0, 2.0, 0.05, 0.0, 2, "Fine edges; too much shows halos"),
    "denoise":     ("Detail", "Noise reduction", 0.0, 1.0, 0.05, 0.0, 2, "Smooths grain from dark venues, keeps edges; too much looks waxy"),
}
CROPS = {"none": "Keep the frame", "9:16": "Crop to 9:16 (full screen)", "4:5": "Crop to 4:5",
         "1:1": "Crop to 1:1"}

SHADER = """
#ifdef GL_ES
precision highp float;
#endif
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float width;
uniform float height;
uniform float ref;
uniform float exposure, black, white, shadows, highlights, brightness, contrast, gam;
uniform float warmth, tint, saturation, vibrance, hue, clarity, sharpen, denoise;

vec3 px(vec2 o) { return texture2D(tex, v_texcoord + o / vec2(width, height)).rgb; }
float luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }

void main () {
  vec3 c = px(vec2(0.0));
  if (denoise > 0.0) {                       // 5x5 bilateral: averages similar neighbours only
    float rs = 0.02 + denoise * 0.10;
    vec3 acc = vec3(0.0);
    float wsum = 0.0;
    for (int i = -2; i <= 2; i++) {
      for (int j = -2; j <= 2; j++) {
        vec3 s = px(vec2(float(i), float(j)) * ref);
        vec3 d = s - c;
        float w = exp(-dot(d, d) / (2.0 * rs * rs) - float(i * i + j * j) / 8.0);
        acc += s * w;
        wsum += w;
      }
    }
    c = mix(c, acc / wsum, min(1.0, denoise * 1.5));
  }
  if (sharpen > 0.0) {
    vec3 n = (px(vec2(ref, 0.0)) + px(vec2(-ref, 0.0)) + px(vec2(0.0, ref)) + px(vec2(0.0, -ref))) * 0.25;
    c += (c - n) * sharpen;
  }
  if (clarity > 0.0) {                       // local contrast against a wide blur (two rings)
    vec3 b = vec3(0.0);
    for (int k = 0; k < 12; k++) {
      float a = float(k) * 0.5236;
      vec2 d = vec2(cos(a), sin(a)) * ref;
      b += px(d * 8.0) + px(d * 20.0);
    }
    b /= 24.0;
    float y = luma(c);
    c += vec3(y - luma(b)) * clarity * 1.5 * (1.0 - abs(y - 0.5) * 1.2);
  }
  c = max(c, 0.0);
  if (exposure != 0.0) {                     // in linear light
    c = pow(pow(c, vec3(2.2)) * exp2(exposure), vec3(1.0 / 2.2));
  }
  c = (c - black) / max(white - black, 0.01);
  float y0 = clamp(luma(c), 0.0, 1.0);
  c += shadows * 0.3 * (1.0 - smoothstep(0.0, 0.55, y0)) * (1.0 - y0)
     + highlights * 0.3 * smoothstep(0.45, 1.0, y0) * y0;
  c = (c + brightness - 0.5) * contrast + 0.5;
  c = pow(max(c, 0.0), vec3(1.0 / gam));
  c *= vec3(1.0 + 0.12 * warmth + 0.05 * tint, 1.0 - 0.10 * tint, 1.0 - 0.14 * warmth + 0.05 * tint);
  if (hue != 0.0) {                          // rotate around the grey axis
    float a = radians(hue);
    vec3 k = vec3(0.57735);
    c = c * cos(a) + cross(k, c) * sin(a) + k * dot(k, c) * (1.0 - cos(a));
  }
  float l = luma(c);
  c = mix(vec3(l), c, saturation);
  if (vibrance != 0.0) {
    float mx = max(c.r, max(c.g, c.b));
    float mn = min(c.r, min(c.g, c.b));
    c = mix(vec3(luma(c)), c, 1.0 + vibrance * (1.0 - clamp(mx - mn, 0.0, 1.0)) * 1.2);
  }
  gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0);
}
"""

# shader uniform names (gamma is a GLSL built-in name in some drivers)
_UNIFORM = {k: k for k in CONTROLS}
_UNIFORM["gamma"] = "gam"


def neutral():
    out = {k: c[5] for k, c in CONTROLS.items()}
    out.update(crop="none", pan=0.0)
    return out


def clean(settings):
    """Settings with every key, unknown keys dropped and values clamped."""
    out = neutral()
    for k, v in (settings or {}).items():
        if k in CONTROLS:
            lo, hi = CONTROLS[k][2], CONTROLS[k][3]
            out[k] = min(hi, max(lo, float(v)))
        elif k == "crop" and v in CROPS:
            out[k] = v
        elif k == "pan":
            out[k] = min(1.0, max(-1.0, float(v)))
    return out


def is_neutral(settings):
    return clean(settings) == neutral()


def is_picture_neutral(settings):
    """True when the shader would change nothing (the crop does not count)."""
    s, n = clean(settings), neutral()
    return all(abs(s[k] - n[k]) < 1e-9 for k in CONTROLS)


def uniforms(settings, long_side=1920):
    """The glshader 'uniforms' structure string for these settings."""
    s = clean(settings)
    vals = {_UNIFORM[k]: s[k] for k in CONTROLS}
    vals["ref"] = long_side / 1920
    return "uniforms, " + ", ".join(f"{k}=(float){v:.5f}" for k, v in vals.items())


def describe(settings):
    """Short text of what is changed: 'exposure +0.40, vibrance +0.30, crop 9:16'."""
    s, n = clean(settings), neutral()
    out = [f"{CONTROLS[k][1].lower()} {s[k]:+.2f}" for k in CONTROLS if abs(s[k] - n[k]) > 1e-9]
    if s["crop"] != "none":
        out.append(f"crop {s['crop']}")
    return ", ".join(out)


def crop_box(settings, w, h):
    """(left, right, top, bottom) pixels to cut from an upright w x h picture, or None."""
    s = clean(settings)
    if s["crop"] == "none":
        return None
    a, b = (int(x) for x in s["crop"].split(":"))
    cw, ch = min(w, h * a // b) // 2 * 2, min(h, w * b // a) // 2 * 2
    if cw >= w and ch >= h:
        return None
    left = int((w - cw) * (s["pan"] + 1) / 2) // 2 * 2
    top = (h - ch) // 2 // 2 * 2
    return left, w - cw - left, top, h - ch - top


def auto_light(st):
    """Black/white points and gamma from signalstats of a few frames (see ff.stats): the darkest
    and brightest parts are stretched to full range and the average is brought towards the
    middle. Only the Light settings it returns change."""
    if not st:
        return {}
    lo = (st.get("YLOW", 16) - 16) / 219     # YLOW/YHIGH: 10th / 90th percentile of luma
    hi = (st.get("YHIGH", 235) - 16) / 219
    mn = (st.get("YMIN", 16) - 16) / 219
    mx = (st.get("YMAX", 235) - 16) / 219
    black = max(0.0, min(0.15, mn + (lo - mn) * 0.35))
    white = min(1.0, max(0.75, mx - (mx - hi) * 0.35))
    avg = (st.get("YAVG", 118) - 16) / 219
    norm = min(0.95, max(0.05, (avg - black) / max(0.05, white - black)))
    # gamma g makes out = in^(1/g): find g that brings the average to ~0.45
    gamma = min(2.0, max(0.6, math.log(norm) / math.log(0.45)))
    return {"black": round(black, 3), "white": round(white, 3), "gamma": round(gamma, 2),
            "exposure": 0.0, "brightness": 0.0}
