# Flux — Product Requirements Document

## Overview

Flux is a desktop file converter application for general consumers. It provides a simple, offline-first interface for converting between common image formats (JPG, PNG, WebP, ICO, AVIF, GIF and HEIC/HEIF), and — since Phase 2.1 — for converting video into MP4, still frames and animated GIF. Phase 2.2 widens the video matrix to WebM, MKV, MOV and AVI, and adds audio extraction from clips; Phase 2.5 completes that set with AIFF and Opus. Conversion itself runs entirely offline — the only network traffic is the optional in-app update check — and the app is packaged as a native Windows installer.

Phase 3 adds a third family of inputs, **documents**. Markdown shipped in 3.0 (to HTML and plain text); PDF and Markdown → PDF are subphases 3.1 and 3.2; 3.3 widens the family to HTML and DOCX input and a per-page output list (see Phase 3 below).

**Tech Stack**: Python + pywebview (desktop shell), Vue 3 + Tailwind CSS (frontend, in `src/flux/frontend`), Pillow + pillow-heif (image conversion), a vendored ffmpeg sidecar binary (video conversion, `vendor/ffmpeg.exe`, shipped beside `flux.exe` by the installer), pypdfium2 + mistune + markdownify + mammoth (document conversion, Phase 3), PyInstaller + Inno Setup (packaging).

## Goals

- Provide a clean, CloudConvert-inspired UI (crimson-red + black theme with light/dark toggle) for file conversion
- Support all seven image formats in both directions (Phase 1.1 + 1.3): JPG, PNG, WebP, ICO, AVIF, GIF, HEIC
- Convert video: video containers to MP4, WebM, MKV, MOV and AVI, video to still frames, clips to animated GIF, and clips to MP3, WAV, AIFF or Opus audio (Phase 2.1 + 2.2 + 2.5, capability-gated on ffmpeg)
- Convert documents: Markdown to HTML and plain text (Phase 3.0), then PDF to text and to images, and Markdown to PDF (Phase 3.1 + 3.2), then HTML and DOCX back to Markdown and one image per PDF page (Phase 3.3) — read locally, never uploaded
- Work fully offline — no CDN dependencies, Vue vendored locally, Tailwind compiled via standalone CLI
- Distribute via a single Windows installer (Inno Setup) built with PyInstaller
- Keep conversion operations off the UI thread with progress reporting
- Publish a project site showing what the app does, its release history and its recent activity, kept current automatically from GitHub (Phase 1.2 — **Done** — #67: generated at build time from the release, the registry and `pyproject.toml`, rebuilt on every release)

## Subphase status

The research plan (§5 of `research/phase2-video-mobile/REPORT.md`) splits the
video work into the subphases below. Status is the whole list, so "what is left"
has one answer rather than a hint in Non-Goals.

**Phase 2 — video and audio (shipped in v0.6.0)**

| Subphase | Scope | Status |
| --- | --- | --- |
| 2.0 Foundations | Converter plumbing, capability gating, packaging, licence posture, persistent state | **Done** |
| 2.1 MP4 only | Video → MP4, still frames, animated GIF, GIF as a video input | **Done** |
| 2.2 Containers and audio | WebM/MKV/MOV/AVI, MP3/WAV extraction, audio ring | **Done** |
| 2.3 AV1 | AV1 output on the existing containers | **Done** |
| 2.4 HEVC/H.265 | H.265 output, software path | **Done** (hardware encoders deferred) |
| 2.5 Audio formats | AIFF and Opus output alongside MP3/WAV | **Done** |

The report's sixth subphase — the smartphone PWA — is **out of scope for this
implementation**. It needs its own build and deploy pipeline and shares nothing
with the desktop packaging, so it is tracked separately in #42 rather than
gating a desktop release.

**Phase 3 — documents (shipped in v0.7.0)**

Split by what the work actually is, not by file extension: 3.0 makes documents
a family, 3.1 parses, 3.2 renders and reconstructs structure, 3.3 widens the
inputs and lets one input own many outputs. The dependency research behind the
split is in `research/phase3-documents/REPORT.md` (and `REPORT-docx.md` for
3.3's DOCX survey); the choices are argued in DECISIONS 2026-12-12 and
2026-12-23.

| Subphase | Scope | Status |
| --- | --- | --- |
| 3.0 The family, with Markdown | `DocumentConverter`, `mistune`, capability gating, derived rings, packaging pin, md → HTML/TXT | **Done** — #48 |
| 3.1 PDF in | PDF → TXT; PDF → any image format; `pypdfium2` | **Done** — #49 |
| 3.2 Rendering and structure | md → PDF through WebView2's print engine; PDF → MD with inferred structure | **Done** — #50 (print path needs a manual desktop check) |
| 3.3 Widening | HTML/DOCX input → MD; one input, many outputs (one image per PDF page); DOCX survey | **Done** — #51 |
| 3.4 Code blocks | Pygments highlighting with light/dark/print CSS and a language chip; Mermaid fences → inline SVG through the hidden WebView2 window, source fallback | **Done** — #68 |

## Phase 1.1 — Format support

`image_converter.INPUT_FORMATS` / `OUTPUT_FORMATS` are the single source of truth.
The frontend derives its input→target matrix from `getSupportedFormats()` rather
than keeping its own table, so a format cannot be offered in the UI unless the
backend can actually write it.

| Format | Notes |
|--------|-------|
| JPG | Flattens transparency onto white. Quality and subsampling options. |
| PNG | Lossless; transparency preserved. |
| WebP | Lossy/lossless; transparency preserved. Quality and method options. |
| ICO | Writes 16/32/48/256 frames at once, square-padded with transparency, clamped to what the source can supply. |
| AVIF | libavif, built into Pillow ≥ 11.3 — no extra dependency. Quality and speed options; ICC/XMP carried through. |
| GIF | Palette reduction with a working dither control. Animated sources keep every frame, per-frame duration and disposal. |

Deliberate limits:

- Converting an image to the format it is already in is not offered.
- Animated sources collapse to their first frame for every non-GIF target; only
  GIF output preserves animation.
- GIF transparency is binary (one transparent palette index) — partial alpha is
  cut at a threshold.
- AVIF is encoded 8-bit by Pillow, so HDR *colour profiles* survive but 10-bit
  HDR encoding is not reachable.

## Phase 1.3 — HEIF/HEIC support

Extends the format matrix to seven formats (42 cross-pairs) by adding HEIC/HEIF
— the container iPhone and Android camera apps produce. `.heic` and `.heif` are
the same container and both are accepted as inputs; `heic` is the single
canonical output (following the `jpeg`/`jpg` precedent).

| Format | Notes |
|--------|-------|
| HEIC | HEVC/AV1-coded container via pillow-heif. Quality option; transparency and ICC preserved. `.heif` accepted as input alias. |

Unlike AVIF, HEIF requires a second runtime dependency: **pillow-heif 1.8.1**
(2.32 MB footprint) registers a Pillow opener for `.heic`/`.heif`. The format
is capability-gated exactly like AVIF — a build without the dependency simply
does not offer the target.

Deliberate limits:

- HEIF's lossy coding is H.265/HEVC-based and roughly JPEG-comparable at the
  same quality level; quality defaults to 90 (matching JPEG/WebP, not AVIF's 80).
- Multi-image HEIF sources (bursts) collapse to the first frame for non-GIF
  targets, per the existing animation rule.
- SVG was considered for this phase and excluded — both rasterizers
  (cairosvg, svglib) require cairo, which is unavailable on the build host, and
  raster→SVG output is a potrace-class tracing feature, not a converter feature.

## Phase 2.0 — Foundations

The groundwork the video work needed, most of it invisible to users: the
converter interface and registry were already able to take a second backend, so
this phase added the ffmpeg locator, the progress/cancel plumbing and the
packaging and licence posture that shipping a third-party binary requires.

- **Converter plumbing** — `FFmpegVideoConverter` against the existing
  `BaseConverter`; one shared `run_ffmpeg()` process pump (stdout drain,
  `out_time` progress, `q` → CTRL_BREAK → tree-kill cancel) reused by every
  ffmpeg caller.
- **Capability gating** — the format matrix is derived from `-encoders` (and
  later `-muxers`) rather than hardcoded, so a build without a codec simply
  offers fewer formats.
- **Packaging** — PyInstaller moved from one-file to **onedir**, and the
  `ffmpeg.exe` sidecar ships as an Inno Setup sibling of `flux.exe` rather than
  inside the Python payload. The portable download is the zipped onedir folder.
- **Licence posture** — GPLv3 sidecar accepted with no linking (argv + pipes);
  corresponding-source written offer in the README and `vendor/README.md`;
  `LICENSE-ffmpeg.txt` installed beside the binary; MIT project licence shown
  by the installer; no EULA, so no reverse-engineering clause conflicts with
  the GPL's aggregate-distribution condition.
- **Persistent state** — WebView2 runs non-private with a per-user profile, so
  the chosen output folder, theme and acknowledged release survive a restart.

Acceptance criteria are listed with the other phases at the end of this
document.

## Phase 2.1 — Video conversion

Adds video as an input family and MP4 as an output, driven by a vendored
ffmpeg sidecar (`vendor/ffmpeg.exe`, gyan.dev essentials 9.0.2). The
input→target matrix is still derived entirely from the registry — a video
row offers MP4 plus every still target (the first frame is extracted and
run through the ordinary Pillow pipeline); a GIF row offers every image
target plus MP4, because a GIF is an animation and the video converter
reads it.

| Conversion | Notes |
|--------|-------|
| Video → MP4 | H.264 first (`libx264`, falling back to `libvpx-vp9` by availability), CRF mapped per codec from the quality slider, AAC audio, `+faststart`. |
| Video → stills | First frame extracted to a temp PNG, then the normal image pipeline; the temp file is always cleaned up. |
| Video → GIF | Full animation through ffmpeg's palette chain (`palettegen`/`paletteuse`, fps 15, width capped at 480px), `-loop 0`. |
| GIF → MP4 | GIF accepted as a video input of the video converter. |

Deliberate limits:

- MP4 was the only video **output** in Phase 2.1; Phase 2.2 adds WebM,
  MKV, MOV, AVI and MP3/WAV extraction (see below).
- Image → MP4 is not offered: a one-frame clip is a worse still image, and
  nothing sensible plays it as a video.
- Everything video is capability-gated: without a capable ffmpeg build the
  converter registers nothing, the matrix has no video rows, and the app is
  exactly the image-only converter it was before.
- GIF appears in **both** rings of the format donut (image and video), since
  the same pair — gif → mp4, clip → gif — is a video conversion, while
  still → gif remains an image one; the grouping ships from the backend in
  `getSupportedFormats().rings`.
- The installer ships `ffmpeg.exe` beside `flux.exe` in `{app}`, the same
  directory `locate_ffmpeg` probes in a frozen build, so installed copies get
  the full video/audio matrix. The portable download is the zipped onedir
  folder and is image-only unless the optional `ffmpeg.exe` release asset is
  copied next to the unzipped `flux.exe` (documented in the README).
- LZMA2 solid compression brings the 105 MB binary down to roughly 30 MiB
  inside the setup; `release.yml` measures the real artifact and fails the
  release if it reaches the 100 MB cap rather than trusting that estimate.


## Phase 2.2 — Video containers and audio extraction

Widens the video matrix from MP4 alone to five containers, and adds MP3/WAV
audio extraction from clips. The registry still derives every row from the
converters: a video row offers every video target except itself, every audio
target, and every still target; a still row never sees a video or audio
target. Outputs are capability-gated **per container and per encoder**, so a
build without `libopus` hides WebM/MKV while keeping MP4/MOV/AVI.

| Conversion | Notes |
|--------|-------|
| Video → MP4 | H.264 first (`libx264`, falling back to `libvpx-vp9`), AAC, `+faststart`. |
| Video → WebM | VP9 (`libvpx-vp9`, `-b:v 0 -deadline good -cpu-used 4`), Opus. |
| Video → MKV | Same codec preference as MP4, Opus. |
| Video → MOV | Same as MP4 but deliberately **without** `+faststart`. |
| Video → AVI | Same codec preference as MP4, AAC, `-reserve_index_space`. |
| Video → MP3 | `-vn -c:a libmp3lame -q:a {0..9} -write_xing 0 -id3v2_version 0`. |
| Video → WAV | `-vn -c:a pcm_s16le` (uncompressed; no quality mapping). |

The quality slider stays a single 0–100 "quality" control and is mapped per
encoder: x264 CRF 18–28, VP9 CRF 10–40, libmp3lame `-q:a` 0–9. The MP3 default
is LAME's high-quality VBR tier (2), not the middle of the slider.

Deliberate limits:

- Audio extraction reads only the video containers. A still has no audio
  stream, so MP3/WAV never appear on an image row (GIF included).
- A container is offered only when **both** halves are available: its video
  encoder *and* the audio codec its muxer is paired with. Advertising WebM
  without `libopus` would promise a file ffmpeg cannot finish.
- Codec choice is a second, narrower gate inside an offered container:
  `supported_output_codecs` lists only the codecs this build can encode, so a
  build without `libx265` simply does not offer HEVC. *Which* codec such a
  build writes depends on what it does carry — MP4 is H.264 where `libx264`
  exists, and VP9 or AV1 on a build that has those instead. See Phase 2.3/2.4
  below.
- MOV and AVI are desktop deliverables: they are dead ends for browsers, so
  the PWA subphase (#42) must not advertise them as web-playable.
- WAV inherits the 4 GiB RIFF ceiling (RF64 is not enabled).
- The AVI index reserve is 64 KiB per stream, not the research table's 16M.
  On ffmpeg 9.0.2 a 16 MiB reserve sits inside each AVI `strl` and pushes the
  second stream past the demuxer's header window: the audio stream silently
  disappears and `-v error` reports a JUNK-tag parsing notice. The OpenDML
  superindex costs ~16 bytes/GiB, so 64 KiB covers a 4 TiB file and decodes
  cleanly (DECISIONS 2026-11-01).
- Everything remains capability-gated: a build without ffmpeg is image-only,
  and the whole suite still runs with no binary at all.

## Phase 2.3 and 2.4 — AV1 and HEVC as codec choices

A codec is a property of the stream, not of the file: MP4, MKV, MOV and WebM
all outlive the codec inside them. So neither subphase adds a target to the
matrix. The container stays the target and the **codec becomes an option
inside it** — a segmented picker in the options bar, beside Quality — which
leaves the input→target matrix and the format donut exactly as Phase 2.2 left
them (DECISIONS 2026-12-08).

| Subphase | Scope | Status |
| --- | --- | --- |
| **2.3 — AV1** | AV1 in MP4/MKV/WebM. `libsvtav1` preferred where the build carries it, `libaom-av1` in the shipped one (`-crf 30-50 -b:v 0 -row-mt 1 -cpu-used 6`). Slider maps onto AV1's own 30–50 window. | **Done** |
| **2.4 — HEVC/H.265** | H.265 via `libx265` (`-preset medium -crf 18-30`, `-x265-params log-level=error`) in MP4/MKV/MOV, tagged `hvc1` in the two ISO-BMFF containers so QuickTime will play it. Slider maps onto 18–30. | **Done** |

Which codecs each container offers, in preference order. The first entry is
the container's own default, which is what the picker's **Default** resolves to;
Default itself sends no codec, so each container keeps its own:

| Container | Codecs | Why this set |
| --- | --- | --- |
| MP4 | H.264, VP9, AV1, HEVC | The universal container; carries all four legally. |
| MKV | H.264, VP9, AV1, HEVC | Matroska carries anything. |
| MOV | H.264, HEVC | QuickTime has no AV1 decoder. |
| WebM | VP9, AV1 | The WebM spec's own codec set. |
| AVI | H.264 | No real-world pairing for anything else. |

Deliberate limits:

- **Software encoders only.** Hardware HEVC (`hevc_nvenc`/`_qsv`/`_amf`) and
  hardware AV1 are compiled into the shipped build but their availability is a
  per-machine runtime property, not a build one — gating them would need a real
  encode probe at startup for a path that cannot be verified on user hardware.
  The report's "hardware may be the better 2.4 story" stays a future ADR.
- **AV1 is slow here.** The shipped gyan build has no `libsvtav1`, so AV1 runs
  through `libaom-av1` at its fastest good-quality speed (6): measured ~5.8 s
  for 3 s of 720p, against ~2 s for `libx265`. A build carrying `libsvtav1`
  picks it by preference with no code change.
- An unavailable codec is an **error, not a fallback**: asking for HEVC in WebM
  fails with "HEVC is not available for webm in this build" instead of quietly
  writing H.264, which the user could not detect afterwards.
- The picker only appears when the pending rows leave a real choice. Its
  untouched state is **Default**, which sends no codec at all — so a batch that
  mixes containers keeps each one's own default (MP4 H.264, WebM VP9) instead
  of having the intersection's first entry pushed onto all of them. A mixed
  batch offers only the **intersection** of codecs: an MP4 + MOV batch offers
  H.264 and HEVC, plus Default.
- HEVC remains licence-sensitive and desktop-oriented; browsers are
  hardware-conditional outside Apple platforms, so the PWA (#42) must not
  advertise it.

## Phase 2.5 — AIFF and Opus audio

Widens audio extraction from two targets to four. Both additions were containers
the app's own converter could already write structurally — the same `-vn` drop,
the same shared ffmpeg pump — so this was two more rows in the audio tables
rather than a new converter. Verified against the shipped binary before the
command lines were written: `pcm_s16be` with the `aiff` muxer, and `libopus`
with the `opus` (Ogg Opus) muxer.

| Conversion | Notes |
| --- | --- |
| Video → AIFF | `-vn -c:a pcm_s16be`, uncompressed big-endian PCM — the Apple counterpart of WAV. No quality mapping, same as WAV. |
| Video → Opus | `-vn -c:a libopus -b:a {64..192}k`, Ogg Opus in a `.opus` file. 48 kHz, lossy, so the slider maps to a bitrate rather than a quality index. |

Deliberate limits:

- **Gating follows the audio pattern that already existed**: an output is
  offered only when its *encoder* and its *muxer* are both in the probes, so a
  build with `libopus` but no `opus` muxer does not offer `.opus`. `.opus` is
  Ogg Opus and its muxer is named `opus`, not `ogg` — `ogg` would write a
  `.ogg` file under a `.opus` name.
- **Two different quality units.** MP3 keeps libmp3lame's `-q:a` 0–9; Opus takes
  `-b:a` and gets its own `opus_bitrate()` mapping, 64k–192k, with the untouched
  default at 128k (the bitrate the video path already pairs with Opus, and the
  middle of the window). AIFF ignores the slider entirely, like WAV.
- **AIFF inherits the 4 GiB size-field ceiling**, same class of limit as WAV's
  RIFF ceiling (AIFF-C or RF64 would be needed beyond it).
- **Outputs only.** The audio converter still reads `VIDEO_INPUT_FORMATS`, so
  this added targets, not an audio *input* family — an `.mp3 → .opus`
  conversion is still not possible. Widening inputs is its own decision.
- The formats join the existing **audio ring** of the donut; the input→target
  matrix needed no new rule, because a video row already offers every audio
  target.
- Parity lists were updated in the same change: the `useFlux.js` dev mock
  (outputs, kinds, rings), `TARGET_PREFERENCE` in `main.js`, and the assertions
  in `tests/test_formats.py`. No `window.py` change was needed — the native
  picker lists *inputs*, and these are outputs.

## Phase 3.0 — Document conversion

A third input family beside images and video: **documents**. Markdown and PDF
first, because they are the two text formats a general consumer actually has on
disk and the only two with a clean, permissively-licensed path to a working
converter.

The phase is split by what the work is rather than by extension: 3.0 makes
documents a family, 3.1 parses them, 3.2 renders and reconstructs them, 3.3
widens the inputs and the output contract.

| Conversion | Subphase | Notes |
| --- | --- | --- |
| Markdown → HTML | **3.0** | `mistune` with its table, strikethrough, task-list and footnote plugins; written as a self-contained file with the CSS inlined |
| Markdown → TXT | **3.0** | The same parse walked for text nodes — no second renderer, no second dependency |
| PDF → TXT | **3.1** | `pypdfium2` text page in reading order, one blank line between pages | 
| PDF → images | **3.1** | `page.render(scale=2)` → Pillow → the existing image pipeline; an A4 page is ~1190×1684. One file per page since 3.3 |
| Markdown → PDF | 3.2 | WebView2's own `PrintToPdfAsync`; the zero-dependency route (below) |
| PDF → Markdown | 3.2 | Text *plus* inferred structure — headings, lists and emphasis recovered from font size and geometry |
| HTML → Markdown | 3.3 | `markdownify` over the document body; pipe tables, fenced code and task lists kept |
| DOCX → Markdown | 3.3 | `mammoth` maps Word's styles to HTML, the HTML reader turns that into Markdown; 0.16 MB, pure Python |

### Phase 3.0 — The document family, with Markdown

The groundwork plus the first real conversions, because the groundwork alone is
not a thing anyone can use: a converter that declares no formats cannot
register, is unreachable from the matrix, and leaves the donut's third ring
empty. So 3.0 ships the family **and** the Markdown half of it, and PDF arrives
in 3.1 with the dependency it needs.

- **One dependency, not two** — `mistune` (BSD-3) is all 3.0 adds. `pypdfium2`
  is deliberately **deferred to 3.1**: until a PDF conversion exists nothing
  imports it, and a shipped-but-unimported 8.14 MB library (7.5 MB of it
  `pdfium.dll`) would be exactly the speculative weight this project avoids.
  Both are permissive and both are *imported into the process*, which is why
  AGPL `PyMuPDF` (60 MB) stays rejected while GPL `ffmpeg` remains acceptable as
  a subprocess (DECISIONS 2026-12-12).
- **Measured, not estimated: the whole Markdown slice costs 42 KB** in the
  frozen bundle — 26 modules, 144 KB of source, compressed into the PYZ archive
  at PyInstaller's zlib level (0.06% of the 71.55 MiB payload). It keeps the
  app's download indistinguishable from v0.6.0's.
- **Capability gating stays the rule** — the formats exist only when the
  renderer is installed, so a build without it is the image/video app it was,
  and the whole suite still runs without it. The gate answers with
  `importlib.util.find_spec`, so availability is known **without importing the
  library**; the import happens inside the renderers, on the first document
  conversion. Pinned by a subprocess test that checks `sys.modules` after the
  app's entry point is imported.
- **A third donut ring, derived.** `supported_output_rings` started from a
  literal `{"image": [], "video": []}`, which no third family could ever join;
  the ring set now comes from the kinds of the converters actually registered,
  and the donut, `TARGET_PREFERENCE`, the `useFlux.js` mock and `check-donut.js`
  follow it to four rings.
- **The native picker** gains `*.md;*.markdown`, pinned against the converters
  by `tests/test_formats.py` like the other two entries.
- **Packaging needed no spec change** — `pyinstaller-hooks-contrib` already
  ships `hook-mistune`, which collects `mistune.plugins` because mistune ≥ 3.0
  loads them indirectly. What is pinned is the property that makes the hook
  reach it: the package must be imported with a **literal statement inside a
  function** (a dynamic import is invisible to PyInstaller's analysis), and it
  must not be imported at module scope.
- **Deliberate limit: no options.** HTML and TXT are lossless, so the quality
  slider stays hidden for both — `LOSSY_TARGETS` does not name them.

Deliberate limits:

- **Raw HTML in a Markdown file is escaped, not passed through.** `mistune`
  passes `<script>` and `<img onerror=...>` through by default (verified — both
  survived into the output), which is correct for a general renderer and
  unacceptable here: Flux *is* a WebView, and a converted document loaded in-app
  would be script execution in a window with `FluxAPI` bound. HTML output shows
  the raw tags as text; TXT output drops them, because they are markup rather
  than prose. No converted document is ever loaded into the app's own webview.
- **Text output is a reconstruction, not a round-trip.** Table rows come back as
  pipe-separated lines and list items as lines; nothing survives that has no
  text form. That is the honest shape of "plain text", and 3.2 is where
  structure gets rebuilt in the other direction.
- **`.md` and `.markdown` only.** PDF, DOCX and everything else is 3.1 onward;
  a `.txt` input is refused rather than guessed at.

### Phase 3.1 — PDF in

One parser, two conversions, no rendering engine. PDF is read with `pypdfium2`
and written as text, or rasterised into the image pipeline. `pypdfium2` joins
`pyproject.toml` here, with `hook-pypdfium2_raw` collecting `pdfium.dll` — the
one packaging change the family deferred, verified on a real build.

| Conversion | Notes |
| --- | --- |
| PDF → TXT | `textpage.get_text_range()` per page, joined in page order with one blank line between pages. Deliberately plain: no headings or paragraphs are invented here — that is the Markdown reconstruction's job, and mixing the two would make a "text" output full of guessed structure. |
| PDF → image | Each page drawn at scale 2 (~144 DPI, so an A4 page is ~1190×1684) and handed to the ordinary Pillow pipeline, so **every** image target works — the same shape as video → stills, including its temp-file cleanup. One file per page since 3.3 (see below). |

Deliberate limits:

- **`txt` has two producers and one writer.** The registry allows a single
  converter per output format, so the family is split by *output* rather than by
  input: `MarkdownConverter` writes HTML from Markdown, `PlainTextConverter`
  writes TXT from Markdown or a PDF. The user-facing matrix is unchanged — a
  `.md` row still offers both — and it keeps the "one writer" rule intact
  instead of weakening it for one format (DECISIONS 2026-12-12).
- **One input row owns a list of outputs (since 3.3).** `ConversionResult.outputs`
  is `(input, outputs)` — one entry per input, holding every file it wrote — so
  a 12-page PDF becomes 12 images (`report-page-1.png` …) and all twelve stay on
  the row that produced them. 3.1 shipped first-page-only because one row
  produced exactly one pair; the contract changed once for every family when
  multi-page output arrived (DECISIONS 2026-12-12, revised 2026-12-23), and the
  row UI lists every file a finished row wrote.
- **The document converters never write an image format.** `register()` raises
  on a duplicate output format, so `png` stays the image converter's. PDF
  input works the way video input already does: the **image converter declares
  `pdf` as an input**, rasterises each page, and hands it to its own pipeline —
  so quality, transparency and ICO sizes apply to a page exactly as to a photo.
- **A scanned PDF yields nothing.** Text extraction reads an embedded text
  layer; a scan is pixels. OCR is a separate dependency class (Tesseract) and
  is not in scope — the app must say "no text found", not produce an empty file
  that looks like a successful conversion.
- **Encrypted PDFs are refused**, not silently blanked.
- **No PDF → HTML.** HTML is a rich rendering of *Markdown*; a PDF's text is
  not Markdown, so that pair does not exist in the matrix rather than existing
  and half-working.

### Phase 3.2 — Rendering and structure

The two conversions that need real engineering rather than a library call, and
the only ones whose contract is a *per-element* one: "renders faithfully" is not
testable, so issue #50 fixed a subset of Markdown and every row of it is a test.

| Conversion | How |
| --- | --- |
| Markdown → PDF | The same standalone HTML the HTML target writes — print stylesheet included — printed by WebView2's `PrintToPdfAsync` in a hidden window. **No new dependency.** |
| PDF → Markdown | `pypdfium2` page objects: headings from font size, bold/italic from the font's own name/weight, code from a monospace family, lists from their markers, paragraphs from the gaps between lines |

**Markdown → PDF costs no new dependency**, and the renderer is the engine the
app already ships:

- **It needs a hidden second window.** Navigating the app's own webview to a
  document would destroy the session. `create_window(hidden=True)` costs a
  second WebView2 process in memory, no bytes on disk.
- **`PrintToPdfAsync` is asynchronous** (a .NET `Task`): the print is started on
  the GUI thread and the wait happens on a worker, because blocking the GUI
  thread deadlocks the loop the task needs.
- **The CDP port is not the mechanism.** The `debug=True` remote-debugging port
  that `scripts/ui/check-*.js` drives is drivable by any local process; the
  object-model call avoids it entirely and a packaged build opens no port.
- **The print itself cannot run in CI.** WebView2 will not initialise a control
  headlessly (measured), so the printer is a seam the converter accepts by
  injection. What CI pins is everything around it: the HTML handed over carries
  the print stylesheet and the document's base directory, a printer failure
  reports and leaves no file, and `pdf` disappears from the target list when
  printing is unavailable.

**The print stylesheet is the fidelity contract.** `@media print` sets A4 with
18 mm margins, `print-color-adjust: exact` so header shading and code
backgrounds survive, `white-space: pre-wrap` + `overflow-wrap: anywhere` so a
200-character line wraps instead of clipping, `break-inside: avoid` on rows,
images and code, and `break-after: avoid` on every heading so none is stranded
at the bottom of a page.

**PDF → Markdown is inference, and says so.** What is recovered: `#`–`###` from
font size, paragraphs from the vertical gap, ordered and unordered lists from
their markers, **bold and italic from the font name and weight**, inline code
and fenced code blocks from a monospace family, wrapped lines rejoined and
hyphenated splits healed. What is **not**: `h4`–`h6` (indistinguishable from
body text by size), tables, link URLs, images, footnotes, and multi-column
reading order. Every one of those is documented rather than silently lost.

Deliberate limits:

- **One page size** (A4). No page setup, no headers/footers, no page numbers.
- **Syntax highlighting shipped in 3.4** — code blocks are coloured by Pygments
  in both themes (print forced light) and Mermaid fences render as diagrams;
  the earlier "monospace only, not Pygments" limit is lifted by #68. Unknown
  languages still fall back to plain monospace text.
- **No MathJax/KaTeX** — `$x$` stays literal, because the HTML target's plugin
  set is the same and the two must agree.
- **A code block's leading indentation may flatten** — PDFium's text extraction
  does not preserve leading spaces reliably.
- **No OCR**, no digital signatures, no PDF/A, no encryption on output.

### Phase 3.3 — Widening: HTML and DOCX in, many outputs out

Three changes, all shipped under #51:

- **HTML as an input.** `markdownify` (0.09 MB, MIT) plus BeautifulSoup (0.39
  MB) and soupsieve (0.22 MB) reads an HTML document back into Markdown. Only
  the body is read — the `<head>` carries the title and the stylesheet, neither
  of which is content — and task-list checkboxes get their own converter so a
  `[x]`/`[ ]` list stays one. The probe that decided it round-tripped the
  rendered `tables.md` corpus to a **pipe table intact**, and that is a test.
  The matrix gives the `.html` and `.htm` rows `md` and nothing else: no html
  (a file is never a target of itself), no PDF, no stills.
- **One input row, many outputs.** `ConversionResult.outputs` became
  `(input, outputs)` — one entry per input, holding every file it wrote — and
  `output_paths` is now derived from it. Video, audio and the single-output
  document converters report a one-element list; the image converter is the
  first writer that reports several. A multi-page PDF renders **one image per
  page**, named `report-page-1.png`, `report-page-2.png` …, rendered and
  encoded one page at a time so a long document holds one page's pixels; a
  one-page PDF keeps the plain `report.png` name every other input gets. A
  page that fails takes the earlier pages back: a failed row leaves nothing.
  The bridge sends the groups in `outputs: [{input, outputs: [...]}]` and the
  row UI lists every file a finished row wrote (full path in the tooltip).
- **DOCX input through mammoth.** The survey measured mammoth 0.15 MB + cobble
  0.01 MB (BSD-2, pure Python, no hook needed) against **python-docx + lxml at
  10.14 MB**, and the cheap half was taken: mammoth maps Word's own styles onto
  semantic HTML (headings, bold and italic, bullet and numbered lists, tables)
  and the HTML reader turns that into Markdown, so a `.docx` row converts to
  `md` and nothing else. The table header row is inferred (`mammoth` writes
  `<td>` only, never `<th>`), an empty or corrupt document reports instead of
  writing a blank file, and the reader is gated on mammoth **and** markdownify
  because the second half of the pipeline is markdownify's. A hand-built DOCX
  fixture in `tests/docx_fixture.py` keeps python-docx out of the test suite
  too. `research/phase3-documents/REPORT-docx.md` holds the full measurements.

Deliberate limits:

- **HTML output stays Markdown's.** `html` is written only by
  `MarkdownConverter`; the HTML input lands on the other side of the family,
  so `.html` → `.html` does not exist in the matrix.
- **HTML → TXT and DOCX → TXT are not offered.** Those rows offer `md` only;
  docx2txt (~0.02 MB) is the surveyed route to `docx → txt` if it is ever
  wanted, but a text export is a second walk nobody asked for.
- **DOCX output (`md → docx`) is declined.** It is the one conversion that
  needs python-docx + lxml (10.14 MB) — bigger than everything Phase 3 adds
  together — so it stays a decision for a future subphase, not a free addition.
- **DOCX tables are read best-effort.** The first row becomes the pipe table's
  header, merged cells and nested tables are mammoth's call, and DOCX styles
  outside its default map are dropped rather than guessed.
- **One page size, one still per page.** A PDF's pages are rasterised at the
  same scale 2 and the same ceiling; there is no per-page target format, and
  pages are not collated into a contact sheet.
- **EPUB, ODT and RTF inputs are still out.** They were never surveyed; an
  EPUB is a zip of XHTML and may ride on the HTML reader if it is ever taken.

### Phase 3.4 — Code blocks that look the part (issues #68)

Markdown code blocks already converted faithfully, but plainly: no colour in
any language and a ```` ```mermaid ```` fence came out as raw code. 3.4 adds two
things without changing the format matrix:

- **Syntax highlighting through Pygments.** Pygments 2.21 is a runtime
  dependency (measured 4.97 MB raw / 1.36 MB zlib; the frozen build collects
  `pygments` submodules because lexers and styles load by name at runtime). It
  is capability-gated like the other document libraries - `find_spec`, literal
  in-function imports - and missing Pygments simply renders plain monospace code
  instead of failing a conversion. Unknown languages, including Mermaid, fall
  back to plain escaped text. The exported document ships Pygments' token CSS
  for the light (`default`) and dark (`monokai`) themes, scoped to
  `.code-block`, with `@media print` last repeating the light rules and resetting
  the dark backgrounds so a dark OS theme prints light ink; the fenced language
  token (sanitised to identifier characters) sits in a `data-lang` chip corner
  label.
- **Mermaid fences become inline SVG.** The pinned Mermaid 13.0.0 bundle is
  vendored at `src/flux/assets/mermaid.min.js` (2,661,855 bytes, SHA-256
  `bf855332…71bc5`, MIT; no CDN, per offline-first). At conversion time each
  fence is rendered in both themes through a hidden WebView2 window loading a
  temporary `file://` page - `NavigateToString` refuses documents over 2 MB and
  the bundle is 2.66 MB - with `securityLevel: 'strict'`. The returned SVG is
  sanitised (no script/foreignObject/event handlers/external URLs, deterministic
  namespaced ids so multiple diagrams cannot collide) and inlined as a
  light/dark pair swapped by `prefers-color-scheme` and forced light in print;
  exported HTML/PDF stays script-free. A diagram that fails to parse, a build
  without WebView2, and a window that never loads all fall back to the plain
  Mermaid source block for that diagram; TXT output always keeps the source.

Deliberate limits:

- **Mermaid needs the live WebView2 window.** The renderer is injected into
  `render_html` so the parse and styling are testable headlessly; the real
  render is verified on a desktop and falls back to source elsewhere.
- **Only Mermaid is diagrammed.** Other fence languages are highlighted or
  plain; there is no generic diagram/math engine.

## Non-Goals

- **Audio formats beyond MP3, WAV, AIFF and Opus** (FLAC, M4A, AC-3) — not in
  scope yet; AIFF and Opus are Phase 2.5 above
- **Document editing** — no PDF merge/split/annotate, no markdown authoring,
  conversion only (same rule as images and video)
- **OCR of scanned PDFs** — a scanned page has no text layer, and Tesseract is a
  whole other dependency class; Phase 3.1 refuses rather than emitting nothing
- **A faithful PDF → Markdown round-trip** — 3.2 reconstructs structure
  best-effort from geometry; PDF was never markup
- **DOCX output, EPUB, ODT and RTF** — DOCX input shipped in 3.3 (mammoth,
  0.16 MB); DOCX output needs python-docx + lxml (10.14 MB) and stays declined,
  and EPUB/ODT/RTF were never surveyed and remain unscheduled
- Cloud/online conversion features — app must work fully offline
- macOS/Linux installers in v1.0 — Windows only initially
- Batch folder processing — single/multiple file selection only
- Advanced editing (crop, resize, filters) — conversion only
- Plugin/extension system — fixed converter set per release
- A separate visual identity for the site — it reuses the app's design system
  (DECISIONS 2026-10-02)
- An in-repo `CHANGELOG.md` — GitHub Releases is the single source, surfaced by
  the site (DECISIONS 2026-10-02)

## User Stories / Use Cases

1. **As a general consumer**, I want to drag and drop an image file and convert it to another format so I can use it in applications that don't support the original format.
2. **As a general consumer**, I want to convert multiple files at once so I don't have to repeat the process for each file.
3. **As a general consumer**, I want a simple, beautiful interface that works offline so I can convert files without internet access or privacy concerns.
4. **As a general consumer**, I want to see conversion progress so I know when my files are ready.
5. **As a general consumer**, I want to turn a Markdown note into a PDF I can send someone, and pull the text out of a PDF I was given — without uploading either to a website.
6. **As a general consumer**, I want every page of a PDF turned into its own image, and an HTML page converted back to Markdown, with each file landing on the row it came from.

## Success Criteria

- App launches in under 2 seconds on typical Windows hardware
- Image conversions complete successfully for all supported format pairs
- Installer size stays under 100 MB
- Zero external network calls at runtime, except the user-visible in-app update check/download (GitHub releases). The one component that *could* fetch a URL from a file — ffmpeg, probing a media input by content — is pinned to the local `file` protocol on every input, so a crafted media file cannot make a conversion phone home either
- Previews only read files the user picked or dropped in the current session: the preview bridge is bound to that selection, not just to a suffix allowlist
- Light/dark theme toggle persists across sessions
- No UI freezing during conversions (progress reported via frontend)
- Document conversion is local-only too: a dropped `.md` or `.pdf` is never uploaded, and a converted document is never rendered in the app's own webview
- The project site meets WCAG AA contrast in both themes, with no authenticated
  request issued from the browser

## Phase 1.1 acceptance criteria

- [x] All 6 formats convertible in both directions (30 cross-pairs verified)
- [x] Transparency preserved across conversions (except JPG, which has no alpha)
- [x] No installer size increase > 10 MB — AVIF ships inside Pillow, so no new
      dependency; `PIL/_avif.pyd` was already bundled by PyInstaller's Pillow
      hook before this phase
- [x] Animation preserved in GIF output (frames, per-frame duration, disposal)
- [x] Colour quality maintained for AVIF output (ICC/XMP carried through)
- [x] Unit tests for the new format paths (`tests/test_image_converter.py`,
      `tests/test_formats.py`)

## Phase 1.3 acceptance criteria

- [x] HEIC and HEIF readable both ways, quality option honoured on write
- [x] All 42 cross-pairs between the 7 formats verified
- [x] Transparency preserved (except JPG, which has none)
- [x] Multi-frame `.heic` → first frame, per the existing animation rule
- [x] Installer growth ≤ 10 MB — pillow-heif is 2.32 MB, under the 100 MB cap
- [x] `flux.spec` bundles libheif — pinned by `test_spec_collects_pillow_heif_binaries`
- [x] AVIF output unchanged after registration (quality, speed, ICC)
- [x] A build without pillow-heif runs and simply omits the format
- [x] Tests pass on both CI legs

## Phase 2.0 acceptance criteria

- [x] `FFmpegVideoConverter` implements the existing `BaseConverter`; no
      interface change was needed
- [x] Binary locator, two-pipe reader, `out_time` progress parser and the
      three-rung cancel handler, with the researched behaviours as test oracles
- [x] Capability gating derives the matrix; no format table is hardcoded
- [x] `ffmpeg.exe` ships beside `flux.exe` (installer sibling, not in the
      Python payload) with its GPLv3 text
- [x] PyInstaller builds onedir; the portable download is the zipped folder
- [x] Corresponding-source written offer published (README + vendor docs)
- [x] The installer shows a licence page; the project keeps no EULA
- [x] WebView2 runs non-private, so the remembered output folder survives a
      restart

## Phase 2.1 acceptance criteria

- [x] Video containers convertible to MP4; a format is never a target of itself
- [x] Video inputs convertible to every still target via frame extraction
- [x] GIF → MP4 and video → animated GIF both work end to end
- [x] GIF listed in both donut rings from the backend `rings` payload
- [x] A build without ffmpeg is image-only and every test still passes
      (fake-backed suite runs with no binary at all)
- [x] Vendored binary SHA-256-verified against the release digest and ships
      libx264 — pinned by `test_the_vendored_build_includes_libx264`
- [x] Real-ffmpeg encodes decode back cleanly (`ffmpeg -v error … -f null -`)
- [x] Tests 111 → 141; check-frontend and all four UI checks green
- [x] Release packaging: installer ships `ffmpeg.exe` next to `flux.exe`, with
      its GPLv3 licence text; `release.yml` stages the binary, enforces the
      100 MB cap and publishes an optional companion asset for portable installs

## Phase 2.2 acceptance criteria

- [x] WebM, MKV, MOV and AVI convert end to end; each output decodes cleanly
      (`ffmpeg -v error -i <out> -f null -`) and carries both streams
- [x] MP3 and WAV extraction produce audio-only files (`-vn`), with the MP3
      VBR flags and WAV's uncompressed PCM
- [x] Stills never offer MP3/WAV; only video containers do (GIF included)
- [x] Every output is capability-gated per encoder and per audio pairing; a
      build without ffmpeg stays image-only
- [x] All encodes go through the shared `run_ffmpeg()` pump (progress and the
      three-rung cancel chain unchanged)
- [x] The quality slider maps per encoder (x264 CRF 18–28, VP9 CRF 10–40,
      LAME `-q:a` 0–9; defaults 23 / 32 / 2)
- [x] The matrix, kinds and donut rings still come from the registry; the
      frontend gains the new outputs and an audio ring with no format table
- [x] `getSupportedFormats()` stays self-consistent (kind, ring and matrix
      all name the same gated outputs)
- [x] Tests cover the encoder tables, per-output gating, and at least one
      real encode per output
- [x] The vendored build ships `libvpx-vp9`, `libopus`, `libmp3lame` and
      `pcm_s16le` — pinned alongside `test_the_vendored_build_includes_libx264`
- [x] `uv run pytest tests/ -q`, `node scripts/check-frontend.js` and all
      four UI checks are green
- [x] Release packaging ships the sidecar (carried over from Phase 2.1 and
      resolved — see the installer and size notes in that section)

## Phase 3.0 acceptance criteria

- [x] `DocumentConverter` implements the existing `BaseConverter` with
      `kind="document"`; no interface change was needed
- [x] `mistune` is the only addition, permissive-licensed and capability-gated:
      a build without it registers no document formats and the whole suite still
      passes (`pypdfium2` deferred to 3.1, where a PDF conversion will import it)
- [x] The renderer is not imported on the startup path — pinned by a subprocess
      test that checks `sys.modules` after `flux.window` is imported
- [x] The measured bundle cost is recorded from a real PyInstaller build:
      **42 KB** across 26 collected modules, all 12 plugin modules included
- [x] The packaging property that makes the hook reach the package is pinned —
      a literal in-function import, no dynamic import, no module-scope import
- [x] `supported_output_rings` derives its ring set instead of listing
      `image`/`video`; the donut, `TARGET_PREFERENCE`, the `useFlux.js` mock and
      `check-donut.js` carry a fourth ring
- [x] Markdown → HTML produces a standalone file (CSS inlined) with tables, task
      lists, footnotes and fenced code intact
- [x] Markdown → TXT comes from the same parse, with no HTML-strip pass and no
      second dependency
- [x] Markdown rendering escapes raw HTML — a document containing `<script>` or
      `<img onerror>` produces text, not a live tag; TXT drops it entirely
- [x] The native picker lists `.md`/`.markdown`, pinned against the converters by
      `tests/test_formats.py`
- [x] `getSupportedFormats()` stays self-consistent: kind, ring and matrix name
      the same gated outputs
- [x] `uv run pytest tests/ -q` (258 passed), `node scripts/check-frontend.js`
      and all seven UI checks are green

## Phase 3.1 acceptance criteria

- [x] `pypdfium2` joins the dependencies when the first PDF conversion needs it,
      `pdfium.dll` reaches the frozen bundle via `hook-pypdfium2_raw`, and the
      installer stays under the 100 MB cap
- [x] PDF → TXT extracts in reading order, one blank line between pages
- [x] A PDF with no text layer reports "no text found" and writes nothing; a
      broken PDF reports rather than crashes; nothing is left behind either way
- [x] PDF → image works for every image target via the existing Pillow pipeline,
      through the image converter declaring `pdf` as an input (no second writer
      for `png`); one file per page since 3.3
- [x] The rasterised page is a temp file and is cleaned up on success, failure
      and cancel — the same rule as video → stills
- [x] `txt` keeps a single writer: the family is split into `MarkdownConverter`
      (md → html) and `PlainTextConverter` (md, pdf → txt), and the user-facing
      matrix is unchanged
- [x] The native picker and the mock's document inputs carry `pdf`, pinned by
      `tests/test_formats.py`, and a pdf row is pinned to text plus every still
      target and never HTML
- [x] `uv run pytest tests/ -q` (275 passed), `node scripts/check-frontend.js`
      and all seven UI checks are green

## Phase 3.2 acceptance criteria

- [x] Every row of the element table has a corpus file and a passing assertion
      (`tests/documents/corpus/*.md`, `tests/test_documents_fidelity.py`)
- [x] Raw HTML is escaped and appears as text — never a live tag
- [x] Task-list boxes are checkbox inputs, not the literal `[x]` text
- [x] A missing image keeps its alt text; remote images are never embedded
- [x] No clipping in the print stylesheet: code wraps, cells break, images scale
- [x] A4 geometry, `print-color-adjust: exact`, headings never stranded, rows kept
      whole
- [x] Relative image paths resolve against the source `.md`'s directory (a
      `<base>` anchor, in the HTML export and in the print view alike)
- [x] PDF → Markdown recovers headings, paragraphs, lists, bold/italic and code
      on the fixtures; every lossy case is documented
- [x] `pdf` is not offered when printing is unavailable, and a failed print
      reports and leaves no file behind
- [x] `uv run pytest tests/ -q` (304 passed), `node scripts/check-frontend.js`
      and all seven UI checks are green
- [ ] **One manual desktop run** proves the real `PrintToPdfAsync` round-trip and
      records the md → PDF → md result — no headless run can start WebView2

## Phase 3.3 acceptance criteria

- [x] A dependency survey for DOCX exists in the Phase 3.0 style: measured
      unpacked size, licence, in-process acceptability, packaging hook status
      (`research/phase3-documents/REPORT-docx.md`, summarised in Phase 3.3 above)
- [x] `ConversionResult` expresses N outputs per input without breaking the
      row-mapping contract, and there are tests for a partially-failed batch
      (`ConversionResult.outputs` is `(input, outputs)`; a multi-page PDF beside
      a broken one in `tests/test_image_converter.py`)
- [x] Multi-page PDF → images emits one file per page, named deterministically
      (`report-page-1.png` …), with the row UI showing all of them
      (`scripts/ui/check-outputs.js`)
- [x] HTML input round-trips to markdown with tables intact
      (`tests/test_documents_converter.py`, against the rendered `tables.md`
      corpus)
- [x] 3.1's "first page only" limit is removed from the PRD and the UI text in
      the same change that makes it untrue (the PRD's 3.1 section, the
      conversion table and the limits list; the UI never had the copy, and the
      image converter's docstring now describes per-page output)
- [x] DOCX input ships through mammoth (0.16 MB, pure Python): headings,
      emphasis, lists and tables become Markdown through the HTML reader, with
      the table header row inferred and a hand-built DOCX fixture keeping
      python-docx out of the suite; DOCX output stays declined at python-docx +
      lxml (10.14 MB)
- [x] `uv run pytest tests/ -q` (337 passed, and 337 in the Linux-shaped run
      with printing unavailable), `node scripts/check-frontend.js` and all
      eight UI checks are green

## Phase 3.4 acceptance criteria

- [x] Known-language fences render Pygments token spans in the HTML output;
      unknown languages and a missing Pygments fall back to plain code without
      failing the conversion (`tests/test_documents_fidelity.py`)
- [x] The exported document carries light (`default`) and dark (`monokai`)
      token CSS, with `@media print` last repeating the light rules and resetting
      the dark backgrounds (`tests/test_documents_fidelity.py`)
- [x] A language label chip is driven by `data-lang`, with a sanitised language
      token that cannot become markup (`tests/test_documents_fidelity.py`)
- [x] `flux.spec` collects `pygments` submodules and Pygments stays off the
      startup path with literal in-function imports
      (`tests/test_packaging_documents.py`)
- [x] A `mermaid` fence renders as inline light/dark SVG with deterministic
      namespaced ids when a renderer is supplied, in HTML and in the HTML handed
      to the PDF printer (`tests/test_documents_fidelity.py`,
      `tests/test_documents_converter.py`)
- [x] Multiple diagrams keep their order and unique ids; a failed diagram falls
      back to its source block per diagram (`tests/test_mermaid.py`,
      `tests/test_documents_fidelity.py`)
- [x] TXT output always keeps the Mermaid source (`tests/test_documents_converter.py`)
- [x] The vendored Mermaid 13.0.0 bundle is pinned by digest and licence, is
      bundled from `src/flux/assets` and resolves in both layouts;
      availability needs Windows, webview and the bundle (`tests/test_mermaid.py`)
- [x] Sanitizer drops script/foreignObject/event handlers/external URLs and
      rejects unsafe style attributes or `<style>` element text; exported HTML
      has no script (`tests/test_mermaid.py`)
- [x] Manual desktop spike + end-to-end run: hidden WebView2 renders multiple
      Mermaid diagrams in both themes, the HTML export is script-free, and
      Markdown → PDF prints the diagram with the light theme (2026-12-31)
