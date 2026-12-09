/**
 * Flux Theme Composable
 * Three themes - System, Light, Dark - where System follows the OS live.
 */
window.Flux = window.Flux || {};
window.Flux.useTheme = function() {
  const STORAGE_KEY = 'flux-theme';

  // The order one click walks through. 'system' leads because it is the
  // default: from there the first click is the user overriding the OS, and the
  // last click hands the choice back to it.
  const CYCLE = ['system', 'light', 'dark'];

  const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');

  const normalizePreference = (value) =>
    CYCLE.includes(value) ? value : null;

  // Two refs, because a choice and its result are different things: the
  // preference can be "follow the OS" while the result is always light or dark.
  // Collapsing them - as this file used to, keeping only the resolved value -
  // makes "System" inexpressible the moment anything has been stored.
  //
  // No stored value means System, so an untouched install follows the OS
  // exactly as it did before this existed, and `system` is written explicitly
  // once the user picks it.
  const themePreference = Vue.ref(
    normalizePreference(localStorage.getItem(STORAGE_KEY)) || 'system'
  );
  const theme = Vue.ref('light');

  function resolve(preference) {
    if (preference === 'system') return mediaQuery.matches ? 'dark' : 'light';
    return preference;
  }

  function sync() {
    const resolved = resolve(themePreference.value);
    theme.value = resolved;
    // index.html paints this same class from the same stored value before the
    // app loads, which is what prevents a flash of the wrong theme; this keeps
    // the two in step from first render onwards.
    document.documentElement.classList.toggle('dark', resolved === 'dark');
  }

  sync();

  function setThemePreference(value) {
    const next = normalizePreference(value);
    if (!next) return;
    themePreference.value = next;
    localStorage.setItem(STORAGE_KEY, next);
    sync();
  }

  function cycleTheme() {
    const index = CYCLE.indexOf(themePreference.value);
    setThemePreference(CYCLE[(index + 1) % CYCLE.length]);
  }

  // The OS only matters while the preference says so: picking Light or Dark
  // leaves this listener with nothing to do, and picking System resumes it
  // without a reload.
  const handleChange = () => {
    if (themePreference.value === 'system') sync();
  };
  mediaQuery.addEventListener('change', handleChange);

  const cleanup = () => {
    mediaQuery.removeEventListener('change', handleChange);
  };

  return {
    theme,
    themePreference,
    setThemePreference,
    cycleTheme,
    cleanup,
  };
};
