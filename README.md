<div align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="src/flux/assets/logo-dark.png">
    <img src="src/flux/assets/logo-light.png" alt="Flux" width="150">
  </picture>
</div>

## Promo

https://github.com/user-attachments/assets/f1d97c9c-2196-4789-9b38-408d0b334726

## Features

- 🖼️ **Drag & drop or pick** — drop images onto the window or use **Select files**; dropped files keep their real paths (a Python-side drop listener delivers them over the bridge).
- 🔁 **Batch conversion** — queue as many files as you like and hit **Convert all**; files are grouped by target format and each row finishes with its own status.
- 🎛️ **Per-file format picker** — every row offers the targets its input can actually reach: image formats in both directions, video/audio targets for clips, and the document targets (Markdown → HTML/TXT/PDF; PDF, HTML and DOCX → Markdown); a sensible target is preselected based on the input format.
- 🎚️ **Conversion options** — a quality slider for lossy targets (JPG, WebP, AVIF), a dithering toggle for GIF and a codec picker for video containers, shown only when the selected targets actually use them.
- 🖼️ **ICO at every size** — one `.ico` with 16/32/48/256px frames at once, square-padded with real transparency.
- 🎞️ **Animation survives** — an animated source keeps every frame, its per-frame duration and its disposal methods when written to GIF.
- 🎬 **Video and audio** — transcode clips to MP4, WebM, MKV, MOV or AVI, pull a still frame or an animated GIF, and extract MP3, WAV, AIFF or Opus; capability-gated on the bundled ffmpeg sidecar.
- 📄 **Documents** — Markdown renders to a standalone HTML page, plain text or a printed PDF; code blocks are syntax-highlighted in both themes (print stays light) and `mermaid` fences render as inline SVG diagrams through the hidden WebView2 window (source kept in TXT, and when rendering is unavailable); PDF, HTML and DOCX read back to Markdown (PDF to plain text as well); a multi-page PDF becomes one image per page, listed on its row.
- 🌈 **Colour profiles kept** — AVIF output carries the source's ICC/XMP instead of being silently reinterpreted as sRGB.
- 👁️ **Previews** — every row shows a thumbnail; click it for a fullscreen preview modal with an alpha checkerboard backdrop.
- 📊 **Live progress** — per-row progress bars stream from Python as `flux-progress` events, so conversions never freeze the UI.
- ⚙️ **Settings screen** — a gear in the header opens a settings screen; the gear turns a quarter turn while it is open. More options will live here.
- 📁 **Output folder in Settings** — choose where converted files go from the settings screen, then jump there with **Open output folder**.
- 🌗 **System / light / dark theme** — System follows the OS live; Light and Dark are explicit picks the app remembers. Reachable from the header switcher and from Settings.
- 🔔 **In-app updates** — a bell in the header shows a yellow badge when a newer GitHub release exists; download it with live progress and speed, then restart straight into the new version.
- 🔒 **Offline-first** — Vue, Tailwind and the Inter font are vendored/committed; there is no CDN and no runtime network call except the update check.
- 🧩 **Extensible converters** — every format family plugs into a single `BaseConverter` interface (images, video/audio and documents today).

> **Network note:** Flux has no background network traffic — the only requests it ever makes are the once-per-launch GitHub release check (silent when it fails) and the download of an update you explicitly start. Everything else, including all conversions, runs locally.

## Architecture

```
flux/
├── .github/
│   └── workflows/
│       ├── test.yml              # CI: pytest matrix, frontend checks, CSS freshness, Inno script, site build
│       ├── release.yml           # CD: v* tags → portable zip + flux-setup-<ver>.exe (+ SHA-256)
│       └── pages.yml             # builds the site with scripts/build-site.py and deploys it to Pages
├── installer/
│   └── flux.iss                  # Inno Setup script (packages dist/flux/ into the setup)
├── scripts/
│   ├── build-site.py             # generates the project site from the release, the registry and pyproject.toml
│   ├── check-frontend.js         # node syntax/template/index checks (no npm dependencies)
│   └── ui/                       # headless-browser UI checks (no npm dependencies)
│       ├── lib.js                # browser discovery + CDP driver + instrumented copy
│       ├── check-layout.js       # equal wings, centred button/ring, no sideways scroll
│       ├── check-donut.js        # slice pick, kind toggle, keyboard activation
│       ├── check-picker.js       # row picker's popover: open, pick, Escape, focus
│       ├── check-codec.js        # codec pills: appearance rules, order, intersection
│       ├── check-settings.js     # gear, focus trap, Escape, folder relocation
│       ├── check-theme.js        # theme switcher, system preference, reload persistence
│       ├── check-outputs.js      # a finished row lists every file it wrote
│       ├── check-app.js          # the shipped frontend mounts clean, over file://
│       ├── capture-screenshots.js # captures docs/screenshots/ for the project site
│       └── measure.js            # prints the rendered geometry
├── docs/
│   ├── index.html                # Template of the public site (filled by scripts/build-site.py)
│   ├── screenshots/              # app-light.png / app-dark.png for the site
│   ├── PRD.md                    # Product requirements & scope
│   ├── ARCHITECTURE.md           # Layers, bridge API surface, threading model
│   ├── DECISIONS.md              # Architecture decision records
│   └── timeline.md               # Build log
├── src/
│   └── flux/
│       ├── __init__.py           # __version__ - derived from the single pin (pyproject.toml)
│       ├── main.py               # Entry point: pywebview window, --version / --help
│       ├── window.py             # FluxAPI - the JS ↔ Python bridge (and updater entry points)
│       ├── converter.py          # BaseConverter ABC, registry, format normalization
│       ├── services/
│       │   ├── image_converter.py     # PillowImageConverter (images; PDF pages and video frames)
│       │   ├── video_converter.py     # FFmpegVideoConverter (video containers, stills, GIF)
│       │   ├── audio_converter.py     # FFmpegAudioConverter (MP3/WAV/AIFF/Opus)
│       │   ├── ffmpeg.py              # ffmpeg discovery, probing, codecs, process handling
│       │   ├── documents.py           # gates, renderers and readers for Markdown/PDF/HTML/DOCX
│       │   ├── documents_converter.py # MarkdownConverter, PlainTextConverter, ToMarkdownConverter
│       │   ├── pdf_print.py           # HTML → PDF through WebView2's PrintToPdfAsync
│       │   └── updater.py             # GitHub release check + installer download
│       ├── assets/               # Logos, favicons, app icon
│       └── frontend/             # Vue 3 + Tailwind (vendored, no bundler)
│           ├── index.html
│           ├── main.js           # App state and wiring
│           ├── components/       # AppHeader, SettingsButton/SettingsPanel, UpdateBell, DropZone, FileList, FileRow, ...
│           ├── composables/      # useFlux (bridge calls), useTheme
│           ├── assets/           # input.css (source) + app.css (compiled, committed)
│           ├── package.json      # pinned Tailwind CLI (dev dependency) + its lock file
│           └── vendor/           # vue.global.prod.js
├── tests/                        # pytest suite (converters, matrix parity, packaging pins, updater)
├── flux.spec                     # PyInstaller spec → dist/flux/flux.exe (onedir)
├── pyproject.toml                # Metadata, deps, uv_build backend
└── uv.lock                       # Locked dependency graph
```

## Flow

```
   Drop files / Select files
             │
             ▼
┌────────────────────────────┐
│  Rows appear               │  name · size · thumbnail · target format
│  (Python pushes real paths │
│   back as dropped paths)   │
└────────────────────────────┘
             │  Convert all
             ▼
┌────────────────────────────┐        ┌────────────────────────────────┐
│  Bridge: convert(files,    │───────▶│  PillowImageConverter          │
│  format, { outputDir })    │        │  open → transform → save       │
│  → returns jobId at once   │        └────────────────────────────────┘
└────────────────────────────┘                        │ progress_cb(i, n)
             ▲                                        ▼
             │  flux-progress events        ┌────────────────────────────────┐
             │  { jobId, status, progress } │  FluxAPI._emit_progress        │
             │                              │  (worker thread → evaluate_js) │
             └──────────────────────────────┴────────────────────────────────┘
```

## Update flow

```
  Bell badge          checkForUpdate        GitHub /releases/latest
  (newer release) ◀── (once per launch) ◀── (draft/prerelease excluded)
        │
        ▼  Download update
  flux-setup-<ver>.exe streamed to the temp dir and kept only if its SHA-256
  matches the digest the release publishes next to it
  (flux-update-progress events: %, bytes, speed)
        │
        ▼  Restart & update
  setup runs /SILENT → Flux closes → files replaced → Flux relaunches
```

## Tech Stack

| Category       | Technology                                                                 |
| -------------- | -------------------------------------------------------------------------- |
| Shell          | [pywebview](https://pywebview.flowrl.com/) (WebView2 on Windows)            |
| Backend        | Python 3.12                                                                 |
| Image engine   | [Pillow](https://python-pillow.org/) (+ pillow-heif for HEIC)               |
| Video/audio engine | ffmpeg sidecar (`vendor/ffmpeg.exe`), GPLv3, invoked as a child process and capability-gated |
| Document engines | mistune (Markdown), Pygments (syntax highlighting), a vendored Mermaid 13.0.0 bundle rendered through the hidden WebView2 window, pypdfium2 (PDF), markdownify + BeautifulSoup (HTML), mammoth (DOCX) and WebView2's own printer for md → PDF |
| Frontend       | [Vue 3](https://vuejs.org/) global build, vendored — no bundler, no build step |
| Styling        | [Tailwind CSS](https://tailwindcss.com/) v3, compiled via the standalone CLI (`app.css` committed) |
| Theming        | CSS variables + `dark` class, OS detection, `localStorage` persistence       |
| Bridge         | `window.pywebview.api` calls + `CustomEvent` progress streams                |
| Updates        | GitHub Releases API via the standard library (`urllib`) — no extra deps      |
| Packaging      | [PyInstaller](https://pyinstaller.org/) onedir bundle + [Inno Setup](https://jrsoftware.org/isinfo.php) installer |
| CI/CD          | GitHub Actions (`.github/workflows/test.yml`, `release.yml`) + [uv](https://docs.astral.sh/uv/) |
| Testing        | pytest (backend) + node frontend checks (syntax, templates, page wiring)     |

## Usage

Launch the app (no flags) to get the window — a 900×600 resizable frame, minimum 640×400.

| Area        | What you get                                                                    |
| ----------- | ------------------------------------------------------------------------------- |
| **Header**  | Flux wordmark, update bell, light/dark toggle                                    |
| **Drop zone** | Drag & drop or click; turns crimson while dragging over                        |
| **File list** | Toolbar (file count, converted count, Clear all) + rows with thumbnail, name, size, format picker, status badge, progress bar, remove button |
| **Options bar** | Codec picker (only when the pending rows leave more than one codec), Quality slider and GIF dithering toggle — visible only while a pending row targets a format that uses them |
| **Footer**  | Convert all · Open output folder · output folder picker · Clear completed        |

### Update bell

| Action                    | What it does                                                                                     |
| ------------------------- | ------------------------------------------------------------------------------------------------ |
| **Download update**       | Streams `flux-setup-<version>.exe` to a temp folder; the card shows version, size, %, speed and bytes transferred. The file is kept only if it matches the SHA-256 published beside it |
| **Dismiss**               | Hides the badge for this session (it returns on the next launch)                                  |
| **Mark as read / Mark all as read** | Remembers the version, so the badge stays away until a newer release appears             |
| **Restart & update**      | Runs the downloaded setup silently (per-user, no UAC prompt) and relaunches Flux on the new version |

### CLI

| Command              | Description                                                       |
| -------------------- | ----------------------------------------------------------------- |
| `flux`               | Launch the desktop app (the normal way to use it)                  |
| `flux --version`     | Print the version and exit (also the CI smoke test)                |
| `flux --help`        | Print usage and exit                                               |

Example:

```bash
flux --version     # flux 0.7.2
```

## Testing

```bash
uv run pytest tests/              # backend: version sync + updater primitives
node scripts/check-frontend.js    # frontend: syntax, Vue templates, page wiring
```

### UI checks

`scripts/check-frontend.js` is static: it reads the files. The checks under
`scripts/ui/` drive a real headless browser against the real frontend and
read the rendered result back, which is the only way to check the rules that
only exist after layout — two equal wings, a centred button, a popover that
is not clipped by the file list's overflow.

```bash
node scripts/ui/check-app.js      # the shipped frontend mounts clean
node scripts/ui/check-layout.js   # the layout invariants hold
node scripts/ui/check-donut.js    # the format ring behaves
node scripts/ui/check-picker.js   # the row picker's popover behaves
node scripts/ui/check-codec.js    # the codec picker's appearance rules behave
node scripts/ui/check-settings.js # the settings overlay behaves
node scripts/ui/check-theme.js    # the theme switcher and system preference behave
node scripts/ui/check-outputs.js  # a finished row lists every file it wrote
node scripts/ui/measure.js        # print the rendered geometry
```

They need Chrome or Edge (Edge is used when present, and `FLUX_BROWSER`
overrides the choice) and no npm packages. Node 22+ is required for its
global WebSocket, which the UI driver uses directly without an external
library. They are local checks rather than
CI jobs because they need a browser, which the CI runner does not install.

`uv run pytest tests/`:

```
============================= test session starts =============================
platform win32 -- Python 3.12.13, pytest-9.2.0, pluggy-1.6.0
rootdir: D:\Projects\flux
configfile: pyproject.toml
collected 511 items

tests\test_audio_converter.py .................                          [  3%]
tests\test_documents_converter.py ...................................... [ 10%]
.................                                                        [ 14%]
...
tests\test_window_jobs.py .                                              [100%]

======================= 511 passed in 88.55s (0:01:28) ========================
```

`node scripts/check-frontend.js` (abridged):

```
ok    src/flux/frontend/components/UpdateBell.js syntax
ok    src/flux/frontend/composables/useFlux.js loads
ok    src/flux/frontend/components/FileList.js template compiles
ok    index.html script tags match files on disk

all frontend checks passed
```

The frontend script has no npm dependencies: it runs `node --check` over every script, compiles each component template with the **vendored Vue build the app ships**, and fails if `index.html` and the files on disk disagree about which components exist.

### CI

`.github/workflows/test.yml` runs on pushes to `main`/`feature` and on pull requests:

| Job                  | What it verifies                                                                              |
| -------------------- | --------------------------------------------------------------------------------------------- |
| `python` (ubuntu + windows) | pytest on both platforms, plus `flux.spec` syntax                                        |
| `frontend`           | `scripts/check-frontend.js` — syntax, template compilation, `index.html` wiring                |
| `css`                | installs the locked Tailwind CLI (`npm ci` from `package-lock.json`) and fails if rebuilding makes the committed `app.css` stale |
| `installer`          | installs the pinned, SHA-256-verified Inno Setup and compiles `installer/flux.iss` with ISCC (placeholder exe + sidecar), asserting the setup artifact is produced |
| `site`               | builds the project site with `scripts/build-site.py` and fails on a leftover placeholder, a missing asset, a dead anchor or a version that does not match the release — the same builder the Pages deploy uses |

## Installation

### Prerequisites

- **Windows 10/11** with the WebView2 runtime — preinstalled on Windows 11 and present on Windows 10 with a current Edge.
- **Python 3.12+** and [uv](https://docs.astral.sh/uv/) — only when installing from source.

### Install via the Windows setup (recommended)

Download `flux-setup-<version>.exe` from [Releases](https://github.com/agniveshtm/flux/releases), run it, and launch Flux from the Start Menu.

- Per-user install (`%LOCALAPPDATA%\Programs\Flux`) — no admin prompt, no UAC on updates
- Ships `ffmpeg.exe` and its GPLv3 licence beside `flux.exe`, so video/audio conversion works out of the box
- Start Menu entry always; optional desktop shortcut
- Uninstall from *Apps & features* / *Add or remove programs*

### Install via the portable build

Download `flux-windows-x64.zip` from [Releases](https://github.com/agniveshtm/flux/releases), unzip it anywhere and run `flux.exe` — no installation and no Python required.

> **Video needs the companion:** the portable build ships without `ffmpeg.exe`, so video and audio conversion are unavailable until you download `ffmpeg.exe` and `LICENSE-ffmpeg.txt` from the same release and put both in the folder with `flux.exe` — that also keeps the GPLv3 licence with the binary. Images and documents work either way. The Windows setup stages the sidecar for you.

> **Tip:** Releases carry the portable zip, the installer, the installer's SHA-256 and the optional `ffmpeg.exe` companion with its licence text. The setup is what the in-app updater downloads — and verifies against that checksum before offering **Restart & update** — so installed copies upgrade themselves in place.

### Install from source (development)

```bash
git clone https://github.com/agniveshtm/flux.git
cd flux
uv sync
uv run flux
```

Release artifacts are the exe, the installer, the installer's SHA-256 and the optional `ffmpeg.exe` companion with its licence text — no wheel or sdist is published. On macOS/Linux the app runs from source wherever pywebview has a native backend (WebKit, GTK or Qt).

## Building & releasing

Build the artifacts locally:

```bash
uv run pyinstaller flux.spec                    # → dist/flux/ (onedir + _internal)
cp vendor/ffmpeg.exe dist/ffmpeg.exe              # sidecar for the installer
ISCC /DMyAppVersion=0.7.2 installer\flux.iss    # → dist/flux-setup-0.7.2.exe
```

The `.iss` packages both binaries into `{app}`. `release.yml` performs the same staging and fails the build if the compiled setup reaches the 100 MB cap.

To diagnose a packaged build, set `FLUX_DEBUG=1`: `webview.start` then runs with `debug=True` and the resolved frontend/icon paths are logged to stderr. The exe is windowed, so stderr only carries output when a handle is attached — e.g. `Start-Process -RedirectStandardError err.txt dist\flux\flux.exe`.

Cut a release:

```bash
# 1. bump the single pin (rewrites pyproject.toml and uv.lock together)
uv version --bump minor
# 2. tag it and push
git tag v0.7.2
git push origin v0.7.2
```

`release.yml` then verifies that the tag, `pyproject.toml` and `flux.__version__` all agree, checks that the tagged commit is an ancestor of `main`, runs the test suite, builds the onedir bundle (`dist\flux\`, smoke-tested via `--version`), stages the vendored ffmpeg sidecar into `dist\`, zips the portable folder, compiles the installer with that version, enforces the 100 MB size cap, publishes the installer's SHA-256 beside it (the digest the updater verifies before installing), and uploads those files — plus the optional sidecar and its licence — to the release with auto-generated notes. The tag version is what the updater compares against, so the three-way check is what keeps updates working for everyone already installed.

## Documentation

- [docs/PRD.md](docs/PRD.md) — product requirements, scope and success criteria
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — layers, bridge API surface, threading, update design
- [docs/DECISIONS.md](docs/DECISIONS.md) — architecture decision records (Pillow, pywebview, packaging, updater)
- [docs/timeline.md](docs/timeline.md) — chronological build log

## Project Links

- [pywebview](https://pywebview.flowrl.com/) — native-window shell and JS ↔ Python bridge
- [Pillow](https://python-pillow.org/) — image decoding/encoding
- [Vue 3](https://vuejs.org/) — frontend framework (vendored global build)
- [Tailwind CSS](https://tailwindcss.com/) — styling (compiled CSS committed)
- [uv](https://docs.astral.sh/uv/) — dependency sync, packaging and tooling
- [PyInstaller](https://pyinstaller.org/) — standalone executable builds
- [Inno Setup](https://jrsoftware.org/isinfo.php) — Windows installer and silent upgrades
- [GitHub Repository](https://github.com/agniveshtm/flux)
- [Releases](https://github.com/agniveshtm/flux/releases)

## Licensing

Flux itself is [MIT](LICENSE) © 2026 [agniveshtm](https://github.com/agniveshtm).

Releases also ship `ffmpeg.exe`, a separate program that is **GPLv3** (the
gyan.dev essentials build enables libx264). Its licence text travels beside the
binary as `LICENSE-ffmpeg.txt`, both in the installer and as a release asset.
Flux runs it as a child process over argv and pipes and never links it, so the
GPL covers that binary and nothing else in this repository.

**Corresponding source offer.** The shipped binary is built from FFmpeg 9.0.2.
The exact upstream release source is published by the FFmpeg project at
<https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz> (`.asc` signature beside it),
and the build configuration used for the Windows binary is published by its
builder at <https://www.gyan.dev/ffmpeg/builds/>. This written offer is valid
for three years from the release date and applies to every copy of
`ffmpeg.exe` distributed with Flux. If either location stops serving the files,
open an issue and a copy of the corresponding source will be provided.

**Patent note.** H.264/AVC encoding may require a patent licence in some
jurisdictions. Flux ships the GPL build rather than Cisco's OpenH264 binary
because the latter's licence does not cover redistribution inside a bundled
application. This is a product decision recorded in
[docs/DECISIONS.md](docs/DECISIONS.md), not legal advice.



