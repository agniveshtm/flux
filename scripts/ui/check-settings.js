/**
 * Check the settings entry point and the folder control's new home.
 *
 *   node scripts/ui/check-settings.js
 *
 * Static checks can prove the component templates compile, but only a real
 * browser can prove the gear opens the screen, rotates, and that Escape and
 * Close get us back out - and that the path bar really left the footer.
 */
'use strict';

const { check, finish, instrumentFrontend, openPage } = require('./lib');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

(async () => {
  const page = await openPage({ url: instrumentFrontend() });

  try {
    const initial = await page.evaluate(`
      (function(){
        var gear = document.querySelector('header button[aria-label="Settings"]');
        var footer = document.querySelector('footer');
        return {
          gear: !!gear,
          inHeader: !!gear && !!gear.closest('header'),
          expanded: gear ? gear.getAttribute('aria-expanded') : null,
          footerHasPath: footer ? footer.textContent.indexOf('No output folder selected') !== -1 : false,
          footerHasPicker: footer ? footer.textContent.indexOf('Select output folder') !== -1 : false,
          panelBefore: !!document.querySelector('[role="dialog"]')
        };
      })()
    `);

    check('a gear button sits in the header', initial.gear && initial.inHeader,
      'no button labelled Settings in the header');
    check('the gear starts collapsed', initial.expanded === 'false',
      `aria-expanded was ${initial.expanded}`);
    check('the path bar is gone from the footer',
      !initial.footerHasPath && !initial.footerHasPicker,
      'the footer still shows or offers the output folder');
    check('the settings screen starts closed', !initial.panelBefore,
      'the dialog is present before the gear is clicked');

    await page.evaluate(`document.querySelector('header button[aria-label="Settings"]').click()`);
    await sleep(400);

    const open = await page.evaluate(`
      (function(){
        var gear = document.querySelector('header button[aria-label="Settings"]');
        var icon = gear.querySelector('.settings-gear');
        var panel = document.querySelector('[role="dialog"]');
        var body = panel ? panel.textContent : '';
        return {
          expanded: gear.getAttribute('aria-expanded'),
          rotating: icon.classList.contains('is-open'),
          transform: getComputedStyle(icon).transform,
          title: panel ? panel.querySelector('#settings-title').textContent.trim() : '',
          hasFolder: body.indexOf('Output folder') !== -1,
          emptyState: body.indexOf('No output folder selected') !== -1,
          hasChange: body.indexOf('Change') !== -1,
          focusedClose: document.activeElement
            ? document.activeElement.getAttribute('aria-label') : null
        };
      })()
    `);

    check('the gear opens the screen', open.expanded === 'true' && !!open.title,
      `aria-expanded=${open.expanded}, title=${open.title}`);
    check('the gear rotates while the screen is open',
      open.rotating && open.transform !== 'none' && open.transform !== '',
      `class=${open.rotating}, transform=${open.transform}`);
    check('the output folder lives in settings',
      open.hasFolder && open.emptyState && open.hasChange,
      `folder=${open.hasFolder}, empty=${open.emptyState}, change=${open.hasChange}`);
    check('the close button takes focus', open.focusedClose === 'Close settings',
      `focus went to ${open.focusedClose}`);

    // The sheet has to read as a screen, not a dialog that hugged its one
    // section: a floor width and height keep it from collapsing back to a
    // popover as sections come and go.
    const sheet = await page.evaluate(`
      (function(){
        var box = document.querySelector('.settings-sheet');
        if (!box) return null;
        var r = box.getBoundingClientRect();
        return {
          width: Math.round(r.width),
          height: Math.round(r.height)
        };
      })()
    `);
    check(
      'the settings screen is wide enough to be a screen',
      !!sheet && sheet.width >= 540,
      `the sheet is ${sheet ? sheet.width : 'missing'}px wide`
    );
    check(
      'the sheet keeps a floor height instead of hugging its content',
      !!sheet && sheet.height >= 300,
      `the sheet is ${sheet ? sheet.height : 'missing'}px tall`
    );

    // What happens in a *small* window is a claim about a viewport this page
    // does not have, so shrink to the app's minimum (640x400 in main.py) and
    // measure there. And a body can only be called the scroll container if
    // scrollTop actually moves: `overflow-y: auto` is a declaration, not
    // evidence, and the real content is too short to overflow at any size.
    await page.send('Emulation.setDeviceMetricsOverride', {
      width: 640,
      height: 400,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await sleep(350);
    const small = await page.evaluate(`
      (function(){
        var box = document.querySelector('.settings-sheet');
        var body = document.querySelector('.settings-body');
        if (!box || !body) return null;
        var r = box.getBoundingClientRect();
        var filler = [];
        for (var i = 0; i < 6; i++) {
          var block = document.createElement('div');
          block.style.height = '120px';
          body.appendChild(block);
          filler.push(block);
        }
        body.scrollTop = 0;
        var scrollable = body.scrollHeight > body.clientHeight + 1;
        body.scrollTop = body.scrollHeight;
        // scrollTop moves on an overflow:hidden container too - it stays
        // programmatically scrollable - so the movement alone does not prove
        // the body is the *visible* scroll container. The computed overflow
        // plus the movement together do.
        var scrolled = body.scrollTop > 0;
        var overflowY = getComputedStyle(body).overflowY;
        var result = {
          width: Math.round(r.width),
          height: Math.round(r.height),
          viewport: [window.innerWidth, window.innerHeight],
          insideWidth: r.left >= 0 && r.right <= window.innerWidth + 1,
          insideHeight: r.top >= 0 && r.bottom <= window.innerHeight + 1,
          scrollable: scrollable,
          scrolled: scrolled,
          overflowY: overflowY,
          sheetScrolled: document.querySelector('.settings-overlay').scrollTop
        };
        filler.forEach(function(node) { node.remove(); });
        body.scrollTop = 0;
        return result;
      })()
    `);
    check(
      'the sheet fits inside a minimum-size window',
      !!small && small.insideWidth && small.insideHeight
        && small.height <= Math.round(small.viewport[1] * 0.85) + 1,
      `sheet ${small ? small.width + 'x' + small.height : '?'} in `
        + `${small ? small.viewport.join('x') : '?'}, inside=`
        + `${small ? small.insideWidth + '/' + small.insideHeight : '?'}`
    );
    check(
      'the body is the scroll container when its content overflows',
      !!small && small.scrollable && small.scrolled
        && ['auto', 'scroll'].includes(small.overflowY)
        && small.sheetScrolled === 0,
      `scrollable=${small && small.scrollable}, scrollTop moved=${small && small.scrolled}, `
        + `overflow-y=${small && small.overflowY}, overlay scrolled=${small && small.sheetScrolled}`
    );
    await page.send('Emulation.clearDeviceMetricsOverride');
    await sleep(250);

    // aria-modal promises that the background cannot be reached. With no
    // folder chosen the focusable order is [close, Change] (Clear is
    // disabled), so Shift+Tab from the first and Tab from the last must wrap.
    const trap = await page.evaluate(`
      (function(){
        var sheet = document.querySelector('.settings-sheet');
        var close = sheet.querySelector('button[aria-label="Close settings"]');
        close.focus();
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Tab', shiftKey: true, bubbles: true}));
        var back = document.activeElement;
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Tab', bubbles: true}));
        var forward = document.activeElement;
        return {
          backLabel: back.textContent.trim(),
          forwardLabel: forward.getAttribute('aria-label') || forward.textContent.trim(),
          stayedInside: sheet.contains(back) && sheet.contains(forward)
        };
      })()
    `);
    check(
      'Tab wraps inside the settings screen',
      trap.stayedInside &&
        trap.backLabel === 'Change' &&
        trap.forwardLabel === 'Close settings',
      `Shift+Tab -> ${trap.backLabel}, Tab -> ${trap.forwardLabel}`
    );

    await page.evaluate(`
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    `);
    await sleep(300);

    const escaped = await page.evaluate(`
      (function(){
        var gear = document.querySelector('header button[aria-label="Settings"]');
        var active = document.activeElement;
        return {
          panel: !!document.querySelector('[role="dialog"]'),
          expanded: gear.getAttribute('aria-expanded'),
          rotating: gear.querySelector('.settings-gear').classList.contains('is-open'),
          focus: active ? (active.getAttribute('aria-label') || active.textContent.trim()) : null
        };
      })()
    `);
    check('Escape closes the screen and settles the gear',
      !escaped.panel && escaped.expanded === 'false' && !escaped.rotating,
      JSON.stringify(escaped));
    check('closing returns focus to the gear', escaped.focus === 'Settings',
      `focus went to ${escaped.focus}`);
  } finally {
    page.close();
  }

  finish();
})().catch((error) => {
  console.error('FAILED', error);
  process.exit(1);
});
