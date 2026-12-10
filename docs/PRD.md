# Flux — Product Requirements Document

## Overview

Flux is a desktop file converter application for general consumers. It provides a simple, offline-first interface for converting between common image formats (JPG, PNG, WebP, ICO, AVIF, GIF and HEIC/HEIF), and — since Phase 2.1 — for converting video into MP4, still frames and animated GIF. Phase 2.2 widens the video matrix to WebM, MKV, MOV and AVI, and adds audio extraction from clips; Phase 2.5 completes that set with AIFF and Opus. Conversion itself runs entirely offline — the only network traffic is the optional in-app update check — and the app is packaged as a native Windows installer.

**Tech Stack**: Python + pywebview (desktop shell), Vue 3 + Tailwind CSS (frontend, in `src/flux/frontend`), Pillow + pillow-heif (image conversion), a vendored ffmpeg sidecar binary (video conversion, `vendor/ffmpeg.exe`, shipped beside `flux.exe` by the installer), PyInstaller + Inno Setup (packaging).

## Goals

- Provide a clean, CloudConvert-inspired UI (crimson-red + black theme with light/dark toggle) for file conversion
- Support all seven image formats in both directions (Phase 1.1 + 1.3): JPG, PNG, WebP, ICO, AVIF, GIF, HEIC
- Convert video: video containers to MP4, WebM, MKV, MOV and AVI, video to still frames, clips to animated GIF, and clips to MP3, WAV, AIFF or Opus audio (Phase 2.1 + 2.2 + 2.5, capability-gated on ffmpeg)
- Work fully offline — no CDN dependencies, Vue vendored locally, Tailwind compiled via standalone CLI
- Distribute via a single Windows installer (Inno Setup) built with PyInstaller
- Keep conversion operations off the UI thread with progress reporting
- Publish a project site showing what the app does, its release history and its recent activity, kept current automatically from GitHub (Phase 1.2)

## Subphase status

The research plan (§5 of `research/phase2-video-mobile/REPORT.md`) splits the
work into these subphases. Status is the whole list, so "what is left" has one
answer rather than a hint in Non-Goals.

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

## Non-Goals

- **Audio formats beyond MP3, WAV, AIFF and Opus** (FLAC, M4A, AC-3) — not in
  scope yet; AIFF and Opus are Phase 2.5 above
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

## Success Criteria

- App launches in under 2 seconds on typical Windows hardware
- Image conversions complete successfully for all supported format pairs
- Installer size stays under 100 MB
- Zero external network calls at runtime, except the user-visible in-app update check/download (GitHub releases)
- Light/dark theme toggle persists across sessions
- No UI freezing during conversions (progress reported via frontend)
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