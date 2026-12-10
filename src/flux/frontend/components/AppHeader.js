/**
 * Flux App Header Component
 * Wordmark on left, settings, update bell and theme toggle on right
 */
window.Flux = window.Flux || {};
window.Flux.AppHeader = {
  name: 'AppHeader',
  components: {
    SettingsButton: window.Flux.SettingsButton,
    ThemeToggle: window.Flux.ThemeToggle,
    UpdateBell: window.Flux.UpdateBell,
  },
  props: {
    // What the user chose ('system' | 'light' | 'dark') and what it resolves
    // to ('light' | 'dark'). The switcher shows the preference and labels the
    // result, so the third state is visible rather than implied.
    theme: {
      type: String,
      required: true,
    },
    themePreference: {
      type: String,
      required: true,
    },
    update: { type: Object, default: null },
    updateBadge: { type: Boolean, default: false },
    updateState: { type: String, default: 'idle' },
    updateProgress: { type: Number, default: 0 },
    updateReceived: { type: Number, default: 0 },
    updateTotal: { type: Number, default: 0 },
    updateError: { type: String, default: '' },
    updateCheckError: { type: String, default: '' },
    isNative: { type: Boolean, default: false },
    settingsOpen: { type: Boolean, default: false },
  },
  emits: [
    'open-settings',
    'cycle-theme',
    'update-check',
    'update-download',
    'update-install',
    'update-dismiss',
    'update-mark-read',
  ],
  template: `
    <header class="h-14 px-4 flex items-center justify-between border-b border-line bg-surface sticky top-0 z-10">
      <div class="flex items-center gap-3">
        <span class="text-xl font-semibold text-accent select-none" aria-label="Flux">Flux</span>
      </div>
      <div class="flex items-center gap-2">
        <SettingsButton
          :open="settingsOpen"
          @toggle="$emit('open-settings')"
        />
        <UpdateBell
          :update="update"
          :badge="updateBadge"
          :state="updateState"
          :progress="updateProgress"
          :received="updateReceived"
          :total="updateTotal"
          :error="updateError"
          :check-error="updateCheckError"
          :is-native="isNative"
          @check="$emit('update-check')"
          @download="$emit('update-download')"
          @install="$emit('update-install')"
          @dismiss="$emit('update-dismiss')"
          @mark-read="$emit('update-mark-read')"
        />
        <ThemeToggle
          :theme="theme"
          :preference="themePreference"
          @cycle="$emit('cycle-theme')"
        />
      </div>
    </header>
  `,
};