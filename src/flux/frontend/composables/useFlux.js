/**
 * Flux API Composable
 * Wraps all pywebview.api calls with mock fallbacks for browser dev
 */
window.Flux = window.Flux || {};

// pywebview injects its JS bridge from a background thread *after* the page has
// loaded: `window.pywebview` appears first, but `window.pywebview.api` is only
// created once the `pywebviewready` event fires (webview/js/finish.js). Sampling
// the bridge once at mount raced that injection and made the packaged app fall
// back to the browser mocks - e.g. the output-folder picker then used WebView2's
// showDirectoryPicker(), which is blocked on file:// pages ("Can't open this
// folder"). So the bridge must be checked at call time, and readiness awaited.
const hasBridge = () => Boolean(window.pywebview && window.pywebview.api);

// Resolves true as soon as the native bridge is usable, false when running in a
// plain browser (no bridge will ever arrive).
const bridgeReady = new Promise((resolve) => {
  if (hasBridge()) {
    resolve(true);
    return;
  }
  window.addEventListener('pywebviewready', () => resolve(true), { once: true });
  window.setTimeout(() => resolve(hasBridge()), 3000);
});

// The timeout above is a deadline for *reporting* browser mode, not a verdict on
// the bridge: a native app whose bridge lands late (slow startup) must still be
// able to check for and install updates, so callers ask whether a bridge is
// usable now instead of trusting the resolved value alone.
const bridgeUsable = () => bridgeReady.then((ready) => ready || hasBridge());

// Normalizes a directory path that came from the native folder picker or from
// localStorage. pywebview's WinForms backend returns the selection as a tuple,
// and an earlier build stringified it, so a stored value could be tuple repr
// text - "('D:\\Projects',)" with every separator doubled. Such a value is not
// a path: Python rejected it with "The output directory does not exist", so it
// is unwrapped (and the repr escaping undone) on the way in and on read from
// localStorage. Plain paths - including UNC paths, which legitimately start
// with two separators - are returned unchanged.
const normalizeDirPath = (value) => {
  if (typeof value !== 'string') return '';

  let path = value.trim();
  if (!path) return '';

  // Browser-dev placeholders are not real directories.
  if (path.startsWith('[Dev Mode]')) return '';

  const tuple = path.match(/^\((['"])([\s\S]*)\1,?\)$/);
  if (tuple) {
    path = tuple[2].replace(/\\\\/g, '\\').trim();
  }

  return path;
};

window.Flux.useFlux = function() {
  // Reactive flag so the UI can reflect the real mode once the bridge lands.
  const isNative = Vue.ref(hasBridge());
  const markNativeIfReady = () => {
    if (hasBridge()) {
      isNative.value = true;
    }
  };
  bridgeReady.then(markNativeIfReady);
  // A bridge that arrives *after* the readiness timeout still counts as native,
  // so the card never claims "Update checks run in the desktop app" while the
  // update calls below are in fact reaching the bridge.
  window.addEventListener('pywebviewready', markNativeIfReady);

  // Mock delay helper
  const delay = (ms) => new Promise(resolve => setTimeout(resolve, ms));

  // Stand-in for the backend's getSupportedFormats(), used for browser dev (there
// is no native bridge to ask) and as the app's pre-load fallback for input
// validation, so a file dropped while the bridge is still starting is not
// rejected for a format Flux does support. tests/test_formats.py pins both
// lists to image_converter.INPUT_FORMATS/OUTPUT_FORMATS (and the video rows
// to flux.services.ffmpeg.VIDEO_INPUT_FORMATS) so this copy cannot drift
// away from the encoders it shadows.
const mockSupportedFormats = {
  input: ['jpg', 'jpeg', 'png', 'webp', 'ico', 'gif', 'avif', 'heic', 'heif',
    'mp4', 'mov', 'mkv', 'avi', 'webm', 'm4v', 'wmv', 'flv',
    'mpg', 'mpeg', 'mts', 'm2ts', 'ts', '3gp', 'ogv',
    'md', 'markdown', 'pdf', 'html', 'htm', 'docx'],
  output: [
    'jpg', 'png', 'webp', 'ico', 'gif', 'avif', 'heic',
    'mp4', 'webm', 'mkv', 'mov', 'avi', 'mp3', 'wav', 'aiff', 'opus',
    'html', 'txt', 'md', 'pdf',
  ],
  // Which converter writes each output format. The real matrix comes from
  // the bridge, which reports this from the converter registry; the copy
  // here has to agree with it or the UI would group formats wrongly.
  // Pinned to the backend by tests/test_formats.py.
  kinds: {
    jpg: 'image', png: 'image', webp: 'image', ico: 'image',
    gif: 'image', avif: 'image', heic: 'image',
    mp4: 'video', webm: 'video', mkv: 'video', mov: 'video', avi: 'video',
    mp3: 'audio', wav: 'audio', aiff: 'audio', opus: 'audio',
    html: 'document', txt: 'document', md: 'document', pdf: 'document',
  },
  // The donut's ring membership, mirroring
  // ConverterRegistry.supported_output_rings: every format in the ring its
  // converter kind declares, plus GIF in the video ring as well - the mock's
  // video rows offer gif -> mp4, so its video ring has to show GIF like the
  // real payload does. Audio extraction writes its own kind, so every audio
  // target sits in the audio ring. Pinned to the backend by tests/test_formats.py.
  rings: {
    image: ['avif', 'gif', 'heic', 'ico', 'jpg', 'png', 'webp'],
    video: ['avi', 'gif', 'mkv', 'mov', 'mp4', 'webm'],
    audio: ['aiff', 'mp3', 'opus', 'wav'],
    document: ['html', 'md', 'pdf', 'txt'],
  },
  // Which codecs each output can carry, mirroring
  // ConverterRegistry.supported_output_codecs. Only the containers that can
  // hold more than one codec appear; the order is the backend's preference
  // order, so the first entry is the container's default. The real payload
  // shrinks on a build without these encoders (the shipped gyan build has
  // libaom-av1, not libsvtav1), and the frontend has to render whatever list
  // it is given - including a single entry, which hides the picker.
  // Pinned to the backend by tests/test_formats.py.
  codecs: {
    mp4: ['h264', 'vp9', 'av1', 'hevc'],
    webm: ['vp9', 'av1'],
    mkv: ['h264', 'vp9', 'av1', 'hevc'],
    mov: ['h264', 'hevc'],
    avi: ['h264'],
  },
  // The video rows of `input` above, listed separately because the mock's
  // matrix builder (just below) has to know which inputs are videos - the
  // real one gets that from the registry. Mirrors
  // flux.services.ffmpeg.VIDEO_INPUT_FORMATS; pinned by tests.
  videoInputs: ['mp4', 'mov', 'mkv', 'avi', 'webm', 'm4v', 'wmv', 'flv',
    'mpg', 'mpeg', 'mts', 'm2ts', 'ts', '3gp', 'ogv'],
  // The document rows of `input`, listed separately for the same reason as
  // videoInputs: the matrix builder below has to know which inputs are
  // documents. Mirrors flux.services.documents.MARKDOWN_INPUT_FORMATS,
  // PDF_INPUT_FORMATS, HTML_INPUT_FORMATS and DOCX_INPUT_FORMATS; pinned by
  // tests/test_formats.py.
  documentInputs: ['md', 'markdown', 'pdf', 'html', 'htm', 'docx'],
};

// The mock's input->target matrix, the shape FluxAPI.getSupportedFormats()
// returns as `targets`: images convert to image formats, videos to every
// video and audio target plus the still formats a frame can be pulled to -
// the same pairing rule the registry derives, built from the lists above so
// the two cannot disagree. Built here rather than inside the literal so the
// test parsers above keep reading flat arrays.
mockSupportedFormats.targets = {};
mockSupportedFormats.input.forEach((input) => {
  // jpeg/heif rows are looked up under their normalized names, exactly as
  // the real matrix keys them (normalize_format in flux.converter).
  const key = input === 'jpeg' ? 'jpg' : (input === 'heif' ? 'heic' : input);
  const isVideo = mockSupportedFormats.videoInputs.includes(input);
  const isDocument = mockSupportedFormats.documentInputs.includes(input);
  // GIF is read as a video as well (gif -> mp4 runs through ffmpeg, exactly
  // like the registry's gif input row), so its row offers the video targets;
  // every other image row still excludes them. Audio extraction is for
  // video containers only - a GIF has no audio stream, and a still has none.
  const takesVideo = isVideo || input === 'gif';
  const takesAudio = isVideo;
  // A target appears only when the converter that writes it also reads this
  // input, which is the registry's pairing rule. Markdown rows offer the two
  // document targets and nothing else; a PDF row offers plain text (the PDF's
  // text layer) and Markdown plus every image target, because each page is
  // rasterised and becomes an ordinary still; an HTML or DOCX row converts
  // back to Markdown and nothing else. No still or clip row offers HTML:
  // rendering an image to HTML would be a "<img src>" page, not a conversion.
  const kinds = mockSupportedFormats.kinds;
  const isPdf = input === 'pdf';
  const markdownBack = input === 'html' || input === 'htm' || input === 'docx';
  const documentTargets = markdownBack
    ? ['md']
    : (isPdf ? ['md', 'txt'] : ['html', 'pdf', 'txt']);
  mockSupportedFormats.targets[input] = mockSupportedFormats.output.filter((out) => {
    if (out === key) return false;
    const kind = kinds[out];
    if (kind === 'document') return isDocument && documentTargets.includes(out);
    // A Markdown row stops here; a PDF row falls through to the still targets.
    if (isDocument && !isPdf) return false;
    if (kind === 'image') return true;
    if (kind === 'video') return takesVideo;
    return takesAudio;
  });
});

  const mockJobs = new Map();
  let mockJobCounter = 0;

  async function callApi(name, args) {
    if (hasBridge()) {
      // Surface bridge rejections (Python exceptions arrive as Error{name,
      // message, stack}) instead of leaving unhandled promise rejections
      // that silently swallow the real failure.
      const invoke = () => window.pywebview.api[name](...args);
      return bridgeReady.then((ready) => {
        if (!ready) {
          return invoke();
        }
        return invoke().catch((error) => {
          console.error(`pywebview.api.${name} failed:`, error);
          throw error;
        });
      });
    }

    // Browser dev fallback - never reach the native bridge.
    return null;
  }

  async function convert(files, targetFormat, options = {}) {
    if (hasBridge()) {
      // Never ship native File/Blob objects through the bridge: pywebview's
      // serializer keeps only own enumerable properties, so a File arrives
      // in Python as an empty object and every path check fails. The
      // payload must be plain {name, size, type, path} objects only.
      const plainFiles = files.map((f) => ({
        name: f.name,
        size: f.size || 0,
        type: f.type || '',
        path: typeof f.path === 'string' ? f.path : '',
      }));
      return callApi('convert', [plainFiles, targetFormat, options]);
    }

    // Mock implementation
    await delay(100);
    const jobId = `mock-job-${++mockJobCounter}`;
    const totalFiles = files.length;
    let completed = 0;

    mockJobs.set(jobId, {
      status: 'running',
      progress: 0,
      outputs: [],
      error: null,
      totalFiles,
      completed,
    });

    // Simulate async conversion
    (async () => {
      for (const file of files) {
        await delay(500 + Math.random() * 1000);
        const job = mockJobs.get(jobId);
        // Honour cancellation between files: a cancelled job must not be
        // flipped back to 'complete' by the loop running to the end.
        if (!job || job.status === 'cancelled') break;
        completed++;
        const progress = Math.round((completed / totalFiles) * 100);
        job.progress = progress;
        job.completed = completed;
        // Browser-dev rows carry no filesystem path, so the row key falls back
        // to the filename - see applyOutputs in main.js, which matches on the
        // same key. A PDF converted to an image is one file per page, and the
        // mock shows three so the row has several outputs to list.
        const stem = file.name.replace(/\.[^.]+$/, '');
        const isPdfImage = /\.pdf$/i.test(file.name)
          && mockSupportedFormats.kinds[targetFormat] === 'image';
        const outputs = isPdfImage
          ? [1, 2, 3].map((page) => `/mock/output/${stem}-page-${page}.${targetFormat}`)
          : [`/mock/output/${stem}.${targetFormat}`];
        job.outputs.push({
          input: file.path || file.name,
          outputs,
        });
        if (completed === totalFiles) {
          job.status = 'complete';
        }
      }
    })();

    return { jobId };
  }

  async function getProgress(jobId) {
    if (hasBridge()) {
      return callApi('getProgress', [jobId]);
    }

    // Mock implementation
    await delay(50);
    const job = mockJobs.get(jobId);
    if (!job) {
      return { code: 'NOT_FOUND', message: 'Job not found' };
    }
    return {
      status: job.status,
      progress: job.progress,
      outputs: job.outputs,
      error: job.error,
    };
  }

  async function cancel(jobId) {
    if (hasBridge()) {
      return callApi('cancel', [jobId]);
    }

    // Mock implementation
    await delay(50);
    const job = mockJobs.get(jobId);
    if (!job) {
      return { code: 'NOT_FOUND', message: 'Job not found' };
    }
    if (job.status === 'complete') {
      return { code: 'ALREADY_COMPLETE', message: 'Job already complete' };
    }
    job.status = 'cancelled';
    return { cancelled: true };
  }

  async function getSupportedFormats() {
    if (hasBridge()) {
      return callApi('getSupportedFormats', []);
    }

    // Mock implementation
    await delay(50);
    return mockSupportedFormats;
  }

  async function pickFiles(multiple = true) {
    if (hasBridge()) {
      return callApi('pickFiles', [{ multiple }]);
    }

    // Mock implementation - create a file input and simulate selection
    return new Promise((resolve) => {
      const input = document.createElement('input');
      input.type = 'file';
      input.multiple = multiple;
      input.accept = 'image/jpeg,image/png,image/webp,image/x-icon,image/gif,image/avif,image/heic,video/*';
      input.style.display = 'none';
      input.onchange = (e) => {
        const files = Array.from(e.target.files);
        document.body.removeChild(input);
        if (files.length === 0) {
          resolve({ code: 'CANCELLED', message: 'File selection cancelled' });
        } else {
          resolve({ paths: files });
        }
      };
      document.body.appendChild(input);
      input.click();
    });
  }

  async function pickOutputDir() {
    if (hasBridge()) {
      const result = await callApi('pickOutputDir', []);
      if (result && result.path) {
        // The native picker is the one place a real directory path enters the
        // app state, so it is normalized here rather than trusted verbatim.
        const path = normalizeDirPath(result.path);
        if (!path) {
          return { code: 'CANCELLED', message: 'Folder selection cancelled' };
        }
        return { path };
      }
      return result;
    }

    // Mock implementation - try the File System Access API, which only exists in
    // http(s) dev. On a file:// page (the packaged app) WebView2 blocks it with
    // "Can't open this folder", so it must never be attempted there.
    if (/^https?:$/.test(location.protocol) && 'showDirectoryPicker' in window) {
      try {
        const handle = await window.showDirectoryPicker();
        return { path: handle.name };
      } catch (e) {
        // User cancelled or API not available
        return { code: 'CANCELLED', message: 'Folder selection cancelled' };
      }
    }

    // Fallback for non-secure contexts - return a clear dev-only path
    await delay(100);
    return { path: '[Dev Mode] Select output folder in native app' };
  }

  // These wait for bridgeUsable() like the update calls, because they also run
  // at startup: the bridge is injected from a background thread after page
  // load, and a hasBridge() check that lost that race would return an empty
  // settings object and silently drop the remembered folder.
  async function getSettings() {
    if (!(await bridgeUsable())) {
      // Browser dev has no settings file; localStorage is all there is.
      await delay(20);
      return { outputDir: '', outputDirExists: false };
    }
    const result = await callApi('getSettings', []);
    if (result && typeof result.outputDir === 'string') {
      return result;
    }
    return { outputDir: '', outputDirExists: false };
  }

  async function setOutputDir(path) {
    if (!(await bridgeUsable())) {
      await delay(20);
      return { ok: true, outputDir: path || '' };
    }
    return callApi('setOutputDir', [path || '']);
  }

  async function openOutputDir(path) {
    if (hasBridge()) {
      return callApi('openOutputDir', [{ path }]);
    }
    // Mock implementation
    await delay(50);
    if (path && path.startsWith('[Dev Mode]')) {
      console.log('Dev mode: Cannot open output directory in browser');
      return { code: 'DEV_MODE', message: 'Open output folder only works in native app' };
    }
    console.log('Mock: Opening output directory:', path);
    return { opened: true };
  }

  // Listen for dropped-file paths pushed from Python (flux-dropped-paths
  // CustomEvents; see FluxAPI.attach_drop_listener). The subscription lives
  // for the page lifetime - drops are a repeating user action, so there is
  // nothing to unsubscribe from. `handler` receives the delivered file list
  // ([{name, path, size}, ...]) or an empty array.
  function onDroppedPaths(handler) {
    window.addEventListener('flux-dropped-paths', (e) => {
      handler(e.detail && Array.isArray(e.detail.files) ? e.detail.files : []);
    });
  }

  // `maxEdge` bounds the longest edge of the returned image (Python default is
  // a thumbnail size); rows pass nothing, the fullscreen modal asks for a
  // larger one. Without it every row would pull a full-resolution image across
  // the bridge at once, just to paint a 64x64 box.
  async function getFilePreview(path, options = {}) {
    if (hasBridge()) {
      return callApi('getFilePreview', [{ path, ...options }]);
    }
    // Mock implementation - can't read local files in browser
    await delay(50);
    return { code: 'DEV_MODE', message: 'Preview only works in native app' };
  }

  // --- In-app update API --------------------------------------------------
  // These wait for bridgeReady before touching the bridge, unlike the
  // conversion calls: they run at startup, regularly *before*
  // window.pywebview.api has been injected, and hasBridge() would then read
  // as "browser mode" for a native app that is merely not ready yet. In a
  // plain browser they resolve to null, which App renders as "no update".
  async function checkForUpdate() {
    if (!(await bridgeUsable())) return null;
    return callApi('checkForUpdate', []);
  }

  async function downloadUpdate() {
    if (!(await bridgeUsable())) return null;
    return callApi('downloadUpdate', []);
  }

  async function installUpdate() {
    if (!(await bridgeUsable())) return null;
    return callApi('installUpdate', []);
  }

  // Progress and terminal phases pushed from Python as flux-update-progress
  // CustomEvents ({phase: 'downloading'|'downloaded'|'error', ...}). The
  // subscription lives for the page lifetime - one download per launch, and
  // the listener must exist before downloadUpdate() is ever called.
  function onUpdateProgress(handler) {
    window.addEventListener('flux-update-progress', (e) => {
      handler(e.detail && typeof e.detail === 'object' ? e.detail : {});
    });
  }

  return {
    convert,
    getProgress,
    cancel,
    getSupportedFormats,
    fallbackFormats: mockSupportedFormats,
    pickFiles,
    pickOutputDir,
    openOutputDir,
    getSettings,
    setOutputDir,
    onDroppedPaths,
    getFilePreview,
    isNative,
    normalizeDirPath,
    checkForUpdate,
    downloadUpdate,
    installUpdate,
    onUpdateProgress,
  };
};