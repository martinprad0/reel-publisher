# Reel Publisher

**Turn a tagged dance event into Instagram Reels, in batches, through the official API.** A libadwaita desktop app that takes the clips of an event, lets you fix the picture on the GPU, writes every caption from one template (round, style, dancers' handles), and publishes each clip as a Reel, with the dancers as collaborators and as a trial reel if wanted, from a queue that respects Instagram's limits.

It reads the tags written by [Dance Tagger](https://github.com/martinprad0/dance-tagger), so who is in each clip and which round it belongs to never has to be typed twice.

![Tags & text: one caption template, its @words, and the caption it writes for the selected clip (demo event)](docs/texts.png)

![Upload: the picked clips as posts, the queue with a pause between posts, and each post's cover and caption (demo event)](docs/upload.png)

## Highlights

- **Caption templates** with fill-in words: `@round`, `@style`, `@instagram_users`, `@name_1`, counts, dates, fixed text. Any other `@mention` and `#hashtag` stays as written, `#@style` becomes `#popping`, and every caption is checked against Instagram's limits (2,200 characters, 30 hashtags, 20 mentions).
- **Picture doctor on the GPU**: exposure, contrast, highlights/shadows, white balance, saturation and vibrance, plus crop and rotation previewed live through a GLSL shader, with undo/redo per clip and copy/paste of settings between clips.
- **Upload copies made on the GPU**: NVDEC → OpenGL (same shader) → NVENC H.264, loudness evened out to −14 LUFS, then a remux to the exact MP4 shape Instagram accepts. A minute of 4K takes about 20 s.
- **A publishing queue that survives restarts**, with a pause between posts, the 100-posts-per-24-h limit, and a ledger that refuses to publish the same clip twice.
- **Collaborators and trial reels** through the Graph API (`collaborators`, `trial_params`), and the resumable byte upload, so no public URL is needed.
- **Hard-won API behaviour** handled in code: see [What the first real posts showed](#what-the-first-real-posts-showed).

## Setup

- Linux with Python 3.11+, GTK 4, libadwaita, GStreamer (with the `nvcodec` plugins for the GPU path) and ffmpeg.
- A Meta app with `instagram_basic`, `instagram_content_publish` and `pages_read_engagement` through Facebook Login, and the Instagram professional account linked to a Facebook Page.
- The token goes in `~/.config/instagram_uploads/secrets.env` (`chmod 600`), never in the project:

  ```
  FB_ACCESS_TOKEN=...
  ```

  Another location can be given with `REEL_PUBLISHER_SECRETS`. `tools/check_token.py` checks it without printing it.

```
./uploader.py [PROJECT]          # a project is created the first time a folder is opened
```

Nothing is published without the confirmation dialog of the Publish… button.

## Tests

```
python3 -m unittest discover -s tests -v                       # offline: captions, dropped links
tools/smoke_test.py --project P --pick A,B,C --search NAME     # drives the real window on a copy of a project; never publishes
```

The smoke test replaces every publishing call with a fake and fails if anything else tries to publish.

## The uploader
```
./uploader.py [PROJECT]          # default: the last project used (work/ui.json)
```
Drop a video, a `People/` or `Moments/` link, an `smb://` or NAS path, or a event download page address (e.g. media.example.com) onto the window to pick that clip and open it in Edit. A link counts as its target (`uploads/links.py`).

### 1. Clips
- **Open folder…** chooses the project's folder; the clock menu reopens a project. A new folder gets its own project in `projects/`:
  - an event export that dance_tagger's `events.json` knows: tags from the camera folders
  - any other export: `Metadata/tags`, videos from `Files/`
  - a dance_tagger camera folder
  - a plain folder of videos, with no tags
- Every clip that is not discarded is shown as the thumbnail of its middle frame. Badges: ✓ posted, ✎ edited (a Resolve edit: `Files/<stem>_edit.MP4`, its tag file in the export's `Metadata/tags`), mal grabado.
- **Click a clip to pick or unpick it** (check mark, blue frame).
  - Shift+click picks or unpicks everything from the last clicked clip.
  - *Pick shown* and *Unpick shown* act on what the search, section and show filters list.
- The picked clips are saved in the project and are the ones Edit, Tags & text and Upload work on.

### 2. Edit
- **Viewer:** the open clip with its picture settings applied live on the GPU.
  - Compare: off, side by side, or split (drag the line). Both halves share zoom and position.
  - Zoom: scroll to zoom at the pointer, drag to pan, double-click for Fit or 100 %.
  - Full-resolution 4K, and pop-out into its own window.
  - Timeline, *Start here*, *End here* (trim), and 16 frames to click. The cover is chosen in the Upload tab.
  - **A crop is shown as the crop:** only the cropped part is drawn, exactly as it will be posted.
- **Picture** (right): scopes, the project-default switch, ↶ ↷ undo/redo, *Auto light*, *Reset*, *Use project default*, and every setting with its own reset.
- **Filmstrip** (bottom): the picked clips as they will be posted (settings, crop, cover frame), in recording order.
  - Click opens a clip, and ◀ ▶ or Page Up/Page Down go clip by clip.
  - **Ctrl+click and Shift+click select several**; the open clip stays open.
  - **Right-click** or the buttons above the strip:
    - *Copy picture settings* (one clip)
    - *Paste picture settings to N clips*
    - *Apply the open clip's settings to N selected*
    - *Reset the picture of N clips*
    - *N clips use the project default*
  - "own" marks clips with their own settings.
- **Saved on every change:** each clip's settings go to `work/clips/<stem>.json` at once. Its undo history goes to `work/history/<stem>.json` (one step per slider drag, up to 200), so nothing is lost if the app closes.

**Keys** (Edit, when no text field has focus):

| Keys | Action |
|---|---|
| Space | play / pause |
| ← / → | one frame |
| Shift+← / → | one second |
| I / O | trim start / end |
| B | compare mode |
| + / − | zoom |
| 0 | fit |
| 1 | 100 % |
| Page Up / Page Down | previous / next clip |
| Ctrl+C / Ctrl+V | copy / paste picture settings |
| Ctrl+Z / Ctrl+Shift+Z (Ctrl+Y) | undo / redo |

### 3. Tags & text
- **Caption template**, saved as you type, with a button per @word, and a **preview** for any picked clip.
- **@ words:** every fill-in word of the project, each with a name and a kind. Click one to change it, use + to add one, the bin to delete it, and *Defaults* to go back to the standard set. Renaming a word renames it in the template, and a deleted word stays in the template as plain text.

  | kind | writes | settings |
  |---|---|---|
  | Fixed text | the same text for every clip | text |
  | All dancers | every dancer, joined | format, between dancers |
  | One dancer | dancer N | number, format |
  | Tag of a category | the clip's tag with its name | category, own words per tag, text when there is no tag |
  | Section name | the section with the tag names | |
  | Recording date | the date | strftime format, e.g. `%d/%m/%Y` |
  | Number of dancers | the count | format with `{n}`, e.g. `{n}v{n}` |

  Dancer formats use `{name}`, `{handle}`, `{at_handle}` (@handle) and `{at_handle_or_name}`. For example `{name} ({at_handle})` with " vs " gives `lucy funk (@lucycoba) vs flowty (@lautato15)`. Any other @word in the template (`@funk_dc`) stays a real mention, and right after `#` a filled word loses its spaces (`#@round` gives `#Top8`).
- **Names of the tags:** prelims → Filtros, top 8 → Top 8 … (stored in dance_tagger's `events.json`, or in the project when the folder has none).
- **Relink** rebuilds the People/Moments links on this computer and the server with those names.

### 4. Upload
- **Grid:** each picked clip as its post: the cover frame (or the middle of the trim) with the picture settings and crop, the whole frame visible. Badges: ✓ posted, queued, uploading…, ⚠ failed. The second line is the caption's first line.
- **Click a post:** it plays as it will be posted (the trimmed part in a loop, from the cover), with its options: **Cover** on top (**Let Instagram pick the cover**, the frame and *Choose…*), then own caption, collaborators, kind, main grid, tag the dancers, loudness, location, audio name, project defaults.
- **Cover window:** *Choose…* next to Cover (or right-click > *Choose the cover…*) opens a separate window.
  - The controls are on top: the tick, 16 frames to click, a slider, ◀ ▶ (←/→ one frame, Shift one second), the zoom, *Use this frame*. Below is the post exactly as posted (settings and crop) over the trimmed part, in the post's shape.
  - **Zoom** (scroll on the picture, drag to move, the Zoom slider, *Whole frame* or a double-click to undo): the picture shows exactly the cover, a part of the frame in the post's shape. Up to 4×.
  - *Use this frame* (Enter) makes the frame (and zoom) the cover and turns the tick off.
  - A zoomed cover is sent as an image (`cover_url`): when the post goes out, the frame is taken from the original at full size with the picture settings and crop (the same GPU shader as the copy), cut, and saved as a 1080×1920 JPEG (`work/covers/`, `uploads/covers.py`). Instagram only fetches cover images from a **public URL**, so this needs `COVER_SCP=host:/folder` and `COVER_URL=https://…/folder` in the secrets file; the JPEG gets a random name and is deleted right after the post is created. Without them, the frame is used without the zoom (`thumb_offset`), and the queue log says so.
  - **Let Instagram pick the cover** on: no `thumb_offset` is sent, and Instagram chooses. Off without a chosen frame: the middle of the trimmed part.
  - The tick is an upload option, so *Copy/Paste post settings* carry it to other posts; the chosen frame itself stays per post.
- **Several posts:** Ctrl+click and Shift+click select several, and the shown post stays. Right-click, or Ctrl+C / Ctrl+V:
  - *Copy post settings* (one post): kind, main grid, tag the dancers, loudness, the cover tick, location, audio name, whether its dancers are collaborators, the other collaborators, and its own caption if it has one.
  - *Paste post settings to N posts*, or *Paste … keeping their captions*. Each post gets its **own** dancers as collaborators when the copied post had its dancers on.
  - *N posts use the project default*.
  - *Queue N selected*, and *Remove N from the queue*.
  - *Mark N as not posted…* (also **Not posted…** on a posted post's header), for a post you deleted in the Instagram app (a technical problem, a wrong video …):
    - The dialog first lists the account's posts (read only, `api.account_media`) and says for each one whether it's still on Instagram. Asking for one post by its id doesn't work: Instagram answers "does not exist" for live posts too.
    - A post still on Instagram gets a warning and a *Mark anyway* button, so a clip isn't posted twice by mistake.
    - Marking writes `{"clip", "deleted_media_id", "permalink", "note"}` to the ledger (`api.mark_not_posted`) and drops the clip's finished queue entry. The ✓ posted badge goes away, and the clip can be queued again.
- **Private or unknown collaborators:** when Instagram can't load a collaborator (error 2207018, "cannot be accessed": a private profile or a wrong handle), that person is tagged instead; when the tag fails too, they're left out. The post goes on in both cases, the queue log says who, and the ledger entry has `tagged_instead` / `left_out`.
- A hand-made collaborator list is only stored when it differs from what the options give, so changing the defaults reaches every post that wasn't changed by hand.
- **Queue N posts** (every picked clip not posted yet) or **Queue this post**:
  - A dialog shows every post that will be sent. *Queue and start* is the OK.
  - The posts then go out one after another: GPU copy, upload, publish, then the pause between posts (minutes, default 2).
  - Editing a post that is still waiting in the queue (cover, caption, options, picture, trim, the caption template) updates what it will send, with a toast. The post being uploaded keeps what it had.
  - *Pause* stops after the current post, and a failure or the 24 h limit (`content_publishing_limit`, checked before each post) also pauses it.
  - Failed posts can be queued again. *Remove queued* takes the waiting posts out, so they can be changed and queued again. **Clear queue** (red, after a confirmation) stops the queue and empties it, history included; a post uploading at that moment finishes, and published reels stay on Instagram.
  - `work/queue.json` is saved on every change. After a restart the app asks before resuming.

**New project defaults:** a MANUAL trial reel, not on the main grid, no collaborators, nobody tagged. Each project and each clip can change them.

### How the video work is done (NVIDIA GPU path)
- **Preview:** GStreamer `playbin3` decodes the proxy, then OpenGL runs `uploads/doctor.py`'s GLSL shader on each frame. The frame goes to GTK as a texture.
  - Slider changes only update shader uniforms, so they show on the next frame; while paused, the frame is decoded again (~30 ms).
  - The untouched branch for compare comes from a `tee`. Both branches must always get frames: a `valve` or a dropping probe there stalls the pause.
- **Upload copy** (`uploads/copies.py`):
  - **NVDEC** decode, then crop if any, then OpenGL rotate, scale to ≤1920 px and the **same shader**, then **NVENC** H.264 High (VBR 14 Mbps, 20 peak, GOP 60), AAC 128k 48 kHz.
  - Then an ffmpeg stream-copy remux: faststart, no edit lists, no metadata.
  - A minute of 4K takes about 20 s, and a trim is a frame-accurate seek in the same pipeline.
  - Loudness: ffmpeg's EBU R128 meter measures, and a single gain reaches −14 LUFS (true peak ≤ −1 dBTP).
- GStreamer ignores the MP4 rotation flag here, so the rotation comes from ffprobe (`glvideoflip`). The source's tags are dropped before the encoder, so the copy carries no rotation flag that would rotate it a second time.
- **Proxies** (`work/proxies/<stem>.mp4`: upright H.264, long side 1280, a keyframe every 15 frames, ~5 s per clip with CUDA).
  - They exist because the 4K originals have a keyframe every ~8 s, so seeking them is slow.
  - They can be deleted at any time.
- ffmpeg (the one on `PATH`, with HEVC decoding and libx264) is used for proxies, the frames strip, auto light and the remux. GStreamer, NVDEC/NVENC and GL do the rest.
- Python only moves finished frames to GTK, about 30 fps at a third of one core. The slow part of the first version was starting ffmpeg (through the toolbox) for every preview frame.

### Where things are saved
| | |
|---|---|
| `projects/<name>.json` | the project: folder, event name, tag folders, video folders, people.json, export root (for drops), events.json and event key (tag names), posting account, caption template and its @words (`tokens`), picked clips, upload defaults (`upload`), picture defaults (`doctor`), last tab and clip (`ui`) |
| `work/clips/<stem>.json` | what was changed for one clip: `caption`, `collaborators`, `upload`, `doctor`, `trim` [start, end] s, `cover` s, `cover_crop` [x, y, size] (the cover's zoom, fractions of the post frame). A missing key means "use the project's". |
| `work/proxies/<stem>.mp4` | preview proxies |
| `work/thumbs/raw/<stem>.jpg` | middle-frame thumbnails (keyframe nearest the middle, ~0.7 s each, made in the background) |
| `work/thumbs/post/<stem>-<hash>.png` | post thumbnails: settings + crop at the cover frame; the hash follows the settings |
| `work/history/<stem>.json` | undo history of each clip's picture settings |
| `work/queue.json` | the upload queue with each post's confirmed plan |
| `work/ui.json` | the last project |
| `work/copies/<stem>-<hash>.mp4` | upload copies; the hash covers picture settings, trim and loudness |
| `work/covers/<stem>.jpg` | the last zoomed cover image made for a clip |
| `work/ledger.jsonl` | every upload attempt and publish; deleted posts as `{"clip", "deleted_media_id"}` (written by *Mark as not posted…*) |
| `dance_tagger/tools/events.json` | tag names (`labels`), shared with the export |

The tags and people.json are only read.


## Instagram API: the facts that shape the design
From Meta's reference for `POST /<IG_USER_ID>/media` (Graph API v25.0, checked 2026-10-05):
https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media

- **Publishing takes two steps:**
  1. Create a container (`media_type=REELS`) with either a `video_url` that Meta can fetch from a **public server**, or `upload_type=resumable` to upload the file yourself.
  2. Poll the container until its status is `FINISHED`, then `POST /<IG_USER_ID>/media_publish` with `creation_id`.
- **`collaborators`:** "up to 3 instagram usernames". Each collaborator gets an invite and must accept it. (Some third-party docs say 5; Meta's reference says 3.)
- **`trial_params`:** `{"graduation_strategy": "MANUAL" | "SS_PERFORMANCE"}` publishes the reel as a **trial reel**.
  - `MANUAL`: it stays a trial until it is graduated in the app.
  - `SS_PERFORMANCE`: Meta graduates it automatically if it does well with non-followers.
  - Some third-party articles claim the API can't do trials. Meta's reference does list this parameter, so test it on one video first.
- **Other fields:**
  - `caption`: up to 2200 characters, 30 hashtags, 20 @mentions.
  - `share_to_feed`, `cover_url` or `thumb_offset` (ms), `audio_name` (can be renamed only once), `user_tags` (`[{username}]`), `location_id`.
- **Video specs for Reels:**
  - MP4/MOV with the moov atom at the front, HEVC or H.264, closed GOP, 4:2:0.
  - 23–60 fps.
  - **at most 1920 px horizontally**
  - **at most 25 Mbps**
  - **at most 300 MB**
  - AAC audio, 48 kHz max, 128 kbps.
  - 3 s to 15 min long.
  - **So no export file can be uploaded as is.** Each one needs an upload copy: scaled to fit 1920 px, H.264 or HEVC at 25 Mbps or less (8-bit is the safe choice), AAC 128k 48 kHz, faststart, rotation applied. At about 15 Mbps a 184 s clip is about 345 MB, so long clips need a lower bitrate to stay under 300 MB.
- **Limits:** "400 containers within a rolling 24 hour period" per account. There is also a cap on published posts per day; read it from `GET /<IG_USER_ID>/content_publishing_limit` before each batch.
- **Account and permissions:**
  - The account must be an Instagram **professional** account (Business or Creator).
  - It needs a Meta app with `instagram_basic` + `instagram_content_publish` (+ `pages_read_engagement`) through Facebook Login, linked to a Facebook Page.
  - Or the "Instagram API with Instagram Login" flavour (graph.instagram.com, scopes `instagram_business_basic` + `instagram_business_content_publish`), which needs no Facebook Page. Decide which to use.
- **Public video URLs:** a small server can serve files publicly (see `server/`), for example a temporary, unguessable route for the upload copies. Or use the resumable upload and skip public URLs altogether.

### More limits (Meta's content publishing guide, checked 2026-10-05)
https://developers.facebook.com/docs/instagram-platform/content-publishing/
- **100 API-published posts per rolling 24 h** per account (carousels count as one). This sits next to the 400 containers per 24 h.
- **Containers expire after 24 h**, so create them only shortly before publishing.
- **Not supported through the API:**
  - filters, shopping tags, and alt text on Reels
  - licensed music: `audio_name` only renames the clip's own audio
  - text overlays, stickers, and edits (they must be baked into the video file)
- **Media must be publicly reachable** when the container is created (`video_url`), unless the resumable upload is used. The resumable upload goes to `https://rupload.facebook.com/ig-api-upload/v25.0/<IG_CONTAINER_ID>`.
- **Account types:**
  - Meta says the Instagram Login flavour works for "businesses and creators" and needs **no Facebook Page**.
  - Some third-party guides say Creator accounts can't publish, or that Reels are limited to 90 s. That contradicts Meta's own reference (3 s to 15 min), so test it.
  - Whether `trial_params` really works is also disputed by third parties (one says "not exposed as of June 2026", others use it). Test it on one clip.


## What the first real posts showed
It was made with `tools/make_copy.py` and `tools/publish.py`, and recorded in `work/ledger.jsonl`.
- **An Instagram Login token can't upload bytes:**
  - `upload_type=resumable` fails with "The parameter video_url is required".
  - Direct upload needs the **Facebook Login** flavour: the Instagram account is linked to a Facebook Page , and the token is `FB_ACCESS_TOKEN` in the secrets file.
- **Upload with the Page access token,** taken from `/me/accounts?fields=access_token`.
  - With the user token, rupload answers `ProcessingFailedError` and receives 0 bytes.
- **The first upload right after creating a container fails.**
  - Sometimes a retry on the same container after about 10 s works.
  - Sometimes the failed attempt kills the container: later uploads answer "The ig container is not in the status to upload a video", and `video_status` shows `FILE_NOT_FOUND`.
  - `publish.py` waits 20 s before each attempt, which so far works on the first try. If the container is dead, it makes a new one (up to 3).
- **`status_code` FINISHED can be a lie:** a container that never got the file still says FINISHED. `publish.py` checks `video_status.uploading_phase.bytes_transferred == file size` before publishing.
- **What the API shows after publishing:**
  - `GET /<media>/collaborators` shows each invite and its status.
  - There is no `trial_params` field on published media, so check the trial state in the app.
- **Expiry:**
  - The Graph API Explorer token is short-lived (about 1 h).
  - Extend it in the Access Token Tool (about 60 days).
  - A Page token taken from a long-lived user token does not expire.
- **The trial setting was ignored.**
  - The first post went out as a normal reel, and the owner deleted it.
  - Metricool's help says trial reels need **at least 1,000 followers**. That is wrong: the owner has posted trial reels from this account by hand.
  - It also says trial reels **can't have collaborators**. That is the likely cause, but it is not proven yet. The test would be one clip with `trial_params` and no collaborators.
  - A second test with a collaborator and `trial_params` came out as a normal reel too.
- **Hiding from the main grid:** `share_to_feed=false` (`publish.py --no-grid`) puts the reel only in the Reels tab of the profile. The published media then shows `is_shared_to_feed: false`.
- The Explorer already defaults to v26.0, and rupload URIs come back as v26.0; the code calls v25.0.


## Code
```
uploader.py               launcher
uploads/
  project.py              Project (projects/*.json, for_folder()), Clip, per-clip state, picked clips, undo history, tag labels
  caption.py              @words (tokens) and their kinds, fill(), check() against Meta's limits
  doctor.py               picture settings, the GLSL shader, uniforms(), crop_box(), auto_light()
  gpu.py                  GStreamer GL chain, shader setup, stills (cropped, scaled)
  copies.py               GPU upload copies, loudness, remux, spec check
  thumbs.py               thumbnail cache (raw middle frames, post frames) with worker threads
  plan.py                 the snapshot of one post (what is sent), summaries for the dialogs
  queue.py                the upload queue (work/queue.json), one post after another
  ff.py                   ffmpeg/ffprobe: proxies, frames strip, signalstats
  links.py                dropped file/link/URL -> clip
  api.py                  Graph API (Facebook Login): publish_reel(), quota(), ledger, token expiry
  gui/app.py              window, the four tabs, Proxies queue, drops, keys, pop-out
  gui/clips_page.py, edit_page.py, texts_page.py, upload_page.py    the tabs
  gui/viewer.py           Engine (playbin3 + GL shader), Canvas (zoom/compare/crop), Timeline, Stage, MiniPlayer
  gui/grid.py             thumbnail tiles and stores shared by the grids and the filmstrip
  gui/picture_panel.py, scopes.py, post_panel.py, widgets.py
tools/
  smoke_test.py           GUI test on throwaway state; publishing is faked (see CLAUDE.md)
  make_copy.py            CLI: upload copies
  publish.py              CLI: publish one copy (--no-grid, --thumb-ms, --trial, --collab)
  check_token.py          Instagram Login token check (the old flavour)
```


## License

MIT
