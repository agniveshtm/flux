/**
 * Check the three-state theme: System, Light, Dark.
 *
 *   node scripts/ui/check-theme.js
 *
 * Two things are only true in a real browser: that "System" actually follows
 * prefers-color-scheme (including *while the app is open*, which no static
 * check can see), and that the header switcher and the Settings row are the
 * same state rather than two copies. Both are exercised here by flipping the
 * media query over CDP and watching which control agrees.
 */
'use strict';

const { check, finish, instrumentFrontend, openPage } = require('./lib');

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const setPrefersDark = (page, dark) =>
  page.send('Emulation.setEmulatedMedia', {
    features: [{ name: 'prefers-color-scheme', value: dark ? 'dark' : 'light' }],
  });

const readState = (page) => page.evaluate(`
  (function(){
    var flux = window.__flux || {};
    var button = document.querySelector('header button[aria-label^="Theme:"]');
    var pill = document.querySelector('#settings-theme-label')
      ? document.querySelector('[role=radiogroup][aria-labelledby=settings-theme-label] [aria-checked=true]')
      : null;
    return {
      dark: document.documentElement.classList.contains('dark'),
      preference: flux.themePreference ? flux.themePreference.value : null,
      resolved: flux.theme ? flux.theme.value : null,
      stored: localStorage.getItem('flux-theme'),
      label: button ? button.getAttribute('aria-label') : null,
      monitorIcon: button ? !!button.querySelector('svg') &&
        button.querySelectorAll('svg path').length === 2 : false,
      settingsSelected: pill ? pill.textContent.trim() : null,
      settingsHint: (function(){
        var body = document.querySelector('.settings-body');
        if (!body) return null;
        var lines = body.innerText.split('\\n');
        for (var i = 0; i < lines.length; i++) {
          if (lines[i].indexOf('Following the system') !== -1
              || lines[i].indexOf('Always ') === 0) return lines[i].trim();
        }
        return null;
      })()
    };
  })()
`);

const clickHeaderToggle = async (page) => {
  await page.evaluate(`document.querySelector('header button[aria-label^="Theme:"]').click()`);
  await sleep(250);
};

const openSettings = async (page) => {
  await page.evaluate(`document.querySelector('header button[aria-label="Settings"]').click()`);
  await sleep(400);
};

const clickSettingsTheme = async (page, label) => {
  await page.evaluate(`
    (function(){
      var buttons = document.querySelectorAll(
        '[role=radiogroup][aria-labelledby=settings-theme-label] [role=radio]'
      );
      for (var i = 0; i < buttons.length; i++) {
        if (buttons[i].textContent.trim() === ${JSON.stringify(label)}) {
          buttons[i].click();
          return true;
        }
      }
      return false;
    })()
  `);
  await sleep(300);
};

(async () => {
  const page = await openPage({ url: instrumentFrontend() });

  try {
    // 1. Fresh profile, nothing stored: System is the default and follows the
    //    browser, which is light here.
    let state = await readState(page);
    check('a fresh install defaults to System',
      state.preference === 'system' && state.stored === null,
      `preference=${state.preference}, stored=${state.stored}`);
    check('System starts from the browser preference',
      state.resolved === 'light' && state.dark === false,
      `resolved=${state.resolved}, dark class=${state.dark}`);
    check('the header switcher labels the state and the next click',
      state.label === 'Theme: System (light). Switch to Light.',
      `label was ${JSON.stringify(state.label)}`);
    check('the system state shows its own icon, not a sun or a moon',
      state.monitorIcon === true,
      'the third icon is missing');

    // 2. The OS flips while the app is open: System follows it, live, without
    //    a reload. This is the behaviour the old two-state toggle could not
    //    express at all once anything was stored.
    await setPrefersDark(page, true);
    await sleep(350);
    state = await readState(page);
    check('System follows a live OS change',
      state.resolved === 'dark' && state.dark === true,
      `resolved=${state.resolved}, dark class=${state.dark}`);
    check('the label reports what System resolved to',
      state.label === 'Theme: System (dark). Switch to Light.',
      `label was ${JSON.stringify(state.label)}`);

    // 3. One click from System: Light, stored explicitly.
    await clickHeaderToggle(page);
    state = await readState(page);
    check('clicking from System picks Light and stores it',
      state.preference === 'light' && state.stored === 'light' && state.dark === false,
      `preference=${state.preference}, stored=${state.stored}, dark=${state.dark}`);
    check('the switcher now offers Dark next',
      state.label === 'Theme: Light. Switch to Dark.',
      `label was ${JSON.stringify(state.label)}`);

    // 4. An explicit choice ignores the OS both ways.
    await setPrefersDark(page, false);
    await sleep(300);
    await setPrefersDark(page, true);
    await sleep(350);
    state = await readState(page);
    check('an explicit Light choice ignores OS changes',
      state.resolved === 'light' && state.dark === false,
      `resolved=${state.resolved}, dark=${state.dark}`);

    // 5. Light -> Dark -> System closes the cycle.
    await clickHeaderToggle(page);
    state = await readState(page);
    check('Light -> Dark',
      state.preference === 'dark' && state.dark === true && state.stored === 'dark',
      `preference=${state.preference}, dark=${state.dark}`);
    check('the switcher offers System after Dark',
      state.label === 'Theme: Dark. Switch to System.',
      `label was ${JSON.stringify(state.label)}`);

    await clickHeaderToggle(page);
    state = await readState(page);
    check('Dark -> System hands the choice back to the OS',
      state.preference === 'system' && state.stored === 'system' && state.dark === true,
      `preference=${state.preference}, stored=${state.stored}, dark=${state.dark}`);

    // 6. The Settings row reads the same state, in the same words.
    await openSettings(page);
    state = await readState(page);
    check('Settings shows the same preference as the header',
      state.settingsSelected === 'System',
      `Settings selected ${JSON.stringify(state.settingsSelected)}`);
    check('Settings reports what System resolves to',
      state.settingsHint === 'Following the system — currently dark.',
      `hint was ${JSON.stringify(state.settingsHint)}`);

    // 7. Changing it in Settings moves the header too, mid-session, with no
    //    event forwarded between them - they read one ref.
    await clickSettingsTheme(page, 'Light');
    state = await readState(page);
    check('a Settings pick moves the header switcher',
      state.preference === 'light'
        && state.label === 'Theme: Light. Switch to Dark.'
        && state.dark === false,
      `preference=${state.preference}, label=${JSON.stringify(state.label)}`);
    check('and it is persisted from the Settings side',
      state.stored === 'light',
      `stored=${state.stored}`);

    // 8. Keyboard: the group is one tab stop and the arrows apply a choice.
    check('the theme group is a single tab stop',
      await page.evaluate(`
        (function(){
          var buttons = document.querySelectorAll(
            '[role=radiogroup][aria-labelledby=settings-theme-label] [role=radio]'
          );
          var stops = 0;
          for (var i = 0; i < buttons.length; i++) {
            if (buttons[i].getAttribute('tabindex') === '0') stops++;
          }
          return stops === 1 && buttons.length === 3;
        })()
      `),
      'more than one theme pill sits in the Tab order');

    await page.evaluate(`
      (function(){
        var selected = document.querySelector(
          '[role=radiogroup][aria-labelledby=settings-theme-label] [aria-checked=true]'
        );
        selected.focus();
        selected.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
        return true;
      })()
    `);
    await sleep(300);
    state = await readState(page);
    check('ArrowRight picks the next theme',
      state.preference === 'dark' && state.dark === true,
      `preference=${state.preference}, dark=${state.dark}`);

    // 9. Header first, Settings second: the other direction of the same claim.
    await page.evaluate(`document.querySelector('button[aria-label="Close settings"]').click()`);
    await sleep(300);
    await clickHeaderToggle(page);
    state = await readState(page);
    check('the header cycles Dark -> System again',
      state.preference === 'system' && state.stored === 'system',
      `preference=${state.preference}, stored=${state.stored}`);

    await openSettings(page);
    state = await readState(page);
    check('Settings follows the header pick',
      state.settingsSelected === 'System',
      `Settings selected ${JSON.stringify(state.settingsSelected)}`);

    // 10. A reload keeps the choice, and the *inline* script paints it before
    //     any app code runs - which is the whole reason theme lives in
    //     localStorage rather than the backend settings file.
    //
    //     Checking the class after the page settles proves nothing: useTheme()
    //     applies the same class on mount, so it would pass even with the
    //     inline script deleted. Instead this probes the class writes
    //     themselves - patched in before any page script runs - and asserts the
    //     dark class arrived while `window.Flux` was still undefined, i.e. from
    //     <head>, and that nothing had to correct it afterwards.
    await clickSettingsTheme(page, 'Dark');
    await sleep(300);
    await setPrefersDark(page, false);
    await sleep(300);
    await page.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `
        (function(){
          var probe = { adds: [], removes: [], toggles: [] };
          window.__early = probe;
          var proto = DOMTokenList.prototype;
          var isRoot = function(list) {
            return document.documentElement && list === document.documentElement.classList;
          };
          var record = function(kind, name, extra) {
            if (name !== 'dark') return;
            probe[kind].push(Object.assign({
              fluxLoaded: typeof window.Flux !== 'undefined'
            }, extra || {}));
          };
          var add = proto.add;
          proto.add = function() {
            if (isRoot(this)) {
              for (var i = 0; i < arguments.length; i++) record('adds', arguments[i]);
            }
            return add.apply(this, arguments);
          };
          var remove = proto.remove;
          proto.remove = function() {
            if (isRoot(this)) {
              for (var i = 0; i < arguments.length; i++) record('removes', arguments[i]);
            }
            return remove.apply(this, arguments);
          };
          var toggle = proto.toggle;
          proto.toggle = function(name, force) {
            if (isRoot(this)) {
              record('toggles', name, {
                force: force === undefined ? null : !!force,
                wasDark: this.contains('dark')
              });
            }
            return toggle.apply(this, arguments);
          };
        })();
      `,
    });
    try {
      await page.evaluate('location.reload()');
    } catch (error) {
      /* the navigation tears the execution context down underneath us */
    }
    await sleep(1800);
    state = await readState(page);
    const early = await page.evaluate('JSON.stringify(window.__early || null)').then(
      (raw) => (raw ? JSON.parse(raw) : null)
    );

    check('an explicit pick survives a reload',
      state.preference === 'dark' && state.stored === 'dark' && state.dark === true,
      `preference=${state.preference}, stored=${state.stored}, dark=${state.dark}`);
    check('the probe observed the document at all',
      !!early && Array.isArray(early.adds),
      `window.__early was ${JSON.stringify(early)}`);
    check('the inline pre-paint script painted dark, before any app code loaded',
      !!early && early.adds.length > 0 && early.adds[0].fluxLoaded === false,
      `adds=${JSON.stringify(early && early.adds)}`);
    check('and nothing had to correct it afterwards',
      !!early && early.removes.length === 0
        && early.toggles.every((entry) => !(entry.force === true && entry.wasDark === false)),
      `removes=${JSON.stringify(early && early.removes)}, toggles=${JSON.stringify(early && early.toggles)}`);
  } finally {
    page.close();
  }

  finish();
})().catch((error) => {
  console.error('FAILED', error);
  process.exit(1);
});
