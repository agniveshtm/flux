/**
 * Flux Theme Toggle Component
 * Icon-only button that cycles System -> Light -> Dark, keyboard accessible,
 * crimson focus ring
 *
 * The icon shows the *preference*, not the resolved theme: "System" gets a
 * monitor glyph even though the app is currently painting, say, dark. That is
 * the whole point of the third state - the same control has to be able to say
 * "you have not overridden the OS" - so the label spells out both, e.g.
 * "Theme: System (dark). Switch to light."
 */
window.Flux = window.Flux || {};
window.Flux.ThemeToggle = {
  name: 'ThemeToggle',
  props: {
    // What the user chose: 'system' | 'light' | 'dark'.
    preference: {
      type: String,
      required: true,
    },
    // What that currently resolves to: 'light' | 'dark'.
    theme: {
      type: String,
      required: true,
    },
  },
  emits: ['cycle'],
  computed: {
    currentLabel() {
      if (this.preference === 'system') return `System (${this.theme})`;
      return this.preference === 'dark' ? 'Dark' : 'Light';
    },
    nextPreference() {
      const cycle = ['system', 'light', 'dark'];
      const index = cycle.indexOf(this.preference);
      return cycle[(index + 1) % cycle.length];
    },
    nextLabel() {
      return this.nextPreference === 'system'
        ? 'System'
        : (this.nextPreference === 'dark' ? 'Dark' : 'Light');
    },
    label() {
      return `Theme: ${this.currentLabel}. Switch to ${this.nextLabel}.`;
    },
  },
  template: `
    <button
      type="button"
      class="btn-ghost p-2 rounded-lg"
      @click="$emit('cycle')"
      :aria-label="label"
      :title="label"
    >
      <!-- Sun: an explicit Light choice. -->
      <svg
        v-if="preference === 'light'"
        class="w-5 h-5 text-fg transition-opacity duration-200"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 3v1m0 16v1m9-9h-1M4 12H3m15.364 6.364l-.707-.707M6.343 6.343l-.707-.707m12.728 0l-.707.707M6.343 17.657l-.707.707M16 12a4 4 0 11-8 0 4 4 0 018 0z" />
      </svg>
      <!-- Moon: an explicit Dark choice. -->
      <svg
        v-else-if="preference === 'dark'"
        class="w-5 h-5 text-fg transition-opacity duration-200"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M20.354 15.354A9 9 0 018.646 3.646 9.003 9.003 0 0012 21a9.003 9.003 0 008.354-5.646z" />
      </svg>
      <!-- Monitor: following the system. -->
      <svg
        v-else
        class="w-5 h-5 text-fg transition-opacity duration-200"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M4 4h16a1 1 0 011 1v10a1 1 0 01-1 1H4a1 1 0 01-1-1V5a1 1 0 011-1z" />
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 20h6M12 16v4" />
      </svg>
    </button>
  `,
};
