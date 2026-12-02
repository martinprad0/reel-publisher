"""Caption templates and their fill-in words ("tokens").

The project has one template. Every @word in it that is one of the project's tokens is filled
per clip; any other @word (a real @mention) and #hashtags stay as written. Right after "#" a
filled value loses its spaces and dots, so "#@round" gives "#Top8".

The tokens are a list in the project ("tokens"), editable in the Tags & text page. Each has a
name (letters, digits, _) and a kind:

    text      the same text for every clip                     {"text": "Demo Jam 2026"}
    dancers   every dancer, written with "format", joined by "sep"
                                                               {"format": "{at_handle}", "sep": " "}
    dancer    one dancer (index 1, 2, 3 …) written with "format"  {"index": 1, "format": "{name}"}
    tag       the clip's tag of one category with its label (prelims -> Filtros); "map" can give
              this token its own words per tag, "default" is used when the clip has no tag
                                                               {"category": "Round", "map": {}, "default": ""}
    section   the section name with the labels ("Filtros Popping")
    date      the recording date, strftime "format"            {"format": "%d/%m/%Y"}
    count     how many dancers ("1v1", "2v2" …): "format" with {n}  {"format": "{n}"}

Dancer formats can use {name}, {handle} (bare), {at_handle} (@handle, empty without one) and
{at_handle_or_name}. A dancer whose format comes out empty is left out of "dancers".
"""

import re
from datetime import datetime

LIMITS = {"chars": 2200, "hashtags": 30, "mentions": 20}       # Meta's reference
KINDS = {"text": "Fixed text", "dancers": "All dancers", "dancer": "One dancer", "tag": "Tag of a category",
         "section": "Section name", "date": "Recording date", "count": "Number of dancers"}
NAME_OK = re.compile(r"^[A-Za-z0-9_]+$")


def default_tokens(event=""):
    return [
        {"name": "name", "kind": "dancers", "format": "{name}", "sep": " & "},
        {"name": "name_1", "kind": "dancer", "index": 1, "format": "{name}"},
        {"name": "name_2", "kind": "dancer", "index": 2, "format": "{name}"},
        {"name": "name_3", "kind": "dancer", "index": 3, "format": "{name}"},
        {"name": "instagram_users", "kind": "dancers", "format": "{at_handle}", "sep": " "},
        {"name": "instagram_user_1", "kind": "dancer", "index": 1, "format": "{at_handle_or_name}"},
        {"name": "instagram_user_2", "kind": "dancer", "index": 2, "format": "{at_handle_or_name}"},
        {"name": "instagram_user_3", "kind": "dancer", "index": 3, "format": "{at_handle_or_name}"},
        {"name": "round", "kind": "tag", "category": "Round", "map": {}, "default": ""},
        {"name": "style", "kind": "tag", "category": "Style", "map": {}, "default": ""},
        {"name": "section", "kind": "section"},
        {"name": "event", "kind": "text", "text": event},
        {"name": "date", "kind": "date", "format": "%Y-%m-%d"},
    ]


def describe(tok):
    """One line about what a token writes."""
    k = tok.get("kind")
    if k == "text":
        return f"“{tok.get('text', '')}”"
    if k == "dancers":
        return f"every dancer as {tok.get('format', '{name}')}, joined by “{tok.get('sep', ' ')}”"
    if k == "dancer":
        return f"dancer {tok.get('index', 1)} as {tok.get('format', '{name}')}"
    if k == "tag":
        own = len(tok.get("map") or {})
        return f"the {tok.get('category', '?')} tag" + (f", {own} own words" if own else "")
    if k == "date":
        return f"date as {tok.get('format', '%Y-%m-%d')}"
    if k == "count":
        return f"number of dancers as {tok.get('format', '{n}')}"
    return KINDS.get(k, k)


def _dancer(name, handle, fmt):
    vals = {"name": name, "handle": handle or "", "at_handle": f"@{handle}" if handle else "",
            "at_handle_or_name": f"@{handle}" if handle else name}
    try:
        return fmt.format(**vals).strip()
    except (KeyError, IndexError, ValueError):
        return fmt


def value(tok, clip, labels=None):
    """What one token writes for one clip (a project.Clip)."""
    k = tok.get("kind")
    people = clip.people
    if k == "text":
        return tok.get("text", "")
    if k == "dancers":
        parts = [_dancer(n, clip.handles.get(n), tok.get("format", "{name}")) for n in people]
        return tok.get("sep", " ").join(p for p in parts if p)
    if k == "dancer":
        i = int(tok.get("index", 1)) - 1
        if 0 <= i < len(people):
            return _dancer(people[i], clip.handles.get(people[i]), tok.get("format", "{name}"))
        return ""
    if k == "tag":
        cat = tok.get("category", "")
        raw = (clip.rec.get("time_tags") or {}).get(cat)
        tags = raw if isinstance(raw, list) else [raw] if raw else []
        if not tags:
            return tok.get("default", "")
        own = tok.get("map") or {}
        names = (labels or {}).get(cat, {})
        return " ".join(own.get(t) or names.get(t, t) for t in tags)
    if k == "section":
        return clip.section_label(labels)
    if k == "date":
        try:
            return datetime.fromisoformat(clip.recorded[:19]).strftime(tok.get("format", "%Y-%m-%d"))
        except ValueError:
            return clip.recorded[:10]
    if k == "count":
        try:
            return tok.get("format", "{n}").format(n=len(people))
        except (KeyError, IndexError, ValueError):
            return str(len(people))
    return ""


def _pattern(tokens):
    names = sorted((t["name"] for t in tokens if t.get("name")), key=len, reverse=True)
    if not names:
        return None
    return re.compile(r"(#?)@(" + "|".join(map(re.escape, names)) + r")(?![\w.])")


def fill(template, tokens, clip, labels=None):
    """The template with every token filled for this clip; the spaces an empty token leaves
    are tidied."""
    pat = _pattern(tokens)
    by_name = {t["name"]: t for t in tokens}
    if pat:
        def sub(m):
            v = value(by_name[m.group(2)], clip, labels)
            return m.group(1) + (v.replace(" ", "").replace(".", "") if m.group(1) else v)
        template = pat.sub(sub, template)
    out = re.sub(r"[ \t]{2,}", " ", template)
    return "\n".join(line.strip() for line in out.splitlines()).strip()


def check(caption, tokens=()):
    """Problems of a caption against Instagram's limits, and its counts."""
    counts = {"chars": len(caption), "hashtags": len(re.findall(r"#\w", caption)),
              "mentions": len(re.findall(r"@[\w.]", caption))}
    bad = [f"{counts[k]} {k} (max {LIMITS[k]})" for k in LIMITS if counts[k] > LIMITS[k]]
    pat = _pattern(tokens)
    left = pat.findall(caption) if pat else []
    if left:
        bad.append("unfilled: " + ", ".join("@" + t[1] for t in left))
    return bad, counts
