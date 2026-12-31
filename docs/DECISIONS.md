## 2026-09-30 — AVIF via Pillow's native libavif; no `pillow-avif-plugin`

- **Decision:** Encode/decode AVIF with Pillow's built-in libavif support (Pillow ≥ 11.3) instead of adding the `pillow-avif-plugin` dependency the issue suggested considering.
- **Alternatives:** `pillow-avif-plugin`, shelling out to `avifenc`, or dropping AVIF from scope.
- **Why:** Phase 1.1 asked for AVIF with no installer-size increase. Pillow already ships AVIF, and PyInstaller's Pillow hook bundles `PIL/_avif.pyd` (7.5 MB) into the exe whether or not we reference it — so the plugin would have added a *second* AVIF implementation and no size benefit. Verified `PIL.AvifImagePlugin` lands in the PYZ and `PIL._avif` in the binary archive of a real build. `pyproject.toml` is unchanged. The plugin also lags Pillow's native path on newer libavif features.
- **Consequence:** AVIF availability is now capability-dependent, so `INPUT_FORMATS`/`OUTPUT_FORMATS` are computed from `PIL.features.check("avif")`. A build without libavif omits AVIF rather than offering a target it cannot write.

## 2026-09-30 — Format matrix derived from the backend, not duplicated in the frontend

- **Decision:** Delete the frontend's hardcoded format table and derive the input→target matrix from `getSupportedFormats()` (i.e. from `image_converter.INPUT_FORMATS`/`OUTPUT_FORMATS`).
- **Alternatives:** Keep the hardcoded table and remember to update it; or push the whole matrix to the frontend as a new bridge call.
- **Why:** The matrix was written out in five places (the converter, `main.js`, `FormatSelect.js`, `useFlux.js`'s dev mock, and the `pickFiles` dialog filter). Nothing made them agree, so a format could be offered in the dropdown and then rejected by the converter, or the reverse. Since `getSupportedFormats()` already returns both lists, the frontend only needs "every output format is a valid target for every input format except itself". `tests/test_formats.py` now pins the two remaining shadows — the dev mock and the pickers — to the backend lists, so drift fails CI.
- **Consequence:** Adding a format is a backend change plus (only if a new control is needed) UI work, instead of four coordinated edits.

## 2026-09-19 — Pillow for Phase 1 image conversion

- **Decision:** Use Pillow instead of bundling ImageMagick for Phase 1 image conversion.
- **Alternatives:** ImageMagick (via `magick` CLI or `wand`/`pgmagick` bindings), raw `PIL` via `pyvips`, `imageio` with plugins.
- **Why:** Pillow is pure Python with binary wheels, well-maintained, supports all Phase 1 formats (JPG, PNG, WebP) natively, zero external dependencies, small bundle size increase (~8 MB), and integrates cleanly with the `BaseConverter` interface.

## 2026-09-19 — No Vite; Vue vendored locally, Tailwind via standalone CLI

- **Decision:** Do not use Vite. Vendor Vue 3 locally in `src/flux/frontend/` and compile Tailwind with the standalone CLI so the app works fully offline.
- **Alternatives:** Vite + `vite-plugin-vue` + CDN-hosted Vue/Tailwind, `vite-plugin-tailwind` with local build, Webpack, Parcel.
- **Why:** Offline-first requirement forbids any network calls at runtime. Vite dev server and HMR are dev-only; production build still needs Node at build time. Standalone Tailwind CLI is a single binary (~15 MB) with no Node dependency. Vendoring Vue (ESM build) keeps the frontend self-contained. PyInstaller bundles the built `dist/` folder as static assets.

## 2026-09-19 — pywebview for desktop shell

- **Decision:** Use pywebview as the desktop application shell.
- **Alternatives:** Electron/Tauri (Node/Rust + WebView2), `tkinter`/`PyQt`/`PySide` (native widgets), `wxPython`, `flet`, `webview` (Go), plain `webbrowser` + local server.
- **Why:** pywebview is lightweight (~2 MB), uses native OS webview (WebView2 on Windows), Python-first API, supports `window.pywebview.api` for JS↔Python bridge, no Node/Rust toolchain, works with PyInstaller out of the box, and matches the "Python backend + Vue frontend" architecture.

## 2026-09-19 — PyInstaller + Inno Setup for packaging and distribution

- **Decision:** Package with PyInstaller and create Windows installer via Inno Setup.
- **Alternatives:** `cx_Freeze`, `py2exe`, `Nuitka`, `msi` via `wix`, `nsis`, zip/portable only, `pyapp`/`briefcase`.
- **Why:** PyInstaller is mature, handles hidden imports and data files well, produces a single executable or onedir bundle. Inno Setup creates professional Windows installers (uninstaller, start menu, shortcuts, file associations) with scripting for versioning and code signing. Both are pure Python/Windows tooling with no external runtime.

## 2026-09-19 — Leaning ffmpeg for Phase 2 video conversion (tentative)

- **Decision:** Lean toward ffmpeg for Phase 2 video conversion; mark as tentative.
- **Alternatives:** `moviepy` (Python wrapper), `imageio-ffmpeg`, `pymedia`, `gstreamer` Python bindings, cloud transcoding APIs.
- **Why:** ffmpeg is the industry standard, supports every codec/format, static Windows builds available (~50 MB), CLI interface fits the `BaseConverter` pattern, and can be bundled as a sidecar binary. Marked tentative because Phase 2 scope, timeline, and format requirements are not finalized; `moviepy` may suffice for simpler needs.

## 2026-09-19 — Frontend: Vue 3 global build + classic script tags (no bundler)

- **Decision:** Use Vue 3 global production build (`vue.global.prod.js`) loaded via classic `<script>` tags, no bundler, no `.vue` files, no `<script setup>`.
- **Alternatives:** Vite + SFC compilation, Webpack + vue-loader, esbuild, Rollup.
- **Why:** `file://` protocol (used by pywebview) blocks ES modules (`type="module"`). Classic scripts work reliably. Global namespace (`window.Flux`) avoids module complexity. Components as plain JS objects with template strings are simple and debuggable.

## 2026-09-19 — Frontend: Tailwind CSS compiled via standalone CLI (v3)

- **Decision:** Compile Tailwind CSS at build time using the standalone CLI (`npx tailwindcss@3 -i ... -o ...`), commit `assets/app.css`.
- **Alternatives:** Tailwind v4 (new CLI), PostCSS plugin, CDN.
- **Why:** v3 standalone CLI is a single binary with no Node runtime required in packaged app. Custom theme values (colors, fonts) map to CSS variables for dynamic theming. Committed CSS works offline and from `file://`.

## 2026-09-19 — Frontend: Inter font bundled locally

- **Decision:** Bundle Inter variable font (TTF) locally in `assets/fonts/`, declare via `@font-face`, fallback to `system-ui`.
- **Alternatives:** Google Fonts CDN, `@fontsource` npm package, system fonts only.
- **Why:** Offline-first requirement forbids CDN. Variable font covers all weights (100-900) in one file (~260 KB). `system-ui` fallback matches platform UI font style.

## 2026-09-19 — Frontend: Theming via CSS variables + Tailwind darkMode: 'class'

- **Decision:** Define all colors as CSS variables on `:root` (light) and `.dark` (dark), mapped to semantic Tailwind classes (`bg-surface`, `text-fg`, `border-line`, `bg-accent`). Toggle `.dark` class on `<html>`.
- **Alternatives:** Tailwind `darkMode: 'media'` only, inline styles, CSS-in-JS.
- **Why:** CSS variables enable instant theme switching without rebuild. `darkMode: 'class'` gives programmatic control. Inline script in `index.html` applies saved theme before paint to prevent flash. Semantic class names (`bg-surface` not `bg-white`) keep components theme-agnostic.

## 2026-09-19 — Frontend: Convention mode design (CloudConvert-inspired)

- **Decision:** Follow convention mode (utility tool) — familiar patterns, no signature element, no unrequested aesthetic risks. Fixed palette from brief (crimson + neutrals).
- **Why:** File converter is a tool; users need to find "Convert" without thinking. CloudConvert reference sets expectations. One name per action across flow ("Convert all" → "Converted"). Errors state what went wrong and how to fix, no apologies. Empty states guide next action.

## 2026-09-24 — Release pipeline: PyInstaller one-file + Inno Setup, tag-driven CI

- **Decision:** Ship every `v*` tag through `.github/workflows/release.yml`: pytest gate, tag↔pyproject↔`flux.__version__` version check, PyInstaller one-file `dist/flux.exe` (windowed, smoke-tested via `--version`), Inno Setup `dist/flux-setup-<ver>.exe` from `installer/flux.iss`, both uploaded to the GitHub release. No wheel/sdist artifacts.
- **Alternatives:** onedir bundle (faster start, folder to ship), `cx_Freeze`/`Nuitka`, publishing only the exe or only the installer, keeping `uv build` outputs in the release.
- **Why:** The release needs both artifacts for a reason: `flux.exe` is the portable download, `flux-setup-<ver>.exe` is what the in-app updater can actually run to replace an installation (and what the `.iss` relaunches after upgrade). One-file keeps the portable download a single file; `console=False` keeps users from seeing a terminal. The smoke test uses `--version` because a GUI exe would hang CI otherwise. Version is asserted in three places (tag, pyproject, `__version__`) because the updater compares `__version__` against release tags — a mismatch would break update detection for everyone already installed.

## 2026-09-24 — In-app updates: GitHub releases via stdlib, bell UI, explicit restart

- **Decision:** Check GitHub `/releases/latest` at startup with stdlib `urllib` (`flux/services/updater.py`), surface newer releases through a bell button in the header with a yellow "!" badge, and offer Download update / Dismiss / Mark as read. The downloaded artifact is always the Inno setup; applying it requires an explicit **Restart & update**, which runs the setup `/SILENT` and closes the app.
- **Alternatives:** `requests`/`httpx` for networking, a full auto-updater framework (e.g. `pyupdater`, `tufup`), silent auto-install the moment the download completes, checking on a timer instead of at startup, ignoring the badge state in `localStorage`.
- **Why:** The offline-first dependency policy rules out a networking client for one GET; `urllib` ships with Python. Auto-installing the moment bytes land would kill in-flight conversions — the industry-standard explicit restart step keeps the user in control while `/SILENT` + `PrivilegesRequired=lowest` makes the actual upgrade (and relaunch, via the `.iss` `[Run]` entries) unattended and UAC-free. Dismiss is session-only and Mark as read persists (`flux-seen-release`), so "later" and "never for this version" stay distinct. Download goes to the temp dir as `.part`-then-rename so a truncated file can never be executed as an installer.

## 2026-09-25 — Update downloads: origin allowlist, SHA-256 verification, Windows-only install

- **Decision:** Verify the installer before the app can run it. Every release publishes `<installer>.sha256` (CI writes it with `Get-FileHash` in `sha256sum` format), `check()` records that asset's URL, and `download()` fetches the digest from a GitHub host over https, hashes the streamed file and discards it unless the two match (`CHECKSUM_MISMATCH`); a release that publishes no digest is refused outright (`NO_CHECKSUM`) before a single installer byte is fetched. Both payload URLs are allowlisted (`is_trusted_download_url`, re-checked after redirects), the asset name is reduced to one safe filename component inside `flux-update/` (`safe_download_name`), and `installUpdate` refuses to run off Windows (`UNSUPPORTED_PLATFORM`).
- **Alternatives:** Authenticode (`WinVerifyTrust` via `ctypes`) against a pinned publisher certificate, a digest pinned out-of-band in the app or a separate `SHA256SUMS` fetch path, trusting `browser_download_url`, the asset name and the payload bytes as given (the previous behaviour), launching the downloaded setup on any platform and letting the OS fail.
- **Why:** The URL, the name and the bytes all come from whoever published the release, and the file is subsequently *executed*, so none of them may be taken on faith. The digest is fetched as its own request — and, for release assets, from a different host than the body (github.com → `*.githubusercontent.com`) — so bytes substituted in transit cannot also adjust the value they are checked against; the residual trust is GitHub's release metadata over TLS. Authenticode would be stronger but is unimplementable today: the artifacts are unsigned, so verification could only fail closed and block every release until the project owns a signing certificate, which is the recorded follow-up (together with the CI step that would attach the signature). Failing closed on a missing digest costs nothing because no release predates this rule.

## 2026-09-25 — Packaged resources: resolve via sys._MEIPASS, fail loudly, FLUX_DEBUG

- **Decision:** Resolve bundled data files through one helper, `flux.main._bundled_path()`: a source run anchors at `Path(__file__).parent`, a frozen build anchors at `sys._MEIPASS/"flux"` — the destination `flux.spec` bundles into. A missing `index.html` raises instead of rendering WebView2's `ERR_FILE_NOT_FOUND` page, and `webview.start(debug=...)` plus resolved-path logging are gated behind a `FLUX_DEBUG` environment variable so any built exe can be diagnosed without rebuilding it.
- **Alternatives:** Keeping `Path(__file__).parent` in both modes (the v0.1.0 behaviour), moving the spec's data destinations to the archive root, serving the frontend from an embedded HTTP server instead of `file://`, resolving `sys._MEIPASS` ad hoc at each call site.
- **Why:** The v0.1.0 exe shipped broken: PyInstaller runs the entry script as `__main__` with `__file__` set to `<_MEIPASS>/main.py` — one level *above* the package — so `Path(__file__).parent / "frontend"` looked in `<_MEIPASS>/frontend/` while the files were bundled at `<_MEIPASS>/flux/frontend/`, and every launch opened the "File not found" page (the window icon resolved wrong the same way). The release smoke test could not catch it because `--version` never opens a window; `tests/test_main.py` now pins the resolver against `flux.spec`'s destinations so the two sides cannot drift apart again. Bundling at the archive root would only fit the entry script and would break any real package module doing the same lookup later. Raising on a missing frontend turns a silent blank window into a traceback dialog (`disable_windowed_traceback=False` in `flux.spec`), and `FLUX_DEBUG=1` reproduces the diagnostic run — pywebview `debug=True` plus the resolved paths on stderr, which for a windowed exe needs a redirected stderr handle — without ever shipping a debug build to users.


## 2026-10-02 — Release and commit data via REST + a committed cache, not GraphQL

- **Decision:** The project site reads releases and commits from `docs/cache.json`, regenerated by a workflow using curl + jq against the GitHub REST API. The page falls back to calling REST directly when the cache is absent.
- **Alternatives:** GitHub GraphQL from the browser; hand-maintained changelog text; fetching REST directly on every page load with no cache.
- **Why:** GraphQL requires an authentication token, and a token shipped in browser JavaScript is readable by anyone who views source. REST needs none. The cache keeps the page working (and rate-limit-free) while still being current, and mirrors the approach already used by the author's Portfolio repo. Fetching live on every load would put the site at the mercy of the unauthenticated 60 requests/hour cap. Stdlib-free by construction: curl and jq only run in CI.

## 2026-10-02 — GitHub Releases is the changelog; no in-repo CHANGELOG.md

- **Decision:** Release notes live in GitHub Releases and are surfaced on the site through the cache. The repository deliberately has no `CHANGELOG.md`.
- **Alternatives:** A hand-written `docs/CHANGELOG.md`; generating one in CI alongside the cache.
- **Why:** A second copy of the release notes is a second source of truth, and it drifts - which is exactly the failure already fixed once in this project, where the format matrix was duplicated across four frontend files. The notes are already written once, at release time, where they belong.
- **If this changes:** If the project ever needs an in-repo changelog (offline reading, non-GitHub distribution), generate it from the same cache rather than writing it by hand, and note that both now exist.

## 2026-10-02 — The site reuses the app's design system rather than defining its own

- **Decision:** `docs/index.html` is styled with the same CSS custom properties as the desktop app, loads the same vendored Inter font and logo artwork, and shares the `flux-theme` localStorage key.
- **Alternatives:** An independent visual identity for the site; importing the app's compiled Tailwind CSS.
- **Why:** Two design systems for one product is a maintenance cost with no user-visible benefit, and the site reads as marketing for a specific build rather than a separate brand. Sharing the theme key means a visitor who picks dark mode in the app gets dark mode on the site. Tailwind was rejected because it would mean a build step for a page whose whole value is being a single file that opens from disk.
- **Consequence:** The site must not introduce colours outside the token set. An accessibility pass found crimson #DC143C fails AA as small text in both themes (3.94:1 dark, 3.70:1 on tint), so it is confined to buttons, borders and graphics where the 3:1 threshold applies. Every change must be checked against both themes.

## 2026-10-02 — Pages deploys an assembled `_site/`, not the repository

- **Decision:** `pages.yml` assembles a `_site/` directory containing the page, the four asset files it needs, and the cache, rewriting the page's in-repo asset paths as it copies. The repository itself is never uploaded.
- **Alternatives:** GitHub's suggested `upload-pages-artifact` with `path: '.'`, which publishes the whole checkout; committing a duplicate copy of the artwork into `docs/assets/`.
- **Why:** Uploading the repository puts the site at `/docs/` instead of the root and makes `src/`, `tests/` and `scripts/` reachable URLs. Committing duplicate assets was rejected earlier for the same reason - one source of truth. Assembling at deploy time gives the clean URL without the duplication, at the cost of one `sed` in the workflow.
- **Consequence:** Adding an asset to the page means copying it in the workflow too. The workflow's push paths must cover wherever that asset lives, or a change to it will not trigger a rebuild - which is how the vendored font was initially missed.

## 2026-10-10 - The site fetches the GitHub API directly; the cache is gone

- **Decision:** `docs/index.html` reads the GitHub REST API on every load (`/releases` and `/commits` in parallel, normalised in the page) and keeps a 2-minute localStorage copy to absorb the 60 requests/hour unauthenticated limit. There is no generated data file: `update-cache.yml`, `docs/cache.json`, `scripts/build_cache.py` and `scripts/build_cache.jq` are deleted, and a failure to reach GitHub now shows a link to GitHub rather than a stale snapshot.
- **Alternatives:** keep the workflow-written cache as the primary source (the original design); keep it as an offline fallback behind the API (an intermediate state that lasted a few hours and generated an hourly "update cache" commit for data nothing read first).
- **Why:** the page asks GitHub directly, so a release is visible the moment it is published instead of after the next workflow run, and the repo stops accumulating a commit per hour that only rewrites a file nothing depends on. REST rather than GraphQL keeps the no-token-in-browser-JavaScript property. The 2-minute localStorage copy covers the rate limit and paints instantly on a repeat visit; what it cannot cover - a genuinely offline visitor - is better served by an honest message than by a snapshot of unknown age.
- **Consequence:** two API calls per cold page view, per visitor, not per view. `/releases` lists drafts and pre-releases to anyone with push access and the app's updater ignores both, so `normalise()` filters them here too. *(Supersedes the fetch order in the 2026-10-02 REST entry; its REST-not-GraphQL rationale stands.)*

## 2026-10-14 - The default conversion target is an explicit preference list

- **Decision:** `TARGET_PREFERENCE = ['jpg', 'png', 'webp', 'ico', 'gif', 'avif']` in `main.js` decides which target a dropped file is preselected, via `defaultTargetFor()`, rather than taking `targetsForInput(ext)[0]`.
- **Alternatives:** keep the derived first target (the previous behaviour); ask the backend for a preferred default; make the choice depend on the input format.
- **Why:** the matrix is derived from `getSupportedFormats()`, which returns **sorted** lists, so "the first target" was the alphabetically first - `avif` for every input except AVIF itself. That made AVIF the silent default for every file a user dropped: the slowest encoder here and the least compatible output for a general consumer, offered before they chose anything, with the quality slider appearing alongside it. A per-format table would reintroduce the duplicated-format-list problem Phase 1.1 deleted.
- **Consequence:** adding an output format means adding it to `TARGET_PREFERENCE` or the `offered[0]` fallback decides instead. `tests/test_formats.py` pins that AVIF stays last and that the list covers every backend output; `scripts/check-frontend.js` executes the real `defaultTargetFor` and asserts the wiring, because the source-parsing test alone cannot catch a regression in `getDefaultTargetFormat`.

## 2026-10-14 - PyInstaller is build tooling, not a runtime dependency

- **Decision:** `pyinstaller` moves from `[project].dependencies` to `[dependency-groups].dev`. Runtime dependencies are `pillow` and `pywebview` again, as ARCHITECTURE decision 3 always stated.
- **Alternatives:** leave it as a runtime dependency (status quo); keep it in both places.
- **Why:** PyInstaller produces the frozen exe and is never imported by the running app, so declaring it a runtime requirement put a build tool and its dependency tree into every install of the package - directly contradicting the documented dependency policy. `uv sync` installs the default `dev` group, so the release workflow's `uv run pyinstaller flux.spec` is unaffected.
- **Consequence:** `uv sync` still provisions PyInstaller for local builds and CI, so nothing in the pipeline changes. Anyone installing Flux as a package gets only what the app actually imports.

## 2026-10-14 - The installer declares the architecture it builds

- **Decision:** `installer/flux.iss` sets `ArchitecturesAllowed=x64compatible` and `ArchitecturesInstallIn64BitMode=x64compatible` - Inno's documented pair for a 64-bit-only app.
- **Alternatives:** declare no architectures (status quo); `x64` alone; `win64`.
- **Why:** `ArchitecturesAllowed`'s default depends on whether ISCC emits a 32-bit or a 64-bit Setup, and on a 32-bit Setup it defaults to `x86compatible` - which would install this x64 build on 32-bit Windows, where it then fails to launch. `x64compatible` covers x64 and Arm64 (which runs x64 under emulation), so it does not over-restrict.
- **Consequence:** a 32-bit Windows user is refused at install time instead of getting a broken install. `tests/test_packaging.py` pins both directives, along with the manual-build fallback version, which had drifted to 0.1.0 because CI always overrides it with `/DMyAppVersion`.

## 2026-10-14 - A behavioural frontend check belongs in check-frontend.js

- **Decision:** `scripts/check-frontend.js` gained a check that extracts `TARGET_PREFERENCE` and `defaultTargetFor` from `main.js`, executes them, and asserts `getDefaultTargetFormat` calls the helper - alongside the existing syntax, template-compile and index-wiring checks.
- **Alternatives:** rely on `tests/test_formats.py` (which parses the same source and compares the list in Python); accept that the wiring is unverified.
- **Why:** a source-parsing test cannot catch a regression in the *wiring*. Reverting `getDefaultTargetFormat` to `return targets[0] || 'png'` left the pytest fully green while every dropped file preselected AVIF again - a reviewer caught exactly that, and the gap was real. Node can execute the shipped code, so the check runs the real function instead of a replica of it.
- **Consequence:** the pytest now states plainly that it pins the list's contents and that the wiring is verified elsewhere, rather than implying it covers both. The two are complementary: the pytest knows the backend's `OUTPUT_FORMATS` (the authoritative list), the node check executes the frontend logic.

## 2026-10-15 - Accept pillow-heif as HEIF's second runtime dependency

- **Decision:** Add `pillow-heif>=1.8.1` to `[project].dependencies` (beside `pillow` and `pywebview`) and capability-gate HEIF exactly like AVIF: `_heif_available()` tries `import pillow_heif` + `register_heif_opener()` and omits the format on failure.
- **Alternatives:** drop HEIF from scope (the pre-audit status quo); shell out to a bundled `heif-enc` CLI; require Pillow to grow native HEIF support.
- **Why:** Pillow has no HEIF support of its own (`features.check("heif")` is `False`). `pillow-heif` was verified in a throwaway venv, not assumed: 752-byte round-trip with transparency, 2.32 MB installed footprint (well under the ≤10 MB acceptance criterion), AVIF unaffected after registration. This is a deliberate exception to Architecture decision 3's "runtime deps are Pillow + pywebview only" - the issue that proposed HEIF recommended accepting it, and the capability gate means a build without the dependency still runs (the format simply does not appear).
- **Consequence:** `flux.spec` needs an explicit `binaries=` collection because pillow-heif ships `libheif-<hash>.dll` at site-packages root, not inside the package - PyInstaller's static analysis would miss it. Pinned by `test_spec_collects_pillow_heif_binaries`. The installer grows by ~2.32 MB per release.

## 2026-10-15 - HEIC is the canonical HEIF output; both extensions are inputs

- **Decision:** `.heic` and `.heif` are the same container. Both are accepted as inputs (`INPUT_FORMATS = (..., "heic", "heif")`), but only `heic` is offered as a target (`OUTPUT_FORMATS = (..., "heic")`). `normalize_format("heif")` returns `"heic"` (mirroring `jpeg` → `jpg`), and the frontend's `normalizeExt` does the same.
- **Alternatives:** treat them as two distinct formats (8 outputs / 56 pairs); canonicalize to `heif` instead (pillow-heif's format ID); accept both as outputs.
- **Why:** the `jpeg`/`jpg` precedent already established that one encoder means one canonical target name while multiple input extensions are accepted. `heic` is chosen over `heif` as the canonical because it is what iPhone users search for and expect; the underlying encoder is selected by format ID (`HEIF`), so the extension is purely a filename convention. Treating them as distinct would double the pair count for no functional gain - the same bytes are written either way.
- **Consequence:** 7 formats / 42 cross-pairs, not 8 / 56. A `.heif` input dropped into the UI is looked up under `heic` via `normalizeExt`, so the row shows the correct target list. `test_formats.py` pins the mock, picker and preview allowlist to include both extensions.

## 2026-10-19 - pillow-heif import is optional in the spec

- **Decision:** Wrap `import pillow_heif` in `try/except ModuleNotFoundError` inside `_pillow_heif_binaries()`. If absent, the function returns `[]`, allowing PyInstaller to build successfully with HEIF simply unbundled.
- **Alternatives:** Require pillow-heif in the build venv (adding friction for builds that intentionally omit HEIF); fail fast with a clear error message.
- **Why:** HEIF support is capability-gated at runtime (`_heif_available()` catches missing pillow-heif). The PyInstaller spec should reflect this: if dependency intentionally excluded, build should still succeed with HEIF omitted. Requiring the package would make the build brittle against optional dependencies, contradicting the capabilaty-gate pattern.
- **Consequence:** `uv run pyinstaller flux.spec` succeeds without pillow-heif; the frozen exe simply lacks HEIF support. CI always installs the runtime deps via `uv sync`, so this primarily helps local builds or CI variants that skip optional features.

## 2026-10-24 — FFmpeg 9.0.2 vendored from gyan.dev essentials; libx264-first

- **Decision:** Ship `vendor/ffmpeg.exe` as the gyan.dev *essentials* 9.0.2 build (downloaded from the GyanD/codexffmpeg GitHub mirror, SHA-256 checked against the release API `digest`, provenance pinned in `vendor/README.md`), and keep the MP4 encoder preference `libx264 → libvpx-vp9` by availability. Finalizes the tentative ffmpeg lean from DECISIONS 2026-09-19.
- **Alternatives:** BtbN `lgpl-master` builds (smaller licence surface, but **no libx264**); BtbN `gpl-master` (has libx264, but tracks master — no immutable version to pin); vp9-first to stay LGPL-friendly (breaks the report's locked "Phase 2.1 MP4/H.264" contract); system-installed ffmpeg (no guarantee on user machines, and tests must run without one); `moviepy`/`imageio-ffmpeg` wrappers (extra Python layers over the same binary, weaker process control).
- **Why:** libx264-first was already locked pre-research for compatibility, so the binary *must* contain it — gyan essentials is the only version-pinned Windows build that does. The GitHub mirror gives an immutable tag plus a verifiable digest instead of a mutable download URL. GPLv3 stays with the binary because Flux invokes it over argv + pipes and never links (report §1.2.1); capability-gating means a machine without it simply runs the image-only app.
- **Consequence:** `vendor/*.exe` is gitignored (105 MB) while `vendor/README.md` carries the re-download/verify recipe; `video_available()` decides the whole video surface at once; `tests/test_vendor_ffmpeg.py` runs real encodes only when a binary resolves and skips otherwise. Release packaging (shipping the exe beside `flux.exe`) was left open here and is now resolved by the 2026-11-23 decision below.

## 2026-10-24 — GIF stays the image converter's output; the video converter only reads it

- **Decision:** Keep one writer per output: `PillowImageConverter` owns `gif` (still conversions unchanged; a *video* input targeting GIF runs ffmpeg's palette chain inside the image converter), while `FFmpegVideoConverter` gained `gif` as an **input** (gif → mp4). Ring membership for the donut ships as a backend `rings` payload on `getSupportedFormats()`, declared by a new `BaseConverter.also_video_outputs` (image converter returns `("gif",)` when ffmpeg is available).
- **Alternatives:** The video converter also registering `gif` output (two writers for one output — registry target selection and `window.py`, which routes by output format alone, would both need new disambiguation); moving GIF entirely to ffmpeg (loses Pillow's still-gif path, per-frame duration/disposal handling and dither control); a frontend "gif is also video" special case (violates the backend-single-source-of-truth rule that replaced `TARGETS_BY_INPUT`).
- **Why:** GIF genuinely is both kinds — still → gif is an image conversion, clip → gif and gif → mp4 are video ones — but *routing* must stay unambiguous, so kind membership is registry data the UI renders rather than a rule it invents. Everything inherits the existing capability gate: no ffmpeg → no video → GIF, GIF remains image-only.
- **Consequence:** The matrix needs no exception beyond the registry's derived gif row (gif + mp4 alongside every image target); the donut's video ring has two slices (GIF, MP4); `check-donut.js` asserts them. Image → mp4 stays the one deliberately excluded pair.

## 2026-11-01 — Audio extraction is its own converter and donut kind

- **Decision:** `FFmpegAudioConverter` (`audio_converter.py`, `kind = "audio"`) writes MP3/WAV and reads only `VIDEO_INPUT_FORMATS`. It is registered beside the video converter; MP3/WAV form a third donut ring. The batch loop and quality clamp move to `converter.py::convert_files` / `clamp_quality`, shared by both ffmpeg converters.
- **Alternatives:** add MP3/WAV as extra outputs on `FFmpegVideoConverter` (one converter, but the registry would group an audio file under the video kind and the donut would have no honest audio ring); put audio-only inputs in the image converter (wrong kind, and stills would have to special-case "no audio"); duplicate the batch loop per converter.
- **Why:** the registry derives kind and matrix from the converter that writes a format. A separate converter makes "audio targets only from video inputs" fall out of the existing pairing rule instead of needing an exception, and gives the donut a real audio ring. Sharing the loop keeps failure/cancel cleanup identical across encoders.
- **Consequence:** a still never offers MP3/WAV (and GIF does not either — it has no audio stream); `getSupportedFormats()` gains `audio` in `kinds` and `rings`; `TARGET_PREFERENCE` includes the video and audio outputs so a clip still preselects a video conversion.

## 2026-11-01 — Capability gating is per container, and checks the audio pairing

- **Decision:** codec tables live in `services/ffmpeg.py`: `VIDEO_OUTPUT_ENCODERS` (per-container video preference), `VIDEO_AUDIO_ENCODERS` (AAC for MP4/MOV/AVI, Opus for WebM/MKV), `AUDIO_OUTPUT_ENCODERS` (libmp3lame / pcm_s16le). `video_output_available(target)` requires **both** the video encoder and the container's paired audio encoder; `audio_encoder_for(target)` gates each extraction target. The command builders read the same tables.
- **Alternatives:** gate video as a family on `pick_encoder()` (the Phase 2.1 behaviour); check only the video encoder and let ffmpeg fail on a missing Opus; keep a second copy of the codec choice in the command builder.
- **Why:** a build may carry libx264 without libopus. Advertising WebM/MKV there promises a muxer the build cannot finish, while MP4/MOV/AVI still work. One table read by both the gate and the argv means the codec that is checked is the codec that is written.
- **Consequence:** `supported_output_formats` is filtered per target, and the input list follows it (`supported_input_formats` is empty when nothing can be written). `_ENCODERS_NO_OPUS` and `_ENCODERS_VP9_ONLY` are pinned in `test_video_converter.py`; the vendored build's `libvpx-vp9`/`libopus`/`libmp3lame`/`pcm_s16le` are pinned in `test_vendor_ffmpeg.py`.

## 2026-11-01 — AVI reserves 64 KiB of index space, not the research table's 16M

- **Decision:** `container_args("avi")` passes `-reserve_index_space 65536` (`AVI_INDEX_RESERVE_BYTES`). The research report's table said `16M`.
- **Alternatives:** keep `16M` exactly as written; drop the flag entirely; reserve a different fixed size.
- **Why:** measured against the vendored ffmpeg 9.0.2, `16M` writes a ~16 MiB JUNK chunk inside each AVI `strl`. That pushes the second stream past the demuxer's header window: the output keeps only the video stream (audio silently disappears), and `ffmpeg -v error … -f null -` prints `Something went wrong during header parsing, tag JUNK has size 15999992`. The OpenDML superindex the reserve exists for costs roughly 16 bytes per GiB of file, so 64 KiB covers a ~4 TiB AVI and stays far inside the parser's limit. A 1.2 s clip at 64 KiB decodes cleanly with both streams.
- **Consequence:** the real-ffmpeg suite asserts every video container carries both streams and decodes with empty stderr, so a return to `16M` fails the AVI case. The deviation is called out in PRD Phase 2.2 and ARCHITECTURE.

## 2026-11-01 — Gating also checks the muxer, not just the encoders

- **Decision:** `VIDEO_OUTPUT_MUXERS` / `AUDIO_OUTPUT_MUXERS` map each target to its `ffmpeg -muxers` name (MKV's is `matroska`; the rest match their extension). `video_output_available()` now requires video encoder **and** paired audio encoder **and** muxer; `audio_output_available()` requires the encoder **and** muxer. The probe is a second subprocess, cached like `-encoders` and cleared by `reset_probe_cache()`.
- **Alternatives:** trust the encoder probe alone; parse the combined `-formats` listing instead of `-muxers`; fail closed when the muxer probe returns empty.
- **Why:** a custom `FLUX_FFMPEG` build (the documented escape hatch) can compile libx264/libopus and still lack a muxer. Encoder-only gating then advertises a target whose conversion must fail at the last step. A failed/empty probe, though, is not evidence that no muxer exists — failing closed there would blank the whole matrix on a transient probe problem, so `_has_muxer` treats empty as "unknown" and lets the encoder gate decide.
- **Consequence:** `test_video_converter.py` / `test_audio_converter.py` fakes answer `-muxers` too, and new tests remove the WebM/MP3 muxer while keeping their codecs to prove the target disappears. `test_vendor_ffmpeg.py` pins the real build's muxers alongside its encoders.

## 2026-11-01 — Video previews clamp `maxEdge` and cap both edges

- **Decision:** `_video_preview` resolves `maxEdge` before ffmpeg runs: non-numeric/`<= 0` becomes the 512px thumbnail default, and anything above 2048px is clamped to the modal ceiling. The filter is `scale=min(iw,edge):min(ih,edge):force_original_aspect_ratio=decrease`, so both dimensions are bounded and small clips are not upscaled.
- **Alternatives:** inherit the image path's "`maxEdge <= 0` means as stored" (a video has no stored still, and a 1px frame is useless); cap width only with height `-2` (a portrait clip derives a height past the requested edge); rely on the post-read `_MAX_PREVIEW_BYTES` backstop (ffmpeg has already allocated the frame by then).
- **Why:** `maxEdge` is bridge input, so it must be bounded before it becomes filter text and allocation size — clamping at the source fixes the root cause instead of trimming the result afterwards. Capping both edges is what makes "longest edge at most `maxEdge`" true for portrait sources.
- **Consequence:** `tests/test_preview.py` asserts the clamp for `0`, negative and `100_000`, and `test_vendor_ffmpeg.py` decodes a real 180x320 clip at `maxEdge=100` and checks `max(size) <= 100` with height still greater than width.

## 2026-11-23 — Ship ffmpeg as an installer sibling, not inside the PyInstaller payload

- **Decision:** `installer/flux.iss` places `dist\ffmpeg.exe` in `{app}` beside
  `flux.exe`, together with `LICENSE-ffmpeg.txt`. `release.yml` copies
  `vendor\ffmpeg.exe` into `dist\` before ISCC, publishes the same binary as an
  optional release asset for portable installs, and fails the release if the
  compiled setup reaches 100 MB. `test.yml` writes a small placeholder for the
  same path so the installer compile check exercises the real `[Files]` rows.
- **Alternatives:** (a) add the binary to `flux.spec`'s one-file bundle and
  teach `locate_ffmpeg()` to look in `_MEIPASS`; (b) publish a second "full"
  installer alongside the image-only one; (c) keep the status quo and ship
  image-only releases.
- **Why:** `locate_ffmpeg()` already resolves the frozen binary beside
  `sys.executable`, so option (a) would duplicate the 105 MB binary *and*
  require new resolution logic and new tests for a path no other resource
  uses. Option (b) doubles the installer surface and leaves users to pick the
  right download; the site and the updater both assume a single setup. Option
  (c) was the bug: the release advertised video while installed copies could
  not run it. The size objection is measured rather than assumed — LZMA2
  compresses the vendored binary to ~30 MiB, and the cap is now enforced
  against the actual artifact instead of an estimate. The optional asset keeps
  the portable download a single file while giving those users an honest
  upgrade path.
- **Consequence:** installed copies gain the full video/audio matrix with no
  user action; portable downloads stay image-only until the user copies the
  companion beside `flux.exe` (README). The updater ignores the companion
  because `pick_setup_asset` only matches names containing "setup"/"installer".
  Adding a future `Source` row to the `.iss` means adding a placeholder in
  `test.yml` too, or the PR installer check will fail at compile time.

## 2026-11-28 — Licence posture for the GPL sidecar

- **Decision:** Ship the GPLv3 gyan.dev build and answer the obligations the
  research report's Phase 2.0 asked for: the GPL choice and the no-linking
  argument are recorded in 2026-10-24 and 2026-11-23; a **written offer of
  corresponding source** now lives in the README's Licensing section (FFmpeg
  9.0.2 upstream tarball plus the gyan.dev build configuration, valid three
  years) and is mirrored in `vendor/README.md`; the installer shows the MIT
  project licence via `LicenseFile`, while `LICENSE-ffmpeg.txt` is installed
  beside the binary; and the project keeps no EULA, so nothing imposes a
  reverse-engineering prohibition that would conflict with the GPL's
  aggregate-distribution condition.
- **Alternatives:** (a) ship the LGPL build and lose libx264, which the
  Phase 2.1 product decision requires; (b) attach the ~12 MB source tarball to
  every release instead of offering it by reference; (c) keep the Cisco
  OpenH264 binary licence, which does not cover a redistributed bundle; (d)
  add a EULA with a reverse-engineering clause (forbidden by the same
  aggregate condition).
- **Why:** GPLv3 §6 requires the corresponding source to be offered when the
  binary is distributed. A written offer pointing at the exact upstream release
  and the builder's configuration satisfies that without bloating every release
  by 12 MB, and both URLs were checked reachable. The patent question stays a
  product risk rather than a licence one: choosing libx264 converts it from
  Cisco's binary licence (which excludes this distribution shape) into a
  copyleft question Flux can answer. That exposure is accepted, documented in
  the README, and is **not legal advice** - counsel should review it before any
  commercial distribution.
- **Consequence:** replacing the vendored binary means updating the version in
  the source-offer URL, the provenance table, and the release workflow digests
  in one change. `tests/test_packaging.py` pins the installer's licence row so
  the setup cannot ship unlicensed code again.

## 2026-11-28 — Output folder lives in a backend settings file, not localStorage

- **Decision:** the chosen output folder is stored in
  `%LOCALAPPDATA%\Flux\settings.json` (XDG config off Windows) through two
  bridge calls, `getSettings()` and `setOutputDir(path)`. The page keeps a
  localStorage copy only as a paint-before-the-bridge cache and as a migration
  source; WebView2 is additionally started non-private so that cache survives
  too.
- **Alternatives:** keep localStorage as the only store (issue #35's bug);
  store per-conversion in the job record; a full preferences framework with
  schema versioning for one string.
- **Why:** the value is app state, not page state. `file://` localStorage is a
  cache the embedded browser may clear, and it disappeared entirely under
  pywebview's default private profile - so "remembered" was untrue on every
  relaunch. A JSON file in the per-user data directory is inspectable, works
  with any webview backend, and is written atomically (temp file + replace) so
  a crash cannot leave it corrupt. A corrupt or missing file reads as empty
  rather than failing startup.
- **Consequence:** `getSettings()` reports `outputDirExists` so a folder that
  was deleted is *shown* in Settings with an explanation instead of silently
  vanishing; Convert re-prompts while that error stands. `setOutputDir`
  refuses a path that is not a directory, and clearing writes an empty file
  body. `tests/test_settings.py` pins the location, round-trip, corrupt-file
  tolerance, atomic write and the missing-folder report; the bridge was also
  exercised end to end against a real window (write in one process, read back
  in the next).


## 2026-12-08 — AV1 and HEVC are a codec option inside a container, not new targets

- **Decision:** Phase 2.3/2.4 add no formats. The container stays the target
  (`mp4`, `mkv`, `mov`, `webm`, `avi`) and the codec becomes a choice inside it,
  driven by `VIDEO_OUTPUT_CODECS` in `flux/services/ffmpeg.py` (container →
  codec → encoder preference) and surfaced as a segmented picker beside the
  quality slider. `video_codec_for()` resolves which codec will actually be
  written — the resolved name, not the request, is what decides the encoder and
  the `hvc1` sample-entry tag. Software encoders only: `libsvtav1`/`libaom-av1`
  for AV1, `libx265` for HEVC.
- **Alternatives:** codec-qualified targets (`mp4-av1`, `.av1`), which invent
  extensions nobody's shell or player recognises and double every matrix row
  and donut ring; a per-row codec column, which multiplies the file-list UI; a
  separate "advanced" panel, which hides the choice from the people who want
  it; hardware encoders (`hevc_nvenc`/`_qsv`/`_amf`), which are compiled into
  the shipped build but only work on some machines.
- **Why:** a codec is a property of the stream, not of the file. MP4, MKV, MOV
  and WebM all outlive the codec inside them, so the existing model — target
  format = extension, matrix derived from the registry — still answers the
  question correctly. Keeping that model means the matrix, the donut and the
  capability gate needed no new concept; the gates just gained one level
  (`supported_output_codecs` is a subset of `supported_output_formats`). The
  quality slider already worked this way — one 0–100 control mapped per codec —
  so the picker inherits a pattern the UI already had.
- **Consequence:** the picker only renders when the pending rows leave a real
  choice (a single-codec container, an image row, an audio row or a build with
  one encoder hides it), and a mixed batch offers only the intersection across
  its targets. Its first option is **Default**, which sends nothing: without it
  the intersection's first entry would be sent to every row, so an untouched
  MP4 + WebM batch would quietly write VP9 into the MP4s instead of H.264.
  Asking for a codec the container or build cannot carry is an
  **error, not a fallback** — a silent H.264 file would be undetectable
  afterwards. HEVC in MP4/MOV is tagged `hvc1`, because ffmpeg's default `hev1`
  sample entry is the one QuickTime refuses — decided from the *resolved*
  codec, so a build whose default is HEVC gets the tag without anyone asking
  for HEVC. Hardware encoders stay out until something can probe them honestly
  at startup, and the report's "hardware may be the better 2.4 story" is
  therefore still open. `tests/test_video_converter.py` pins the CRF windows,
  the per-encoder command lines, the tag, and the argv a real process receives;
  `scripts/ui/check-codec.js` pins the picker's appearance rules, the Default
  entry and the radio group's keyboard behaviour.


## 2026-12-08 — Theme is a three-state preference, and stays in localStorage

- **Decision:** the theme has three states — `system`, `light`, `dark` — modelled
  as two values: `themePreference` (the choice, defaulting to `system` when
  nothing is stored) and `theme` (what it resolves to). Both the header switcher
  and the Settings row read those refs from the single `useTheme()` call in
  `main.js`; neither keeps its own copy. Persistence remains
  `localStorage['flux-theme']`, not the backend settings file.
- **Alternatives:** keep two states and treat "no stored value" as the implicit
  third, which is what the app effectively had — it breaks the moment the user
  picks a side, and the UI cannot show that it is following the OS. A backend
  `settings.json` for theme, matching the output folder. Separately-owned state
  in each control, synchronised by events between them.
- **Why:** a single ref holding the *resolved* theme conflates the choice with
  its result, so "follow the OS" becomes unrepresentable as soon as anything is
  stored. Persistence is different from the output folder's on one point that
  settles it: `index.html` has to paint the `dark` class **synchronously before
  first paint** to avoid a flash of the wrong theme, and a backend JSON file
  cannot be read at that moment. `localStorage` can. Two controls sharing one
  ref beats two controls kept in sync by events: there is no window in which
  they disagree, and no ordering to get wrong.
- **Consequence:** `index.html` keeps a second copy of the resolution, so
  `scripts/check-frontend.js` asserts the two agree on the key and on the
  "only light/dark are explicit" rule — a drift there paints the wrong theme for
  a frame and is invisible in a headless run. `scripts/ui/check-theme.js` pins
  the behaviour with CDP `Emulation.setEmulatedMedia`, including that System
  follows a mid-session OS change and that an explicit pick ignores it. If theme
  ever grows a per-machine backend requirement, that has to wait for the first
  paint to become asynchronous first (e.g. a splash), not the other way round.


## 2026-12-11 — The version has one pin, in pyproject.toml

- **Decision:** `project.version` in `pyproject.toml` is the only place the
  version is written down. `flux.__version__` derives it (installed distribution
  metadata first, then `pyproject.toml`); `flux.spec` copies the metadata into
  the bundle with `copy_metadata("flux")` and bundles `pyproject.toml` beside
  it as a fallback; `installer/flux.iss` takes `/DMyAppVersion` from the release
  tag and has no literal fallback; the release workflow checks the tag against
  pyproject and smoke-tests the frozen exe's `--version`.
- **Alternatives:** keep four literals and a test that they agree (the state
  before this — it caught drift only after the fact, and the installer fallback
  had already drifted once to 0.1.0); generate a `_version.py` at build time
  from pyproject, which adds a codegen step for what metadata already provides;
  read pyproject.toml at runtime in the frozen build *only*, which would make
  the source checkout take a different path from the shipped one.
- **Why:** `uv version --bump` already rewrites pyproject.toml and `uv.lock`
  together, so the manual work was only ever the other three copies — and the
  one actually shipped was the render that could drift silently, because CI
  always passes `/DMyAppVersion` and never exercised the fallback. Removing pins
  rather than policing them eliminates the drift class instead of detecting it.
  The two resolution paths (metadata, pyproject) are both derived from the same
  pin, so which one answers is unobservable; what matters is that there is one
  writer.
- **Consequence:** a manual installer build now *requires* an explicit
  `/DMyAppVersion` and fails at ISCC time without one, rather than silently
  mislabelling itself — the documented local-build command passes it, and the
  fallback this replaces is gone. `tests/test_version.py` pins the absence of
  literals in `__init__.py`, `flux.iss` and the spec's fallback inputs, so
  reintroducing a pin fails a test instead of waiting for the next bump to
  notice. The frozen metadata path is verified in a source checkout and by
  simulating the `<_MEIPASS>/flux/` layout; it still depends on `copy_metadata`
  remaining in `flux.spec`, which that same test pins.


## 2026-12-12 — Documents ship pypdfium2 + mistune, and markdown → PDF is WebView2's print engine

- **Decision:** Phase 3's document support depends on exactly two new runtime
  packages — `pypdfium2` (PDF read + render) and `mistune` (markdown read) — a
  measured 8.39 MB unpacked. Markdown → PDF is produced by WebView2's
  `PrintToPdfAsync` on a hidden second window, adding no dependency at all.
  `reportlab`, `fpdf2`, `WeasyPrint`, `pdfminer.six`, `PyMuPDF`, `html2text`
  and `pypandoc-binary` are all rejected.
- **Alternatives:** `pypdf` (1.79 MB, pure Python) or `pdfminer.six` (8.16 MB)
  for text only — both cheaper or equal, and neither can draw a page, which is
  the feature that makes PDF support worth having; `PyMuPDF` (60 MB) for the
  best extraction available, rejected on size *and* licence; `WeasyPrint` for
  HTML → PDF, pure Python on PyPI but requiring native Pango/Cairo, the same
  reason `cairosvg` was excluded in Phase 1.3; a Python typesetter
  (`reportlab` +5.24 MB, or +19 MB once font embedding brings `fonttools`);
  and the `debug=True` CDP port that `scripts/ui/check-*.js` drives.
- **Why:** the size is not the deciding factor — 8.39 MB of payload is only
  **3.20 MB compressed** (measured through LZMA2, which is what the installer
  does), so it costs the download about +3 MB on a 46.2 MiB installer, and it is
  smaller than the 21.6 MB `libx265-217.dll` already shipped for HEIC encoding
  alone. What decides it is **licence reach and process
  boundary**. `ffmpeg` is GPLv3 and Flux keeps it at arm's length as a
  subprocess over argv and pipes; a Python PDF engine is *imported into the
  process*, so the same GPL or AGPL in a library would make Flux itself a
  derivative work. `html2text` is GPLv3 (confirmed by reading the `COPYING`
  file inside its wheel — its metadata declares no licence) and AGPL `PyMuPDF`
  is 60 MB, so both are out on the ground the sidecar never had to stand on.
  `pypdfium2` (BSD-3 wrapper over Apache-2.0 PDFium) and `mistune` (BSD-3) are
  permissive, so in-process use is a non-event. On rendering: the bundled
  WebView2 assembly already contains `PrintToPdfAsync`, so markdown → PDF costs
  zero bytes and renders with the engine the app already ships — the
  alternative is hand-building every layout rule, or bundling GTK.
- **Consequence:** this is the first phase shipping in-process third-party C
  code, so the dependency review above is now part of adding one. Capability
  gating stays the rule — without the libraries the app is the image/video
  converter it was, and the suite runs with neither installed. `flux.spec`
  needs no new collection code (`pyinstaller-hooks-contrib` 2026.7 carries
  `hook-pypdfium2_raw` and `hook-mistune`), so the bundle is pinned by a test
  asserting `pdfium.dll` lands in it; the real delta is measured on a build
  rather than extrapolated. The one risk this buys is 3.2's: `PrintToPdfAsync`
  returns a .NET `Task`, so async completion off the UI thread without
  deadlocking pythonnet is spiked before 3.1 commits to its formats. Markdown
  rendering must escape raw HTML — `mistune` passes `<script>` through by
  default, and Flux is itself a WebView with `FluxAPI` bound.

## 2026-12-12 — A document stays one row to one output; multi-page export is its own decision

- **Decision:** Phase 3.1 converts a PDF's **first page** into an image, not
  every page. Multi-page PDF → one image per page is 3.3 and needs a contract
  change, not a converter.
- **Alternatives:** emit N outputs per input row now, which means changing
  `ConversionResult.outputs` from one `(input, output)` pair per input to a
  group, plus the row UI that maps one row to one result — and doing it in the
  same change as the first document formats.
- **Why:** `convert_files()` appends exactly one `(input, output)` pair per
  input, and that pairing is what puts a finished file back on the right row;
  `output_paths` alone is shorter than the request whenever a file fails, which
  is why the pairs exist at all. "One PNG per page" breaks that invariant for
  every existing consumer of it, image and video alike. First-page-only is also
  the behaviour the app already has for the nearest analogue: video → stills
  extracts the first frame.
- **Consequence:** `pdf → png` looks like `video → png` in the matrix, in the
  converter and in the result plumbing, so 3.1 needs no new result shape. The
  honest limit ("first page only") belongs in the UI text and the PRD rather
  than being discovered by a user who expected eleven files. When 3.3 adds
  one-to-many, it changes the result contract once, for all families, with its
  own tests — rather than smuggling a list into `outputs` now.

## 2026-12-12 — Markdown ships first, and `pypdfium2` waits for PDF

- **Decision:** Phase 3.0 ships the document family with the Markdown half only
  (`md → HTML`, `md → TXT`) and adds one dependency, `mistune`. `pypdfium2`
  becomes a dependency in 3.1, alongside the first PDF conversion.
- **Alternatives:** add both libraries now so the family's dependencies land in
  one commit (the original plan, and what #48 asks for); or ship 3.0 as
  infrastructure with no formats at all, registering a `DocumentConverter` whose
  `supported_output_formats` is empty until 3.1.
- **Why:** both alternatives fail on the same point — a converter with no
  outputs cannot register against anything. `ConverterRegistry.register()` maps
  *output formats* to converters, so an empty converter is absent from the
  matrix, unreachable from the UI, and leaves the donut's document ring empty;
  the ring, picker and parity work the subphase exists to do would all be
  unsatisfiable, and the class would be speculative structure awaiting a caller.
  Adding `pypdfium2` early has the opposite problem: 8.14 MB (7.5 MB of it
  `pdfium.dll`) that nothing imports, shipped for a conversion that does not
  exist yet — and this is a project that dropped a CSS engine rather than bundle
  GTK. The Markdown slice costs **42 KB in the frozen bundle** (26 modules,
  144 KB of source, PYZ-compressed) and makes every part of 3.0 observable.
- **Consequence:** 3.0 is a shippable increment rather than a foundations
  commit, and #49 inherits the PDF dependency plus `hook-pypdfium2_raw`. The
  measured bundle cost comes from the build's own TOC, not from the dependency's
  wheel size: the earlier 8.39 MB / 3.20 MB estimates described the *full*
  family including PDF, and are still the numbers 3.1 should land near. The
  renderer's import must stay a literal statement inside a function (PyInstaller
  can see that) and must not be a module-scope import (the gate needs to answer
  without it) — both are pinned, because neither failure is visible in a test
  that only converts a file.

## 2026-12-12 — `txt` splits the document family by output, not by input

- **Decision:** the document family is `MarkdownConverter` (md → html) and
  `PlainTextConverter` (md, pdf → txt). PDF joins as an **input** on the image
  converter for page rasterisation. `pypdfium2` becomes a dependency, and
  PDF → TXT returns the PDF's own text layer without inventing structure.
- **Alternatives:** one converter per input family that writes everything
  (impossible — see below); giving `PdfConverter` the `txt` output and dropping
  Markdown → TXT from `MarkdownConverter` (a regression to make room); adding
  per-pair routing to the registry so `txt` could have two writers and the
  matrix could pick by input.
- **Why the split:** `ConverterRegistry.register()` allows exactly one converter
  per output format, and `txt` has two legitimate producers — the Markdown walk
  that already feeds HTML, and PDF text extraction. The pair-level fix would
  change `supported_targets_by_input` for every family (image, video, audio) to
  solve a problem only one format had, and it would put a second routing rule
  beside the one that already derives the matrix. Splitting by output keeps the
  rule as it is, and the user-facing matrix does not move: a `.md` row still
  offers HTML and TXT; a `.pdf` row offers TXT and every image target.
- **Why the image converter takes `pdf`:** same reason video does. A page is
  rasterised to a PNG and then travels the ordinary pipeline, so quality,
  transparency and ICO sizes apply to it unchanged — and `png` keeps its single
  writer. The alternative was a second image pipeline inside the document
  converter, which is how the two drift apart.
- **Consequence:** the matrix now says, correctly, that a PDF row cannot produce
  HTML — HTML is a rich rendering of *Markdown*, and a PDF's text is not
  Markdown. Asking anyway reports the input as unsupported rather than rendering
  bytes that are not markdown. `pdf → txt` deliberately invents no headings:
  that is the Markdown reconstruction's job (3.2), and mixing them would fill a
  "plain text" file with guessed structure. Both libraries stay off the startup
  path and out of a build that lacks them: with neither installed the family
  declares nothing at all, and with only one, only that half appears.

## 2026-12-15 — `md → PDF` is WebView2's printer; `pdf → md` is font-level inference

- **Decision:** Markdown → PDF prints the *same* standalone HTML the HTML target
  writes, through WebView2's `PrintToPdfAsync` on a hidden second window, with
  the fidelity requirements expressed in the stylesheet's `@media print` block.
  PDF → Markdown reads `pypdfium2` page objects and infers structure from font
  size (headings), font name and weight (bold/italic, monospace → code), line
  position (paragraphs) and leading markers (lists).
- **Alternatives:** a Python typesetter (`reportlab` +5.2 MB, or `fpdf2` +
  `fonttools` ~15 MB) where every layout rule is hand-built; `WeasyPrint`, which
  needs native Pango/Cairo and was excluded in Phase 1.3 for the same reason;
  `PyMuPDF`, for text extraction, rejected on size and AGPL; deriving structure
  from glyph *boxes* rather than the font object.
- **Why the printer seam:** the fidelity problem lives entirely in the HTML, and
  that is CI-testable - "if the HTML is right, the renderer is right", because
  the printer never sees Markdown. Only the print call needs a GUI, so it is one
  injected callable (`MarkdownConverter(printer=...)`), the real one is verified
  by hand, and the suite pins the HTML handed over, the print stylesheet's
  rules, failure cleanup and the capability gate. A typesetter would have been
  fully testable and still worse: it hand-builds every layout rule for a result
  no better than the engine the app already ships.
- **Why font names, not glyph boxes:** measured - a line of "acemn" has a
  shorter bounding box than one with descenders, so a 10 pt bullet measured
  smaller than 10 pt prose and the size ratio stopped meaning "heading". The
  PDF's own font object (`FPDFTextObj_GetFontSize`, and the font's base/family
  name and weight) is the fact the typesetter actually used, and it is what
  makes bold/italic recovery possible at all.
- **Consequence:** `MarkdownConverter` now writes `html` **and** `pdf` (the
  print of that same HTML), and `PdfConverter` writes `md` - a third writer in
  the family, still one per output format. A `.pdf` row therefore offers `md`,
  `txt` and every image target, and a `.md` row offers `html`, `pdf` and `txt`;
  neither offers HTML from a PDF nor Markdown back to itself. The limits are
  stated in the PRD rather than discovered: no `h4`–`h6`, no tables, links or
  images in the recovery, one page size, no syntax highlighting, and a code
  block's leading indentation may flatten because PDFium's extraction does not
  preserve leading spaces. **The real print needs one manual desktop run** -
  it is an unchecked acceptance criterion, not a claim.

## 2026-12-23 — One input writes many outputs; HTML reads back; DOCX stays a survey

_Superseded in part by the entry below: DOCX input shipped via mammoth the same
day, so "DOCX is surveyed, not implemented" and "why DOCX stays a survey" are
now the survey half only. Everything else in this entry stands._

- **Decision:** `ConversionResult.outputs` becomes `(input, outputs)` — one entry
  per input, holding every file it wrote — with `output_paths` derived from it,
  and the bridge/row UI carry the same grouping. A multi-page PDF becomes **one
  image per page**, named `report-page-1.png`, `report-page-2.png` …, with a
  one-page PDF keeping its plain `report.png`. HTML and HTM become document
  inputs read back to Markdown with `markdownify`, through the same
  md-writing converter, renamed `ToMarkdownConverter` because its inputs are no
  longer PDF-only. DOCX is **surveyed, not implemented**.
- **Alternatives:** keeping one `(input, output)` pair and adding a side-channel
  list (exactly the "smuggling a list into `outputs`" the 2026-12-12 decision
  refused); a page-number option that still writes one file per input; adding
  DOCX input in the same subphase; a hand-rolled OOXML reader/writer.
- **Why one-to-many is the contract change, once:** the `(input, output)` pair
  existed to put results back on the right row, and the row only needs the
  *input* key — so the value beside it becomes a list instead of a second
  channel. Video, audio and the single-output document converters report a
  one-element list; the image converter is the first writer that reports
  several. Pages are rendered and encoded one at a time, so a long PDF holds
  one page's pixels, and a failure on a later page unlinks the earlier pages —
  a failed row still leaves nothing behind (revises 2026-12-12's "first page
  only").
- **Why `markdownify`:** 0.09 MB MIT plus BeautifulSoup (0.39 MB) and soupsieve
  (0.22 MB) — the probe round-tripped the rendered `tables.md` corpus to a pipe
  table intact, and the conversion reads only `<body>` (the head is title and
  CSS, not content) with a five-line converter for task-list checkboxes. The
  derived matrix gives `.html`/`.htm` rows `md` and nothing else.
- **Why DOCX stays a survey:** measured on this machine — mammoth 0.15 MB +
  cobble 0.01 MB (BSD-2, pure Python, no hook needed) reads DOCX into HTML that
  markdownify turns into headings, emphasis and bullets; docx2txt (~0.02 MB)
  reads flat text; **python-docx costs 1.47 MB + lxml 8.67 MB = 10.14 MB**, the
  only candidate that reads structure or writes a `.docx` (hooks-contrib ships
  `hook-lxml.py` and `hook-docx.py`). `md → docx` is the next document
  decision, not a free addition.
- **Consequence:** `markdownify` joins the runtime dependencies (the document
  family's third library, gated like the others with an in-function literal
  import); `PdfConverter` is now `ToMarkdownConverter`; the bridge sends
  `outputs: [{input, outputs: [...]}]` and a finished row lists every file it
  wrote; `scripts/ui/check-outputs.js` is the eighth UI check; the PRD's
  "first page only" limit is gone in the same change that made it untrue. The
  surveyed DOCX numbers live in the PRD Phase 3.3 section and
  `research/phase3-documents/REPORT-docx.md`.

## 2026-12-23 — DOCX input ships via mammoth; DOCX output stays declined

- **Decision:** `docx` joins the inputs that convert back to Markdown — a
  `.docx` row offers `md` and nothing else — read by **mammoth 0.15 MB + cobble
  0.01 MB** (BSD-2, pure Python, no packaging hook) into semantic HTML, then
  through the same markdownify pipeline the HTML input already ships. DOCX
  output (`md → docx`) is declined: it is the only conversion that needs
  python-docx + lxml at 10.14 MB.
- **Alternatives:** python-docx + lxml (10.14 MB) for structure reading, which
  is the writer's price paid for a read-only job; docx2txt (~0.02 MB) for flat
  text only; `htmldocx` on top of python-docx for output; hand-rolling OOXML.
- **Why the cheap half of the survey:** the survey measured both halves and the
  gap is 60x - mammoth reads headings, emphasis, bullet/numbered lists and
  tables for 0.16 MB, while python-docx's size is almost entirely `lxml`
  (8.67 MB) and only matters for *writing*. "The format people actually
  receive" is a reader's problem first; taking the input half now and deferring
  the output half keeps the installer where it is.
- **Consequences:** the reader gate is `mammoth and markdownify`, because the
  second half of the pipeline is markdownify's - a build missing either offers
  no `.docx` row rather than a row that fails. A DOCX table arrives as `<td>`
  only, so the shared HTML reader infers the header row (`table_infer_header`);
  an HTML table with `<thead>` is unchanged. The test suite builds its DOCX
  fixtures as hand-written zips (`tests/docx_fixture.py`) so python-docx stays
  out of the dev dependencies too. `docx → txt` is not offered; docx2txt is the
  surveyed route if a plain-text target is ever wanted.

## 2026-12-24 — Security audit findings closed: local-only ffmpeg inputs, verified toolchain, pinned CI, bounded allocations, bound previews

- **Decision:** the six findings from the security audit land together (#55–#60):
  every ffmpeg argv opens its input with `-protocol_whitelist file` immediately
  before `-i` (`INPUT_PROTOCOL_ARGS`, shared by the audio, video and image
  converters and the video preview); `run_ffmpeg` keeps only a bounded stderr
  tail (`_STDERR_TAIL_LINES = 200`) while still draining the pipe; the
  animated-GIF chain caps frames (200) and total pixels (200 M) and fails the
  file explicitly over either ceiling; the remote-image guard is scheme-aware
  instead of a prefix list; CI downloads, SHA-256-verifies and privately
  installs one pinned Inno Setup 6 compiler, pins every action to a 40-character
  commit SHA, scopes `pages: write`/`id-token: write` to the deploy job only,
  and builds the Tailwind CLI from a committed `package-lock.json`; and
  `getFilePreview` previews only files the user picked or dropped this session,
  with image `maxEdge` clamped to the 2048px modal ceiling.
- **Alternatives:** pinning the demuxer to the extension (`-f`) as well as the
  protocol whitelist — rejected: the suffix→demuxer map is lossy for this input
  list (`m4v`, `3gp`, `mts`, `ogv` are multi-demuxer), so a wrong pin breaks
  legitimate conversions while the whitelist alone is the complete SSRF control;
  truncating an over-ceiling animation instead of failing it; keeping
  `choco install innosetup` with a `--version`/`--checksum` flag; a
  config-only allowlist for previews with no session binding.
- **Why argv-level and structural pins:** the shipped ffmpeg 9.0.2 build
  already defaults HLS to a `file,crypto,data` whitelist, so whether a crafted
  file reaches the network is version-dependent — the explicit pin makes the
  confinement ours, not ffmpeg's, and `tests/test_ffmpeg_inputs.py` walks the
  AST so a future fifth `-i` cannot quietly omit it. The old Inno install was
  dead code besides being unpinned: `windows-latest` already carries Inno Setup,
  so `choco install` never ran and the image's own copy compiled the installer.
  A preview allowlist that names suffixes still lets script in the page read
  every image the account owns; binding to the picker/drop selection is what
  makes the bridge's only caller the user. The recorder is a module function
  rather than a method because pywebview's `js_bridge_call` falls back to a
  plain `getattr` on the api object for any function name the page sends
  (`webview/util.py`) - underscore or not - so a method on `FluxAPI` would be
  callable from script and could widen the set itself.
- **Consequence:** previews for a path that was never picked or dropped are
  refused with `VALIDATION_ERROR` before the existence probe, and the suffix
  allowlist is documented as the type half of the boundary. `.gitignore` gains
  `node_modules/`; `src/flux/frontend/package.json` + `package-lock.json` are
  committed and the CSS job runs `npm ci` then `npx --no-install tailwindcss`.
  Tests 340 → 371, all three workflows parse and the pinned Tailwind rebuild
  reproduces the committed `app.css` byte-for-byte.

## 2026-12-25 — The site is generated at build time, not edited

- **Decision:** `docs/index.html` is a template with
  `{{PLACEHOLDER}}` markers that `scripts/build-site.py` fills into `_site/`.
  The version, download URLs, file sizes and installer SHA-256 come from the
  latest published GitHub release and its assets; the format matrices and their
  counts come from `ConverterRegistry` through `getSupportedFormats()`; the
  changelog and the recent commits are fetched once at build time and baked in
  as HTML; the dependency list comes from `pyproject.toml`. Nothing on the page
  is typed by hand, and the page reads complete with JavaScript disabled.
- **Alternatives:** keep the hand-edited page with browser-side `fetch()` of the
  GitHub API (the 2026-10-10 state); a static-site generator or framework; a
  committed generated `index.html` refreshed by a workflow.
- **Why:** the hand-edited page drifted exactly as a hand-edited page does —
  badge at 0.7.1 while the latest Release was 0.7.0, title still selling an
  "image converter", format counts that only the registry can know. Letting the
  browser fetch the data fixed staleness for visitors with JavaScript but left
  the page blank for crawlers, for a JS-off reader and whenever the 60/hour
  unauthenticated limit was spent, and it still could not know the format
  matrix. A build-time generator gives every fact one owner, and a published
  release now updates the site with no commit at all. A framework was rejected:
  the output is one HTML file plus the few assets it references, which `shutil`
  and `str.replace` produce from the standard library.
- **Consequence:** the format matrix is computed with the *shipped* capabilities
  — the ffmpeg encoder tables and the WebView2 print engine — rather than by
  probing the runner, so a CI machine with no ffmpeg or another ffmpeg computes
  the same 30 inputs / 20 targets / 312 pairs the Windows build reports. The
  builder validates what it wrote (leftover placeholders, missing local assets,
  dead in-page anchors, plaintext links, version mismatch, a page that still
  calls the API) and fails on any of them; `pages.yml` runs it on `push` to
  main, on `release: published`, weekly and on dispatch, and smoke-checks the
  live page, its assets and the installer URL after deploying; `test.yml` runs
  the same build on every pull request. Every placeholder is escaped as it is
  substituted — a release tag or asset URL is repository-controlled text, not
  markup — and only the assets the page references are copied into `_site/`,
  which is what keeps the output at the page plus the files it uses. *(Supersedes the
  "site fetches the GitHub API directly" entry of 2026-10-10 and the `sed`-based
  `_site/`
  assembly in the 2026-10-02 Pages entry; the design-system and `_site/`
  rationales stand.)*

## 2026-12-25 — The site shows the app: an interactive donut, screenshots and the missing facts

- **Decision:** the hero carries a replica of the app's `FormatDonut` in plain
  CSS and vanilla JS — same geometry, crimson ramp and interactions (hover or
  focus floats a slice and sweeps the needle, click selects, the centre puck
  cycles image → video → audio → document) — with the slice paths, labels,
  colours and ticks computed in `scripts/build-site.py` from the registry's
  `rings` and shipped as data next to a server-rendered image ring. The page
  gains a two-column hero with a generated stat strip, a three-step "how it
  works" row, surface cards for download and features, light/dark app
  screenshots, and the facts that used to live only in the README: privacy and
  network behaviour, requirements and source install, FAQ, licence and repo
  links. The template keeps its name, `docs/index.html`.
- **Alternatives:** a static picture of the donut; a canvas or `<svg>` drawn at
  runtime by JS from the same arrays; porting the Vue component.
- **Why:** the site was accurate after #67 but read like one text column — the
  app's most recognisable object was absent and useful visitor information never
  made it over. Replicating the widget rather than describing it makes the page
  demonstrate the product's thesis (a ring that switches families) in the same
  colours, and generating its geometry from the registry keeps the rule that
  nothing on the page is typed by hand. Canvas was rejected because the app's
  ring is DOM with focusable options and CSS transitions; Vue was rejected
  because the site ships no framework.
- **Consequence:** `build-site.py` validates the donut's rings against the
  registry slice for slice, and `tests/test_site.py` pins the served image ring,
  the preselected slice, and that a format keeps its colour across rings. The
  screenshots are captured from the real frontend by
  `scripts/ui/capture-screenshots.js` and copied by the builder like the logos;
  while porting, the label's `pointer-events: none` (the app's
  `pointer-events-none` class) proved load-bearing — without it a real mouse
  lands on the label and the slice never hovers. With JavaScript disabled the
  page still renders the complete image ring, the changelog, the commits and
  every download link; `prefers-reduced-motion` disables the transitions, the
  settle animation and the hover lifts.

## 2026-12-25 — A release tag must point at a commit on main

- **Decision:** the `test` job of `release.yml` (which `build-exe` needs) checks
  out full history and fails unless `git merge-base --is-ancestor "$GITHUB_SHA"
  origin/main`; `build-exe` — the only job holding `contents: write` — names a
  `release` environment so a required-reviewer protection rule can be put in
  front of it in repository settings.
- **Alternatives:** restricting who may create tags in a ruleset; triggering the
  release from `main` instead of a tag; relying on branch protection alone.
- **Why:** the workflow triggers on any `v*` tag and its only gate was the
  tag-against-`pyproject.toml` equality — a naming check, not an authorisation.
  A collaborator who could create a tag could publish unreviewed code, and the
  in-app updater of every installed copy then offers and installs it (audit
  finding F-0301db3c07, issue #71). The guard and the named environment stop
  the ordinary case — a tag pushed at an unreviewed commit through the release
  workflow as it stands. Neither holds against a tag author who also rewrites
  `release.yml`: GitHub runs the workflow from the tagged commit, so that
  commit can delete the step and the `environment:` line alike. The control
  outside the workflow is a repository ruleset restricting who may create
  `v*` tags; the environment rule only becomes unremovable when the publish
  credential is an environment secret instead of the default token.
- **Consequence:** a side-branch tag fails the release in its first job, before
  anything is built, unless the tagged commit rewrote the workflow. The reviewer
  gate only bites once a protection rule requiring reviewers is set on the
  `release` environment in repository settings — a documented step, not
  something the repository can enforce, and one a tag author can sidestep by
  dropping the environment name until the credential lives in that environment.
  `tests/test_packaging.py` pins the guard's exact polarity, the absence of
  `continue-on-error`, the publishing job's `needs: test`, the full-history
  checkout and the exact `release` environment name, and executes the
  workflow's own `run:` script against a real temporary repository that accepts
  a tag on `main` and rejects a side-branch tag.

## 2026-12-28 — The update installer is staged privately and re-verified at launch

- **Decision:** each update download gets its own `tempfile.mkdtemp()`
  directory (prefix `flux-update-`) instead of a fixed `flux-update/` path under
  the shared temp dir; the `.part` file and the final installer name are both
  created with `O_CREAT|O_EXCL`; the directory is discarded with the file on any
  refusal; and `installUpdate` re-computes `sha256_file` on the staged setup
  immediately before launching it, against the published digest the download
  was verified against (kept on `Updater.last_verified_sha256` and stored beside
  the path).
- **Alternatives:** a fixed directory under `%LOCALAPPDATA%` with an owner-only
  ACL; keeping the single digest check and accepting the window; verifying the
  installer's Authenticode signature (not available while the setup is
  unsigned).
- **Why:** the staging directory was a predictable name in a directory the app
  does not own exclusively, created with `exist_ok=True` and no ACL, and the
  `.part` was opened with a plain `"wb"` that follows a pre-placed symlink or
  NTFS junction — a lower-integrity process of the same user (or a shared TEMP)
  could pre-create the directory as a junction and turn the download into an
  arbitrary-directory write. And the digest was checked once, then the file sat
  in temp until the user pressed install; swapping it in between installed
  attacker-chosen code (audit finding F-9be84c798d, issue #73).
- **Consequence:** `mkdtemp` creates an unpredictable name atomically and never
  reuses an existing path, and `O_EXCL` refuses a planted link or file at either
  name; a refusal removes both the file and the staging directory. A file
  changed after the download is refused at launch with `CHECKSUM_MISMATCH`, and
  a setup with no verified digest on record with `NOT_VERIFIED`.
  `tests/test_updater.py` pins the private directory, the planted-path refusals
  and the remembered digest; `tests/test_install.py` pins the launch-time
  re-check.

## 2026-12-28 — Audit tail: bounded parses, a public bridge allowlist, local paths only

- **Decision:** close the remaining audit findings (#69, #70, #72, #74, #75,
  #76). Image work is bounded like the rest of the converter: `_PDF_MAX_PAGES`
  (200) / `_PDF_MAX_TOTAL_PIXELS` for page rasterisation, and `_IMAGE_MAX_PIXELS`
  (40 Mpx) checked from the header before `image.load()`; documents are bounded
  before parsing (`DOCUMENT_MAX_BYTES` = 256 MB on whole-file reads and on the
  sum of a DOCX archive's declared `file_size`s; `_MAX_LIST_DEPTH` = 8 and a
  half-body-size floor for the PDF indent unit). The release build runs
  `uv sync --locked`, pins `uv_build==0.14.0`, and checks out with
  `persist-credentials: false`. The bridge no longer hands `FluxAPI` to
  pywebview as `js_api`: `create_window()` passes none and registers an explicit
  `FluxAPI.BRIDGE_METHODS` allowlist through `window.expose()`, and
  `_video_preview` re-checks the selection set and suffix itself. Drops are
  admitted only for paths the platform queued (a recording list on pywebview's
  drop queue), and page-supplied paths are rejected lexically when they name a
  UNC share or device before any `is_dir`/`is_file` probe.
- **Alternatives:** a `js_api` proxy object instead of `window.expose()`;
  reading pywebview's queue inside the drop handler (impossible: `util.py`
  consumes the matched entry before the handlers run); rejecting only
  backslash UNC prefixes; trusting the existing Pillow `MAX_IMAGE_PIXELS`.
- **Why:** each finding was a size, a credential or an access boundary the
  file or page chose. Pillow's own cap warns until ~179 Mpx and then still
  decodes, a few-KB DOCX can declare gigabytes, `uv sync` without `--locked`
  re-resolves in the runner, and pywebview's `getattr` fallback made every
  underscore-prefixed method — including `_video_preview` and
  `_write_settings` — callable from page script.
- **Consequence:** over any ceiling the file fails with a clear conversion
  error and its partial outputs are discarded; a forged drop event is neither
  admitted into the session selection nor announced; a UNC/device path is
  refused before touching the filesystem. `tests/test_image_converter.py`,
  `tests/test_documents_converter.py`, `tests/test_pdf_to_markdown.py`,
  `tests/test_packaging.py`, `tests/test_main.py` and `tests/test_preview.py`
  pin each guard (including a real `webview.util.js_bridge_call` resolution and
  probe-forbidding tests for the path guard).

## 2026-12-31 — The site follows the release workflow, not only the release event

- **Decision:** `pages.yml` also triggers on `workflow_run` for the `release`
  workflow (`types: [completed]`), and its `build` job runs only when that
  workflow concluded `success`; all other triggers behave as before.
  `release: published` stays for releases published by hand or with `gh`'s own
  credentials.
- **Context:** v0.7.2 was published by `release.yml` and the live site stayed
  on v0.7.1. `release.yml` creates the release with the repository
  `GITHUB_TOKEN` (softprops/action-gh-release), and GitHub suppresses events
  raised with that token except `workflow_dispatch` and
  `repository_dispatch`, so `release: published` never started `pages.yml`.
  The only run after the tag was the bump commit's `push` run, which finished
  before the release was published and therefore built v0.7.1 as latest.
- **Alternatives:** calling `gh workflow run pages.yml` from `release.yml`
  (needs `actions: write` on the job that holds the build steps and publishing
  credential, and the project deliberately drops unnecessary tokens); a PAT or
  GitHub App token that does raise events (new secret to rotate); relying on
  the weekly cron (the site would lag a release by days).
- **Why:** `workflow_run` adds no secret, no permission and no credential to
  the release job, and fires on the same workflow that publishes the release.
- **Consequence:** a successful `release` run rebuilds and deploys the site
  with the new release as latest, and a failed release run builds nothing.
  `tests/test_site.py` pins the trigger and the success-only guard; the site
  was rebuilt for v0.7.2 with `workflow_dispatch` while the fix landed.

## 2026-12-31 — Code blocks that look the part: Pygments and Mermaid through the hidden WebView2

- **Decision:** highlight fenced code with Pygments in `block_code`, gated on
  `find_spec("pygments")` and falling back to plain code for a missing library,
  an unknown language (Mermaid included) or any highlighting failure; generate
  Pygments' `default` (light) and `monokai` (dark) token CSS per export, scoped to
  `.code-block`, with the dark rules under `prefers-color-scheme: dark` and the
  light rules repeated last under `@media print` alongside resets for the dark
  backgrounds; label a block with a `data-lang` chip from the fenced language
  token, sanitised to identifier characters. Render `mermaid` fences to inline
  SVG in a hidden WebView2 window that loads a temporary `file://` page with the
  vendored Mermaid 13.0.0 bundle (`src/flux/assets/mermaid.min.js`, 2,661,855
  bytes, MIT), renders every fence in both themes with `securityLevel: 'strict'`,
  and returns the SVGs to `render_html`, which sanitises them (no script,
  foreignObject, `on*` handlers or external URLs; ids namespaced
  `flux-mermaid-<n>-{light,dark}…`) and inlines a light/dark pair swapped by
  `prefers-color-scheme` and forced light in print. `render_html` takes an
  injected `mermaid_renderer`; `MarkdownConverter` supplies `render_diagrams`
  when `mermaid_available()`, and any failure - parse error, missing WebView2,
  window timeout, rejected markup - falls back to the source code block for that
  diagram. `render_text` is untouched, so TXT keeps the Mermaid source.
- **Alternatives:** embedding mermaid.js in exported HTML (+2.66 MB per file,
  breaks the no-scripts-in-output guarantee, makes labels an XSS surface and
  races PDF printing) - rejected; a CDN - rejected by offline-first; inline
  styles (`noclasses=True`) or a hand-written highlighter instead of Pygments
  token CSS - rejected (no per-theme switch without duplicating the HTML);
  `NavigateToString` for the Mermaid page - impossible (WebView2 refuses
  documents over 2 MB and the bundle is 2.66 MB); failing the whole document
  when one diagram fails.
- **Why:** a fenced block was the one part of a converted document that looked
  unfinished, and Mermaid is the diagram language readers actually use in
  Markdown. The spike proved the mechanism: a temporary `file://` page loads the
  full bundle where `html=` fails with "Value does not fall within the expected
  range"; `mermaid.render` with strict security returned clean SVG for flowchart,
  sequence, pie, gantt, class, state, ER, mindmap and timeline in both themes
  (re-initialising `theme: 'dark'` works in one page), with no script tags,
  inline `<style>`, external URLs or inner ids in v13 - the sanitizer and id
  namespacing stay as the guard for anything a future bundle or input changes.
  A hidden window is the same second-window pattern `pdf_print` already uses, so
  neither export loads a script and the PDF print still sees one HTML document.
- **Consequence:** exported HTML/PDF are script-free, code is coloured in both
  themes with light print, and diagrams are inline SVG with no network access;
  Mermaid rendering needs the live GUI like printing, so it is injected for
  tests and falls back to source everywhere headless. Pygments adds 4.97 MB raw /
  1.36 MB zlib and collects its submodules in `flux.spec`; the bundle adds 2.66
  MB raw / 937 KB zlib; a local `pyinstaller flux.spec` build puts the Pygments
  lexers/formatters/styles and `mermaid.min.js` in the frozen bundle, and the
  52.15 MB v0.7.2 installer plus roughly 2.3 MB compressed stays well under the
  100 MB cap. `tests/test_documents_fidelity.py`, `tests/test_documents_converter.py`,
  `tests/test_mermaid.py` and `tests/test_packaging_documents.py` pin the
  highlighting, theme cascade, chip, sanitizer, ids, fallback, injection and
  pinned bundle.




