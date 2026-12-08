/**
 * Check the codec picker in the conversion options bar.
 *
 *   node scripts/ui/check-codec.js
 *
 * AV1 and HEVC are codecs, not containers: the target stays MP4/WebM/MKV and
 * the codec is a choice inside it. So the picker has to appear only when the
 * pending rows actually leave a choice - never for an image, an audio target,
 * or a build whose ffmpeg carries a single encoder - and a batch that mixes
 * containers may only offer the codecs every one of them can carry.
 */
'use strict';

const { check, finish, instrumentFrontend, openPage } = require('./lib');

(async () => {
  const page = await openPage({ url: instrumentFrontend() });

  const settle = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // Seed one row per scenario; the picker reads the pending targets, so each
  // scenario is "which rows exist right now".
  const setRows = (rows) => page.evaluate(`
    (function(){
      var f = window.__flux;
      f.files.value = ${JSON.stringify(rows)}.map(function(row, i) {
        return {
          id: 'f' + i, name: row.name, size: 1, type: row.type,
          path: 'C:/' + row.name, objectUrl: null,
          targetFormat: row.target, status: 'ready', progress: 0
        };
      });
      return true;
    })()
  `);

  const pills = () => page.evaluate(`
    (function(){
      var group = document.querySelector('[role=radiogroup][aria-labelledby=flux-codec-label]');
      if (!group) return null;
      return Array.prototype.map.call(
        group.querySelectorAll('[role=radio]'),
        function(button) {
          return {
            label: button.textContent.trim(),
            selected: button.getAttribute('aria-checked') === 'true'
          };
        }
      );
    })()
  `);

  try {
    // 1. A video row with a multi-codec target shows the picker, defaulting to
    //    the container's first codec.
    await setRows([{ name: 'a.mp4', type: 'video/mp4', target: 'mp4' }]);
    await settle(400);
    const mp4 = await pills();
    check('the picker appears for a multi-codec container', !!mp4, 'no codec picker rendered');
    check(
      'it lists MP4\'s codecs in the backend order',
      JSON.stringify((mp4 || []).map((pill) => pill.label)) ===
        JSON.stringify(['H.264', 'VP9', 'AV1', 'H.265 / HEVC']),
      `rendered ${JSON.stringify(mp4)}`
    );
    check(
      'the container default is selected',
      (mp4 || []).filter((pill) => pill.selected).map((pill) => pill.label).join() === 'H.264',
      'the default codec is not the selected one'
    );

    // 2. Picking one moves the selection and nothing else.
    await page.evaluate(`
      (function(){
        var group = document.querySelector('[role=radiogroup][aria-labelledby=flux-codec-label]');
        var buttons = group.querySelectorAll('[role=radio]');
        for (var i = 0; i < buttons.length; i++) {
          if (buttons[i].textContent.trim() === 'AV1') { buttons[i].click(); return true; }
        }
        return false;
      })()
    `);
    await settle(300);
    check('a click selects that codec',
      await page.evaluate('window.__flux.codecValue.value') === 'av1',
      `codecValue is ${await page.evaluate('window.__flux.codecValue.value')}`);
    const afterPick = await pills();
    check(
      'only the picked codec is marked selected',
      afterPick.filter((pill) => pill.selected).map((pill) => pill.label).join() === 'AV1',
      `selected ${JSON.stringify(afterPick)}`
    );

    // 3. Two containers in one batch: only the codecs both can carry.
    await setRows([
      { name: 'a.mp4', type: 'video/mp4', target: 'mp4' },
      { name: 'b.mov', type: 'video/quicktime', target: 'mov' },
    ]);
    await settle(400);
    const mixed = (await pills() || []).map((pill) => pill.label);
    check(
      'a mixed batch offers the shared codecs only',
      JSON.stringify(mixed) === JSON.stringify(['H.264', 'H.265 / HEVC']),
      `offered ${JSON.stringify(mixed)}`
    );
    // AV1 was picked for MP4 alone and is not a MOV codec: the stale pick falls
    // back to the container default instead of being sent as-is.
    check(
      'a pick the new target cannot carry falls back to the default',
      await page.evaluate('window.__flux.codecValue.value') === 'h264',
      `codecValue is ${await page.evaluate('window.__flux.codecValue.value')}`
    );

    // 4. A single-codec container is not a choice: no picker at all.
    await setRows([{ name: 'a.avi', type: 'video/x-msvideo', target: 'avi' }]);
    await settle(400);
    check('a single-codec container hides the picker',
      (await pills()) === null,
      'the picker rendered for AVI, which only carries H.264');

    // 5. Images and audio have no codec dimension whatsoever.
    await setRows([{ name: 'a.jpg', type: 'image/jpeg', target: 'png' }]);
    await settle(400);
    check('an image row never shows a codec picker',
      (await pills()) === null && !(await page.evaluate('window.__flux.showCodecOption.value')),
      'the picker rendered for an image target');

    await setRows([{ name: 'a.mkv', type: 'video/x-matroska', target: 'mp3' }]);
    await settle(400);
    check('an audio target never shows a codec picker',
      (await pills()) === null,
      'the picker rendered for an MP3 target');

    // 6. While converting, the pills are inert.
    await setRows([{ name: 'a.mp4', type: 'video/mp4', target: 'mp4' }]);
    await settle(400);
    await page.evaluate('window.__flux.isConverting.value = true');
    await settle(300);
    check('the pills are disabled while converting',
      await page.evaluate(`
        (function(){
          var buttons = document.querySelectorAll(
            '[role=radiogroup][aria-labelledby=flux-codec-label] [role=radio]'
          );
          if (!buttons.length) return false;
          for (var i = 0; i < buttons.length; i++) {
            if (!buttons[i].disabled) return false;
          }
          return true;
        })()
      `),
      'a codec can still be switched mid-conversion');
  } finally {
    page.close();
  }

  finish();
})().catch((error) => {
  console.error('FAILED', error);
  process.exit(1);
});
