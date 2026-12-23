/**
 * Flux Main Entry Point
 * Initializes Vue app with all components and composables
 */
const { createApp, ref, computed, watch, onMounted, onUnmounted } = Vue;

// Initialize global namespace
window.Flux = window.Flux || {};

// Register all components
const components = {
  AppHeader: window.Flux.AppHeader,
  Branding: window.Flux.Branding,
  DropZone: window.Flux.DropZone,
  FormatDonut: window.Flux.FormatDonut,
  FileList: window.Flux.FileList,
  FileRow: window.Flux.FileRow,
  FormatSelect: window.Flux.FormatSelect,
  ConversionOptions: window.Flux.ConversionOptions,
  ProgressBar: window.Flux.ProgressBar,
  ThemeToggle: window.Flux.ThemeToggle,
  UpdateBell: window.Flux.UpdateBell,
  SettingsButton: window.Flux.SettingsButton,
  SettingsPanel: window.Flux.SettingsPanel,
  AppFooter: window.Flux.AppFooter,
};

Object.entries(components).forEach(([name, component]) => {
  if (component) {
    window.Flux[name] = component;
  }
});

// Targets whose encoder takes a quality setting. Kept next to the option
// wiring below because it is the one place that decides whether the slider is
// worth showing; a target not listed here ignores a quality option.
// MP4 is quality-driven too - its encoder maps the slider onto CRF (see
// x264_crf/vp9_crf in flux/services/video_converter.py).
// WAV and AIFF are absent on purpose: uncompressed PCM has no bitrate to set,
// which is the same reason the backend ignores a quality option for them.
// Opus is present for the mirror-image reason - its slider maps onto a bitrate
// (opus_bitrate in flux/services/audio_converter.py), so without it an
// Opus-only batch would show no slider and always write the 128k default.
const LOSSY_TARGETS = new Set([
  'jpg', 'webp', 'avif', 'heic',
  'mp4', 'webm', 'mkv', 'mov', 'avi',
  'mp3', 'opus',
]);

// Where the thumb rests while nothing is overridden, per target: the slider
// value that *is* that encoder's untouched default. The backend maps the
// slider onto each encoder's own scale (CRF windows for the video codecs,
// -q:a for MP3, a bitrate for Opus) and each of those defaults sits at a
// different slider position, so a single rest value - 80, as this used to be -
// meant the first touch of the slider jumped every encoder except the ones
// whose default happened to be there. Pinned against the backend mappings by
// tests/test_formats.py.
const DEFAULT_QUALITY = {
  jpg: 90,
  webp: 90,
  heic: 90,
  avif: 80,
  mp3: 80,
  mp4: 50,
  mkv: 50,
  mov: 50,
  avi: 50,
  opus: 50,
  webm: 28,
};
// Codec labels. The keys are the backend's codec names (the registry reports
// which codecs each container can carry); the values are what people call
// them. An unknown key falls back to upper case, so a codec added to the
// backend renders something sensible instead of an empty option.
const CODEC_LABELS = {
  h264: 'H.264',
  vp9: 'VP9',
  av1: 'AV1',
  hevc: 'H.265 / HEVC',
};

// The order a dropped file's target is preselected from, most compatible first.
//
// The matrix is derived and getSupportedFormats() returns it sorted, so "the
// first available target" is alphabetically first - which is 'avif' for every
// input that is not AVIF itself. That made AVIF the silent default for every
// file a user dropped: the slowest encoder here and the least compatible output
// for a general consumer, offered before they chose anything. This list makes
// the choice explicit, and 'avif' sits last so it stays something the user
// picks rather than something they are given.
//
// 'mp4' leads because the matrix is input-aware (see rowTargets inside setup):
// a video row's targets are the video outputs, the audio extractions and the
// still formats a frame can be pulled to, and MP4 is the whole point of
// dropping a video - while image rows never list it, so putting it first
// costs those rows nothing and they still land on 'jpg'. The rest of the
// video outputs follow in the researched matrix's order, so an .mp4 input
// (`webm` is then its first preference) still lands on a video conversion
// rather than on a frame extraction or an MP3. Ties are resolved by this
// order alone, never by the backend's alphabetical one.
// Document targets sit between the audio and image groups, and the position
// only decides the default for a markdown row - which is HTML. No input offers
// both kinds today: a `.md` row lists nothing but HTML and TXT, and no still or
// clip row lists them at all, because the document converter reads neither.
const TARGET_PREFERENCE = [
  'mp4', 'webm', 'mkv', 'mov', 'avi',
  'mp3', 'wav', 'aiff', 'opus',
  // PDF first for a .md row, Markdown first for a .pdf row - what people
  // actually want from each direction, and a file is never its own target.
  'pdf', 'md', 'html', 'txt',
  'jpg', 'png', 'webp', 'ico', 'gif', 'heic', 'avif',
];

// Which target to preselect for an input extension: the first preference the
// matrix actually offers, never the input format itself. Falls back to the
// first offered target so a backend format missing from this list still gets a
// usable selection rather than 'png' by accident.
// Pinned by tests/test_formats.py, which asserts 'avif' stays last.
const defaultTargetFor = (inputExt, targets) => {
  const offered = Array.isArray(targets) ? targets : [];
  if (!offered.length) return 'png';
  for (const fmt of TARGET_PREFERENCE) {
    if (offered.includes(fmt)) return fmt;
  }
  return offered[0];
};

// Extension normalization mirroring the backend's normalize_format
// (src/flux/converter.py). The picker hands back "jpeg" for .jpeg files while
// the backend's format list is normalized to "jpg", so a dropped photo.jpeg has
// to be looked up under "jpg" or it matches no entry and the row renders with
// no selectable targets. The same applies to .heif files, which the backend
// normalizes to "heic".
const normalizeExt = (ext) => {
  const key = String(ext || '').trim().toLowerCase().replace(/^\./, '');
  if (key === 'jpeg') return 'jpg';
  if (key === 'heif') return 'heic';
  return key;
};

// Raw-keyed matrix (backend payload or the mock fallback) -> normalized-keyed,
// the shape rows look themselves up with. The pre-load seed and the load site
// below both run their matrix through this, so the two cannot normalize
// differently.
const normalizeMatrix = (source) => {
  const mapping = {};
  Object.entries(source || {}).forEach(([input, targets]) => {
    mapping[normalizeExt(input)] = (targets || []).map(normalizeExt);
  });
  return mapping;
};

// FileRow resolves a row's targets by the raw extension on its filename, and
// the backend reports "jpg" for a file named photo.jpeg. Exposed so both sides
// normalize identically - without it a .jpeg row matches no matrix entry and
// its dropdown renders "No targets".
window.Flux.normalizeExt = normalizeExt;

// Which target formats each input format may be converted to.
//
// This used to be a hardcoded TARGETS_BY_INPUT table duplicated between main.js
// and FormatSelect.js, which meant every new format had to be added to a
// frontend allowlist that could silently disagree with the backend encoders -
// a format could be offered in the dropdown and then rejected by the converter,
// or vice versa. It now comes from the backend: getSupportedFormats().targets
// pairs each input with the outputs whose converter also reads it (the
// registry derives this - see FluxAPI.getSupportedFormats), and setup() loads
// it into supportedFormats. The fallback derivation (targetsForInput below)
// still exists for a payload that arrives without a matrix - a stub, or an
// older mock - and computes the pre-backend rule: every output except the
// input itself, since re-encoding a file to the format it is already in is a
// no-op nobody wants. Either way the backend stays the single source of truth
// - this file never lists which formats exist.

// Main App Component
const App = {
  name: 'FluxApp',
  components,
  setup() {
    // One useTheme() call for the whole app: the header switcher and the
    // Settings row both read this pair and both call this setter, so they
    // cannot drift apart - nothing is forwarded between the two controls.
    const { theme, themePreference, cycleTheme, setThemePreference, cleanup: cleanupTheme } = window.Flux.useTheme();
    const { convert, getProgress, getSupportedFormats, fallbackFormats, pickFiles, pickOutputDir, openOutputDir, onDroppedPaths, getFilePreview, isNative, normalizeDirPath, checkForUpdate, downloadUpdate, installUpdate, onUpdateProgress, getSettings, setOutputDir } = window.Flux.useFlux();

    const files = ref([]);
    // All four refs are seeded from the composable's mock instead of empty.
    // Rows and the donut can render before getSupportedFormats() resolves,
    // and an empty matrix gives a new row an empty target list -
    // defaultTargetFor then hands it 'png' (a video row pairing png with
    // png too) until the load lands. The mock is pinned to the payload's
    // shape by tests/test_formats.py, so the pre-load frame and the loaded
    // one agree; the load site below replaces all four.
    //
    // Which converter writes each output format ('image', 'video'): the
    // format picker groups the formats it offers by this, so it comes from
    // the backend rather than from a list of extensions kept here.
    const formatKinds = ref(fallbackFormats.kinds || {});
    // Ring membership of the format donut ({ image: [...], video: [...] }).
    // GIF belongs to both rings - image conversion from stills, video
    // conversion from clips - and that mapping arrives here rather than
    // being decided in FormatDonut.
    const formatRings = ref(fallbackFormats.rings || null);
    // Every format the backend can write, and the seed for the input->target
    // matrix below. Kept separate from supportedFormats (which is that matrix,
    // keyed by input) because the two answer different questions.
    const supportedOutputs = ref((fallbackFormats.output || []).map(normalizeExt));
    const supportedFormats = ref(normalizeMatrix(fallbackFormats.targets));
    // Which codecs each output can carry ({ mp4: ['h264', ...], ... }), from
    // getSupportedFormats().codecs. Only containers with a real choice appear,
    // and the order is the backend's preference order, so the first entry is
    // the container's default. Images and audio never appear at all.
    //
    // Deliberately seeded empty rather than from the mock: the other format
    // refs are seeded so rows can render before the bridge answers, but a
    // seeded codec list would *advertise* AV1 and HEVC for the moment before
    // the real capability probe lands, and a build without those encoders
    // would show a choice it cannot honour. Hiding the picker for that frame
    // is the honest failure; the mock still supplies codecs in browser dev,
    // where it is the answer rather than a placeholder.
    const supportedCodecs = ref({});

    // The conversion matrix, derived from what the backend declares rather than
    // hardcoded here - see the comment above the removed TARGETS_BY_INPUT.
    // FormatSelect receives its options from this through FileRow.
    const targetsForInput = (inputExt) => {
      const key = normalizeExt(inputExt);
      return supportedOutputs.value.filter(out => out !== key);
    };
    // A specific row's targets: the backend's input-aware matrix once
    // getSupportedFormats() has landed, the seeded (mock) copy of that matrix
    // before it. Every decision made *for one row* - its default target,
    // whether a bulk pick applies - asks this rather than the global list,
    // because MP4 is a target for videos only while the format tiles are a
    // global choice.
    const rowTargets = (inputExt) => {
      const key = normalizeExt(inputExt);
      const mapped = supportedFormats.value[key];
      return Array.isArray(mapped) ? mapped : targetsForInput(key);
    };
    const outputDir = ref('');
    // The folder picker lives in Settings now. Its last failure is shown
    // there instead of only in the console, so an empty selection has a
    // visible next step.
    const outputDirError = ref('');
    const settingsOpen = ref(false);
    const isDragOver = ref(false);
    const isConverting = ref(false);
    const activeJobs = ref(new Map());
    const progressTimers = ref(new Map());

    // The target the user picked from the format tiles. Null means they have
    // not picked one, and every row keeps its own per-row choice.
    const bulkTarget = ref(null);

    // --- Conversion options -----------------------------------------------
    // qualityOverride is null until the user actually moves the slider. Sending
    // a quality on every conversion would silently overwrite the encoders' own
    // defaults, and those differ per format (90 for JPG/WebP, 80 for AVIF) -
    // a single forced number would make one of them wrong. Null means "let the
    // format decide", and the slider renders as Default.
    const qualityOverride = ref(null);
    const dither = ref(true);

    // The targets the pending rows will actually be converted to, which is what
    // decides whether the quality slider and the GIF dither toggle are relevant.
    const pendingTargets = computed(() => {
      const targets = new Set();
      files.value.forEach((file) => {
        if (file.status !== 'done' && file.targetFormat) targets.add(file.targetFormat);
      });
      return targets;
    });

    const showQualityOption = computed(() => {
      return [...pendingTargets.value].some((target) => LOSSY_TARGETS.has(target));
    });

    // Where the thumb rests. A single pending target answers it directly; with
    // several, the rest positions agree only when every target carries one, and
    // where they disagree (MP4 at 50 next to JPG at 90) the thumb parks at the
    // middle of the range - it is a rest position, not an override, since
    // nothing is sent until the user actually moves it.
    const defaultQuality = computed(() => {
      const rests = [...pendingTargets.value]
        .filter((target) => LOSSY_TARGETS.has(target))
        .map((target) => DEFAULT_QUALITY[target])
        .filter((value) => typeof value === 'number');
      if (!rests.length) return 50;
      const low = Math.min(...rests);
      const high = Math.max(...rests);
      return low === high ? low : Math.round((low + high) / 2);
    });

    // --- Codec option ------------------------------------------------------
    // codecOverride is null until the user actually picks one, for the same
    // reason as qualityOverride: sending a codec on every conversion would
    // overwrite each container's own default, and those differ (MP4 is H.264,
    // WebM is VP9). Null means "let each container decide".
    const codecOverride = ref(null);

    // The codecs offered for the pending rows: the *intersection* over every
    // target in play, in the first target's preference order. One batch can
    // hold an MP4 row and a WebM row, and an option only some of them can
    // honour would be a lie for the rest - so a mixed batch offers the pair
    // they share and nothing else.
    const codecChoices = computed(() => {
      const targets = [...pendingTargets.value].filter(
        (target) => (supportedCodecs.value[target] || []).length,
      );
      if (!targets.length) return [];
      const common = targets.slice(1).reduce(
        (acc, target) => acc.filter(
          (codec) => supportedCodecs.value[target].includes(codec),
        ),
        [...supportedCodecs.value[targets[0]]],
      );
      // One codec is not a choice, so there is nothing to render either way;
      // an empty list hides the picker.
      if (common.length < 2) return [];
      return [
        // "Default" is the untouched state and it sends *nothing*, so every
        // container keeps its own default. Without it a mixed batch would send
        // the intersection's first entry to all of them - which for MP4 + WebM
        // is VP9, quietly replacing the MP4 rows' H.264.
        { value: '', label: 'Default' },
        ...common.map((value) => ({
          value,
          label: CODEC_LABELS[value] || value.toUpperCase(),
        })),
      ];
    });

    const showCodecOption = computed(() => codecChoices.value.length > 0);

    // What the picker shows and what a conversion sends: the user's pick while
    // it is still offered for these targets, otherwise Default ('' - send
    // nothing, let the container choose). A stale pick can survive a row being
    // retargeted, and sending it would then ask for a codec that container
    // cannot carry.
    const codecValue = computed(() => {
      const picked = codecOverride.value;
      if (!picked) return '';
      return codecChoices.value.some((choice) => choice.value === picked) ? picked : '';
    });

    function handleCodecChange(value) {
      codecOverride.value = value || null;
    }

    const showDitherOption = computed(() => pendingTargets.value.has('gif'));

    // The format slice that is highlighted. The bulk pick wins when there is
    // one, so a tile the user just pressed stays lit even if the first row
    // was left alone (a row already in that format is never retargeted to
    // itself - see handleSelectTarget).
    const activeTarget = computed(() => {
      if (bulkTarget.value) return bulkTarget.value;
      const pending = files.value.find((file) => file.status !== 'done');
      return pending ? pending.targetFormat : '';
    });

    function handleQualityChange(value) {
      qualityOverride.value = value;
    }

    function handleQualityReset() {
      qualityOverride.value = null;
    }

    function handleDitherChange(value) {
      dither.value = value;
    }

    // --- In-app update state -----------------------------------------------
    // updateState: checking | idle | downloading | downloaded | installing | error
    const updateInfo = ref(null);
    const updateState = ref('checking');
    const updateProgress = ref(0);
    const updateReceived = ref(0);
    const updateTotal = ref(0);
    const updateError = ref('');
    const updateCheckError = ref('');
    const updateDismissed = ref(false); // session-only "Dismiss"
    const seenRelease = ref(localStorage.getItem('flux-seen-release') || '');

    // Badge rule: only a newer, not-yet-acknowledged, not-yet-acted-on
    // release gets the yellow exclamation. Downloading/dismissing/marking it
    // read all clear it - the bell itself stays clickable either way.
    const showUpdateBadge = computed(() => {
      const info = updateInfo.value;
      if (!info || !info.available) return false;
      if (updateDismissed.value) return false;
      if (seenRelease.value && seenRelease.value === info.latestVersion) return false;
      return updateState.value === 'idle' || updateState.value === 'checking';
    });

    function handleUpdateProgress(detail) {
      if (detail.phase === 'downloading') {
        updateState.value = 'downloading';
        updateProgress.value = detail.progress || 0;
        updateReceived.value = detail.received || 0;
        updateTotal.value = detail.total || 0;
      } else if (detail.phase === 'downloaded') {
        updateState.value = 'downloaded';
        updateProgress.value = 100;
      } else if (detail.phase === 'error') {
        updateState.value = 'error';
        updateError.value = detail.message || 'The update download failed.';
      }
    }

    async function handleUpdateCheck() {
      updateState.value = 'checking';
      updateCheckError.value = '';
      try {
        const info = await checkForUpdate();
        if (info && !info.code) {
          updateInfo.value = info;
        } else {
          // A failed check is not worth disturbing anyone: the menu shows a
          // quiet "could not check" with a retry, and no badge ever appears.
          // The previously known release is dropped along with it - keeping it
          // would leave the card selling a version this check could not
          // confirm (the available branch renders before the error text).
          updateInfo.value = null;
          updateCheckError.value = (info && info.message) || 'Could not check for updates.';
        }
      } catch (e) {
        console.warn('Update check failed:', e);
        updateInfo.value = null;
        updateCheckError.value = 'Could not check for updates.';
      }
      updateState.value = 'idle';
    }

    async function handleUpdateDownload() {
      if (updateState.value === 'downloading') return;
      updateError.value = '';
      updateProgress.value = 0;
      updateReceived.value = 0;
      updateTotal.value = 0;
      // Optimistic: Python confirms with flux-update-progress events, or an
      // immediate error object (NO_UPDATE) if the state is stale.
      updateState.value = 'downloading';
      try {
        const result = await downloadUpdate();
        if (!result || result.code) {
          updateState.value = 'error';
          updateError.value = (result && result.message) || 'Could not start the download.';
        }
      } catch (e) {
        console.warn('Update download failed to start:', e);
        updateState.value = 'error';
        updateError.value = 'Could not start the download.';
      }
    }

    async function handleUpdateInstall() {
      if (updateState.value === 'installing') return;
      updateError.value = '';
      updateState.value = 'installing';
      try {
        const result = await installUpdate();
        if (!result || result.code) {
          // Nothing has started yet, so fall back to the ready state and
          // let the user retry instead of stranding them on "Restarting...".
          updateState.value = 'downloaded';
          updateError.value = (result && result.message) || 'Could not start the installer.';
        }
        // Success: Python runs the setup and closes this window.
      } catch (e) {
        console.warn('Update install failed to start:', e);
        updateState.value = 'downloaded';
        updateError.value = 'Could not start the installer.';
      }
    }

    function handleUpdateDismiss() {
      // Session only - the badge returns on the next launch unless the user
      // marks the release read or actually updates.
      updateDismissed.value = true;
    }

    function handleUpdateMarkRead() {
      if (updateInfo.value) {
        seenRelease.value = updateInfo.value.latestVersion;
        localStorage.setItem('flux-seen-release', seenRelease.value);
      }
      updateDismissed.value = true;
    }

    // Load supported formats on mount
    onMounted(async () => {
      // Subscribe before any await: an early drop would otherwise fire
      // flux-dropped-paths with no listener and permanently lose its paths.
      // Dropped-file paths are pushed from Python after each drop
      // (flux-dropped-paths; see FluxAPI.attach_drop_listener). Enrich any
      // rows still missing a path.
      onDroppedPaths((delivered) => {
        if (!Array.isArray(delivered) || delivered.length === 0) return;
        delivered.forEach(delivery => {
          if (!delivery || !delivery.path) return;
          const pending = files.value.filter(
            f => !f.path && f.status === 'ready' && f.name === delivery.name
          );
          // Prefer the row whose size agrees. Two dropped files can share a
          // name (IMG_0001.png in two folders), and matching on name alone
          // lets the first path-less row win regardless of order - so a row
          // can end up pointing at the other file's path, which then converts
          // the wrong file while reporting success.
          const row = (delivery.size
            ? pending.find(f => f.size === delivery.size)
            : null) || pending[0];
          if (row) {
            row.path = delivery.path;
            if (!row.size && delivery.size) row.size = delivery.size;
          }
        });
        // Now that the paths are known, drop rows that turned out to be the
        // same file - addFiles cannot see this for a browser drop, where every
        // row starts path-less, so a re-drop would otherwise leave two rows
        // converting one file.
        const seenPaths = new Set();
        const unique = [];
        const redundant = [];
        files.value.forEach(file => {
          if (file.path && seenPaths.has(file.path)) redundant.push(file);
          else {
            if (file.path) seenPaths.add(file.path);
            unique.push(file);
          }
        });
        if (redundant.length) {
          redundant.forEach(file => {
            if (file.objectUrl && typeof URL !== 'undefined') {
              URL.revokeObjectURL(file.objectUrl);
            }
          });
          files.value = unique;
        }
      });

      // Update check runs once per start; progress is subscribed first so a
      // fast download cannot outrun its listener. Deliberately not awaited:
      // it waits on the native bridge and must not delay format loading.
      onUpdateProgress(handleUpdateProgress);
      handleUpdateCheck();

      try {
        const formats = await getSupportedFormats();
        // Single source of the input->target matrix for the UI, derived from
        // the backend's declared formats rather than a hand-maintained table.
        const inputs = (formats.input || []).map(normalizeExt);
        supportedOutputs.value = (formats.output || []).map(normalizeExt);
        formatKinds.value = formats.kinds || {};
        formatRings.value = formats.rings || null;
        // The codec choices inside each container this build can write. No
        // fallback to the mock: an absent key means this backend cannot say,
        // and the picker stays hidden rather than guessing.
        supportedCodecs.value = formats.codecs || {};
        const mapping = {};
        if (formats.targets) {
          // The registry computes this per input, pairing each output with
          // the converter that both writes it and reads the input - so a
          // still never offers MP4 (a photo encoded as video is a one-frame
          // clip) and a video never offers a target that cannot open it.
          // Keys arrive raw (jpg and jpeg separately) and are normalized
          // here, matching how rows look themselves up.
          Object.assign(mapping, normalizeMatrix(formats.targets));
          inputs.forEach((input) => {
            if (!mapping[input]) mapping[input] = targetsForInput(input);
          });
        } else {
          // No matrix in the payload (a stub, or a browser-dev mock old
          // enough to ship none): derive the only way available here - every
          // output except the input itself - which is what
          // getSupportedFormats().targets replaces in the real app.
          inputs.forEach(input => {
            mapping[input] = targetsForInput(input);
          });
        }
        supportedFormats.value = mapping;

        // A row admitted before the real matrix landed can now hold a target
        // it does not offer: the seeded mock and this build's capabilities
        // disagree whenever the payload shrinks (a target this Pillow cannot
        // write, or MP4 on a machine with no ffmpeg), and such a row would
        // sit there until Convert rejected it. Re-derive exactly those rows;
        // a target the matrix does offer is kept as-is, including a choice
        // the user made explicitly.
        files.value.forEach(file => {
          const ext = file.name.split('.').pop() || '';
          if (!rowTargets(ext).includes(file.targetFormat)) {
            file.targetFormat = getDefaultTargetFormat(ext);
          }
        });

        // Rows admitted by the pre-load fallback can turn out to be
        // unsupported once the real capabilities land: the fallback lists AVIF
        // unconditionally, but a Pillow build without libavif cannot write it,
        // and such a row would otherwise sit in the list until Convert rejected
        // it with an opaque UNSUPPORTED_FORMAT. Now that supportedFormats holds
        // the backend's real list, isSupportedInput defers to it, so pruning
        // here drops exactly those rows. On a build that does support AVIF the
        // entry is present and nothing is removed.
        const kept = [];
        const dropped = [];
        files.value.forEach(file => {
          const input = isSupportedInput(file.name.split('.').pop() || '');
          (input ? kept : dropped).push(file);
        });
        // Pruned rows never reach removeFile / handleClear*, so their blob URL
        // would leak for the life of the page.
        dropped.forEach(file => {
          if (file.objectUrl && typeof URL !== 'undefined') {
            URL.revokeObjectURL(file.objectUrl);
          }
        });
        files.value = kept;
        if (dropped.length) {
          console.warn(
            `Dropped ${dropped.length} file(s) this build cannot read:`,
            dropped.map(f => f.name).join(', ')
          );
        }
      } catch (e) {
        console.error('Failed to load supported formats:', e);
      }

      // Restore the chosen output folder. The durable copy lives in the
      // backend settings file, because the embedded WebView's file://
      // localStorage is a cache rather than a store - clearing the profile or
      // switching backend used to forget the folder. localStorage is only
      // what paints the value before this call returns, and the migration
      // source for values an earlier build saved there.
      try {
        const saved = await getSettings();
        const fromBackend = normalizeDirPath(saved && saved.outputDir);
        const fromCache = normalizeDirPath(localStorage.getItem('flux-output-dir'));
        const dir = fromBackend || fromCache;
        if (dir) {
          outputDir.value = dir;
          // Persist the normalization so a value stored in an unusable shape
          // by an earlier build cannot resurface on the next launch.
          localStorage.setItem('flux-output-dir', dir);
          if (!fromBackend) {
            // Cache-only value: make it durable from now on. A resolved error
            // object means the file could not be written - warn rather than
            // pretend the migration worked.
            const migrated = await setOutputDir(dir);
            if (migrated && migrated.code) {
              console.warn('Could not migrate the saved output folder:', migrated.code);
            }
          } else if (saved.outputDirExists === false) {
            // The folder was deleted or renamed since it was chosen. Say so in
            // Settings instead of silently showing an empty field.
            outputDirError.value =
              'The saved output folder is no longer available. Choose another.';
          }
        } else {
          localStorage.removeItem('flux-output-dir');
        }
      } catch (e) {
        // Settings are a convenience: a bridge hiccup must not block the app.
        console.error('Failed to load settings:', e);
      }
    });

    onUnmounted(() => {
      cleanupTheme();
      progressTimers.value.forEach(timer => clearInterval(timer));
    });

    // Whether the backend accepts this file as a conversion input, keyed on the
    // extension. The MIME type is deliberately not consulted: it disagrees with
    // itself for the newer formats (Windows reports .ico as image/x-icon or
    // image/vnd.microsoft.icon depending on the shell), while the extension is
    // unambiguous and is what the backend keys on too.
    //
    // Before getSupportedFormats() resolves, fall back to the list the composable
    // ships for browser dev, so a file dropped during startup is not rejected
    // for a format Flux does support.
    function isSupportedInput(ext) {
      const key = normalizeExt(ext);
      const known = Object.keys(supportedFormats.value);
      const accepted = known.length ? known : (fallbackFormats.input || []).map(normalizeExt);
      return accepted.includes(key);
    }

    function addFiles(newFiles) {
      newFiles.forEach(file => {
        const ext = file.name.split('.').pop()?.toLowerCase() || '';
        const isValid = isSupportedInput(ext);

        // Dedup only when a path can prove identity. A browser drop arrives
        // with no path yet, so two IMG_0001.png files from different folders
        // look identical here - and discarding the second would silently lose
        // a file the user chose, with no way to recover it once the paths
        // arrive. Those rows are admitted and paired by the drop handler, which
        // knows the real paths. Same-path duplicates are dropped there instead.
        const isDuplicate = typeof file.path === 'string' && file.path
          ? files.value.some(f => f.path && f.path === file.path)
          : false;

        if (isValid && !isDuplicate) {
          files.value.push({
            id: `file-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`,
            // Rows are plain data: name/size/type plus a path that the
            // native picker fills immediately and a drop fills once Python
            // pushes the dropped-file paths back into the page. A native
            // File object is never kept on the row (it cannot cross the
            // bridge); browser dev keeps an object URL for previews only.
            name: file.name,
            size: file.size || 0,
            type: file.type || '',
            path: typeof file.path === 'string' ? file.path : '',
            objectUrl: typeof File !== 'undefined' && file instanceof File
              ? URL.createObjectURL(file)
              : null,
            targetFormat: getDefaultTargetFormat(ext),
            status: 'ready',
            progress: 0,
          });
        }
      });
    }

    function getDefaultTargetFormat(inputExt) {
      // A bulk pick from the format tiles wins over the per-extension
      // preference, except when the file is already in that format - or when
      // this row cannot be converted to it at all (the tiles are global, the
      // matrix is not: an image row has no MP4 target).
      const key = normalizeExt(inputExt);
      const targets = rowTargets(key);
      if (bulkTarget.value && bulkTarget.value !== key && targets.includes(bulkTarget.value)) {
        return bulkTarget.value;
      }
      return defaultTargetFor(inputExt, targets);
    }

    function removeFile(index) {
      const [removed] = files.value.splice(index, 1);
      if (removed && removed.objectUrl) {
        URL.revokeObjectURL(removed.objectUrl);
      }
    }

    function updateFormat(index, format) {
      if (files.value[index]) {
        files.value[index].targetFormat = format;
      }
    }

    // Bulk retarget from the format tiles: every row that is still pending
    // switches to the picked format, and the pick also becomes the default
    // for files added afterwards.
    //
    // A row whose input is already that format is left alone - converting a
    // PNG to PNG is the no-op the matrix deliberately never offers
    // (see targetsForInput), so honouring the pick there would put a target
    // the dropdown does not even list on the row. The same guard covers the
    // other half of the input-aware matrix: MP4 is a target video rows offer,
    // never an image one, so a global MP4 pick must not stamp it onto stills.
    function handleSelectTarget(format) {
      const key = normalizeExt(format);
      bulkTarget.value = key;
      files.value.forEach((file) => {
        if (file.status === 'done') return;
        const input = normalizeExt(file.name.split('.').pop() || '');
        if (input === key) return;
        if (!rowTargets(input).includes(key)) return;
        file.targetFormat = key;
      });
    }

    // Persisting to the settings file can fail without rejecting: the bridge
    // answers with an error object (`READ_ERROR`, `VALIDATION_ERROR`). A bare
    // `.catch` would miss that, the UI would believe it saved, and the old
    // folder would come back on the next launch - so inspect the result too.
    function persistOutputDir(dir) {
      setOutputDir(dir)
        .then(result => {
          if (result && result.code) {
            console.warn('Could not save the output folder:', result.code, result.message);
            outputDirError.value =
              result.message || 'The output folder could not be saved.';
          }
        })
        .catch(e => console.warn('Could not save settings:', e));
    }

    function forgetOutputDir() {
      outputDir.value = '';
      outputDirError.value = '';
      localStorage.removeItem('flux-output-dir');
      // Clear the durable copy too, or the next launch would restore it.
      persistOutputDir('');
    }

    function toggleSettings() {
      // Deliberately keeps outputDirError: it is the explanation for a folder
      // that has gone missing, and clearing it here would hide the reason
      // while leaving the stale path in place for Convert to trip over.
      settingsOpen.value = !settingsOpen.value;
    }

    function handleClearOutputDir() {
      forgetOutputDir();
    }

    // Shared by both places a directory can be chosen (Settings and the
    // automatic prompt on Convert) so the value is stored in one shape.
    function rememberOutputDir(path) {
      const dir = normalizeDirPath(path);
      if (!dir) return false;
      outputDir.value = dir;
      outputDirError.value = '';
      localStorage.setItem('flux-output-dir', dir);
      // The settings file is authoritative, so a pick is written there too;
      // localStorage alone did not survive a cleared WebView profile.
      persistOutputDir(dir);
      return true;
    }

    async function handleConvertAll() {
      if (files.value.length === 0 || isConverting.value) return;
      if (!outputDir.value || outputDirError.value) {
        const result = await pickOutputDir();
        if (!rememberOutputDir(result && result.path)) {
          return;
        }
      }

      const pendingFiles = files.value.filter(f => f.status !== 'done');
      if (pendingFiles.length === 0) return;

      // Every row must carry a real filesystem path before conversion: the
      // backend resolves input files exclusively through the "path" key.
      const unresolved = pendingFiles.filter(f => !f.path || typeof f.path !== 'string' || !f.path.trim());
      if (unresolved.length > 0) {
        const message = 'File location not available. Please drop the file again or pick it with "Select files".';
        unresolved.forEach(f => { f.status = 'error'; f.error = message; });
        console.error('Conversion blocked:', message);
        return;
      }

      isConverting.value = true;

      // The API converts a batch to a single target format, so rows with
      // different per-row selections are split into one job per format
      // instead of every file inheriting the first row's choice.
      const groups = new Map();
      pendingFiles.forEach(f => {
        const fmt = f.targetFormat || pendingFiles[0].targetFormat;
        if (!groups.has(fmt)) groups.set(fmt, []);
        groups.get(fmt).push(f);
      });

      let startedAnyJob = false;
      let startedRows = [];
      for (const [targetFormat, rows] of groups) {
        try {
          // Plain {name, size, type, path} objects only - a native File object
          // serializes through pywebview's bridge as an empty object and every
          // path check in Python fails.
          const fileObjects = rows.map(f => ({
            name: f.name,
            size: f.size || 0,
            type: f.type || '',
            path: f.path,
          }));
          // One job per target format, so the options are built once and shared by
          // every row in the group. Quality is omitted entirely while nothing is
          // overridden, leaving each format's own default in place.
          const jobOptions = { outputDir: outputDir.value };
          if (qualityOverride.value !== null) jobOptions.quality = qualityOverride.value;
          // Sent only while a codec is actually chosen. Default ('') sends
          // nothing, and an empty value is also what every other target in the
          // batch would ignore - the list is already the intersection over the
          // pending targets, so a sent codec is one each of them can carry.
          if (codecValue.value) jobOptions.codec = codecValue.value;
          if (showDitherOption.value) jobOptions.dither = dither.value;

          const result = await convert(fileObjects, targetFormat, jobOptions);

          if (result && result.jobId) {
            startProgressPolling(result.jobId, rows);
            startedAnyJob = true;
            startedRows.push(...rows);
          } else if (result && result.details && result.details.outputDir) {
            // The remembered output folder is gone (deleted/renamed, or an
            // unusable value an earlier build stored): forget it so the next
            // Convert asks for a real one, and leave the reason in Settings
            // rather than only in the console.
            forgetOutputDir();
            const message = 'The output folder is no longer available. Choose a folder to continue.';
            outputDirError.value = message;
            // Only rows that have not been handed to a job yet. An earlier
            // group may already be converting in the background, and flipping
            // its rows to "error" would orphan a thread that is still writing
            // files - the polling loop owns those rows until it settles.
            const running = new Set(startedRows);
            pendingFiles.forEach(f => {
              if (running.has(f)) return;
              f.status = 'error';
              f.error = message;
            });
            console.error('Conversion failed:', message, result.details.outputDir);
            // A running job still reports its own rows, and its poll clears
            // isConverting once they settle; clearing it here would let a new
            // conversion start while that thread is still writing.
            if (!startedAnyJob) isConverting.value = false;
            return;
          } else {
            // The API rejected the request without throwing (e.g. a validation
            // error object) - surface it and unblock the UI.
            const message = (result && (result.message || result.error)) || 'Conversion failed';
            rows.forEach(f => {
              f.status = 'error';
              f.error = message;
            });
            console.error('Conversion failed:', message);
          }
        } catch (e) {
          console.error('Conversion failed:', e);
          rows.forEach(f => {
            f.status = 'error';
            f.error = String(e);
          });
        }
      }

      if (!startedAnyJob) {
        isConverting.value = false;
      }
    }

    function startProgressPolling(jobId, rows) {
      // setInterval does not wait for the async callback, so a slow
      // getProgress lets two ticks overlap. clearInterval stops *future* ticks
      // but cannot cancel one already awaiting, so a stale "running" response
      // could land after a terminal one and flip settled rows back to
      // converting. `settled` is checked after every await to drop it.
      let settled = false;
      const timer = setInterval(async () => {
        // Any exit from the poll must stop the interval: a job is deleted from
        // Python's registry the moment it reports a terminal state, so the next
        // poll gets {code: 'NOT_FOUND'} with no `status` - and neither a bridge
        // rejection nor that response matches a branch below. Leaving the timer
        // running there wedges the UI on "Converting..." until restart.
        const stop = () => {
          settled = true;
          clearInterval(timer);
          progressTimers.value.delete(jobId);
          checkAllComplete();
        };

        let progress;
        try {
          progress = await getProgress(jobId);
        } catch (e) {
          if (settled) return;
          console.error('Progress polling error:', e);
          failRows(rows, 'Lost contact with the converter.');
          stop();
          return;
        }

        // A newer tick already reached a terminal state for this job; this
        // response is stale and must not touch the rows.
        if (settled) return;

        const status = progress && progress.status;
        if (status === 'running' || status === 'pending') {
          const pct = progress.progress || 0;
          rows.forEach(file => {
            file.status = 'converting';
            file.progress = pct;
          });
        } else if (status === 'complete') {
          applyOutputs(rows, progress);
          stop();
        } else if (status === 'error') {
          failRows(rows, (progress && progress.error) || 'Conversion failed');
          stop();
        } else {
          // Unknown job, or a response shape this loop cannot interpret. The
          // real outcome is unknowable from here, so surface it rather than
          // polling a job id that no longer exists.
          failRows(rows, (progress && progress.message) || 'Conversion status is unavailable.');
          stop();
        }
      }, 200);

      progressTimers.value.set(jobId, timer);
    }

    // Match each input's outputs back to the row that produced them. `outputs`
    // carries the input path alongside its output list; `outputPaths` alone
    // cannot be zipped with the rows, because it is shorter than the request
    // whenever a file failed - positional matching then shows a successful
    // file's path on the row that failed and leaves the real success with no
    // path at all. One input can write several files (a multi-page PDF is one
    // image per page), so a row keeps the whole list.
    function applyOutputs(rows, progress) {
      const outputs = Array.isArray(progress.outputs) ? progress.outputs : null;
      // Indices already paired with an earlier row. A batch may contain the
      // same input twice (the same file added twice), and the converter then
      // writes two conversions - both reported with the identical input key.
      // Matching by key alone would give both rows the first entry and lose
      // the second; consuming entries in request order pairs them 1:1.
      const claimed = new Set();
      rows.forEach((file, idx) => {
        let outputPaths = [];
        if (outputs) {
          // Same key the converter reports: the input path, or the filename for
          // browser-dev rows that have none.
          const key = file.path || file.name;
          let index = -1;
          for (let i = 0; i < outputs.length; i += 1) {
            if (claimed.has(i)) continue;
            if (outputs[i] && outputs[i].input === key) { index = i; break; }
          }
          if (index === -1) {
            file.status = 'error';
            file.error = (progress.error || 'This file did not convert.');
            file.progress = 0;
            return;
          }
          claimed.add(index);
          const paths = outputs[index].outputs;
          outputPaths = Array.isArray(paths) ? paths.filter((p) => typeof p === 'string') : [];
        } else {
          const single = (progress.outputPaths || [])[idx];
          outputPaths = single ? [single] : [];
        }
        file.status = 'done';
        file.progress = 100;
        file.outputPaths = outputPaths;
      });
    }

    function failRows(rows, message) {
      rows.forEach(file => {
        if (file.status === 'done') return;
        file.status = 'error';
        file.error = message;
      });
    }

    function checkAllComplete() {
      const allDone = files.value.every(f => f.status === 'done' || f.status === 'error');
      if (allDone) {
        isConverting.value = false;
      }
    }

    async function handlePickFiles() {
      const result = await pickFiles(true);
      if (result.paths && result.paths.length > 0) {
        // Native dialog returns real path strings; the browser mock returns
        // File objects. Decide by shape - `isNative` may still be settling.
        if (typeof result.paths[0] === 'string') {
          // window.py's pickFiles reports name/size alongside the paths so rows
          // can show real sizes (a File object can't be passed to Python).
          const details = result.files || [];
          result.paths.forEach((path, index) => {
            const info = details[index] || {};
            const name = info.name || path.split(/[/\\]/).pop();
            addFiles([{
              name,
              size: info.size || 0,
              type: `image/${name.split('.').pop().toLowerCase()}`,
              // Keep the real path on the row: handleConvertAll passes these
              // objects to Python, which resolves the file via `path`.
              path,
            }]);
          });
        } else {
          // Browser dev mock: native File objects, which cannot be passed to
          // Python. addFiles stores plain {name, size, type} rows; preview
          // and conversion via Python are unavailable without a bridge.
          addFiles(result.paths);
        }
      }
    }

    async function handlePickOutputDir() {
      const result = await pickOutputDir();
      if (rememberOutputDir(result && result.path)) return;
      // Cancelling keeps whatever folder was already chosen, so it is only
      // worth a message when there is nothing to fall back to; flagging it
      // unconditionally made Convert re-prompt for a folder that still worked.
      if (!outputDir.value) {
        outputDirError.value = 'No folder selected. Choose a folder to save converted files.';
      }
      console.warn('Output folder selection returned no usable directory.');
    }

    async function handleOpenOutputDir() {
      if (outputDir.value) {
        await openOutputDir(outputDir.value);
      }
    }

    function handleClearCompleted() {
      const removed = files.value.filter(f => f.status === 'done');
      removed.forEach(f => {
        if (f.objectUrl) URL.revokeObjectURL(f.objectUrl);
      });
      files.value = files.value.filter(f => f.status !== 'done');
    }

    // Bulk counterpart to removeFile (the per-row "x"): the same per-row
    // cleanup in one pass, so no blob URL is leaked when the whole list is
    // dropped at once. Blocked while a conversion is in flight, matching the
    // per-row button being disabled on a converting row.
    function handleClearAll() {
      if (isConverting.value) return;
      files.value.forEach(f => {
        if (f.objectUrl) URL.revokeObjectURL(f.objectUrl);
      });
      files.value = [];
    }

    function handleDropZoneClick() {
      handlePickFiles();
    }

    function handleDrop(event, incoming) {
      // Rows are created without a path first. The real filesystem paths
      // arrive when Python's document-level drop listener (registered at
      // startup by FluxAPI.attach_drop_listener) receives this same drop
      // event through pywebview's DOM-event channel and pushes a
      // flux-dropped-paths event back into the page; the subscription in
      // onMounted resolves these rows. Note: no JS bridge call can trigger
      // pywebview's FilesDropped delivery - only that Python-side listener
      // can (webview/js/api.js posts AdditionalObjects exclusively from its
      // own pywebviewEventHandler payload).
      addFiles(incoming);
    }

    function handleDragOver() {
      isDragOver.value = true;
    }

    function handleDragLeave() {
      isDragOver.value = false;
    }

    const hasCompleted = computed(() => files.value.some(f => f.status === 'done'));

    return {
      theme,
      themePreference,
      cycleTheme,
      setThemePreference,
      files,
      supportedFormats,
      // The raw list of formats the backend can write, kept separate from
      // supportedFormats (the input->target matrix). The format picker
      // renders from this, so it has to leave setup() - it is the only thing
      // in the UI that shows the backend's output list rather than the
      // matrix.
      supportedOutputs,
      formatKinds,
      formatRings,
      outputDir,
      outputDirError,
      settingsOpen,
      toggleSettings,
      handleClearOutputDir,
      isDragOver,
      isConverting,
      showDitherOption,
      showQualityOption,
      defaultQuality,
      showCodecOption,
      qualityOverride,
      codecValue,
      codecChoices,
      dither,
      activeTarget,
      handleQualityChange,
      handleCodecChange,
      handleQualityReset,
      handleDitherChange,
      hasCompleted,
      isNative,
      // Must be returned from setup(): the template hands it to FileList and
      // FileList to FileRow, whose preview loader calls it. Omitting it fails
      // silently - the production Vue build resolves it to undefined and the
      // prop simply never arrives, so no row ever asked Python for a preview.
      getFilePreview,
      addFiles,
      removeFile,
      updateFormat,
      handleSelectTarget,
      handleConvertAll,
      handlePickFiles,
      handlePickOutputDir,
      handleOpenOutputDir,
      handleClearCompleted,
      handleClearAll,
      handleDropZoneClick,
      handleDrop,
      handleDragOver,
      handleDragLeave,
      updateInfo,
      updateState,
      updateProgress,
      updateReceived,
      updateTotal,
      updateError,
      updateCheckError,
      showUpdateBadge,
      handleUpdateCheck,
      handleUpdateDownload,
      handleUpdateInstall,
      handleUpdateDismiss,
      handleUpdateMarkRead,
    };
  },
  template: `
    <div class="flex flex-col h-screen bg-bg text-fg">
      <AppHeader
        :theme="theme"
        :theme-preference="themePreference"
        :update="updateInfo"
        :update-badge="showUpdateBadge"
        :update-state="updateState"
        :update-progress="updateProgress"
        :update-received="updateReceived"
        :update-total="updateTotal"
        :update-error="updateError"
        :update-check-error="updateCheckError"
        :is-native="isNative"
        :settings-open="settingsOpen"
        @open-settings="toggleSettings"
        @cycle-theme="cycleTheme"
        @update-check="handleUpdateCheck"
        @update-download="handleUpdateDownload"
        @update-install="handleUpdateInstall"
        @update-dismiss="handleUpdateDismiss"
        @update-mark-read="handleUpdateMarkRead"
      />
      <main class="flex-1 flex flex-col overflow-hidden px-4 py-4 gap-4 min-h-0 w-full">
        <Branding :theme="theme" />
        <!-- The drop area and the format picker share a row as two equal
             wings: a grid rather than flex, so the split is exactly half
             and the two panels end up with the same aspect ratio. -->
        <div class="grid grid-cols-2 gap-4 flex-shrink-0">
          <DropZone
            :is-drag-over="isDragOver"
            :is-disabled="isConverting"
            @drop="handleDrop"
            @click="handleDropZoneClick"
            @dragover="handleDragOver"
            @dragleave="handleDragLeave"
          />
          <FormatDonut
            :formats="supportedOutputs"
            :kinds="formatKinds"
            :rings="formatRings"
            :active="activeTarget"
            :disabled="isConverting"
            @select="handleSelectTarget"
          />
        </div>
        <FileList
          :files="files"
          :supported-formats="supportedFormats"
          :is-converting="isConverting"
          :get-file-preview="getFilePreview"
          @remove="removeFile"
          @format-change="updateFormat"
          @clear-all="handleClearAll"
        />
      </main>
      <ConversionOptions
        :quality="qualityOverride"
        :default-quality="defaultQuality"
        :dither="dither"
        :codec="codecValue"
        :codecs="codecChoices"
        :show-quality="showQualityOption"
        :show-codec="showCodecOption"
        :show-dither="showDitherOption"
        :disabled="isConverting"
        @update:quality="handleQualityChange"
        @update:codec="handleCodecChange"
        @update:dither="handleDitherChange"
        @reset-quality="handleQualityReset"
      />
      <AppFooter
        :files="files"
        :is-converting="isConverting"
        :output-dir="outputDir"
        :has-completed="hasCompleted"
        @convert-all="handleConvertAll"
        @open-output-dir="handleOpenOutputDir"
        @clear-completed="handleClearCompleted"
      />
      <SettingsPanel
        v-if="settingsOpen"
        :output-dir="outputDir"
        :error="outputDirError"
        :theme-preference="themePreference"
        :theme="theme"
        @set-theme="setThemePreference"
        @close="toggleSettings"
        @pick-output-dir="handlePickOutputDir"
        @clear-output-dir="handleClearOutputDir"
      />
    </div>
  `,
};

// Create and mount app
const app = createApp(App);
app.mount('#app');