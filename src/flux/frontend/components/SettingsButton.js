/**
 * Flux Settings Button Component
 * Header gear beside the update bell and theme toggle. The icon rotates a
 * quarter turn while the settings screen is open, like Windows Settings.
 */
window.Flux = window.Flux || {};
window.Flux.SettingsButton = {
  name: 'SettingsButton',
  props: {
    open: { type: Boolean, default: false },
  },
  emits: ['toggle'],
  template: `
    <button
      type="button"
      class="btn-ghost p-2 rounded-lg"
      @click="$emit('toggle')"
      :aria-expanded="open ? 'true' : 'false'"
      aria-label="Settings"
      title="Settings"
    >
      <svg
        class="settings-gear w-5 h-5 text-fg"
        :class="{ 'is-open': open }"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
        <circle cx="12" cy="12" r="3" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" />
      </svg>
    </button>
  `,
};
