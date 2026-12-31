## 2026-09-19

- Created project documentation structure (docs/ folder)
- Wrote PRD.md with Overview, Goals, Non-Goals, User Stories, Success Criteria
- Confirmed: target users = general consumers; Phase 2 (video/ffmpeg) is OUT of scope for v1.0
- Documented Phase 1 extensions as sub-phases (additional image formats beyond jpg/png/webp)
- Stack locked: Python/pywebview + Vue 3/Tailwind + Pillow + PyInstaller/Inno Setup
- Set up ARCHITECTURE.md with layers, API surface, threading model, converter interface, folder structure, offline constraints
- Logged initial ADRs in DECISIONS.md: Pillow for images, no Vite/CDN, pywebview shell, PyInstaller+Inno packaging, ffmpeg tentative for Phase 2

## 2026-09-19 (Frontend Implementation)

- Built complete Flux frontend in `src/flux/frontend/` with Vue 3 (vendored) + Tailwind CSS (compiled via standalone CLI)
- Implemented all 8 components: AppHeader, DropZone, FileList, FileRow, FormatSelect, ProgressBar, ThemeToggle, AppFooter
- Created 2 composables: useTheme (light/dark with OS detection + localStorage persistence), useFlux (pywebview API wrapper with mock fallbacks)
- Added Inter font (variable TTF) bundled locally with system-ui fallback
- Implemented design system per spec: CSS variables for both themes, semantic Tailwind classes, 14px base, rounded-lg, 1px borders
- Color palette: Light (bg #FAFAFA, surface #FFFFFF, border #E4E4E7, text #0B0B0D, muted #52525B) / Dark (bg #0B0B0D, surface #141417, border #2A2A30, text #F4F4F5, muted #A1A1AA)
- Accent crimson #DC143C with hover/active/tint variants; success #22C55E; errors use crimson
- Theming: Tailwind darkMode: 'class', inline script in index.html prevents flash, ThemeToggle with sun/moon icons, keyboard accessible, crimson focus ring
- Layout: ~900x600 resizable, min-width 640px, header/dropzone/filelist/footer structure
- All interactive states: hover, focus-visible (crimson ring), active, disabled
- Empty, loading, error, success states for all data-bearing components
- prefers-reduced-motion respected (disables all transitions/animations)
- Relative asset paths for file:// and PyInstaller compatibility
- Tailwind rebuild command: `npx tailwindcss -i ./assets/input.css -o ./assets/app.css --config ./tailwind.config.js`
## 2026-09-30 (Phase 1.1 - ICO, AVIF, GIF)

Delivered in six phases, each independently shippable.

- Foundation: replaced the hardcoded `TARGETS_BY_INPUT` table with a matrix derived
  from `getSupportedFormats()`. The format list was duplicated in five places
  (converter, `main.js`, `FormatSelect.js`, the `useFlux.js` dev mock, and the
  `pickFiles` dialog filter) with nothing keeping them in agreement.
  - `_save` now rejects any target with no encoder instead of falling through to
    the last branch, which would have written WebP bytes under a new extension.
  - Extracted `FluxAPI._mime_type_for` out of `getFilePreview`, and added
    `tests/test_formats.py` to pin the remaining frontend shadows to the backend.
  - Fixed a latent bug while generalizing: the picker reports `jpeg` while the
    backend normalizes to `jpg`, so a dropped `.jpeg` matched no target row.
- ICO: multi-size output (16/32/48/256), square-padded with real transparency.
  Two Pillow behaviours had to be worked around - `thumbnail()` preserves aspect
  ratio (non-square sources produced non-square icon frames), and `_save` silently
  skips sizes larger than the source, so a source below every default size wrote
  an ICO header declaring zero images.
- GIF static: palette reduction reserving one index for transparency, cutting
  partial alpha at a threshold. `Image.quantize(colors=..., dither=...)` silently
  ignores `dither` unless a reference palette is passed, so the palette is built
  first and the image requantized against it - which is also the only case where
  dithering does anything.
- GIF animation: animated sources keep every frame, per-frame duration and
  disposal. Non-GIF targets still collapse to the poster frame.
- AVIF: via Pillow's native libavif - no `pillow-avif-plugin`, so no new
  dependency and no installer growth (PyInstaller already bundled
  `PIL/_avif.pyd` before this phase). Gated on `features.check("avif")` so a build
  without libavif omits the format rather than failing at save time.
- Options UI: new `ConversionOptions` component with a quality slider and a GIF
  dithering toggle, shown only when a pending row targets a format that uses them.
  Quality stays null until touched, so each format keeps its own default
  (90 for JPG/WebP, 80 for AVIF) instead of one forced number.
- Verified: all 30 cross-format pairs, transparency across every alpha-capable
  target, animation timing, AVIF quality/ICC. Frozen build confirmed to contain
  `PIL.AvifImagePlugin` (PYZ) and `PIL._avif` (binary archive).
- Tests: 39 -> 81.

## 2026-10-02 (Project site)

Added `docs/index.html`, a single-page site for the application: what Flux
does, the six formats and the thirty conversion paths between them, the release
log and recent commits. It reuses the app's own design system - the CSS tokens
from `input.css`, the vendored Inter font, the logo artwork and the `flux-theme`
storage key - so the site and the desktop app cannot drift apart.

- Two workflows. `update-cache.yml` writes `docs/cache.json` on release publish,
  hourly and on manual dispatch, using curl + jq so no new dependency enters the
  project. `pages.yml` deploys the site to GitHub Pages. Rationale for the cache
  shape and for REST over GraphQL in DECISIONS 2026-10-02.
- The page prefers `cache.json` and falls back to the GitHub REST API, so it
  still works when opened from file:// where a sibling fetch is CORS-blocked.
  The version badge, artifact names and latest-version row all come from the
  same data.
- Deploy assembles `_site/` rather than uploading the repository: the URL is
  the site root rather than /docs/, and src/, tests/ and scripts/ are not
  published. It rewrites the page's `../src/flux/assets/` references as it
  copies, which keeps the artwork in one place instead of duplicated into
  docs/.

Bugs found and fixed while building it:

- The theme toggle rendered both icons. `.icon-btn svg { display: block }`
  outranks the UA stylesheet's `[hidden] { display: none }`, so the hidden
  attribute did nothing - and `hidden` is an HTMLElement property, so setting it
  on an `<svg>` was unreliable anyway. The swap is now CSS driven by the `.dark`
  class, with no JavaScript involved.
- The logo was stretched ~15%. logo-dark.png and logo-light.png are portrait
  (251x290), not square, so a fixed width fought the intrinsic aspect ratio. They
  are sized by height alone now. The SVG had hidden this because it is square.
- Crimson #DC143C fails WCAG AA as text: 3.94:1 on the dark background and 3.70:1
  on its own tint. Measured every text and graphic pair rather than sampling it -
  five failures, now zero. Crimson stays where 3:1 applies (buttons, borders,
  graphics) and every label uses --color-text or --color-muted. The green used
  for matrix cells measured 2.07:1 on the light surface and was replaced.

CodeQL reported js/incomplete-multi-character-sanitization on the API fallback's
stripHTML. Valid on both counts: the sink was innerHTML, which does not run
`<script>` but does fetch `<img src>`, so an onerror payload in a release body would
fire - reachable exactly when cache.json is absent. And a single regex pass can
leave a tag re-formed, which is what the rule documents. Replaced with DOMParser,
which builds an inert document where scripts never run and no resources are
fetched. The page now has no innerHTML, outerHTML, insertAdjacentHTML,
document.write, eval or new Function.

Review findings fixed afterwards:

- The release-triggered cache run checked out the tag, so HEAD was detached and a
  bare `git push` failed. Now pushes HEAD:main.
- The download button pointed at releases/latest, which returns text/html. It now
  resolves to the versioned asset, verified to return Content-Disposition:
  attachment.
- The API fallback supplied no `latest`, so the version badge and artifact row
  stayed blank on the file:// path.
- The Pages path filter missed the vendored font directory, so a font-only change
  left the deployed site stale.
- The jq text filter stripped tags but left script and style block contents as
  visible text, unlike build_cache.py and the page's DOMParser path.

One review finding was checked and rejected: the claim that
`${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"}` passes its quotes
through as literals. Tested in Git Bash - curl receives exactly two arguments.


## 2026-10-10 (Site data layer)



- Deleted the whole cache pipeline: `update-cache.yml`, `docs/cache.json`, `scripts/build_cache.py` and `scripts/build_cache.jq`. The site now fetches the GitHub REST API on every load with a terminal 2-minute localStorage copy. Rationale in DECISIONS 2026-10-10.

- Merged PR #10 (`ee2affa`), closing the review round: the cache was made cache-first so the fetch is skipped entirely while a fresh copy exists, and the failure message now links to GitHub instead of printing the words.

- Verified in headless Chrome that the cached path makes zero network calls, by blocking `api.github.com` and requiring the cached copy to render anyway.



## 2026-10-14 (Audit fixes)



- Audited the app before the HEIF/HEIC/SVG work and found seven defects; all are now fixed and each new test was proven able to fail before being kept.

- The preselected conversion target was AVIF for every dropped file, because `getDefaultTargetFormat` took `targets[0]` of a sorted matrix. Now driven by an explicit `TARGET_PREFERENCE` with AVIF last (DECISIONS 2026-10-14).

- Six further defects in the same area, all fixed: `getSupportedFormats()` under-reported `jpeg`; dropped files were matched to rows by name alone; duplicate detection dropped distinct files sharing name and size; a batch with the same input twice shared one output and lost the second; pruned rows leaked object URLs; and the preview allowlist admitted `.bmp`/`.tif`/`.tiff`, which Flux cannot convert.

- Packaging: PyInstaller moved out of runtime dependencies, the installer's fallback version corrected from 0.1.0, and the Inno script now declares the x64 architecture it actually builds (DECISIONS 2026-10-14).

- Two follow-up review findings on those fixes: dropped rows with no path are no longer discarded by the duplicate check, and `check-frontend.js` now runs a behavioural check on the default-target derivation - reverting to `targets[0]` left the pytest green, which is what the review caught.

- Raised the HEIF/HEIC/SVG issue, then scoped SVG out: neither rasterizer works on this host (cairosvg needs a native cairo library no wheel ships; svglib's renderer is cairo-backed too), and raster-to-SVG output cannot be done honestly.


## 2026-10-15 (Phase 1.3 - HEIF/HEIC)

- Implemented HEIF/HEIC conversion support, taking Flux from 6 to 7 formats (42 cross-pairs). SVG remains out of scope per the 2026-10-14 decision.

- Added `pillow-heif>=1.8.1` as the second runtime dependency (deliberate exception to Architecture decision 3), capability-gated exactly like AVIF: a build without the dependency simply does not offer HEIF. Rationale in DECISIONS 2026-10-15.

- `.heic` and `.heif` both accepted as inputs (same container); `heic` is the single canonical output, following the `jpeg`/`jpg` precedent. `normalize_format` and the frontend's `normalizeExt` both map `heif` → `heic`.

- HEIF save branch reuses the lossy quality path (default 90, matching JPEG/WebP rather than AVIF's 80 - HEVC coding is roughly JPEG-comparable).

- `flux.spec` now collects pillow-heif's root-level binaries (`libheif-<hash>.dll` and `_pillow_heif.*.pyd`) explicitly - PyInstaller's static analysis would miss them, and a frozen exe without libheif fails to open `.heic` files while passing the `--version` smoke test. Pinned by `test_spec_collects_pillow_heif_binaries`.

- Extended `window.py`'s preview allowlist and `pickFiles` filter, `main.js`'s `LOSSY_TARGETS` and `TARGET_PREFERENCE`, and `useFlux.js`'s dev mock - all four format touch points updated deliberately, as `test_formats.py` pins them.

- Tests: 95 → 110. New HEIF tests cover quality option, quality clamping, transparency preservation, dual-extension input, readback into every target, and the absence gate. All gates green: pytest 110 passed, frontend checks pass, pyright 0 errors, mypy clean.

- Docs updated: PRD Phase 1.3 section and acceptance criteria, ARCHITECTURE runtime-dependency table, DECISIONS two new ADRs (pillow-heif dependency; HEIC canonical output).

## 2026-10-19 (Code review fixes)

- Fixed two issues flagged during review of the HEIF/HEIC feature:

  1. **flux.spec: pillow-heif import is now guarded.** The `_pillow_heif_binaries()` function wrapped `import pillow_heif` in try/except, returning `[]` when the package is absent. This prevents PyInstaller builds from failing before the app can apply its runtime gate.

  2. **test_formats.py: added HEIF gateway handling.** `test_frontend_mock_matches_backend_formats` now strips heic/heif from the mock when `_heif_available()` is false, matching AVIF's treatment. Without this, a dev environment missing pillow-heif would see stale entries in the browser fallback picker.

## 2026-10-24 (Phase 2.1 — video, GIF, vendored ffmpeg)

- Landed Phase 2.1 end to end: video containers (mp4, mov, mkv, avi, webm, m4v, wmv, flv, mpg, mpeg, mts, m2ts, ts, 3gp, ogv) convert to **MP4** through a new `FFmpegVideoConverter`, and to every still target via ffmpeg frame extraction (temp PNG, always cleaned up). The input→target matrix stays fully registry-derived — no table in the frontend.

- Vendored the sidecar: `vendor/ffmpeg.exe` = gyan.dev essentials **9.0.2** (GPLv3, ships libx264), downloaded from the GyanD/codexffmpeg mirror and SHA-256-verified against the GitHub release digest. Provenance + re-download recipe in `vendor/README.md`, `vendor/*.exe` gitignored. Codec stays libx264-first. Rationale in DECISIONS 2026-10-24, which finalizes the tentative ffmpeg lean from DECISIONS 2026-09-19.

- GIF became a video format too: gif → MP4 (the video converter reads gif as an input), video → **animated** GIF (the report's palette chain — `palettegen`/`paletteuse`, fps 15, `-loop 0`), and the donut shows GIF in both rings via a new `rings` payload on `getSupportedFormats()`. The report's `scale=…:-1` turned out to be an ellipsis placeholder, not valid ffmpeg — the width is now an explicit 480px cap. Architecture rationale in DECISIONS 2026-10-24.

- Both encodes run through one shared `run_ffmpeg()` pump (out_time/`Duration` progress, CRLF-stripped lines, the three-rung cancel chain) — converters only build command lines. Image → MP4 remains deliberately excluded (one-frame clip).

- Tests **111 → 141**: gif/ring/matrix pins in `test_formats.py`, three new fake-backed GIF tests (the stand-in gained a GIF-output branch), and `test_vendor_ffmpeg.py` with four **real-ffmpeg** tests (decode-validated MP4, gif `n_frames > 1`, gif→MP4, vendored libx264 pin) that skip when no binary resolves. Gates green: pytest 141 passed, check-frontend, all four UI checks (`check-donut.js` now expects GIF+MP4 slices instead of the single-circle placeholder).

- PRD revised (scope change): video moved out of Non-Goals into a `## Phase 2.1` section with its own acceptance criteria; Non-Goals now names only video *outputs* beyond MP4. ARCHITECTURE updated (data-flow diagram, converter interface, sidecar, folder tree).

- **Open:** release packaging — `locate_ffmpeg` already checks beside the frozen exe, but `installer/flux.iss` does not ship `ffmpeg.exe` yet, so packaged builds run image-only; bundling the 105 MB binary also collides with the "<100 MB installer" success criterion. Needs a call before the next release.

- Committed as `9572d8c` on `feature`: `feat(app): add video conversion, animated gif, and bundled ffmpeg`.

## 2026-11-01 (Phase 2.2 — more containers and audio extraction)

- Landed issue #21: video now converts to **WebM, MKV, MOV and AVI** alongside MP4, and clips extract to **MP3/WAV**. A new `FFmpegAudioConverter` (`kind = "audio"`) reads only the video containers, so audio targets never appear on a still or GIF row without a matrix exception. The format donut gained an audio ring and cycles image → video → audio.

- Codec choices come from per-output tables in `services/ffmpeg.py`: `libvpx-vp9` + `libopus` for WebM, the MP4 preference + Opus for MKV, the MP4 preference + AAC for MOV/AVI, `libmp3lame` for MP3 and `pcm_s16le` for WAV. A container is offered only when both its video encoder and its paired audio encoder are present; MP3/WAV are gated on their own encoders. Everything still runs through the shared `run_ffmpeg()` pump and the new shared `converter.py::convert_files` / `clamp_quality` helpers.

- Quality mapping stayed per encoder: x264 CRF 18–28, VP9 CRF 10–40, LAME `-q:a` 0–9 (default 2). `TARGET_PREFERENCE` now lists video then audio targets before stills, so an `.mp4` input preselects WebM while other clips land on MP4; image rows still land on JPG.

- AVI's index reserve is **64 KiB per stream**, not the research table's `16M` (DECISIONS 2026-11-01). On ffmpeg 9.0.2 the 16 MiB JUNK padding pushes the second `strl` past the demuxer's header window: the audio stream vanishes and `-v error` reports a JUNK-tag notice. 64 KiB keeps both streams and decodes cleanly.

- Tests **141 → 171**: container/audio command tables, per-output gating, per-container argv, a new `tests/test_audio_converter.py` (mapping, gating, stills refused, MP3/WAV argv, failure cleanup), `test_formats.py` rewritten for three kinds/rings and the new matrix, and `test_vendor_ffmpeg.py` extended with a real encode per output (both streams + clean decode) and a pin for `libvpx-vp9`/`libopus`/`libmp3lame`/`pcm_s16le`. `check-donut.js` now cycles all three rings.

- Docs: PRD gained a Phase 2.2 section and acceptance criteria; ARCHITECTURE gained the audio converter, the codec tables and the AVI note; DECISIONS gained three ADRs (audio converter/kind, per-container gating, AVI reserve).

- Gates green: `uv run pytest tests/ -q` (171 passed, real-ffmpeg tests included), `node scripts/check-frontend.js`, and all four UI checks. Changes are uncommitted on `frontend` pending review.

- Carried over: `installer/flux.iss` still does not ship `ffmpeg.exe`, so packaged builds run image-only; the 105 MB binary vs <100 MB installer criterion still needs a decision.

## 2026-11-01 (video row previews)

- Fixed the "!" thumbnail on every video row. `getFilePreview` used to accept still images only (`"Only image files can be previewed."`), so a dropped clip fell through to the placeholder glyph even though ffmpeg was right there. It now routes the `VIDEO_INPUT_FORMATS` suffixes to a new `_video_preview`: one MJPEG frame from a fast input seek at 00:01 (falling back to 00:00 for clips shorter than a second), scaled inside `maxEdge` and returned as a normal `data:image/jpeg` URL. Rows and the fullscreen modal keep their existing `<img>` path - no player, no whole file on the bridge.
- The still-image MIME map stays image-only (a clip handed to `<img>` is a broken image); `test_formats.py` now pins the video allowlist separately, and `test_vendor_ffmpeg.py` decodes the frame returned for the real synthetic clip. Fake-ffmpeg tests cover the seek fallback, a missing binary (`PREVIEW_UNAVAILABLE`) and a timeout (`READ_ERROR`). ARCHITECTURE's preview section documents the poster-frame path.

## 2026-11-01 (PR #26 review fixes)

- Triaged the bot review on PR #26 and applied only the findings that hold up. Muxer gating (**valid**): capability checks now require the container's `-muxers` entry in addition to its encoders, because a custom `FLUX_FFMPEG` build can carry libx264/libopus and lack the WebM muxer. The probe is cached with `-encoders` and resets together; an empty probe is treated as "unknown" so one failed subprocess cannot hide every target.
- Preview scaling (**valid**): `_video_preview` capped width only, so a portrait clip at `maxEdge=100` became 100x178. It now caps both dimensions with `force_original_aspect_ratio=decrease` and clamps `maxEdge` before ffmpeg runs (`<= 0` → the 512px thumbnail default, since a video has no "as stored" equivalent; anything larger → the 2048px modal ceiling). Wrong PRD quality ranges (**valid**, docs): x264 18–28 / VP9 10–40 / LAME 0–9, defaults 23/32/2.
- Declined: the "preview is out of scope for #21" note (the poster frame was an explicit request and closes a user-visible bug), the docstring-coverage warning (third-party metric), and the command-injection flags (argv-list `subprocess.run` with no shell; the path is an `-i` operand, not shell text). Bounded stdout capture stays as the existing `_MAX_PREVIEW_BYTES` backstop now that the dimension clamp removes the unbounded-frame root cause.
- Tests **177 → 181**: muxer-gating tests for video and audio (codecs present, muxer removed), a bridge-input clamp test for `maxEdge` values `0`/`-40`/`100_000`, and a real-ffmpeg portrait preview that decodes the frame and asserts `max(size) <= 100`. Docs: ARCHITECTURE preview + Phase 2.2 sections updated, two ADRs appended (muxer gating, preview clamping).

## 2026-11-03 (no more console flashes)

- Diagnosed the "shell flickers twice before the app opens" report. It was not threading: `create_window()` runs the registry's capability probes inline on the main thread, and each probe is a `subprocess.run` of a **console** ffmpeg from a **console-less** packaged build, so Windows gave every child its own console window. Two probes (`-encoders`, then `-muxers`, the latter added with the muxer gating) produced exactly two flashes before `webview.start()`; every later encode, preview and cancel flashed again.
- Fix: `NO_WINDOW_FLAGS` (`subprocess.CREATE_NO_WINDOW` on Windows, `0` elsewhere) is passed by both probes, `kill_process_tree`'s `taskkill`, the poster-frame preview, and the image converter's video→still extraction; `ffmpeg_popen_flags()` ORs it with `CREATE_NEW_PROCESS_GROUP` for `run_ffmpeg`, so the CTRL_BREAK cancel rung is unchanged. Tests **181 → 182**: one asserts both probes and the encode flags carry the bit while keeping the process-group bit on Windows, and the preview test pins the kwarg. Real-ffmpeg encodes now run with the flag and still decode cleanly, so it does not disturb encoding.
- Measured the same path at 3.4 s cold for the two probes against `vendor/ffmpeg.exe` (105 MB binary) — pure startup latency, unrelated to the flashes.

## 2026-11-23 (ffmpeg ships in the installer)

- Closed the open packaging item from Phases 2.1/2.2. `installer/flux.iss` now
  copies `dist\ffmpeg.exe` into `{app}` next to `flux.exe` — the exact location
  `locate_ffmpeg()` probes in a frozen build — and ships
  `LICENSE-ffmpeg.txt` alongside it (GPLv3, since the essentials build enables
  libx264). Installed copies now get the full video/audio matrix instead of the
  image-only fallback.
- `release.yml` stages `vendor\ffmpeg.exe` into `dist\` before ISCC (the binary
  is gitignored), enforces the PRD's "<100 MB installer" criterion against the
  compiled artifact, and publishes the same binary as an optional release asset
  so portable users can copy it next to `flux.exe`. The updater ignores it:
  `pick_setup_asset` only matches names containing "setup"/"installer".
  `test.yml` writes a small `dist\ffmpeg.exe` placeholder for its ISCC check,
  so the PR job still exercises the real `[Files]` rows.
- The size objection was measured, not guessed: LZMA2 compresses the 105 MB
  binary to ~30 MiB, and the cap is now a release gate instead of an estimate.
  Rationale and rejected alternatives in DECISIONS 2026-11-23.
- Tests: added seven packaging checks to `tests/test_packaging.py` — sidecar row
  and its `{app}` destination, licence row, frozen resolution beside
  `sys.executable`, release/PR staging order, the size gate and the portable
  companion asset. Reused that file rather than adding a new one; audited all
  eleven test files and found no redundant one, so none were removed. Scoped
  the existing HEIF skip to its own test so the new checks run on builds
  without pillow-heif. Full suite: 191 passed.
- Docs: PRD acceptance criteria for both phases ticked, ARCHITECTURE's release
  and sidecar sections updated, README's install/build/CI instructions amended.

## 2026-11-25 (Settings screen — issue #34, primary steps)

- Added `SettingsButton.js` beside `UpdateBell` and `ThemeToggle` in
  `AppHeader`. The gear rotates a quarter turn while settings is open, with a
  reduced-motion branch; `aria-expanded` tracks the state and the button keeps
  the existing ghost-button/icon-only pattern.
- Added `SettingsPanel.js`, an in-app overlay (`role="dialog"`, focus moved to
  the close button, Escape to dismiss) holding the output-folder picker and a
  quiet "more settings will appear here" note. Path selection now reports a
  visible error in the panel instead of only a console warning.
- Removed the path bar and its `pick-output-dir` event from `AppFooter`; the
  footer keeps Convert all, Open output folder and Clear completed. `main.js`
  owns `settingsOpen`/`outputDirError` and reuses the existing
  `rememberOutputDir`/`forgetOutputDir` helpers for both entry points.
- Rebuilt the committed `app.css` from `input.css` (pinned Tailwind 3.4.19) so
  the overlay and rotation ship offline. Added `scripts/ui/check-settings.js`
  for the gear, rotation, folder relocation and Escape behaviour.
- Gates: `check-frontend.js`, pytest (192 passed) and all five headless UI
  checks pass, including the pre-existing layout/donut/picker checks.
- Issue #35 (durable path persistence) is deliberately untouched here — the
  current localStorage write stays as-is until that separate issue is built.

## 2026-11-28 (Phase 2.0 foundations + durable settings)

- Closed out the Phase 2.0 items the research plan left open. **pywebview was running in private mode**, which is why the settings screen never kept its path: WebView2 got a fresh temporary profile every launch and every `localStorage` value was wiped on exit. `webview.start()` now takes `private_mode=False` with a profile under `%LOCALAPPDATA%\Flux\webview` (XDG data dir off Windows), falling back to pywebview's default profile if that path is unwritable rather than failing to start. Proven end to end: a real window wrote a value, a second process read it back.

- Issue #35 also asked for durability outside the page cache, so the output folder now lives in a backend settings file (`%LOCALAPPDATA%\Flux\settings.json`) via new `getSettings()` / `setOutputDir()` bridge calls. localStorage is only the paint-before-the-bridge cache and the migration source; a cache-only value is promoted to the file on first run. `getSettings` reports `outputDirExists`, so a deleted folder is shown in Settings with an explanation instead of silently disappearing, and Convert re-prompts while that error stands. Writes are atomic (temp + replace); a corrupt file reads as empty.

- **PyInstaller moved from one-file to onedir** (`dist/flux/flux.exe` + `_internal/`), the other half of Phase 2.0's packaging item that the sidecar work had not done. Startup no longer unpacks the whole payload to a temp directory. Built and launched locally: `--version` prints `flux 0.5.0`, the window stays up, and `_bundled_path()` resolves `flux/frontend` and `flux/assets` unchanged because `_MEIPASS` now points at `_internal`. The installer packages the whole `dist\flux\` tree; the portable download is `flux-windows-x64.zip` (the folder zipped), and the PR workflow's ISCC check writes a placeholder there.

- Licence posture finished: a **written offer of corresponding source** (FFmpeg 9.0.2 tarball + gyan.dev build configuration, both URLs checked reachable) in the README and `vendor/README.md`; the installer now shows the MIT licence via `LicenseFile`; the AVC patent exposure and the absence of any EULA reverse-engineering clause are recorded in DECISIONS.

- Tests **184 → 209**: `tests/test_startup.py` (profile location, options, unwritable fallback, `main()` wiring), `tests/test_settings.py` (round-trip, dict form, clear, corrupt file, missing-folder report, atomic write), plus packaging pins for onedir and the zipped portable asset. All green: pytest 209, `check-frontend`, and the settings/donut/picker/app/layout UI checks.

- Fixed a rendering bug in this file: two HTML tags were left outside code spans, and one sat at the start of a line - CommonMark reads that as an HTML block, so the following paragraph was swallowed (the "markdown turned into comments" report). `<svg>` and `<script>`/`<img src>` are backticked now, and two arrows that had been mangled to `?` are restored. The same scan over ARCHITECTURE, PRD and DECISIONS came back clean.

- Enumerated the subphases properly. The PRD listed 2.0/2.1/2.2 but only hinted at 2.3 in Non-Goals and never named 2.4 or the PWA, so "what is left" had no single answer. It now carries a status table for all six subphases plus short scope sections for 2.3 (AV1), 2.4 (HEVC, hardware path per the report's measurement) and the final PWA subphase.

## 2026-12-08 (Phase 2.3 + 2.4 — AV1 and HEVC)

- Shipped AV1 and HEVC as **codec choices inside the containers the app already writes**, not as new targets. A codec is a property of the stream, and MP4/MKV/MOV/WebM all outlive it, so adding `mp4-av1`-style entries would have invented non-standard extensions and doubled the matrix. The container stays the target; the picker sits beside Quality (DECISIONS 2026-12-08).

- `VIDEO_OUTPUT_CODECS` replaces the flat `VIDEO_OUTPUT_ENCODERS` table in `flux/services/ffmpeg.py`: container → codec → encoder preference, where the first codec with a present encoder *is* the container's default. New `available_video_codecs(fmt)` and a codec-aware `video_encoder_for(fmt, codec)`; `pick_encoder()` is now just `video_encoder_for("mp4")`. Codecs offered: MP4/MKV H.264 + VP9 + AV1 + HEVC, WebM VP9 + AV1, MOV H.264 + HEVC, AVI H.264 (AV1 in MOV and HEVC in AVI are real-world dead ends).

- Per-encoder rows in `video_converter`: `libsvtav1` (preferred, absent from the shipped build), `libaom-av1` (`-b:v 0 -row-mt 1 -cpu-used 6` — libaom clamps good-quality speeds at 6, and speed 0 is minutes for seconds of video) and `libx265` (`-preset medium -x265-params log-level=error`, which keeps its stderr banner out of the shared engine's duration parse and error pick). Quality maps per codec as before: AV1 onto its own 30–50 CRF window, HEVC onto 18–30, unset equal to the slider's middle so "Default" and "50" cannot produce different files.

- HEVC in MP4/MOV is tagged `-tag:v hvc1`; ffmpeg's default `hev1` sample entry is the one QuickTime and Apple's players refuse to recognise. Verified with a real encode: the output stream reads `hevc (Main) (hvc1 / 0x31637668)`.

- An unavailable codec is an **error, not a fallback**: `codec: hevc` on a WebM returns "HEVC is not available for webm in this build" rather than quietly writing H.264, which the user could not detect afterwards. A build without `libx265` still writes MP4 as H.264 and simply lists one fewer codec.

- Frontend: a segmented codec row in `ConversionOptions` (no native `<select>` — WebView2 draws it as an OS-shaped grey box, the same reason FormatSelect is a popover). It appears only when the pending rows leave more than one option, offers **Default** plus the intersection across their targets, and falls back to Default when a pick stops applying after a retarget. `getSupportedFormats()` gained a `codecs` key; the browser-dev mock mirrors the tables and is pinned by `tests/test_formats.py`. Rebuilt the committed `app.css` (pinned Tailwind 3.4.19).

- Measured on 3 s of 720p with the shipped gyan build: `libaom-av1` ~5.8 s, `libx265` ~2.0 s, `hevc_qsv` ~1.8 s. **Hardware encoders are deliberately out of scope** — `hevc_nvenc`/`_qsv`/`_amf` are compiled in, but their availability is a per-machine runtime property, so gating them needs a real encode probe at startup for a path that cannot be verified on user hardware. That stays a future ADR.

- Verified end to end through `FluxAPI.convert` against the real binary: MP4/AV1, MP4/HEVC, MKV/AV1, WebM/AV1, MOV/HEVC all produce the right stream and tag, and HEVC-in-WebM / AV1-in-AVI are refused with a job error rather than a wrong file. Tests 210 → 224, plus a new `scripts/ui/check-codec.js`; pytest, `check-frontend` and all six UI checks pass.

- Review round on PR #41 (CodeAnt). Four of its findings were real and are fixed: **a mixed untouched batch sent the intersection's first entry to every row**, so an MP4 + WebM batch wrote VP9 into the MP4s instead of H.264 — the picker now carries an explicit **Default** that sends nothing; **the `hvc1` tag was decided from the request rather than the resolved codec**, so a build whose only MP4 encoder is libx265 would have written untagged HEVC — `video_codec_for()` now resolves the codec first and the encoder and tag follow it; the **codec ref was seeded from the mock**, which advertised codecs the installed ffmpeg may not carry for the frame before the probe landed — it now starts empty; and a **test assertion gated on `video_available()`** could fail on a build with an encoder but no usable muxer, so it is gated on the offered containers instead. The picker also became a proper radio group (one tab stop, arrow keys, Home/End) as the design review asked. One finding was invalid: `check-codec.js` calls `page.close()`, and `openPage()` does return `close` as a function. Tests 224 → 226; `check-codec.js` is now 19 checks.

- Scope bookkeeping: the smartphone PWA is **out of the current implementation**. It needs its own build and deploy pipeline, shares nothing with the desktop packaging, and was only ever a "Not started" row that made "what is left" read as unfinished desktop work — so the PRD's status table and its PWA section are gone and the subphase lives in #42 with its full scope, constraints and draft acceptance criteria. The two "the future PWA must not advertise this" notes now point at that issue instead of an unnamed future phase. Document conversion is a direction under consideration; nothing has been written for it.

## 2026-12-08 (System theme, and a settings sheet that looks like a screen)

- **Theme has three states now, not two** (#43). `useTheme()` used to keep one ref holding the *resolved* theme, which meant the choice and the result were the same value — so "follow the OS" became inexpressible the moment anything was stored, and the header button could only ever flip between light and dark. It now exposes a pair: `themePreference` (`system` default when nothing is stored, so untouched installs behave exactly as before) and `theme` (always light or dark). Picking Light or Dark stops the `prefers-color-scheme` listener from having any effect, and picking System resumes it without a reload.

- **Both controls read the same refs, by construction.** The header switcher is one button cycling System → Light → Dark and shows a monitor, sun or moon for the *preference* (not the resolved theme — otherwise "you have not overridden the OS" would be invisible); its label names both, e.g. "Theme: System (dark). Switch to Light." Settings gained a Theme row with a three-pill `radiogroup` and a hint that reports what System resolves to. Both are fed by the single `useTheme()` call in `main.js` and emit the same setter, so neither keeps a local copy and nothing is forwarded between them — "no loose connection" is structural rather than synchronised.

- **Persistence stays in `localStorage`, deliberately.** `index.html` carries an inline copy of the resolution because it has to paint the `dark` class *before* first paint; a backend `settings.json` cannot be read synchronously there, so moving the theme to the settings file (as the output folder was) would trade a flash of the wrong theme for a tidier store. The two copies are now kept honest by a new `check-frontend.js` assertion covering the shared key and the "only light/dark are explicit" rule — verified to fail when the key drifts, since that failure is invisible in a headless run.

- **Settings sheet sized up**: 480×224 → 560×320 measured at an 874×527 viewport. It had been sizing itself from its one section, so it read as a popover over the converter; it now has `min-height: min(320px, 80vh)` (capped by the viewport, so a short window scrolls the body rather than spilling out of the overlay), a 600px max-height for the sections still to come, and 1.5rem body padding. `check-settings.js` pins the floor and the viewport cap.

- Verified: new `scripts/ui/check-theme.js` (22 checks) drives `Emulation.setEmulatedMedia` over CDP, so "System follows the OS" is exercised by actually flipping the media query — including mid-session, which no static check can see. It also walks both directions of header ↔ Settings agreement, the keyboard contract, and a reload. pytest 226, `check-frontend`, and all seven UI checks pass; `app.css` rebuilt with the pinned Tailwind build.

## 2026-12-10 (Phase 2.5 planned: AIFF and Opus audio)

- The next planned subphase is **2.5 — AIFF and Opus audio**, not the smartphone PWA: two more audio outputs on the converter that already writes MP3/WAV, instead of a separate web build with its own pipeline. It is written up in the PRD with its status row and section, and tracked as an issue.

- Both targets are verified present in the shipped ffmpeg build before being written down, since the ring and the gates depend on it: `pcm_s16be` with the `aiff` muxer, and `libopus` with the `opus` (Ogg Opus) muxer. Encoded one clip through each (`-vn -c:a pcm_s16be` → 706 kb/s big-endian PCM; `-vn -c:a libopus -b:a 128k` → 48 kHz Opus, 153 kb/s) so the planned command lines are measured rather than assumed.

- Two things the write-up pins down rather than leaves to implementation: Opus needs a **second quality mapping** because libopus takes `-b:a` bitrate while libmp3lame takes `-q:a` 0–9, and AIFF ignores the slider at all (uncompressed, like WAV). And this is **outputs only** — the audio converter still reads video containers, so `.mp3 → .opus` stays out of scope, with widening audio *inputs* recorded as its own open decision.

- Phase 2.5 shipped. `AUDIO_OUTPUT_ENCODERS` gains `aiff: pcm_s16be` and `opus: libopus`, with `aiff`/`opus` in the muxer table — the latter being the name that matters, since `.opus` is Ogg Opus and ffmpeg's muxer is `opus`, not `ogg`. `opus_bitrate()` joins `mp3_quality()`: slider 0–100 onto 64k–192k with the untouched default at 128k, which is both the middle of that window and the bitrate the video path already pairs with Opus, so "Default" and "halfway" stay the same request. AIFF passes no quality flag at all.

- Verified end to end through `FluxAPI.convert` with the real sidecar: MP3 46 kb/s, WAV `pcm_s16le` 705 kb/s, AIFF `pcm_s16be` 705 kb/s, Opus 48 kHz — and the slider demonstrably moves Opus (9.5 KB at quality 0, 27.5 KB at 100). Every output is audio-only, which is what `-vn` is there for. `tests/test_vendor_ffmpeg.py` now pins `pcm_s16be` alongside the other shipped encoders, and its parametrised audio test covers all four targets rather than two.

- Parity followed the usual contract: the `useFlux.js` mock's outputs/kinds/rings, `TARGET_PREFERENCE` in `main.js` (a missing entry silences the preselect), and `check-donut.js`, which had `['MP3', 'WAV']` hardcoded and now asserts the four-slice ring. No `window.py` change was needed — the native picker lists *inputs*, and these are outputs. pytest 226 → 232.

## 2026-12-11 (version has one pin)

- The version used to be recorded in four places — `pyproject.toml`, `uv.lock`, `src/flux/__init__.py` and a `#define` fallback in `installer/flux.iss` — and every bump was four hand edits that drifted whenever one was missed (the fallback sat at 0.1.0 while the project was at 0.2.0). There is now exactly one pin: `project.version` in `pyproject.toml`, which `uv version --bump` rewrites together with `uv.lock`.

- `flux.__version__` derives instead of declaring: `importlib.metadata` first (present in a venv and in the frozen build, where `flux.spec` now collects it with `copy_metadata("flux")`), then `pyproject.toml` at the repository root — or, in a frozen layout, the copy bundled beside it. The fallback's location is the subtle part: a frozen module's `__file__` sits under `sys._MEIPASS/flux/`, so `<repo>/pyproject.toml` is one *more* level up than in a source checkout, and the resolver probes both depths rather than assuming either. `flux.spec` bundles `pyproject.toml` at the bundle root for that fallback.

- The installer's fallback literal is **gone**. `release.yml` and `test.yml` always pass `/DMyAppVersion`, so the fallback only ever served manual local builds — and a stale one mislabelled them. A missing definition is now a build error (`#error`), which is the honest failure. `release.yml` also dropped its init-version comparison: with one pin there is nothing to compare, and the tag-vs-pyproject check is the whole gate, with the built exe's `--version` smoke test still proving the frozen path.

- Verified: `importlib.metadata` reads 0.6.0 in the venv, and the pyproject fallback resolves 0.6.0 both from a source layout and from a simulated `<_MEIPASS>/flux/` layout with metadata blocked. `tests/test_version.py` now pins the absence of literals as well as their agreement; the packaging test's fallback assertion inverts to "must not exist". pytest 232 → 236.

## 2026-12-12 (Phase 3.0 planned: Markdown and PDF documents)

- v0.6.0 shipped, so **Phase 2 is closed** and the next phase is **documents**, not the smartphone PWA (#42). Nothing is implemented yet: this round is the research and the write-up, and the session was renamed off "Phase 2.0" because that is no longer what it is.

- Split into four subphases by *what the work is*, not by file extension: **3.0** makes documents a family (converter, dependencies, gating, third ring, packaging), **3.1** parses (md → HTML/TXT, PDF → TXT, PDF → first page as any image), **3.2** renders and reconstructs (md → PDF, PDF → MD), **3.3** is a candidate list (DOCX/HTML/EPUB, one-to-many outputs). The PRD carries the status table and the per-subphase limits; DECISIONS carries the argument.

- Research was **measured, not quoted**. Every candidate was pulled from PyPI and its **unpacked** wheel measured, because PyInstaller ships unpacked files and the download figure understates a binary-carrying package by roughly 2×. That corrected a number this project was already repeating: `pypdfium2` is **8.14 MB unpacked**, not the "4.0 MiB" of its wheel — the Phase 2 sizing note was quoting a download.

- Chosen: **`pypdfium2` (8.14 MB, BSD-3 over Apache-2.0 PDFium) + `mistune` (0.25 MB, BSD-3)** = 8.39 MB of payload, but only **3.20 MB compressed** — measured by running the payload through LZMA2 the way Inno Setup does, since the installer ships compressed rather than raw. That is the number that matters: 46.2 MiB → roughly 49 MiB, **+3 MB on the download**, and the app stays as lightweight as it was. Rejected with numbers: `PyMuPDF` (60.13 MB download, AGPL), `pandoc` (221.06 MB of `pandoc.exe`), `pdfminer.six` (8.16 MB, no renderer, drags `cryptography`), `html-to-markdown` (19.7 MB unpacked Rust extension), `WeasyPrint` (needs native Pango/Cairo — the same reason `cairosvg` was excluded in 1.3), and `html2text`, whose licence is **GPLv3 with an empty metadata field** — confirmed by reading the `COPYING` inside its wheel.

- **The licence line moved.** Phase 2 could accept GPL `ffmpeg` because it stays a subprocess over argv and pipes; a Python PDF engine is *imported into the process*, so AGPL/GPL there would make Flux itself a derivative work. That is why a permissive 8.14 MB library beats a better 60 MB one, and it is now a standing rule for adding a dependency rather than a one-off.

- **Markdown → PDF costs zero bytes.** pywebview 6.2.1's EdgeChromium backend exposes the WinForms `WebView2` control, and the bundled `Microsoft.Web.WebView2.Core.dll` contains `PrintToPdfAsync` — verified by reading the assembly, not assumed. So Phase 3.2 renders through the same engine the app already ships, with our own print stylesheet. The risk is that it returns a .NET `Task` and needs a second *hidden* window, so it is spiked before 3.1 commits to formats. The CDP port the UI checks use is explicitly **not** the mechanism — it is drivable by any local process.

- Behaviour checked rather than assumed: `pypdfium2` extracted 3,713 chars from a 3-page synthetic PDF in 148 ms with correct reading order (`pypdf` is 6× faster at text at 1.79 MB, and cannot draw a page — not worth shipping both), and `page.render(scale=2)` produced 1191×1684 RGB in **11 ms**, which is the whole PDF → image feature.

- **A security finding for the plan:** `mistune` passes raw HTML through by default — a `<script>` in a test document survived into the output. That is correct renderer behaviour and unacceptable here, because Flux *is* a WebView with `FluxAPI` bound. 3.1 must render with `escape=True` or sanitise, and no converted document may be loaded in the app's own webview.

- Three plumbing constraints shaped the split more than the dependencies did. **One input row produces exactly one output** (`ConversionResult.outputs` is one `(input, output)` pair, and that pairing is what puts a result on the right row), so PDF → image is **first page only** in 3.1 and one-image-per-page waits for a contract change. **A format has exactly one writer** (`register()` raises on duplicates), so PDF → image works the way video → stills does: the *image* converter declares `pdf` as an input. And **the donut rings are a literal** `{"image": [], "video": []}`, so a third ring is a code change there, not a registration side effect.

- Packaging checked: `pyinstaller-hooks-contrib` 2026.7 already ships `hook-pypdfium2_raw` (collects `pdfium.dll`) and `hook-mistune` (collects its plugins), so `flux.spec` needs no new collection code — unlike pillow-heif. What gets pinned is the outcome, with the real bundle delta measured on a build.

- Docs updated for the plan, not the implementation: PRD gains the Phase 3 overview, the subphase status table and per-subphase sections with limits, three new Non-Goals (document editing, OCR, faithful PDF → MD) and Phase 3.0/3.1 acceptance criteria written as **unchecked** boxes; ARCHITECTURE gains the document pipeline and the in-process licence boundary; DECISIONS gains two entries. The measured research lives in `research/phase3-documents/REPORT.md`, which is gitignored by design — the tracked docs stand on their own.

- Each subphase is tracked as its own issue — #48, #49, #50, #51 — cross-linked, with 3.0 carrying the other three as a task list and the PRD's status column naming them. Same reasoning that put the PWA in #42: "what is left" is one honest list rather than a hint in Non-Goals.

## 2026-12-12 (Phase 3.0 shipped: Markdown to HTML and plain text)

- **Documents are a real family now.** `DocumentConverter` registered against the existing `BaseConverter` with `kind="document"`, no interface change — the third backend the registry was built to take. Markdown converts to HTML (standalone file, CSS inlined) and to plain text (the same parse, walked for text), through the shared `convert_files()` batch loop, so unique naming and cleanup-on-failure are the behaviour images and video already have.

- **One dependency, deliberately, not two.** `mistune` only — `pypdfium2` waits for 3.1. An empty converter could not register against anything (`register()` maps *output formats*), so "foundations only" would have been structure awaiting a caller, and shipping the PDF engine early would have been 8.14 MB that nothing imports. The Markdown slice makes every part of the subphase observable, and it costs **42 KB** in the frozen bundle: 26 modules, 144 KB of source, PYZ-compressed, all 12 plugin modules collected. Measured from the build's own TOC, because pure-Python modules live inside the appending archive and never appear as files under `dist/`.

- **The gate answers without importing.** `markdown_available()` uses `importlib.util.find_spec`, so the app knows whether document formats exist without loading the renderer; the import happens in the renderer, on the first conversion. Pinned by a subprocess test asserting `mistune` is not in `sys.modules` after `flux.window` is imported — a module-scope import would have looked fine in every conversion test and slowed the launch path silently.

- **Raw HTML is escaped.** `mistune` passes `<script>` and `<img onerror=...>` through by default (verified before writing the code). Flux is itself a WebView with `FluxAPI` bound, so HTML output shows the tags as text and TXT drops them outright. A converted document is never loaded into the app's own page.

- **The donut's ring set is derived, not listed.** `supported_output_rings` used to start from a literal `{"image": [], "video": []}`, which no third family could join; it now comes from the converters' kinds. The donut needed no code change — it already cycled whatever rings it was given — so this was `TARGET_PREFERENCE`, the `useFlux.js` mock, the native picker entry and a new document-ring cycle in `check-donut.js` (plus explicit `Document`/`DOC` labels where the fallback used to infer them).

- **Two bugs the tests did not catch until the output was read.** mistune's AST puts the header cells directly under `table_head` with no `table_row` wrapper, so a header rendered as `AB` instead of `A | B`; and `task_lists` renames `list_item` to `task_list_item`, so a checklist glued itself to the block after it (`doneprint(1)`). Both are now pinned by the text-rendering test, which asserts a table row, a heading and a code block each land on their own line.

- Packaging needed no spec work: `pyinstaller-hooks-contrib` already ships `hook-mistune`, which collects `mistune.plugins` because mistune ≥ 3.0 loads them indirectly. What is pinned instead is the property that lets the hook reach the package — a **literal in-function import** (a dynamic import is invisible to PyInstaller's analysis, and the frozen app would offer document formats with no renderer behind them) and no module-scope import. Verified falsifiable: swapping in `importlib.import_module` fails the pin.

- Tests 243 → 258 (15 document-converter/packaging tests, three parity tests extended for the fourth kind), `check-frontend` and all seven UI checks green, and the frozen exe still smoke-tests at `flux 0.6.0`. Falsification was the rule throughout: removing `escape=True`, restoring the old ring literal, and downgrading the import to dynamic each produced a failing test before the fix went back in.

## 2026-12-12 (Phase 3.1 shipped: PDF in — text out, and pages as images)

- **PDF is an input family now.** `pdf → txt` reads the text layer page by page and `pdf → first page → any image format` rasterises through PDFium and hands the page to the existing Pillow pipeline. `pypdfium2` becomes a dependency here, and only here: nothing imported it before this subphase existed.

- **`txt` forced the family to split by output.** The registry allows one converter per output format, and `txt` has two legitimate producers — the Markdown walk that already feeds HTML, and PDF text extraction. Rather than teach the registry per-pair routing (a rule change for image, video and audio too), the family became `MarkdownConverter` (md → html) and `PlainTextConverter` (md, pdf → txt). The user-facing matrix did not move: a `.md` row still offers HTML and TXT. DECISIONS 2026-12-12 has the argument.

- **PDF → image is an extra input, not a second writer.** The image converter declares `pdf` exactly as it declares `VIDEO_INPUT_FORMATS`: `_rasterize_pdf` renders page 1 at `scale=2` (~1190×1684 for A4) to a temp PNG, and every image option — quality, transparency, ICO sizes — then applies to a page exactly as to a photo. `png` keeps its single writer. The temp file follows the video frame's rule: unlinked on success, failure and cancel.

- **A pdf row is pinned to what it can actually do**: text plus every still target, never HTML and never a video or audio target. HTML is a rich rendering of *Markdown*; a PDF's text is not Markdown, so that pair does not exist rather than existing and half-working — asking anyway reports the input as unsupported instead of rendering bytes that are not markdown.

- `pdf → txt` deliberately invents nothing. It returns the PDF's own text layer in page order with one blank line between pages; headings, lists and paragraphs are the Markdown reconstruction's job (3.2), and mixing the two would fill a "plain text" file with guessed structure. A page with no text layer is refused with "no text found" rather than written blank, and PDFium's unmappable-glyph control codes are stripped.

- **Gating is per library, not per family.** A build with the PDF reader but no Markdown renderer still converts PDFs; with neither, the converters declare nothing and the document ring never appears. Both are imported with literal in-function statements so `hook-mistune` and `hook-pypdfium2_raw` can reach them, and both are off the startup path — pinned by a subprocess check on `sys.modules` and by a packaging test over *both* readers.

- Tests 264 → 275 (PDF text extraction, the no-text-layer refusal, a broken PDF, the pdf-row matrix, a PDF page rendered to PNG and asserted non-blank, and the per-library gating cases), `check-frontend` and all seven UI checks green, and the suite is 258 passed / 17 skipped in the no-sidecar shape CI runs.

## 2026-12-15 (Phase 3.2 shipped: Markdown to PDF, and PDF back to Markdown)

- **Both remaining document conversions are in.** Markdown → PDF prints the *same* standalone HTML the HTML target writes, through WebView2's `PrintToPdfAsync` on a hidden second window — no new dependency, and the PDF is laid out by the engine the app already ships. PDF → Markdown reads `pypdfium2` page objects and infers structure: headings from font size, **bold and italic from the font's own name and weight**, code blocks and inline code from a monospace family, lists from their markers, paragraphs from the gap between lines, wrapped lines rejoined, hyphen splits healed.

- **`md` is a third writer in the family, and one per output format still.** `MarkdownConverter` now writes `html` and `pdf` (the print of its own HTML), `PdfConverter` writes `md`. The derived matrix follows: a `.md` row offers html/pdf/txt, a `.pdf` row offers md/txt plus every image target — and no PDF offers HTML, no Markdown offers itself.

- **The print stylesheet carries the fidelity contract, because the HTML is the only thing CI can test.** `@media print` sets A4 with 18 mm margins, `print-color-adjust: exact` so header shading survives, `white-space: pre-wrap` + `overflow-wrap: anywhere` so a long code line wraps instead of clipping, `break-inside: avoid` on rows/images/code, and `break-after: avoid` on headings so none is stranded at a page bottom. A `<base>` tag anchors relative image paths to the source document's directory — in the HTML export and in the print view alike.

- **Font names, not glyph boxes.** Measuring size from a run's bounding box was wrong (a line of "acemn" is shorter than one with descenders, so a 10 pt bullet read smaller than 10 pt prose) — the PDF's own font object gives the size and the name, and the name is what makes bold/italic recovery possible at all. Code keeps its leading whitespace because monospace whitespace *is* structure; prose collapses it.

- **A corpus replaced the adjectives.** Issue #50 was rewritten as an element-by-element contract, and `tests/documents/corpus/*.md` now holds the files: blocks and inline elements, tables with alignment, code with a 200-character line, raw HTML, a remote image and a relative one. `tests/test_documents_fidelity.py` asserts each row of that table against the rendered HTML — headings, `<strong>`/`<em>`/`<del>`, task-list checkboxes that are boxes and not the literal `[x]`, table alignment, escaped `<script>`, the print stylesheet's rules, the `<base>` anchor.

- **The one thing CI cannot run is the print itself.** WebView2 will not initialise a control headlessly, so the printer is a seam (`MarkdownConverter(printer=...)`) and the suite pins everything around it: the HTML handed over, a failed print leaving no file behind, `pdf` vanishing from the target list when printing is unavailable. The real round-trip is an unchecked acceptance criterion and needs one desktop run.

- **The donut's colour ramp ran out of resolution again** at 22 slices: computed style rounds to whole HSL, and a ramp that moved only saturation and lightness topped out around 13 distinct colours, so two formats shared a rim — `check-layout.js` catches that, every time. The first fix widened the **hue** from 336 to 356, which made the end of the ramp read as pink next to the rest of the ring; the accent's single hue (348) stays, and distinctness comes from a deeper lightness span instead — 55% down to 30%, bright crimson to dark red, all 22 unique.

- Tests 280 → 304 (the corpus, PDF → Markdown recovery, the print seam, gating), `check-frontend` and all seven UI checks green, and the matrix parity pins extended for the two new outputs.

## 2026-12-23 (Phase 3.3 shipped: HTML input, one file per PDF page, DOCX surveyed)

- **One input writes many outputs.** `ConversionResult.outputs` is now `(input, outputs)` — one entry per input holding every file it wrote, with `output_paths` derived — so a multi-page PDF becomes one image per page instead of only the first. A one-page PDF keeps its plain `report.png`; a multi-page one writes `report-page-1.png`, `report-page-2.png` … Pages render and encode one at a time (a long document holds one page's pixels), and a failure on a later page unlinks the earlier pages, so a failed row still leaves nothing behind. The bridge sends `outputs: [{input, outputs: [...]}]`, `applyOutputs` keeps the list on the row, and the row lists every file it wrote with the full path in the tooltip.

- **HTML is the way back to Markdown.** `markdownify` (0.09 MB MIT + BeautifulSoup 0.39 + soupsieve 0.22) joins the document family, reading only the `<body>` — the head is title and stylesheet, not content — with a small converter that keeps task-list `[x]`/`[ ]` checkboxes. The probe round-tripped the rendered `tables.md` corpus to a pipe table intact, and that is now a test. The matrix gives `.html`/`.htm` rows `md` and nothing else; the md-writing converter is renamed `ToMarkdownConverter` since its inputs are no longer PDF-only.

- **DOCX stays a survey, with numbers.** Measured on this machine: mammoth 0.15 MB + cobble 0.01 MB (BSD-2, pure Python, no hook) reads DOCX into HTML that markdownify turns into headings, emphasis and bullets; docx2txt (~0.02 MB) reads flat text; **python-docx costs 1.47 MB + lxml 8.67 MB = 10.14 MB**, the only candidate that reads structure or writes a `.docx`, with hooks-contrib already shipping `hook-lxml.py` and `hook-docx.py`. Recommended for a future subphase: mammoth for `docx → md`, docx2txt for `docx → txt`, python-docx + lxml as the price of `md → docx`. Nothing DOCX ships in 3.3.

- **3.1's "first page only" limit is gone** from the PRD's status table, conversion table, limits list and acceptance criteria in the same change that made it untrue, and the image converter's docstring describes per-page output. Two `markdownify`-adjacent packaging facts are pinned with the mistune ones: a literal in-function import and a `find_spec` gate.

- Tests 318 → 331 (multi-page naming and cleanup, a partially-failed batch, HTML round-trips, gating per library, the bridge's grouped progress payload, picker and preview pins), `check-frontend` and all eight UI checks green (`scripts/ui/check-outputs.js` is the new one), 331 in the Linux-shaped run with printing unavailable, and `app.css` rebuilt for the row's output list.

## 2026-12-23 (DOCX input shipped: the cheap half of the survey)

- **DOCX reads back to Markdown.** mammoth 0.15 MB + cobble 0.01 MB (BSD-2, pure Python, no hook) maps Word's own styles onto semantic HTML — headings, bold and italic, bullet and numbered lists, tables — and the HTML reader that shipped hours earlier turns that into Markdown. A `.docx` row offers `md` and nothing else. DOCX output stays declined: `md → docx` needs python-docx + lxml at 10.14 MB, 60x the reader's price.

- **The gate is `mammoth and markdownify`.** The second half of the pipeline is markdownify's, so a build missing either offers no `.docx` row rather than a row that fails; mammoth is imported with the same literal in-function statement the other document libraries use, pinned by the packaging test.

- **Tables get their header back.** mammoth emits `<td>` cells and never `<th>`, so the shared HTML reader turns on markdownify's `table_infer_header` — without it a DOCX table came out with an empty header row above the data. An HTML table that has a `<thead>` renders exactly as before.

- **The test suite builds its own DOCX.** `tests/docx_fixture.py` writes the OOXML zip by hand (content types, relationships, document, styles, numbering), the same choice `pdf_fixture.py` made for PDFs — so python-docx stays out of the dev dependencies as well as the app.

- **The issue is the follow-up record.** #51's five criteria are ticked, DOCX input is added and delivered, and what stays out (DOCX output, EPUB/ODT/RTF, thumbnail sheets) is written down there instead of being implied.

- Tests 331 → 337 (the DOCX round trip, broken and empty documents, per-library gating and the markdownify dependency in the DOCX gate), `check-frontend` and all eight UI checks green, 337 in the Linux-shaped run.

## 2026-12-23 (v0.7.0 shipped: Phase 3 closed)

- **v0.7.0 carries all of Phase 3.** The bump was one command — `uv version --bump` moves the single pin in `pyproject.toml` and `uv.lock`, `flux.__version__` derives from it, and the installer takes `/DMyAppVersion` from the tag — so there was no literal to chase. Four subphases shipped documents: 3.0 the family with Markdown (#48), 3.1 PDF in (#49), 3.2 Markdown → PDF and PDF → Markdown (#50, print path verified by hand) and 3.3 HTML and DOCX input with one-to-many outputs (#51).

- **The README and the site caught up with the app.** Both were still v0.2.0-era copy — "six formats, both directions", "thirty conversion paths", "runtime dependencies: Pillow, pywebview" — so the feature list, the tech-stack table, the image matrix (HEIC added, now 7×6), the at-a-glance facts (30 readable format names, 20 targets, 312 pairs in the shipped build) and the release instructions (`uv version --bump`, one pin) now say what v0.7.0 actually is.

- **What stays out is written down, not implied.** Issue #51's "Deliberately not implemented" list is the honest remainder: DOCX output (python-docx + lxml, 10.14 MB), `docx → txt` (docx2txt, ~0.02 MB), EPUB/ODT/RTF (never surveyed) and the video thumbnail sheet the one-to-many contract unlocks but no conversion implements.

- Tests 337 passed; `check-frontend` and all eight UI checks green; the repo at that point is the merged Phase 3.3 branch with the README/site copy brought up to v0.7.0.

## 2026-12-24 (security audit findings closed: #55–#60)

- **ffmpeg only reads local files now.** `INPUT_PROTOCOL_ARGS = ("-protocol_whitelist", "file")` sits immediately before every `-i` — the audio, video and image converters plus the video preview — because ffmpeg picks its demuxer by probing content, so an HLS playlist named `clip.mp4` would otherwise make the encode fetch the segment URLs it names. Pinning `-f` too was rejected: the suffix→demuxer map is lossy for this input list. Worth knowing: the bundled ffmpeg 9.0.2 already defaults HLS to `file,crypto,data`, so exposure was version-dependent — the pin makes the confinement ours; a structural test walks the AST so a future fifth input cannot omit it.

- **Two unbounded allocations capped.** The animated-GIF chain refuses over 200 frames or 200 M accumulated pixels with an explicit per-file error (truncating would silently hand back a different animation), and `run_ffmpeg` keeps only the last 200 stderr lines while still draining the pipe, since a stalled reader would block ffmpeg and cancel would never reach it.

- **The remote-image guard is scheme-aware.** `_is_remote_image` treats a URL as unsafe when it starts with `/` or `\` (raw or percent-decoded) or carries any scheme before the first `?`, `/` or `#` — `http:/host`, `http:host` and `\\host` normalise to a network fetch in a browser and were emitted as live `<img>` before. Relative paths (`images/a.png`, `./a.png`, `#anchor`) stay live; drive-letter paths and `data:` URIs become alt text, documented as deliberate.

- **The installer toolchain is verified like the payload.** `release.yml` and `test.yml` download Inno Setup 6.7.4 from the upstream GitHub release, check its SHA-256 (`a5499293…0e8c`), and install it into a private folder — the old `choco install` was dead code besides unpinned, because `windows-latest` already ships Inno Setup and the "if ISCC.exe is missing" guard never fired. Every `actions/*` reference is now a 40-character commit SHA; `pages: write` and `id-token: write` moved from the Pages workflow to the deploy job only; the CSS job installs the Tailwind CLI from a committed `src/flux/frontend/package-lock.json` (`npm ci` + `npx --no-install`), verified to reproduce the committed `app.css` byte-for-byte.

- **The preview bridge is bound to the user's own selection.** `pickFiles` and the drop listener record chosen paths through a module-level recorder (a method on `FluxAPI` would be callable from page script: pywebview's `js_bridge_call` falls back to `getattr` for any name the page sends, underscore or not); `getFilePreview` refuses unselected paths with `VALIDATION_ERROR` before probing existence, and image `maxEdge` is clamped to the 2048px modal ceiling like the video path — a null or non-numeric `maxEdge` now falls back to the 512px default instead of collapsing onto the "as stored" branch. Paths are compared under `normcase(abspath(expanduser(path)))` so case/separator differences do not break a real row.

- Tests 340 → 371 (argv whitelist per target + AST guard, stderr flood, animation ceilings, scheme-aware image URLs, selection binding, maxEdge clamp, workflow pins), 371 in the Linux-shaped run, `check-frontend` and all eight UI checks green, and the pinned CSS rebuild idempotent.

## 2026-12-24 (v0.7.1 shipped: the security-audit fixes)

- **v0.7.1 is the security patch for the audit findings (#55–#60), merged in #66.** The feature set of v0.7.0 is unchanged: ffmpeg inputs are pinned to the local `file` protocol, the animated-GIF and ffmpeg-stderr allocations are capped, the remote-image guard is scheme-aware, the preview bridge is bound to the user's own selection with the image `maxEdge` clamped, and the installer toolchain and CI supply chain are pinned and verified. The bump was `uv version --bump patch` on the single pin (`pyproject.toml` + `uv.lock`); the README examples and the site's fallback badge and footer moved to 0.7.1, while the PRD's "Phase 3 shipped in v0.7.0" stays a historical fact.

- Tests 371 passed in both suite shapes; `check-frontend` and all eight UI checks green; the pinned CSS rebuild stays byte-identical; the tag is `v0.7.1`.

## 2026-12-25 (The site is generated, not edited — issue #67)

- **`docs/index.html` became a template, and `scripts/build-site.py` fills it.** The generator is stdlib Python: the version, release date, download URLs, file sizes and the installer's SHA-256 come from the latest published release and its assets; the format matrices and their counts come from `ConverterRegistry` via `getSupportedFormats()`; the changelog and the 20 recent commits are fetched once at build time and baked in as HTML; the dependencies come from `pyproject.toml`. The page reads complete with JavaScript disabled — the only script left is the theme toggle.

- **The matrix is the shipped build's, on any machine.** A CI runner has no bundled ffmpeg and no WebView2 print engine, so the builder answers the capability gates from the encoder tables in `flux.services.ffmpeg` and assumes the print engine — the same 30 readable formats, 20 targets and 312 pairs the Windows build reports, computed identically on ubuntu. The gates are restored afterwards, so the test suite still sees the real ones.

- **The builder refuses to publish a broken page.** It validates what it wrote — leftover placeholders, local assets and in-page anchors that do not resolve, plaintext `http://` links, a page that does not show the release it was built from, a page that still calls the GitHub API — and exits non-zero. Release bodies and commit subjects are escaped and rendered as text, never as markup.

- **The site rebuilds itself from a release.** `pages.yml` now triggers on `release: published`, a weekly schedule and manual dispatch alongside `push` to `main` (paths extended to the registry, `pyproject.toml` and the builder); its build job runs `uv sync` and the generator, and the deploy job smoke-checks the live page, its four assets and the installer URL the page links to. `test.yml` gained a `site` job that runs the same build on every pull request. The copy was refreshed too: title and description are the full converter, a promo video from the README, an installer-vs-portable download section with sizes and SHA-256, and the repo description/homepage set.

- Tests 371 → 402 (31 new in `tests/test_site.py`: a full build from a fixture payload, escaping, draft/prerelease filtering, the 30/20/312 pin, matrix-vs-registry parity, the validator's failure modes, and the workflow wiring), all green; the live build against the real v0.7.1 release passes its own validation and renders without overflow or console errors at 1040px and 390px.

## 2026-12-25 (The site shows the app — issue #78)

- **The hero carries the app's format donut, ported rather than pictured.** The same geometry as `FormatDonut.js` (100×100 units, outer 47 / inner 24 radii, rim inset 2, needle at 49.6, hover lift 1.8), the same hash-stable crimson ramp and the same interactions, in plain CSS and vanilla JS: hover or focus floats a slice, glows it and sweeps the needle; a click selects it; the centre puck cycles image → video → audio → document with the settle animation; slices are focusable and select on Enter/Space; the puck is a real `<button>`. `build-site.py` computes the slice paths, labels, colours and ticks from the registry's `rings` and ships them as data beside a server-rendered image ring, so the page is complete with JavaScript disabled, and the validator checks the donut's rings against the registry slice for slice. A porting slip caught by a real-mouse test: the label needed the app's `pointer-events: none`, or the pointer lands on the text and the slice never hovers.

- **A visual pass in the same colours.** Two-column hero (copy beside the ring, stacked under 860px) with a generated stat strip (version, pairs, installer size, offline), a three-step "how it works" row with the app's alpha-checkerboard as the badge texture, surface cards for download and features with hover lifts that `prefers-reduced-motion` turns off, and the screenshots section. No new colours, no dependencies, no CDN.

- **Screenshots are captures of the real frontend.** `scripts/ui/capture-screenshots.js` drives the instrumented copy the UI checks use (four queued rows, mock bridge) and writes `docs/screenshots/app-light.png` / `app-dark.png`; the page swaps the pair with the theme via CSS, like the logos.

- **The facts that lived only in the README moved onto the page.** Privacy and network behaviour, requirements and the source install, a five-question FAQ, the two licences, and links to the README, PRD, architecture, decisions, timeline, releases and issues — all static HTML, all with the version, sizes and counts still coming from the generator. The template also went back to its original name, `docs/index.html`.

- Tests 408 → 415 (screenshots published and theme-swapped, the donut's rings matching the registry, the served image ring, the preselected slice, colour stability across rings, and two validator failure modes), all green; seven new guards falsified one at a time; and a Playwright pass over the built page: real-mouse hover floats the slice and sweeps the needle, a real click selects, clicking the puck cycles all four rings, keyboard focus + Enter and Space select, light/dark swaps the screenshot and the ring's well colour, the hero is side-by-side at 1280px and stacked without overflow at 390px, the page still renders the whole image ring with JavaScript disabled, reduced motion kills the transforms, and the console reports zero errors or warnings.

## 2026-12-25 (Releases are gated on main — issue #71)

- **The release job checks the tag is an ancestor of `main` before it builds anything.** `release.yml` triggers on any `v*` tag and its only gate was the tag-against-`pyproject.toml` equality — a naming check, not an authorisation — so a collaborator who could create a tag could publish unreviewed code, which every installed copy's updater then offers (audit finding F-0301db3c07). The `test` job now checks out full history, fetches `main` and fails unless `git merge-base --is-ancestor "$GITHUB_SHA" origin/main`; `build-exe` also names a `release` environment so a required-reviewer rule can attach to the only job holding `contents: write`. Both sit in the workflow the tagged commit runs, so they stop the ordinary case — a tag on an unreviewed commit — and not a tag author who also rewrites `release.yml`; the control for that is a repository ruleset limiting who may create `v*` tags, or holding the publish credential in an environment secret.

- Tests 419 → 422 (`test_packaging.py`: the guard's exact polarity, no `continue-on-error`, the job's `needs: test`, the full-history checkout and the `release` environment name; and a real-git round that runs the workflow's own `run:` script and accepts a tag on main while rejecting a side-branch tag), all green; six mutations falsified one at a time.

## 2026-12-28 (The update installer is staged privately — issue #73)

- **The download no longer lands at a predictable path, and the digest is checked again at launch.** `download()` used a fixed `flux-update/` folder created with `exist_ok=True` and a plain `"wb"` open, so a lower-integrity process of the same user could pre-create it (or a junction) and redirect the write; and the checksum was compared once, leaving the file swappable in temp until the user pressed install (audit finding F-9be84c798d). Each download now gets its own `mkdtemp` directory, the `.part` and the final name are both created with `O_CREAT|O_EXCL`, a refusal takes the staging directory with it, and `installUpdate` re-computes `sha256_file` against the published digest the download was verified against (`CHECKSUM_MISMATCH` on a mismatch, `NOT_VERIFIED` with no digest on record).

- Tests 422 → 430 (updater: private staging dir, planted old path ignored, planted `.part` and final name refused, digest remembered and cleared on refusal, unexpected failure still cleans up, a truncated read mapped to a network error; install: a swapped installer and an unverified download refused at launch), all green; the new guards falsified one at a time.

## 2026-12-28 (The audit tail: bounded parses, a public bridge, local paths only — issues #69, #70, #72, #74, #75, #76)

- **The converters bound what a file asks them to allocate.** `_PDF_MAX_PAGES` (200) and `_PDF_MAX_TOTAL_PIXELS` cap PDF page rasterisation; still images are refused from the header above `_IMAGE_MAX_PIXELS` (40 Mpx) before `load()`; `DOCUMENT_MAX_BYTES` (256 MB) bounds whole-file reads and the sum of a DOCX archive's declared `file_size`s before mammoth parses it; PDF list nesting is clamped to `_MAX_LIST_DEPTH` (8) with sub-half-body sizes ignored as the indent unit (#69, #70).

- **The release build honours its lockfile and stops leaving the token around.** Every `uv sync` is `--locked`, `uv_build` is pinned to `==0.14.0` instead of a range, and the release checkouts set `persist-credentials: false` (#72).

- **The bridge exposes only public methods, and page-supplied paths stay local.** `create_window()` passes no `js_api` and registers an explicit allowlist through `window.expose()`; `_video_preview` re-checks selection and suffix; drops are admitted only for paths the platform queued (a recording list on pywebview's drop queue); UNC/device paths are refused lexically before any filesystem probe in `setOutputDir`, `openOutputDir`, `convert`, `getFilePreview` and `_video_preview` (#74, #75, #76).

- Tests 430 → 482 across the six issues (image caps, DOCX/PDF bounds, workflow locks and credential pins, drop provenance, bridge allowlist incl. a real `js_bridge_call` resolution, UNC/device refusal with probe-forbidding assertions), all green; each new guard falsified one at a time.

## 2026-12-30 (v0.7.2 shipped: the audit tail)

- **v0.7.2 is the release for the remaining audit findings (#69, #70, #72, #74, #75, #76), merged in #83 on top of v0.7.1.** The feature set is unchanged: the converters bound what a file asks them to allocate (PDF page and still-image pixel ceilings, 256 MB document reads and DOCX declared-expansion sums, PDF list-depth clamp), the release build honours its lockfile with `uv sync --locked`, an exact `uv_build==0.14.0` pin and `persist-credentials: false`, the bridge registers only its 13 public methods through `window.expose()`, drops are admitted only for paths the platform queued, and UNC/device paths are refused lexically before any filesystem probe. The bump moved the single pin (`pyproject.toml` + `uv.lock`) to 0.7.2 and the README examples (`flux --version`, the `ISCC /DMyAppVersion` line, the tag-and-push snippet) to match; the site needs no edit because `docs/index.html` is a template whose badge and footer take the version from the published release, and the PRD's "Phase 3 shipped in v0.7.0" and "Phase 2 shipped in v0.6.0" stay historical facts.

- Tests 482 passed (2:07 on the Windows suite), all green after the bump; the README's sample pytest output was refreshed to the real run, and the tag is `v0.7.2`.

## 2026-12-31 (The site actually follows a release — `workflow_run` on `release.yml`)

- **The site stayed on v0.7.1 after v0.7.2 shipped although `pages.yml` lists `release: published`.** The release was created by `release.yml` with the repository's `GITHUB_TOKEN`, and GitHub suppresses events raised with that token except `workflow_dispatch` and `repository_dispatch`, so no release-event run ever started; the bump commit's `push` run (18:21–18:22 UTC) finished before the release was published (18:23–18:26 UTC) and built v0.7.1 as latest.
- `pages.yml` now also triggers on `workflow_run` for the `release` workflow (`types: [completed]`), with the `build` job gated on `github.event_name != 'workflow_run' || github.event.workflow_run.conclusion == 'success'` so a failed release run publishes nothing; `release: published` remains for releases published by hand. The site was rebuilt for v0.7.2 with `workflow_dispatch` (run 52814859202) on 2026-12-30 while this fix was being prepared.
- Tests 482 → 483 (`test_site.py`: the `workflow_run` trigger on `release` and the success-only build guard), all green; the guard was falsified by removing it and dropping the success condition.

## 2026-12-31 (Code blocks that look the part — issue #68)

- **Fenced code is coloured by Pygments, with print forced light.** Pygments 2.21 joins the runtime dependencies (measured 4.97 MB raw / 1.36 MB zlib; `flux.spec` collects `pygments` submodules because lexers/styles load by name), gated like the other document libraries on `find_spec("pygments")` with literal in-function imports. `block_code` keeps `<pre><code class="language-…">` inside a `.code-block` wrapper, highlights known lexers with `HtmlFormatter(nowrap=True)` (leading whitespace and trailing newlines preserved), and falls back to escaped plain code for unknown languages (Mermaid included), a missing Pygments or any highlighting failure. Each export ships Pygments' `default` (light) and `monokai` (dark) token CSS scoped to `.code-block`, dark inside `prefers-color-scheme: dark`, light repeated last inside `@media print` with resets for the dark code/pre/th backgrounds, blockquote and table borders so a dark OS prints light ink; the fenced language token (reduced to identifier characters, capped at 32) drives a `data-lang` corner chip.
- **Mermaid fences render as inline SVG through the hidden WebView2 window.** The pinned Mermaid 13.0.0 bundle (2,661,855 bytes, SHA-256 `bf855332…71bc5`, MIT, from the npm tarball whose sha1 is pinned in the test) is vendored at `src/flux/assets/mermaid.min.js` with `LICENSE-mermaid.txt`; no CDN. `services/mermaid.py` writes a temporary `file://` page (the bundle and fence sources travel as escaped JSON), loads it in a hidden window, renders each fence in `default` and `dark` themes under `securityLevel: 'strict'`, polls `window.__fluxMermaid`, destroys the window and removes the temp folder; `render_html` sanitises each SVG (drops script/foreignObject/`on*`/external URLs, rejects unsafe style attributes or `<style>` element text, namespaces nested ids `flux-mermaid-<n>-{light,dark}…` with a suffix when two original ids clean to the same base) and wraps the pair in `.mermaid-light` / `.mermaid-dark` swapped by `prefers-color-scheme` and forced light in print. Any failure falls back to the source block per diagram; TXT output keeps the source, and `MarkdownConverter` takes an injected `mermaid_renderer` (real `render_diagrams` when `mermaid_available()`).
- **Spike + real end-to-end run.** `NavigateToString` failed with "Value does not fall within the expected range" on the 2.66 MB bundle (WebView2's 2 MB limit), so the page is loaded from a temp `file://` URL instead; a hidden window rendered flowchart, sequence, pie, gantt, class, state, ER, mindmap and timeline diagrams in both themes with no script tags, inline `<style>`, external URLs or inner ids, and strict mode escaped a hostile `<img onerror>` label. Real conversions through the converter produced a script-free HTML with 3 figures + 1 fallback and unique `flux-mermaid-{1,2,4}-*` ids, and Markdown → PDF through WebView2 printed a 1-page 60 KB PDF containing the diagram text (`Start Ok? yes Done`) and the highlighted code. A Playwright pass over the generated HTML confirmed computed styles: light keyword `rgb(0, 128, 0)` on `#f4f4f6`; dark monokai `rgb(102, 217, 239)` on `#1e1e22` with the dark diagram shown; print media under a dark colour scheme forced white background, light tokens and the light diagram; the `data-lang` chip rendered `"python"` and the page had zero scripts. A local `pyinstaller flux.spec` build smoke-tested `dist\flux\flux.exe --version` (`flux 0.7.2`), and its toc carries `flux.services.mermaid`, `mermaid.min.js` and the Pygments lexers/formatters/styles. No installer compile was run locally; the estimate is 52.15 MB setup + ~2.3 MB compressed ≈ 54.5 MB, well under the 100 MB cap (the uncompressed onedir payload is ~102 MB).
- Tests 483 → 513 (30 new: `test_documents_fidelity.py` highlighting/theme/print/chip/fallback + injected Mermaid figures/sanitizer/theme CSS, `test_documents_converter.py` Mermaid HTML/PDF/TXT/fallback/wiring, `test_mermaid.py` bundle pin + `.gitattributes` guard + layouts + availability + page escaping + fake-window rendering/timeout + sanitizer + `<style>` URLs + colliding ids, `test_packaging_documents.py` Pygments imports + spec collection), all green; the new guards were falsified one at a time. CodeAnt's review of the PR caught sanitizer gaps in `services/mermaid.py` - external `@import`/`url()` inside a `<style>` element was not inspected, CSS-escaped forms like `\75rl(` and `image-set()` URLs slipped past the literal check, and ids `a:b` / `a-b` collapsed to one namespaced id - all validated and fixed with tests. The Windows CI checkout also had the vendored `mermaid.min.js` converted LF→CRLF (523 extra bytes, digest mismatch), fixed by marking `*.min.js binary` in `.gitattributes`.

## 2026-12-31 (The installer puts `flux` on the user PATH — issue #85)

- **An installed copy now exposes `flux` in a new terminal.** `installer/flux.iss` had no PATH entry at all (`PrivilegesRequired=lowest` installs to `%LOCALAPPDATA%\Programs\Flux`, but `cmd` only looks on PATH), so `flux --help` / `flux --version` failed on an installed copy even though the executable itself worked by full path. The setup now rewrites the user PATH in `[Code]`: `CurStepChanged(ssPostInstall)` calls `UpdatePath(ExpandConstant('{app}'), True)` and `CurUninstallStepChanged(usUninstall)` calls it with `False`, with `ChangesEnvironment=yes` so Setup broadcasts `WM_SETTINGCHANGE`. `UpdatePath` splits `HKCU\Environment\Path` on `;`, drops empty entries (whose leading/embedded `;` Windows resolves to the current directory), compares entries case-insensitively, keeps exactly one copy of `{app}` on reinstall or silent in-app update, and writes the result back as `REG_EXPAND_SZ` (or deletes the value when nothing remains). The README's CLI section and the architecture's update paragraph say what a new terminal now gets; the installer compile check in `test.yml` is the one that runs ISCC on the new `[Code]` hooks.
- **CodeAnt review of the PR caught the declarative form and the weak tests.** The first cut used `[Registry]` rows with `ValueData: "{olddata};{app}"`, which turns a PATH already ending in `;` into `...;;{app}` - the current-directory empty entry the install was trying to avoid - and which no `[Registry]` check could normalise; moving the edit into `UpdatePath` removed that string entirely. The review also showed the tests matched loose substrings rather than control flow (swapping the uninstall write/delete branches or removing the delimited check still passed), so they now pin the whitespace-normalised guard blocks, branch conditions, case-insensitive equality function and the write/delete branch. The CI installer job then caught the last compile issue: `[Code]` is Pascal Script, so Inno's `;` comment lines are statements and ISCC aborted with `'BEGIN' expected`; the block now uses `//` comments, `_iss_code()` asserts no `;` comment line survives, and a local ISCC 6.7.4 compile of the script succeeds.
- Tests 513 → 515 (`test_packaging.py`: the `ssPostInstall`/`usUninstall` guarded hooks, the entry-splitting and dedupe conditions, the `REG_EXPAND_SZ` write and empty-value deletion), all green; mutations of the installer script were falsified one at a time.


