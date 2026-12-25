/**
 * Capture the site's screenshots from the real frontend.
 *
 *   node scripts/ui/capture-screenshots.js
 *
 * Writes docs/screenshots/app-light.png and docs/screenshots/app-dark.png -
 * the pair the generated site shows under "Screenshots", swapped by the site's
 * theme toggle. It drives the same instrumented copy the UI checks use: the
 * shipped frontend with the browser-dev mock bridge, seeded with a few rows so
 * the capture is not an empty drop zone. Re-run it when the app's layout
 * changes; scripts/build-site.py copies whatever is in docs/screenshots/.
 *
 * This is a capture tool, not a check - the UI checks stay the nine
 * check-*.js scripts (and measure.js).
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { instrumentFrontend, openPage, ROOT } = require('./lib');

const OUT = path.join(ROOT, 'docs', 'screenshots');

const settle = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const ROWS = [
  { name: 'holiday-01.jpg', size: 2456789, type: 'image/jpeg', target: 'webp' },
  { name: 'holiday-02.png', size: 1832410, type: 'image/png', target: 'avif' },
  { name: 'clip.mp4', size: 18324112, type: 'video/mp4', target: 'mp4' },
  { name: 'notes.md', size: 4821, type: 'text/markdown', target: 'pdf' },
];

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const page = await openPage({
    url: instrumentFrontend(),
    width: 1180,
    // Tall enough for four queued rows plus the format ring without the file
    // list scrolling: the capture should show a full window, not a clipped one.
    height: 1010,
    settle: 3000,
  });

  try {
    await page.evaluate(`
      (function () {
        var f = window.__flux;
        f.files.value = ${JSON.stringify(ROWS)}.map(function (row, i) {
          return {
            id: 'shot' + i, name: row.name, size: row.size, type: row.type,
            path: 'C:/Users/flux/Pictures/' + row.name, objectUrl: null,
            targetFormat: row.target, status: 'ready', progress: 0
          };
        });
        f.setThemePreference('light');
        return true;
      })()
    `);
    await settle(700);
    await page.screenshot(path.join(OUT, 'app-light.png'));

    await page.evaluate("window.__flux.setThemePreference('dark')");
    await settle(700);
    await page.screenshot(path.join(OUT, 'app-dark.png'));

    if (page.problems.length) {
      console.error('console problems during capture:\n' + page.problems.join('\n'));
      process.exitCode = 1;
    } else {
      console.log('captured docs/screenshots/app-light.png and app-dark.png');
    }
  } finally {
    page.close();
  }
})();
