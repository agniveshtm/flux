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
    document.addEventListener('keydown', this.onKeydown);
    if (this.$refs.closeButton) this.$refs.closeButton.focus();
  },
  beforeUnmount() {
    document.removeEventListener('keydown', this.onKeydown);
  },
  methods: {
    onKeydown(event) {
      if (event.key === 'Escape') this.$emit('close');
    },
  },
  template: `
    <div class="settings-overlay" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div class="settings-sheet">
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
