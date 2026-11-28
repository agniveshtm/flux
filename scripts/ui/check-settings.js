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

    await page.evaluate(`
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    `);
    await sleep(300);

    const escaped = await page.evaluate(`
      (function(){
        var gear = document.querySelector('header button[aria-label="Settings"]');
        return {
          panel: !!document.querySelector('[role="dialog"]'),
          expanded: gear.getAttribute('aria-expanded'),
          rotating: gear.querySelector('.settings-gear').classList.contains('is-open')
        };
      })()
    `);
    check('Escape closes the screen and settles the gear',
      !escaped.panel && escaped.expanded === 'false' && !escaped.rotating,
      JSON.stringify(escaped));
  } finally {
    page.close();
  }

  finish();
})().catch((error) => {
  console.error('FAILED', error);
  process.exit(1);
});
