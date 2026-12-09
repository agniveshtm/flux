/**
 * Flux Settings Panel Component
 * An in-app screen over the converter, reached from the header gear. The
 * output folder lives here now; the screen is a container for future options.
 */
window.Flux = window.Flux || {};
window.Flux.SettingsPanel = {
  name: 'SettingsPanel',
  props: {
    outputDir: { type: String, default: '' },
    error: { type: String, default: '' },
    // The same pair the header switcher reads: the choice and its result. Both
    // controls are driven from main.js's single useTheme() call, so neither can
    // drift from the other.
    themePreference: { type: String, default: 'system' },
    theme: { type: String, default: 'light' },
  },
  emits: ['close', 'pick-output-dir', 'clear-output-dir', 'set-theme'],
  mounted() {
    // Focus is trapped in the sheet while it is open (aria-modal promises
    // this), and handed back to whatever opened it - the header gear - when
    // the sheet closes.
    this._previousFocus = document.activeElement;
    document.addEventListener('keydown', this.onKeydown);
    if (this.$refs.closeButton) this.$refs.closeButton.focus();
  },
  beforeUnmount() {
    document.removeEventListener('keydown', this.onKeydown);
    // Hand focus back to the control that opens this screen. The gear is
    // preferred over the remembered element because a programmatic open may
    // never have focused the button.
    const gear = document.querySelector('header button[aria-label="Settings"]');
    const previous = gear || this._previousFocus;
    if (
      previous &&
      typeof previous.focus === 'function' &&
      document.contains(previous)
    ) {
      previous.focus();
    }
    this._previousFocus = null;
  },
  computed: {
    themeOptions() {
      return [
        { value: 'system', label: 'System' },
        { value: 'light', label: 'Light' },
        { value: 'dark', label: 'Dark' },
      ];
    },
    // System alone has a result the label cannot state on its own, so it is
    // spelled out: "following the system, currently dark".
    themeHint() {
      if (this.themePreference === 'system') {
        return `Following the system — currently ${this.theme}.`;
      }
      return `Always ${this.themePreference}.`;
    },
  },
  methods: {
    focusables() {
      if (!this.$refs.sheet) return [];
      return Array.from(
        this.$refs.sheet.querySelectorAll(
          'a[href], button:not([disabled]), input:not([disabled]), ' +
          'select:not([disabled]), textarea:not([disabled]), ' +
          '[tabindex]:not([tabindex="-1"])'
        )
      );
    },
    // role="radio" on the theme pills promises the same keyboard contract the
    // codec picker honours: one tab stop, arrows move the selection.
    handleThemeKeydown(event) {
      const forward = ['ArrowRight', 'ArrowDown'];
      const backward = ['ArrowLeft', 'ArrowUp'];
      if (!forward.includes(event.key) && !backward.includes(event.key)
          && event.key !== 'Home' && event.key !== 'End') {
        return;
      }
      event.preventDefault();
      const group = this.$refs.themeGroup;
      if (!group) return;
      const buttons = Array.from(group.querySelectorAll('[role="radio"]'));
      const index = buttons.indexOf(event.currentTarget);
      if (index < 0) return;
      const last = buttons.length - 1;
      let next;
      if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = last;
      else if (forward.includes(event.key)) next = index === last ? 0 : index + 1;
      else next = index === 0 ? last : index - 1;
      const target = buttons[next];
      target.focus();
      this.$emit('set-theme', target.dataset.value);
    },
    onKeydown(event) {
      if (event.key === 'Escape') {
        this.$emit('close');
        return;
      }
      if (event.key !== 'Tab') return;
      const items = this.focusables();
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      const inside = this.$refs.sheet && this.$refs.sheet.contains(active);
      if (event.shiftKey && (active === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    },
  },
  template: `
    <div class="settings-overlay" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div class="settings-sheet" ref="sheet">
        <div class="settings-header">
          <h2 id="settings-title" class="text-lg font-semibold text-fg">Settings</h2>
          <button
            ref="closeButton"
            type="button"
            class="settings-close"
            @click="$emit('close')"
            aria-label="Close settings"
            title="Close settings"
          >
            <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div class="settings-body scrollbar-thin">
          <section class="settings-section">
            <h3 class="text-sm font-semibold text-fg" id="settings-theme-label">Theme</h3>
            <p class="text-xs text-muted">{{ themeHint }}</p>
            <div
              ref="themeGroup"
              class="flex items-center gap-1 p-0.5 rounded-lg border border-line self-start"
              role="radiogroup"
              aria-labelledby="settings-theme-label"
            >
              <button
                v-for="option in themeOptions"
                :key="option.value"
                type="button"
                role="radio"
                :aria-checked="option.value === themePreference"
                :tabindex="option.value === themePreference ? 0 : -1"
                :data-value="option.value"
                class="px-2.5 py-1 rounded-md text-xs transition-colors duration-150"
                :class="option.value === themePreference
                  ? 'bg-accent text-on-accent font-semibold'
                  : 'text-muted hover:text-fg'"
                @click="$emit('set-theme', option.value)"
                @keydown="handleThemeKeydown"
              >
                {{ option.label }}
              </button>
            </div>
          </section>
          <section class="settings-section">
            <h3 class="text-sm font-semibold text-fg">Output folder</h3>
            <p class="text-xs text-muted">Converted files are saved here.</p>
            <div class="card settings-path-row">
              <svg class="w-4 h-4 text-muted flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z" />
              </svg>
              <span
                class="text-sm text-fg truncate flex-1 min-w-0"
                :title="outputDir || 'No output folder selected'"
              >
                {{ outputDir || 'No output folder selected' }}
              </span>
              <button type="button" class="btn-ghost whitespace-nowrap" @click="$emit('pick-output-dir')">
                Change
              </button>
              <button
                type="button"
                class="btn-ghost whitespace-nowrap"
                :disabled="!outputDir"
                @click="$emit('clear-output-dir')"
              >
                Clear
              </button>
            </div>
            <p v-if="error" class="settings-error text-xs" role="alert">{{ error }}</p>
          </section>
          <p class="text-xs text-muted">More settings will appear here.</p>
        </div>
      </div>
    </div>
  `,
};
