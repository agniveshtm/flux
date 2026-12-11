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
    // 1. A video row with a multi-codec target shows the picker. It opens on
    //    "Default" - the untouched state, which sends no codec at all and so
    //    lets the container pick its own.
    await setRows([{ name: 'a.mp4', type: 'video/mp4', target: 'mp4' }]);
    await settle(400);
    const mp4 = await pills();
    check('the picker appears for a multi-codec container', !!mp4, 'no codec picker rendered');
    check(
      'it lists Default then MP4\'s codecs in the backend order',
      JSON.stringify((mp4 || []).map((pill) => pill.label)) ===
        JSON.stringify(['Default', 'H.264', 'VP9', 'AV1', 'H.265 / HEVC']),
      `rendered ${JSON.stringify(mp4)}`
    );
    check(
      'Default is what an untouched picker shows',
      (mp4 || []).filter((pill) => pill.selected).map((pill) => pill.label).join() === 'Default',
      `selected ${JSON.stringify((mp4 || []).filter((pill) => pill.selected))}`
    );
    check(
      'and Default sends no codec at all',
      await page.evaluate('window.__flux.codecValue.value') === '',
      `codecValue is ${JSON.stringify(await page.evaluate('window.__flux.codecValue.value'))}`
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

    // 3. Two containers in one batch: only the codecs both can carry, and the
    //    untouched state stays Default - which is the whole point. Sending the
    //    intersection's first entry instead would push VP9 into the MP4 rows
    //    and quietly replace their H.264.
    await setRows([
      { name: 'a.mp4', type: 'video/mp4', target: 'mp4' },
      { name: 'b.mov', type: 'video/quicktime', target: 'mov' },
    ]);
    await settle(400);
    const mixed = (await pills() || []).map((pill) => pill.label);
    check(
      'a mixed batch offers the shared codecs only',
      JSON.stringify(mixed) === JSON.stringify(['Default', 'H.264', 'H.265 / HEVC']),
      `offered ${JSON.stringify(mixed)}`
    );
    // AV1 was picked for MP4 alone and is not a MOV codec: the stale pick falls
    // back to Default instead of being sent as-is, or silently becoming H.264.
    check(
      'a pick the new target cannot carry falls back to Default',
      await page.evaluate('window.__flux.codecValue.value') === '',
      `codecValue is ${JSON.stringify(await page.evaluate('window.__flux.codecValue.value'))}`
    );
    check(
      'so an untouched mixed batch keeps every container\'s own default',
      (await pills() || []).filter((pill) => pill.selected).map((pill) => pill.label).join() === 'Default',
      'a shared codec was preselected for the whole batch'
    );

    // 4. The group is one tab stop, and the arrow keys move the selection -
    //    what role="radio" promises and buttons do not do by themselves.
    await setRows([{ name: 'a.mp4', type: 'video/mp4', target: 'mp4' }]);
    await settle(400);
    // The AV1 pick from step 2 is still remembered and applies again now that
    // MP4 is the only target - the same contract as the quality slider.
    check(
      'a remembered pick returns when the targets widen again',
      await page.evaluate('window.__flux.codecValue.value') === 'av1',
      `codecValue is ${JSON.stringify(await page.evaluate('window.__flux.codecValue.value'))}`
    );
    // Reset to Default so the keyboard walk below starts from a known state.
    await page.evaluate(`
      (function(){
        var buttons = document.querySelectorAll(
          '[role=radiogroup][aria-labelledby=flux-codec-label] [role=radio]'
        );
        for (var i = 0; i < buttons.length; i++) {
          if (buttons[i].textContent.trim() === 'Default') { buttons[i].click(); return true; }
        }
        return false;
      })()
    `);
    await settle(300);
    check(
      'clicking Default clears the pick',
      await page.evaluate('window.__flux.codecValue.value') === '',
      `codecValue is ${JSON.stringify(await page.evaluate('window.__flux.codecValue.value'))}`
    );
    check(
      'the radio group is a single tab stop',
      await page.evaluate(`
        (function(){
          var buttons = document.querySelectorAll(
            '[role=radiogroup][aria-labelledby=flux-codec-label] [role=radio]'
          );
          var stops = 0;
          for (var i = 0; i < buttons.length; i++) {
            if (buttons[i].getAttribute('tabindex') === '0') stops++;
          }
          return stops === 1 && buttons.length > 1;
        })()
      `),
      'more than one pill sits in the Tab order'
    );
    await page.evaluate(`
      (function(){
        document.querySelector('[role=radiogroup][aria-labelledby=flux-codec-label] [aria-checked=true]').focus();
        return true;
      })()
    `);
    await page.evaluate(`
      (function(){
        var focused = document.activeElement;
        focused.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
        return true;
      })()
    `);
    await settle(300);
    check(
      'ArrowRight moves to the next codec and selects it',
      await page.evaluate('window.__flux.codecValue.value') === 'h264',
      `codecValue is ${JSON.stringify(await page.evaluate('window.__flux.codecValue.value'))}`
    );
    check(
      'the focus follows the arrow key',
      (await page.evaluate("document.activeElement ? document.activeElement.textContent.trim() : ''")) === 'H.264',
      'the focus stayed on the Default pill'
    );
    await page.evaluate(`
      (function(){
        document.activeElement.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })
        );
        return true;
      })()
    `);
    await settle(300);
    check(
      'ArrowLeft walks back to Default',
      await page.evaluate('window.__flux.codecValue.value') === '',
      `codecValue is ${JSON.stringify(await page.evaluate('window.__flux.codecValue.value'))}`
    );

    // 5. A single-codec container is not a choice: no picker at all.
    await setRows([{ name: 'a.avi', type: 'video/x-msvideo', target: 'avi' }]);
    await settle(400);
    check('a single-codec container hides the picker',
      (await pills()) === null,
      'the picker rendered for AVI, which only carries H.264');

    // 6. Images and audio have no codec dimension whatsoever.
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

    // 6b. The quality slider follows the same rule one level up, and it is the
    //     one place an audio target can lose its only control. Opus takes a
    //     bitrate, so its slider is worth showing; WAV and AIFF are uncompressed
    //     and have nothing to set.
    const sliderVisible = async () => page.evaluate(`
      (function(){
        var slider = document.querySelector('#flux-quality');
        return {
          rendered: !!slider,
          enabled: slider ? !slider.disabled : false,
          shown: window.__flux.showQualityOption.value,
          value: slider ? Number(slider.value) : null,
          rest: window.__flux.defaultQuality.value
        };
      })()
    `);

    await setRows([{ name: 'a.mkv', type: 'video/x-matroska', target: 'opus' }]);
    await settle(400);
    const opus = await sliderVisible();
    check('an Opus-only batch shows the quality slider',
      opus.rendered && opus.shown,
      `slider rendered=${opus.rendered}, shown=${opus.shown}`);
    // The untouched default is 128k, which the slider reaches at its middle -
    // so the thumb has to rest there, or the first touch jumps the bitrate.
    check('...and the thumb rests on the 128 kb/s default',
      opus.rest === 50 && opus.value === 50,
      `rest=${opus.rest}, thumb=${opus.value}`);

    await setRows([{ name: 'a.mkv', type: 'video/x-matroska', target: 'aiff' }]);
    await settle(400);
    const aiff = await sliderVisible();
    check('an AIFF-only batch hides the quality slider',
      !aiff.rendered && !aiff.shown,
      `slider rendered=${aiff.rendered}, shown=${aiff.shown}`);

    await setRows([{ name: 'a.mkv', type: 'video/x-matroska', target: 'wav' }]);
    await settle(400);
    const wav = await sliderVisible();
    check('a WAV-only batch hides the quality slider too',
      !wav.rendered && !wav.shown,
      `slider rendered=${wav.rendered}, shown=${wav.shown}`);

    // 6c. Each encoder's untouched default sits at a different slider position,
    //     so the thumb has to rest per target - the old fixed 80 made the first
    //     touch a jump for every encoder except MP3 and AVIF.
    const restFor = async (target) => {
      await setRows([{ name: 'a.mkv', type: 'video/x-matroska', target }]);
      await settle(350);
      const visible = await sliderVisible();
      return visible.rendered ? visible.rest : null;
    };
    check('the thumb rests at 50 for MP4 (the CRF midpoint)',
      (await restFor('mp4')) === 50,
      'MP4 rested somewhere else');
    check('...at 90 for JPG (Pillow quality default)',
      (await restFor('jpg')) === 90,
      'JPG rested somewhere else');
    check('...at 80 for AVIF',
      (await restFor('avif')) === 80,
      'AVIF rested somewhere else');
    check('...at 28 for WebM (where VP9 reproduces its CRF 32 default)',
      (await restFor('webm')) === 28,
      'WebM rested somewhere else');
    check('AIFF and WAV have no rest position to rest on',
      (await restFor('aiff')) === null && (await restFor('wav')) === null,
      'an uncompressed target showed a slider');

    // 7. While converting, the pills are inert.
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
