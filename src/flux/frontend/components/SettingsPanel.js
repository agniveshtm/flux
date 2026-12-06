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
  },
  emits: ['close', 'pick-output-dir', 'clear-output-dir'],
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
