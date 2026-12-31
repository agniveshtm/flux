# Flux — Architecture

## System Layers & Data Flow

```mermaid
flowchart LR
    subgraph Desktop["pywebview Window (Native)"]
        FE["Vue 3 Frontend\n(src/flux/frontend)"]
    end

    Bridge["window.pywebview.api\n(JS ↔ Python Bridge)"]

    subgraph Backend["Python Backend (src/flux)"]
        API["API Layer\n(window.py)"]
        Conv["Converter Interface\n(converter.py)"]
        ImgConv["PillowImageConverter\n(image_converter.py)"]
        VidConv["FFmpegVideoConverter\n(video_converter.py)"]
        AudConv["FFmpegAudioConverter\n(audio_converter.py)"]
        FFmpegSvc["ffmpeg service\n(services/ffmpeg.py)"]
        FS["Filesystem\n(OS)"]
    end

    FFmpeg["vendor/ffmpeg.exe\n(sidecar process)"]

    FE -- "convert(files, format, options)" --> Bridge
    Bridge -- "calls Python API" --> API
    API -- "delegates to" --> Conv
    Conv -- "uses" --> ImgConv
    Conv -- "uses" --> VidConv
    Conv -- "uses" --> AudConv
    ImgConv -- "video→stills, video→GIF" --> FFmpegSvc
    VidConv -- "builds argv; shares the pump" --> FFmpegSvc
    AudConv -- "builds argv; shares the pump" --> FFmpegSvc
    FFmpegSvc -- "argv + pipes: progress, cancel" --> FFmpeg
    ImgConv -- "reads/writes" --> FS
    FFmpeg -- "reads/writes" --> FS
    ImgConv -- "progress callbacks" --> API
    VidConv -- "progress callbacks" --> API
    AudConv -- "progress callbacks" --> API
    API -- "emits progress events" --> Bridge
    Bridge -- "updates UI" --> FE
```

## API Surface (Exposed to Frontend)

| Method | Arguments | Returns | Errors |
|--------|-----------|---------|--------|
| `convert` | `{ files: { name, size, type, path }[], targetFormat: string, options?: { outputDir: string, quality?: number, dither?: boolean, icoSizes?: number[] } }` | `{ jobId: string }` | `VALIDATION_ERROR`, `UNSUPPORTED_FORMAT` |
| `getProgress` | `{ jobId: string }` | `{ status: 'pending'\|'running'\|'complete'\|'error', progress: 0-100, outputPaths?: string[], outputs?: { input: string, outputs: string[] }[], error?: string }` | `NOT_FOUND` |
| `cancel` | `{ jobId: string }` | `{ cancelled: boolean }` | `NOT_FOUND`, `ALREADY_COMPLETE` |
| `getSupportedFormats` | — | `{ input: string[], output: string[], kinds: Record<format, 'image'\|'video'\|'audio'>, targets: Record<input, format[]>, rings: { image: format[], video: format[], audio: format[] } }` — the single source of truth for the UI's conversion matrix *and* the donut's ring grouping (GIF appears in both image and video; the audio targets form the audio ring) | — |
| `pickFiles` | `{ multiple?: boolean }` | `{ paths: string[] }` | `CANCELLED` |
| `pickOutputDir` | — | `{ path: string }` | `CANCELLED` |
| `openOutputDir` | `{ path: string }` | `{ opened: boolean }` | `VALIDATION_ERROR`, `OPEN_ERROR` |
| `getFilePreview` | `{ path: string, maxEdge?: number }` | `{ dataUrl: string }` | `VALIDATION_ERROR`, `READ_ERROR`, `PREVIEW_UNAVAILABLE` |
| `checkForUpdate` | — | `{ available, currentVersion, latestVersion, notes, publishedAt, assetName, assetSize }` | `NETWORK_ERROR`, `NO_RELEASES`, `BAD_RESPONSE` |
| `downloadUpdate` | — | `{ started: boolean }` | `NO_UPDATE` |
| `installUpdate` | — | `{ installing: boolean }` | `NOT_DOWNLOADED`, `UNSUPPORTED_PLATFORM`, `INSTALL_ERROR` |

**Error shape**: `{ code: string, message: string, details?: object }`

### Previews

Previews cross the bridge as base64 data URLs, so the payload is bounded rather
than the file: `getFilePreview` decodes the image and re-encodes it with its
longest edge capped at `maxEdge` (default 512px, i.e. a row thumbnail).
`FileRow` therefore requests a thumbnail when it mounts and a larger render
(2048px) only when the fullscreen modal opens - fetching full resolution for
every row made peak memory scale with batch size while the extra pixels were
never displayed. `maxEdge <= 0` returns the stored bytes, still subject to the
`_MAX_PREVIEW_BYTES` cap, and a positive value is clamped to
`_PREVIEW_FULL_MAX_EDGE` (2048px) on the image path exactly as on the video
one - `maxEdge` is bridge input, so a page cannot ask for an unbounded
re-encode. Transparent images stay PNG, everything else re-encodes as JPEG.

**Only files the user chose this session can be previewed.** The suffix
allowlist says which *types* the bridge may read; the session's selection set
says *which files*. `pickFiles` records the dialog result and the drop listener
records the paths pywebview delivers, both through the module-level
`_remember_selected_paths`; `getFilePreview` refuses anything else with
`VALIDATION_ERROR` before the existence probe, so a refusal leaks nothing about
whether an unchosen path exists. The recorder is deliberately **not a method on
`FluxAPI`**: pywebview only *lists* non-underscore functions
(`get_functions`), but `js_bridge_call` falls back to a plain `getattr` chain on
the api object for any function name the page sends
(`webview/util.py`), so anything callable on the instance — underscored or not —
would be callable from page script. A module function is not an attribute of
the api object at all; the set itself is a `WeakKeyDictionary` keyed by the
instance, guarded by its own lock (bridge calls and drop delivery arrive on
different threads). Paths are compared under
`normcase(abspath(expanduser(path)))`, so case and separator differences between
the dialog, the drop delivery and the page do not break a legitimate row.

**The bridge exposes only the public allowlist, the drop path is not evidence,
and page-supplied paths stay local.** Because pywebview resolves an unknown
bridge name with a plain `getattr` chain over whatever was passed as `js_api`,
`create_window()` passes no `js_api` object; it registers an explicit list
(`FluxAPI.BRIDGE_METHODS`) through `window.expose()`, so an unlisted name
resolves to nothing (issue #75), and `_video_preview` re-checks the selection
set and the video-suffix allowlist itself rather than trusting `getFilePreview`
to have done it. A drop path is admitted only if the platform actually queued
it: a recording list installed as pywebview's drop queue remembers every
`(name, path)` the OS drop delivered, pywebview's own handler consumes the queue
entry before the listener runs, and the listener claims the event's
`pywebviewFullPath` against that record — a synthetic `pywebviewEventHandler`
event is neither admitted nor announced, and a delivery with no queue to check
against fails closed (issue #74). Finally, page-supplied paths are checked
lexically before any filesystem probe: `setOutputDir`, `openOutputDir`,
`convert` (output folder and every input), `getFilePreview` and `_video_preview`
refuse UNC and device spellings (`\\host\share`, `//host\share`, `\\?\…`,
`\\.\…`, drive-relative `C:foo`, device-name segments like `NUL`) with
`VALIDATION_ERROR`, so a page cannot make the app open an SMB session or use
`is_dir()` as an existence oracle (issue #76).

Video inputs are previewed as a poster frame: the same call runs the bundled
ffmpeg with a fast seek one second in (`-ss` before `-i`), falls back to 00:00
for clips shorter than that, and pipes one MJPEG frame back (no audio). The
result is still a `data:image/jpeg` URL, so rows and the modal use the existing
`<img>` path with no player and no full file on the bridge. A build without
ffmpeg returns `PREVIEW_UNAVAILABLE`; the video row cannot exist there anyway,
because the converter registers no formats.

The frame is scaled with `scale=min(iw,edge):min(ih,edge):force_original_aspect_ratio=decrease`,
so **both** dimensions are capped and a portrait clip can no longer derive a
tall edge past `maxEdge`; `min()` also keeps a small clip from being upscaled.
`maxEdge` is clamped before ffmpeg starts: `<= 0` means the thumbnail default
(512px - the image path's "as stored" has no video equivalent), and anything
larger is held to the modal ceiling of 2048px, so a bridge caller cannot make
ffmpeg allocate an arbitrary frame. The input is read with
`-protocol_whitelist file` ahead of `-i`, the same rule every converter's ffmpeg
argv follows.

### Dialog results

`create_file_dialog` does not return a consistent type: the WinForms backend
returns a bare string for a single-select OPEN dialog, a tuple of paths for a
multi-select one, and a single-element tuple for FOLDER - the folder dialog is
a re-purposed `OpenFileDialog` whose `FileNames` list is re-wrapped
(`webview/platforms/winforms.py`, `OpenFolderDialog.show`). Selections are
therefore normalized (`_dialog_paths` / `_first_path`) instead of stringified:
`str()` on the tuple stores repr text (`"('C:\\dir',)"`, separators doubled),
which no filesystem call accepts and which made every conversion fail with
`The output directory does not exist`. The frontend applies the same
normalization (`normalizeDirPath`) to what the picker returns and to the value
it reads back from `localStorage`, so a directory persisted in the unusable
shape by an earlier build is migrated instead of re-used. That value only
survives between launches because WebView2 is started non-private (see
Packaging); the default private profile discarded it on every exit.

### Dropped files

A native drop reaches the page as File objects only - the paths of the dropped
files live in WebView2's `CoreWebView2File` additional objects, which pywebview
hands to Python exclusively while a Python-side DOM drop listener is registered
(`FluxAPI.attach_drop_listener`). The page therefore renders dropped rows with a
blob-URL thumbnail and no path, and Python pushes the real paths back as a
`flux-dropped-paths` CustomEvent (`{ detail: { files: [{ name, path, size }] } }`)
once the drop lands, at which point the row is enriched and its preview is
re-fetched as a data URL. Nothing about this flow can be primed from JavaScript:
a JS-side bridge call cannot populate pywebview's drop state.

### In-app updates

The header's bell button (`UpdateBell`) surfaces newer GitHub releases: a
tiny yellow "!" badge appears when `checkForUpdate` (run once at startup,
after the bridge is ready) reports a release newer than `flux.__version__`,
and the popover offers **Download update**, **Dismiss** (session-only) and
**Mark as read** (persists the seen version in `localStorage` under
`flux-seen-release`). The only runtime network calls the app makes are this
check and the user-initiated download. Readiness is re-checked per call, so a
bridge that arrives after the three-second readiness timeout still enables the
update calls, and a check that fails clears the last known release - the card
then shows the quiet "could not check" with a retry rather than a stale update
offer.

Every release (built by `.github/workflows/release.yml` on each `v*` tag)
carries the portable `flux-windows-x64.zip` (the onedir bundle), the Inno
Setup installer `flux-setup-<ver>.exe`, that installer's
`flux-setup-<ver>.exe.sha256`, and an optional `ffmpeg.exe` companion plus its
`LICENSE-ffmpeg.txt` to copy next to the unzipped `flux.exe`. The setup
bundles the whole `dist/flux/` tree and the sidecar into `{app}`; `release.yml`
stages `dist\ffmpeg.exe` before ISCC and fails the build if the setup reaches
the 100 MB cap. The toolchain is verified like the payload: `release.yml` and
`test.yml` download one pinned Inno Setup 6 installer, check its SHA-256 and
install it into a private folder (the `windows-latest` image ships its own
unpinned copy, so a fallback to that would be the same hole), and every
`actions/*` reference is pinned to a 40-character commit SHA - only the deploy
job on Pages carries `pages: write` and `id-token: write`. Every workflow runs
`uv sync --locked`, the `uv_build` backend is pinned to an exact version rather
than a range, and each release checkout sets `persist-credentials: false` so the
job token does not sit in `.git/config` for the later build steps (issue #72). A
tag is not an authorisation on its own: the workflow's first check compares the
tagged commit
with the default branch (`git merge-base --is-ancestor "$GITHUB_SHA"
origin/main`, on a full-history checkout) and fails the `test` job - which
`build-exe` needs - when the commit is not on `main`, and `build-exe` names a
`release` environment so a required-reviewer protection rule can attach to the
one job that holds `contents: write` (issue #71). Both live in the workflow the
tagged commit runs, so they stop the ordinary case - a tag pushed at an
unreviewed commit through the release workflow as it stands - and neither
survives a tag author who rewrites `release.yml`: the control outside the
workflow is a repository ruleset restricting who may create `v*` tags, and the
environment rule only becomes unremovable when the publish credential is an
environment secret rather than the default token. The
updater downloads the **installer** -
`pick_setup_asset` refuses to fall back to the portable exe - into the OS
temp dir, one private `mkdtemp` directory per download (prefix `flux-update-`,
never a fixed path), streamed in chunks to a `.part` file created with
`O_CREAT|O_EXCL` and renamed to the installer's name only when complete and
only at a name nothing exists at (issue #73). Everything the payload supplies is
validated before the bytes are read: the installer URL and the checksum URL must
be `https` on a GitHub-controlled host (`is_trusted_download_url`, re-checked
after redirects), the asset name is reduced to a single safe filename component
(`safe_download_name`) so it cannot leave the staging directory, and the
installer is only handed over once its SHA-256 matches the digest published as
the `<installer>.sha256` release asset (`CHECKSUM_MISMATCH` discards the file
and its staging directory; `NO_CHECKSUM` refuses a release that publishes no
digest, so an installer that cannot be verified is never downloaded). The
verified digest is kept on the `Updater` and stored with the path: `installUpdate`
re-computes `sha256_file` on the staged setup at the moment of launch and
refuses with `CHECKSUM_MISMATCH` (or `NOT_VERIFIED` when no digest is on record)
if the file changed while it sat in the temp dir. Python pushes
`flux-update-progress` CustomEvents (`{ phase: 'downloading' | 'downloaded' |
'error', progress, received?, total?, message? }`) exactly like `flux-progress`.

Applying an update is an explicit **Restart & update** action:
`installUpdate` launches the downloaded setup with `/SILENT` (per-user
install, `PrivilegesRequired=lowest`, so no UAC prompt) and then destroys
the window. The setup replaces the app's files and relaunches it (see the
`[Run]` entries in `installer/flux.iss`), completing the upgrade to whatever
version the release carried. The installer also adds `{app}`
(`%LOCALAPPDATA%\Programs\Flux`) to the user `PATH` under `HKCU\Environment`
with `ChangesEnvironment=yes` - idempotently, so silent in-app updates never
duplicate it - and removes that entry on uninstall, which is what makes
`flux --version` and `flux --help` work in a new terminal (issue #85). The
action is Windows-only - every release
artifact is a Windows installer - so anywhere else it returns
`UNSUPPORTED_PLATFORM` instead of handing a foreign binary to the OS.

## Threading & Progress Reporting

- **UI thread**: pywebview main loop + Vue frontend (single-threaded JS)
- **Conversion thread**: Each `convert` call spawns a `threading.Thread` running the converter
- **Progress channel**: Converter accepts a `progress_cb(current, total)` callable (float `current` within a file, integral at file boundaries, so a batch bar advances monotonically); backend pushes updates via `window.evaluate_js()` to a Vue-side event bus
- **Job registry**: In-memory dict `jobId → { thread, converter, status, progress, outputPaths, outputs, error }`; cleaned up on completion or explicit cancel. A terminal status deletes the entry, so a poll that arrives afterwards gets `NOT_FOUND` — the frontend treats a response with no recognizable `status` as terminal rather than polling a job that no longer exists
- **Cancellation**: Cooperative — converter checks a `threading.Event` flag between files/operations. Inside one ffmpeg encode the same Event drives `run_ffmpeg`'s three-rung chain: `q` on stdin (exit 0) → `CTRL_BREAK` (exit 255) → process-tree kill after a 10 s grace; exits 0-on-cancel and 255 both read as *cancelled*, never as an error, and the partial output is unlinked

### Matching outputs to rows

A batch that partially fails reports fewer inputs than were requested, so
`outputPaths` alone cannot be zipped with the request rows by position — that
shifted every output after a failure onto the wrong row. `ConversionResult.outputs`
carries one `(input, outputs)` entry per input that produced anything —
`outputs` is a list because one input can write several files (a multi-page PDF
is one image per page) — `getProgress` forwards the groups as
`{ input, outputs: string[] }[]`, and the frontend matches on the input path:
the row keeps the whole list (`file.outputPaths`) and lists every file it wrote.
Rows with no matching entry are the ones that failed and are shown as such.

## Converter Interface (Phases 1–3: images, video/audio, documents)

```python
# src/flux/converter.py
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Optional

@dataclass
class ConversionResult:
    errors: list[str]
    outputs: list[tuple[str, list[str]]]   # (input, outputs) per input that wrote anything
    # output_paths is a property: every file, flat, derived from outputs

class BaseConverter(ABC):
    @property
    @abstractmethod
    def supported_input_formats(self) -> list[str]: ...

    @property
    @abstractmethod
    def supported_output_formats(self) -> list[str]: ...

    @property
    def also_video_outputs(self) -> tuple[str, ...]:
        """Outputs that are also video conversions (default: none)."""
        ...

    @abstractmethod
    def convert(
        self,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict,
        progress_cb: Callable[[float, float], None],  # (current, total)
        cancel_event: threading.Event,
    ) -> ConversionResult: ...
```

- **Phase 1.1 + 1.3**: `PillowImageConverter` implements `BaseConverter`, covering
  JPG, PNG, WebP, ICO, AVIF, GIF and HEIC/HEIF. `INPUT_FORMATS` /
  `OUTPUT_FORMATS` in `image_converter.py` declare what it can do, and the
  frontend derives its whole input→target matrix from `getSupportedFormats()` —
  there is deliberately no format table in the JS, so a format cannot be
  offered unless an encoder exists for it. AVIF is gated on
  `PIL.features.check("avif")`, so a build without libavif simply does not
  offer it. HEIF is gated on a successful `pillow_heif.register_heif_opener()`,
  so a build without pillow-heif simply does not offer it either. Both `.heic`
  and `.heif` are accepted as inputs (same container); `heic` is the single
  canonical output, following the `jpeg`/`jpg` precedent.
- **Phase 2.1**: `FFmpegVideoConverter` (`video_converter.py`) implements the
  same interface, reading the video containers **plus GIF**. All ffmpeg
  process machinery — binary location, the `-encoders` capability probe,
  progress parsing from `out_time`/`Duration`, and the three-rung cancel
  chain — lives once in `services/ffmpeg.py::run_ffmpeg`; the image converter
  reuses the same pump for video→GIF. Every ffmpeg/taskkill spawn passes
  `NO_WINDOW_FLAGS` (`CREATE_NO_WINDOW` on Windows): a windowed build has no
  console, so without it each child gets its own black window that flashes
  over the UI — once per probe at startup, once per conversion, preview and
  cancel. **Every input a converter opens carries `-protocol_whitelist file`
  immediately before `-i`** (`INPUT_PROTOCOL_ARGS` in `ffmpeg.py`, splatted by
  each converter and by the video preview): the extension check admits the
  file, but ffmpeg picks its demuxer by probing *content*, so an HLS playlist
  named `clip.mp4` would otherwise make the encode fetch the segment URLs it
  names (blind SSRF/beacon). `run_ffmpeg` also keeps only a bounded tail of
  ffmpeg's stderr (`_STDERR_TAIL_LINES = 200`) while still draining the pipe -
  the sole reader is `error_from_stderr`'s last-lines diagnosis, and a crafted
  container could otherwise make the log grow for the whole encode - and the
  animated-GIF chain caps frames (200) and total pixels (200 M), failing the
  file explicitly over either ceiling rather than retaining a gigabyte of
  paletted frames. The same rule covers the other file-chosen sizes: the
  PDF-to-images path caps pages (`_PDF_MAX_PAGES = 200`) and accumulated page
  pixels (`_PDF_MAX_TOTAL_PIXELS`), still images are refused from their header
  above `_IMAGE_MAX_PIXELS` (40 Mpx) before `load()`, text reads and DOCX
  archives are refused above `DOCUMENT_MAX_BYTES` (256 MB) — the DOCX bound is
  the sum of the archive's declared `file_size`s, checked before mammoth
  inflates anything — and PDF list nesting is clamped to `_MAX_LIST_DEPTH` (8)
  with units below half the body size ignored when computing the indent unit
  (issues #69, #70).
- **Phase 2.2**: the video converter now writes MP4, WebM, MKV, MOV and AVI,
  and `FFmpegAudioConverter` (`audio_converter.py`, kind `audio`) extracts
  MP3, WAV, AIFF and Opus (Phase 2.5) from the same containers. Codec tables
  live in
  `services/ffmpeg.py` — `VIDEO_OUTPUT_CODECS` (per-container codec preference,
  each codec mapped to the encoders that can produce it),
  `VIDEO_AUDIO_ENCODERS` (AAC for MP4/MOV/AVI, Opus for
  WebM/MKV), `AUDIO_OUTPUT_ENCODERS` (libmp3lame / pcm_s16le / pcm_s16be /
  libopus), and the
  `VIDEO_OUTPUT_MUXERS`/`AUDIO_OUTPUT_MUXERS` tables (MKV's muxer is
  `matroska`; the rest match their extension). Gating is
  `video_output_available()` (one encodable codec **and** its paired audio
  encoder
  **and** the muxer, from a second `-muxers` probe cached like `-encoders`)
  plus `audio_output_available()`. Encoders alone are not enough: a custom
  `FLUX_FFMPEG` build can compile libx264/libopus and leave out the WebM
  muxer, and the matrix must not promise a file ffmpeg refuses to write. A
  failed muxer probe is treated as "unknown", not "nothing muxes" — the
  encoder gate is still authoritative there, so one bad probe cannot blank
  every target. `converter.py::convert_files` is the shared
  batch loop (validation, atomic name claim, cleanup, cancel) and
  `clamp_quality` the shared 0–100 clamp; both ffmpeg converters call them, so
  a failure leaves exactly the same nothing behind whichever encoder ran.
  The quality slider maps per encoder: x264 CRF 18–28, VP9 CRF 10–40, AV1
  CRF 30–50, x265 CRF 18–30, libmp3lame `-q:a` 0–9. A build with no capable
  binary registers neither converter, so the matrix stays image-only.
- **Phase 2.3/2.4 — codecs**: AV1 and HEVC are a choice *inside* a container,
  not new targets, so the matrix and the donut are unchanged. A container
  advertises `available_video_codecs()` — the codecs its table lists whose
  encoder this build carries, first entry = the container's default — and
  `video_codec_for(target, codec)` resolves which codec will actually be
  written, returning `None` instead of a substitute when the codec does not
  fit. Resolving the codec *before* the encoder is what lets the `hvc1` tag
  follow it: on a build whose only MP4 encoder is libx265 the default is HEVC,
  and it still gets tagged. The converter's `supported_output_codecs` carries
  that to the bridge (`getSupportedFormats().codecs`), and the registry
  collects it like `kinds` and `rings`, so a target that is not offered can
  never show a codec picker. The picker's first option is **Default**, which
  sends no codec — a mixed batch then keeps each container's own default
  rather than the intersection's first entry. Only software encoders are used:
  `libsvtav1`/`libaom-av1` and `libx265`.
- **Audio only from video**: `FFmpegAudioConverter` reads `VIDEO_INPUT_FORMATS`
  and nothing else, so the registry's pairing rule keeps every audio target off
  every still row (GIF included) without a special case. The converter's kind
  puts MP3/WAV/AIFF/Opus in their own donut ring.
- **AVI index reserve**: `container_args` passes
  `-reserve_index_space 65536`, not the research table's 16M. At 16 MiB the
  padding inside each AVI `strl` pushes the second stream past the demuxer's
  header window, so the audio stream is dropped and `-v error` reports a
  JUNK-tag notice. The OpenDML superindex costs ~16 bytes/GiB, so 64 KiB is
  ample and decodes cleanly (DECISIONS 2026-11-01).
- **GIF dual membership**: GIF is written by the image converter — stills
  through Pillow, clips through ffmpeg's palette chain — and the video
  converter merely *reads* it. `also_video_outputs` declares that a format
  can belong to the video ring as well, so the donut's grouping ships as
  registry data (`supported_output_rings` → `getSupportedFormats().rings`)
  instead of a frontend rule.
- **Registry**: `ConverterRegistry` maps format → converter instance;
  `get_converter_for_format()` selects at runtime, `supported_targets_by_input`
  derives the input→target matrix (self-pairings excluded), and
  `supported_output_rings` derives the donut's ring membership.
- **Encoder dispatch**: `_save` rejects any target with no encoder, rather than
  falling through to the last branch — otherwise a format added to
  `OUTPUT_FORMATS` without an encoder would write the previous format's bytes
  under the new extension.

### Document pipeline (Phase 3)

`documents.py` holds the gate and the renderers; `documents_converter.py` is a
third `BaseConverter` with `kind="document"`, registered exactly like the other
two: it declares its outputs, the registry picks the writer, and
`supported_targets_by_input` derives the matrix. Nothing in the plumbing is
document-aware.

Phase 3.0 shipped the Markdown half, 3.1 added PDF input, 3.2 added Markdown →
PDF and PDF → Markdown, 3.3 added HTML input and per-page output, and 3.4 added
syntax highlighting and Mermaid diagrams:

```
.md/.markdown ── mistune ──► HTML (escaped, CSS inlined, Pygments tokens,
                              Mermaid inline SVG from the hidden WebView2 window) ── shipped
                        └──► AST walk ──► TXT (Mermaid source kept)              ── shipped
                        └──► HTML ──► WebView2 PrintToPdfAsync ──► PDF
                                      (hidden 2nd window, print forced light)    ── shipped, desktop-only

.pdf ── pypdfium2 textpage ──► TXT                              ── shipped
     ── pypdfium2 page.render(scale=2) ──► PIL ──► image pipeline ── shipped (one file per page, 3.3)
     ── pypdfium2 text objects ──► font size / font name ──► MD  ── shipped

.html/.htm ── markdownify over <body> ──► MD                    ── shipped (3.3)

.docx ── mammoth ──► HTML ── markdownify over <body> ──► MD      ── shipped (3.3)
```

The families share nothing but the batch loop in `convert_files()`: markdown is
a parse, PDF input is a rasterise or an extract, and PDF *output* is a rendering
engine — which is why they are separate subphases.

Rules this pipeline has to keep:

- **The gate answers without importing.** Availability is probed with
  `importlib.util.find_spec`, so the app decides whether document formats exist
  before anything is rendered and neither library sits on the startup path. The
  imports themselves are **literal statements inside functions**, because that
  is what PyInstaller's bytecode analysis can see; a dynamic import would leave
  the frozen bundle without a renderer or without `pdfium.dll`. Both facts are
  pinned by tests.
- **One writer per output format — so the family splits by output, not input.**
  `ConverterRegistry.register()` raises on a duplicate format, and `txt` and
  `md` each have two legitimate producers: the Markdown walk / HTML and DOCX
  readers on one side, PDF text extraction and HTML/DOCX conversion on the
  other. Hence `MarkdownConverter` (md → html, pdf), `PlainTextConverter` (md,
  pdf → txt) and `ToMarkdownConverter` (pdf, html, docx → md). The user-facing
  matrix is unchanged, and the alternative — per-pair routing in the registry —
  would change the matrix rule for image, video and audio too (DECISIONS
  2026-12-12).
- **PDF → image is an extra input, not a second writer.** The image converter
  declares `pdf` the way it already declares `VIDEO_INPUT_FORMATS`: it
  rasterises every page and runs the ordinary Pillow path, so quality,
  transparency and ICO sizes apply to a page exactly as to a photo.
- **One input row, a list of outputs.** `ConversionResult.outputs` holds one
  `(input, outputs)` entry per input, and the input key is what maps a finished
  file back onto its row (`output_paths` is shorter than the request whenever a
  file fails, so the list is grouped rather than flat). A multi-page PDF writes
  one image per page — `report-page-1.png`, `report-page-2.png` …; a one-page
  PDF keeps its plain name. Pages are rendered and encoded one at a time, and a
  page that fails takes the earlier pages back (DECISIONS 2026-12-23).
- **HTML input is the way back to Markdown.** `markdownify` converts only the
  `<body>` (the head is title and stylesheet, not content) with a small
  converter for task-list checkboxes; the derived matrix gives an `.html`/
  `.htm` row `md` and nothing else. It is gated like the other document
  libraries and imported inside a function, so PyInstaller collects it.
- **DOCX shares the HTML reader's tail.** mammoth (pure Python, 0.16 MB)
  maps Word's styles onto semantic HTML and `_html_to_markdown` finishes the
  job, so the DOCX row offers `md` through the same pipeline and its gate is
  `mammoth and markdownify`. mammoth emits `<td>` only, so the reader infers
  the table's header row; the writer route (`md → docx`, python-docx + lxml,
  10.14 MB) is declined (DECISIONS 2026-12-23).
- **Text output invents nothing; Markdown output is inference.** `pdf → txt`
  returns the PDF's own text layer in page order and nothing else. `pdf → md`
  reconstructs what the page says — headings from font size, bold/italic from
  the font's name and weight, code from a monospace family, lists from their
  markers, paragraphs from the gap between lines — and stops there: `h4`–`h6`,
  tables, links and images are documented as not recovered rather than guessed.
- **Printing and Mermaid rendering are the paths CI cannot run.** WebView2 needs
  a live GUI, so the printer and the Mermaid renderer are injected
  (`MarkdownConverter(printer=..., mermaid_renderer=...)`) and the real runs are
  verified by hand on a desktop. What the suite pins is everything around them:
  the HTML handed over, the print stylesheet's rules, the Mermaid page and
  sanitizer, failure handling, and the capability gates.
- **`md` is written by one converter and offered to none.** `ToMarkdownConverter`
  writes Markdown from a PDF, HTML or DOCX; a `.md` row never lists it back (a
  file is never a target of itself), and `MarkdownConverter` writes `pdf` as
  the print of its own HTML.
- **Raw HTML is escaped.** `mistune` passes `<script>` through by default, and
  the app rendering a converted document in its own webview would be script
  execution with `FluxAPI` bound. Converted documents are files on disk, never
  loaded into the shell. The remote-image guard is scheme-aware rather than a
  prefix list: a URL is cut down to its alt text when it starts with `/` or `\`
  (raw or percent-decoded) or carries any scheme before the first `/`, `?` or
  `#` — `http:/host`, `http:host` and `\\host` normalise to a network fetch in
  a browser, so a converted Markdown file can never phone home.
- **Temp files always go.** The rasterised page is unlinked on success, failure
  and cancel, the rule video → stills already follows.
- **Rings are derived, not listed.** `supported_output_rings` derives the ring
  set from the registered converters' `kind` (plus each converter's
  `also_video_outputs`), so a fourth ring is a registration side effect rather
  than a literal to edit.
- **Capability gating is per library, not all-or-nothing.** Each converter
  gates the formats *it* serves on its own libraries — `mistune` for the
  Markdown renderer, `pypdfium2` for PDF, `markdownify` for HTML, `mammoth`
  and `markdownify` for DOCX — so a build missing one keeps the rows the others
  serve, and a build with none registers nothing and is the app it was before
  the phase.
- **Highlighting is an enhancement, not a format gate (3.4).** `block_code` asks
  `highlight_available()` (`find_spec("pygments")`, literal in-function imports
  in `_pygments_highlight`) and falls back to the escaped plain code when
  Pygments is missing, the language has no lexer (Mermaid included), or
  highlighting raises; `flux.spec` collects `pygments` submodules because lexers
  and styles load by name at runtime. The token CSS is generated per export from
  Pygments' `default` (light) and `monokai` (dark) styles, scoped to
  `.code-block`, with the dark rules inside `prefers-color-scheme: dark` and the
  light rules repeated last inside `@media print` along with resets for the dark
  backgrounds - order is what keeps a dark OS from printing light text on a dark
  block. The language token in a fence info string is reduced to identifier
  characters before it enters `class="language-…"` or the `data-lang` chip.
- **Mermaid renders in the hidden WebView2 window, never into exported script.**
  `mermaid.py` loads the vendored `src/flux/assets/mermaid.min.js` (Mermaid
  13.0.0, MIT, pinned by SHA-256) into a temporary `file://` page in a hidden
  window, renders each fence in `default` and `dark` themes with
  `securityLevel: "strict"`, polls `window.__fluxMermaid`, destroys the window
  and removes the temporary folder. `NavigateToString` refuses documents over
  2 MB and the bundle is 2.66 MB, which is why the page is a file URL.
  `render_html` injects the renderer (`MarkdownConverter(mermaid_renderer=…)`
  in tests; `render_diagrams` when `mermaid_available()`), sanitises each SVG
  (no script/foreignObject/event handlers/external URLs; nested ids namespaced
  `flux-mermaid-<n>-{light,dark}…` so multiple diagrams cannot collide) and
  wraps it in light/dark divs swapped by `prefers-color-scheme` and forced
  light in print. A failure - parse error, no renderer, no WebView2, window
  timeout, rejected markup - falls back to the plain Mermaid code block for that
  diagram; `render_text` never touches diagrams, so TXT keeps the source.

### Runtime dependencies

The app's runtime dependencies are deliberately minimal (Architecture decision 3):

| Dependency | Purpose | Notes |
|------------|---------|-------|
| `pillow` | Image decode/encode | AVIF ships inside Pillow ≥ 11.3 — no extra cost |
| `pillow-heif` | HEIF/HEIC decode/encode | 2.32 MB; registers a Pillow opener. Capability-gated so a build without it still runs. |
| `pywebview` | Desktop shell | Platform backend resolved at runtime |
| `mistune` | Markdown parse → HTML / AST | Phase 3.0. 0.25 MB on disk, **42 KB in the frozen bundle** (PYZ-compressed, plugin modules included). BSD-3. Capability-gated, and imported lazily — the gate answers with `find_spec`. |
| `pypdfium2` | PDF text extraction, page rasterisation | 8.14 MB of payload (7.5 MB of it `pdfium.dll`, collected by `hook-pypdfium2_raw`). BSD-3 over Apache-2.0 PDFium. Imported lazily in `documents.py` and `image_converter.py`, gated with `find_spec`. |
| `markdownify` | HTML input → Markdown | Phase 3.3. 0.09 MB MIT plus BeautifulSoup (0.39 MB) and soupsieve (0.22 MB); pure Python, no spec collection needed. Imported lazily in `documents.py`, gated with `find_spec`. |
| `mammoth` | DOCX input → HTML for the Markdown reader | Phase 3.3. 0.15 MB BSD-2 plus cobble (0.01 MB); pure Python, no hook needed. Imported lazily in `documents.py`, gated with `find_spec` together with markdownify. |
| `pygments` | Syntax highlighting in Markdown → HTML and → PDF | Phase 3.4. Measured 4.97 MB raw / 1.36 MB zlib; `flux.spec` collects its submodules (lexers/styles load by name at runtime). Imported lazily in `documents.py`, gated with `find_spec`; missing Pygments keeps the plain code block. BSD-2. |
| `mermaid.min.js` (vendored asset) | Mermaid fence → inline SVG for HTML/PDF | Phase 3.4. Mermaid 13.0.0, 2,661,855 bytes raw / 937 KB zlib, MIT (`src/flux/assets/LICENSE-mermaid.txt`); no Python package, loaded only into the hidden WebView2 page. |

**In-process third-party code is a licence boundary, not just a size one.**
`ffmpeg` is GPLv3 and stays a *subprocess* (argv and pipes), so the GPL reaches
the binary and nothing else. Every entry in the table above is imported into the
Python process, so the same licence there would make Flux a derivative work —
which is why `pypdfium2` (BSD/Apache) is acceptable where AGPL `PyMuPDF` and
GPL `html2text` are not, at any size (DECISIONS 2026-12-12).

`pyinstaller` is **build tooling only** (in the `dev` dependency group) — it
produces the frozen bundle and is never imported by the running app.
`flux.spec` builds **onedir** (`dist/flux/flux.exe` + `_internal/`): the payload
is unpacked once at build/install time instead of into a temp directory on every
launch, which is the layout that made startup slow and AV scanners suspicious.
`sys._MEIPASS` points at `dist/flux/_internal`, so `_bundled_path()` resolves
`flux/frontend` and `flux/assets` exactly as it did in the one-file build.

**Persistent web state**: `webview.start(private_mode=False, storage_path=…)`
keeps WebView2's profile under `%LOCALAPPDATA%\Flux\webview` (XDG data dir off
Windows). Without it WebView2 runs private by default, hands the page a fresh
temporary profile each launch, and every `localStorage` value — the chosen
output folder, the theme, the acknowledged release — is wiped on exit.

**Sidecar (not a Python dependency)**: `vendor/ffmpeg.exe` — gyan.dev
essentials 9.0.2, GPLv3, ~105 MB, with `libx264`, `libvpx-vp9`, `libaom-av1`,
`libx265`, `libopus`, `libmp3lame` and `pcm_s16le` — no `libsvtav1`, so AV1
runs through libaom (DECISIONS 2026-10-24, 2026-11-01, 2026-12-08).
`locate_ffmpeg()` resolves it beside the frozen executable first (the Inno
Setup deployment path), then `vendor/` in a source checkout, then PATH as a
dev convenience. The installer copies the binary into `{app}` alongside
`flux.exe` (and ships `LICENSE-ffmpeg.txt` with it); release.yml stages it from
`vendor/` into `dist/` before ISCC, and the PR installer check writes a small
placeholder so the same `[Files]` rows compile on every pull request. The
portable zip has no such sibling, which is why the release also offers the
optional companion asset. The binary is never linked: invocation is argv +
pipes, which keeps the GPL with the binary. `vendor/*.exe` is gitignored;
`vendor/README.md` carries the source URL, version, SHA-256 and the
corresponding-source offer the README repeats for users.

## Folder Structure

```
flux/
├── docs/
│   ├── index.html                   # Template of the public site (build-site.py fills it)
│   ├── screenshots/                 # app-light.png / app-dark.png (capture-screenshots.js)
│   ├── PRD.md
│   ├── timeline.md
│   ├── ARCHITECTURE.md
│   └── DECISIONS.md
├── .github/
│   └── workflows/
│       ├── test.yml              # CI: pytest, frontend, CSS, installer, site build
│       ├── release.yml           # tag-driven release pipeline
│       └── pages.yml             # builds the site and deploys it to GitHub Pages
├── installer/
│   └── flux.iss                  # Inno Setup script (dist/flux/ + dist/ffmpeg.exe → setup)
├── src/
│   └── flux/
│       ├── __init__.py           # __version__ (runtime version source)
│       ├── main.py               # pywebview entry point + --version/--help
│       ├── window.py             # API exposure + JS bridge
│   ├── converter.py          # BaseConverter ABC + registry
│   ├── services/
│   │   ├── ffmpeg.py          # locate/probe/gate + shared run_ffmpeg pump
│   │   ├── image_converter.py  # PillowImageConverter (+ video→stills/GIF)
│   │   ├── video_converter.py  # FFmpegVideoConverter (MP4/WebM/MKV/MOV/AVI)
│   │   ├── audio_converter.py  # FFmpegAudioConverter (MP3/WAV/AIFF/Opus from clips)
│   │   ├── documents.py        # GFM rendering, Pygments highlighting, PDF text, PDF -> Markdown inference
│   │   ├── documents_converter.py  # MarkdownConverter (md -> html/pdf), PlainTextConverter (md/pdf -> txt), ToMarkdownConverter (pdf/html/docx -> md)
│   │   ├── pdf_print.py        # HTML -> PDF through WebView2's PrintToPdfAsync
│   │   ├── mermaid.py          # Mermaid fences -> sanitised inline SVG via a hidden WebView2 window
│   │   └── updater.py         # GitHub release check + installer download
│   ├── assets/                 # favicons, logos, vendored mermaid.min.js + its licence
│       └── frontend/               # Vue 3 + Tailwind (vendored)
│           ├── index.html
│           ├── src/
│           │   ├── main.js
│           │   ├── App.vue
│           │   ├── components/
│           │   ├── composables/
│           │   └── styles/
│           └── dist/               # built output (committed)
├── scripts/
│   ├── build-site.py             # generates _site/ from the release, the registry and pyproject.toml
│   ├── check-frontend.js         # node syntax/template/wiring + default-target behaviour
│   └── ui/                       # headless-browser UI checks (no npm dependencies)
│       ├── lib.js                # browser discovery + CDP driver + instrumented copy
│       ├── check-layout.js       # equal wings, centred button/ring, no sideways scroll
│       ├── check-donut.js        # slice pick, image/video/audio ring cycle, keyboard activation
│       ├── check-picker.js       # row picker's popover: open, pick, Escape, focus
│       ├── check-app.js          # the shipped frontend mounts clean, over file://
│       ├── capture-screenshots.js # captures docs/screenshots/ from the real frontend
│       ├── check-settings.js     # gear opens/rotates, folder moved out of the footer, Escape closes
│       └── measure.js            # prints the rendered geometry
├── tests/                        # pytest suite (version + updater + format matrix + video)
├── vendor/                       # ffmpeg sidecar (exe gitignored; README pins URL/version/SHA-256)
├── flux.spec                     # PyInstaller spec (onedir → dist/flux/)
├── pyproject.toml
├── uv.lock
├── .python-version
├── README.md
└── .gitignore
```

## Project Site

`docs/index.html` is a template — one file, no framework, styled with the app's
design system (rationale in DECISIONS 2026-10-02). `scripts/build-site.py` fills
its `{{PLACEHOLDER}}` markers and writes the finished page and its assets into
`_site/`, which `pages.yml` deploys. The page is generated, never edited: every
fact on it has an owner elsewhere (rationale in DECISIONS 2026-12-25).

| Fact on the page | Source the builder reads |
| --- | --- |
| Version, release date, download URLs, sizes | latest published GitHub release + its assets |
| Installer SHA-256 | the release's `flux-setup-<v>.exe.sha256` asset |
| Format matrices and counts | `ConverterRegistry` via `getSupportedFormats()` |
| Format donut (rings, slice paths, labels, colours) | `ConverterRegistry` via `getSupportedFormats().rings` |
| Changelog, recent commits | GitHub REST API at build time, baked in as HTML |
| Runtime dependencies | `pyproject.toml` |

### Build and data flow

```
scripts/build-site.py
   ├── ConverterRegistry (getSupportedFormats)  ── format matrix, counts, donut rings
   ├── pyproject.toml                           ── runtime dependencies
   └── GitHub REST API (releases, commits)      ── version, assets, SHA-256, changelog
                 │
                 ▼
   docs/index.html  ──fill placeholders, rewrite ../src/flux/assets → assets──▶  _site/index.html
                 │                                                              _site/assets/…, _site/screenshots/…
                 ▼
   validate (no leftover placeholder, every local asset and anchor resolves, no
   plaintext link, page shows the release it was built from, no client-side API,
   the donut's rings match the registry slice for slice)
```

The matrix describes the *shipped Windows build*: the builder answers the
capability gates from the ffmpeg encoder tables and assumes the WebView2 print
engine, so a runner with no ffmpeg computes the same 30 inputs / 20 targets /
312 pairs the Windows build reports instead of its own subset.

### The format donut

The hero carries a replica of the app's `FormatDonut`
(`src/flux/frontend/components/FormatDonut.js`): the same geometry (100×100
units, outer 47 / inner 24 radii, rim inset 2, needle at 49.6, hover lift 1.8),
the same hash-stable crimson ramp and the same interactions — hover or focus
floats a slice, glows it and sweeps the needle; a click selects it; the centre
puck cycles image → video → audio → document with the settle animation.

The arithmetic is ported into `scripts/build-site.py` so the slice paths,
labels, colours and ticks are computed once from the registry's `rings` and
shipped as data (`<script type="application/json" id="format-donut-data">`).
The served HTML already contains the whole image ring — wells, rims, labels,
hit paths, hub and needle, with JPG preselected — so with JavaScript disabled
the page still shows a complete, correct ring. The template's script swaps
classes, attributes and the caption for hover and selection, and rebuilds the
ring's child nodes from the same precomputed data when the puck switches kinds;
it builds those nodes with `createElementNS` and never touches `innerHTML`. The
slices are focusable (`role="option"`, `tabindex="0"`, Enter/Space select), the
puck is a real `<button>`, and `prefers-reduced-motion` turns the transitions,
the settle animation and the hover lifts off.

### Screenshots

`docs/screenshots/app-light.png` and `app-dark.png` are captures of the real
frontend, taken by `scripts/ui/capture-screenshots.js` (the same instrumented
copy and mock bridge the UI checks drive, seeded with four queued rows). The
page ships both and swaps them with the theme via CSS, like the logos. Re-run
the capture when the app's layout changes; the builder copies whichever of them
the page references, like every other asset.

Release metadata is repository-controlled text, not markup. The builder escapes
every placeholder value as it substitutes it (`html.escape`) — a tag, an asset
name, a download URL or a digest cannot break out of its attribute or text
context — and renders a release body as a list of escaped text items. Only the
four blocks it built itself (the matrices, the donut, the changelog, the
commits) are inserted as markup. The page carries no `fetch`, no `innerHTML`
and no GitHub API call: with JavaScript disabled it still shows the changelog,
the commits, the download links and the format ring. The only scripts are the
anti-flash theme pick in the head and the toggle/logo-swap plus donut
controller at the end of the body.

### Deployment

`pages.yml` runs the builder (checkout, `uv sync`, `uv run python
scripts/build-site.py --out _site`) and uploads `_site/`. It rebuilds on a push
to `main` that touches a source the page reads, on `release: published` (a
release published by hand), on the successful completion of the `release`
workflow (`workflow_run` - a release published by `release.yml`'s own
`GITHUB_TOKEN` does not raise `release: published` to other workflows), weekly,
and on manual dispatch; the deploy job smoke-checks the live page, its assets
and the installer URL it links to before the run is green. `test.yml` runs the
same build on every pull request, so a page that would not publish fails there.
Uploading the repository instead would put the site at `/docs/` and expose
`src/`, `tests/` and `scripts/`; committing duplicate assets would recreate the
second-source problem the format matrix had.

A local preview is `uv run python scripts/build-site.py --out _site` and open
`_site/index.html` — `--data fixture.json` builds from a payload file with no
network access.

## Offline Constraints

- **No CDN**: Vue 3, Tailwind, and all dependencies vendored in `src/flux/frontend/`
- **Tailwind**: Compiled via the standalone CLI at build time (`npm ci` from the committed `src/flux/frontend/package-lock.json`, then `npx --no-install tailwindcss -i ... -o ...`) — the whole CLI tree is locked and hash-verified, not just the direct package; no Node runtime in the packaged app
- **Vue**: Pre-built `dist/` committed; `main.py` loads `file://` path to `dist/index.html`
- **Python deps**: Resolved via `uv` + `uv.lock`; PyInstaller bundles entire `.venv` site-packages
- **Assets**: All icons, logos, fonts embedded in PyInstaller bundle
- **ffmpeg (Phase 2)**: Static binary bundled alongside executable; no system dependency
- **Documents (Phase 3)**: Parsed and rendered locally — `pypdfium2`,
  `mistune`, `pygments` and the HTML/DOCX readers are bundled wheels, and
  markdown → PDF and Mermaid diagram rendering use the WebView2 engine that is
  already installed with the shell. The Mermaid 13.0.0 bundle is vendored in
  `src/flux/assets/mermaid.min.js` (no CDN) and rendered only inside the hidden
  window; a dropped document is never uploaded, and no converted document is
  loaded into the app's own webview (raw HTML is escaped at render time, and
  Mermaid output is sanitised to script-free SVG before inlining)

## Frontend Design Plan

### Color Tokens (CSS Variables)

**Light Theme** (`:root`):
- `--color-bg: #FAFAFA`
- `--color-surface: #FFFFFF`
- `--color-surface-2: #F4F4F5`
- `--color-border: #E4E4E7`
- `--color-text: #0B0B0D`
- `--color-muted: #52525B`
- `--color-accent: #DC143C`
- `--color-accent-hover: #B8102F`
- `--color-accent-active: #970D26`
- `--color-accent-tint: rgba(220, 20, 60, 0.12)`
- `--color-success: #22C55E`

**Dark Theme** (`.dark`):
- `--color-bg: #0B0B0D`
- `--color-surface: #141417`
- `--color-surface-2: #1C1C21`
- `--color-border: #2A2A30`
- `--color-text: #F4F4F5`
- `--color-muted: #A1A1AA`
- `--color-accent: #DC143C`
- `--color-accent-hover: #B8102F`
- `--color-accent-active: #970D26`
- `--color-accent-tint: rgba(220, 20, 60, 0.12)`
- `--color-success: #22C55E`

**Semantic Tailwind Classes** (mapped in tailwind.config.js):
- `bg-surface`, `bg-surface-2`, `bg-bg`
- `text-fg`, `text-muted`
- `border-line`
- `bg-accent`, `text-on-accent`
- `focus-ring-accent`

### Theme State

Three states, not two: `system`, `light`, `dark`. `useTheme()` exposes a pair —
`themePreference` (the *choice*, defaulting to `system` when nothing is stored)
and `theme` (what it *resolves* to, always light or dark). Keeping them separate
is what makes "follow the OS" expressible; a single ref conflates the choice
with its result, and then any stored value silently ends the following.

- **One source of truth.** Both controls — the header switcher (a single button
  cycling `System → Light → Dark`, showing a monitor/sun/moon for the
  preference) and the Theme row in Settings (a three-pill `radiogroup`) — read
  those same two refs from the single `useTheme()` call in `main.js` and emit
  the same setter. Neither keeps a local copy and nothing is forwarded between
  them, so they cannot drift.
- **System is live.** A `prefers-color-scheme` `change` listener re-resolves the
  theme, but only while the preference is `system`; an explicit Light or Dark
  ignores OS changes until System is picked again.
- **Persistence is `localStorage['flux-theme']`, not the backend settings
  file.** index.html carries an inline copy of the resolution because it has to
  paint the `dark` class *before* first paint; a backend JSON file cannot be read
  synchronously there, and losing that would trade a flash of the wrong theme for
  a tidier store. The two copies are kept in step by `scripts/check-frontend.js`
  (same key, same "only light/dark are explicit" rule).

### Typography

- **Font Family**: Inter (bundled locally) with system-ui fallback
- **Base Size**: 14px (0.875rem)
- **Scale**: 
  - `text-xs` (12px) — metadata, file sizes
  - `text-sm` (14px) — body, labels, buttons
  - `text-base` (16px) — emphasized text
  - `text-lg` (18px) — section headings
  - `text-xl` (20px) — wordmark
- **Weights**: 400 (regular), 500 (medium), 600 (semibold), 700 (bold)

### Layout Concept

- **Window**: ~900×600, resizable, min-width 640px
- **Structure**: Single column, top-to-bottom flow
  1. **Header** (56px): "Flux" wordmark (accent color, semibold) left; SettingsButton gear, UpdateBell and ThemeToggle right. The gear rotates a quarter turn while settings is open
  2. **DropZone** (flex-1, min 200px): Dashed border, centered content, crimson tint on drag-over, primary "Select files" button
  3. **FileList** (flex-1, scrollable): Table-like rows, each with filename, size, FormatSelect, status badge, ProgressBar, remove button
  4. **ConversionOptions** (auto height, conditional): codec picker (only when the pending targets leave more than one codec, offering the intersection across them), Quality slider for lossy targets, GIF dithering toggle — renders nothing when no pending row targets a format that uses them
  5. **Footer** (72px): "Convert all" (primary), "Open output folder" (ghost), "Clear completed". The output folder picker moved to Settings
  6. **Settings** (overlay, on demand): output folder picker plus a container for future options; Escape and the close button dismiss it

### State Coverage

| Component | Empty | Loading | Error | Success |
|-----------|-------|---------|-------|---------|
| DropZone | ✓ Drop prompt | — | — | — |
| FileList | ✓ "No files added" | — | — | ✓ "All converted" |
| FileRow | — | ✓ Spinner in status | ✓ Crimson badge + message | ✓ Green badge + path |
| ProgressBar | — | ✓ Animated | ✓ Crimson (error) | ✓ Green (complete) |
| Footer | — | ✓ "Converting..." | ✓ Disabled primary | ✓ "Converted" |
| SettingsPanel | ✓ "No output folder selected" | — | ✓ Picker error message | ✓ Chosen folder path |

### Transitions & Motion

- 150ms `transition-colors` for hover/focus/active states
- 200ms `transition-opacity` for theme toggle
- `@media (prefers-reduced-motion: reduce)` disables all animations
- No heavy animations; only color/opacity transitions

### Accessibility

- AA contrast in both themes (verified: text 4.5:1, large text 3:1)
- Visible crimson focus rings (`focus-visible: ring-2 ring-accent`)
- Keyboard accessible: all interactive elements reachable and operable
- ARIA labels on icon-only buttons (ThemeToggle, remove, settings)
- Semantic HTML structure