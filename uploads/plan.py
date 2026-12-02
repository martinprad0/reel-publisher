"""What will be posted for one clip: a plain, saved snapshot of everything that is sent.

The upload queue keeps the plan made when the post was queued (and confirmed), so a later edit
is what goes out. An edit made in the GUI while the post is still waiting replaces its plan
(queue.update_plans); the post being uploaded keeps the one it has.
"""

from . import doctor


def fmt_time(s):
    s = max(0.0, s or 0.0)
    return f"{int(s // 60)}:{s % 60:05.2f}"

TRIALS = {"": "Normal reel", "MANUAL": "Trial, graduated by hand", "SS_PERFORMANCE": "Trial, graduated by Instagram"}


def make_plan(project, clip):
    up = project.upload(clip)
    picture, _own = project.picture(clip)
    st = project.state(clip)
    trim, cover = st.get("trim"), project.cover_time(clip)
    lo = trim[0] if trim else 0.0
    return {
        "stem": clip.stem, "title": clip.title(), "account": project.data["account"],
        "caption": project.caption(clip), "collaborators": project.collaborators(clip),
        "trial": up["trial"] or None, "grid": up["grid"],
        "thumb_offset_ms": int(round((cover - lo) * 1000)) if cover is not None else None,
        "user_tags": [clip.handles[n] for n in clip.people if clip.handles.get(n)] if up["tag_dancers"] else [],
        "location_id": up["location_id"], "audio_name": up["audio_name"],
        "picture": picture, "trim": trim, "cover": cover, "cover_crop": project.cover_crop(clip), "loudnorm": up["loudnorm"],
    }


def summary(plan):
    """Lines describing a plan for the confirmation dialogs."""
    lines = [plan["caption"] or "(no caption)", "",
             "Collaborators: " + (", ".join("@" + h for h in plan["collaborators"]) or "none"),
             "Tagged: " + (", ".join("@" + h for h in plan["user_tags"]) or "nobody"),
             f"Kind: {TRIALS[plan['trial'] or '']}",
             "Main grid: " + ("yes" if plan["grid"] else "no, only the Reels tab"),
             "Cover: " + (fmt_time(plan["cover"]) if plan["cover"] is not None else "Instagram picks")
             + (f", zoomed {1 / plan['cover_crop'][2]:.1f}×, sent as an image" if plan.get("cover_crop") else ""),
             "Trim: " + (f"{fmt_time(plan['trim'][0])} – {fmt_time(plan['trim'][1])}" if plan["trim"] else "full clip"),
             "Picture: " + (doctor.describe(plan["picture"]) or "as filmed")]
    if plan["loudnorm"]:
        lines.append("Loudness evened out")
    if plan["location_id"]:
        lines.append(f"Location id: {plan['location_id']}")
    if plan["audio_name"]:
        lines.append(f"Audio name: {plan['audio_name']}")
    return lines
