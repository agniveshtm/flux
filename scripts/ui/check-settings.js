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
    // popover as sections come and go, and the floor is capped by the viewport
    // so a small window scrolls its body instead of overflowing the overlay.
    const sheet = await page.evaluate(`
      (function(){
        var box = document.querySelector('.settings-sheet');
        if (!box) return null;
        var r = box.getBoundingClientRect();
        return {
          width: Math.round(r.width),
          height: Math.round(r.height),
          viewport: [window.innerWidth, window.innerHeight],
          scrolls: box.scrollHeight > 0 && getComputedStyle(
            box.querySelector('.settings-body')).overflowY === 'auto'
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
    check(
      'a small window scrolls the body rather than the overlay',
      !!sheet && sheet.height <= Math.round(sheet.viewport[1] * 0.85) + 1 && sheet.scrolls,
      `sheet ${sheet ? sheet.height : '?'}px in a ${sheet ? sheet.viewport[1] : '?'}px viewport`
    );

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
