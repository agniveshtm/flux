/**
 * Flux Conversion Options Component
 * Codec picker for containers that carry more than one codec, quality slider
 * for lossy targets, dithering toggle for GIF
 *
 * Which controls are shown is decided by the caller from the targets actually
 * selected across the pending rows: offering a GIF-only control while every row
 * targets PNG would be noise, and hiding the quality slider for AVIF - the
 * format most likely to be resized for size - would defeat the point of
 * exposing it. The codec picker follows the same rule one level down: it only
 * appears when the containers in play leave a real choice, so an image row, an
 * audio row, or a build whose ffmpeg carries a single encoder never sees it.
 */
window.Flux = window.Flux || {};
window.Flux.ConversionOptions = {
  name: 'ConversionOptions',
  props: {
    // A null quality means "the format's own default" - see the note on
    // qualityOverride in main.js.
    quality: {
      type: Number,
      default: null,
      validator: (value) => value === null || (value >= 0 && value <= 100),
    },
    // The codec in force and the codecs on offer, both decided by the caller:
    // the list is already the intersection over every pending target, so this
    // component never decides which codecs exist or which one to prefer.
    codec: {
      type: String,
      default: null,
    },
    codecs: {
      type: Array,
      default: () => [],
    },
    dither: {
      type: Boolean,
      default: true,
    },
    showCodec: {
      type: Boolean,
      default: false,
    },
    showQuality: {
      type: Boolean,
      default: false,
    },
    showDither: {
      type: Boolean,
      default: false,
    },
    disabled: {
      type: Boolean,
      default: false,
    },
  },
  emits: ['update:quality', 'update:codec', 'update:dither', 'reset-quality'],
  computed: {
    // The slider always shows a position, so while nothing has been overridden
    // it rests at the same default the encoders use. It reads "Default" rather
    // than a number that is not actually in effect.
    sliderValue() {
      return this.quality === null ? 80 : this.quality;
    },
    qualityLabel() {
      return this.quality === null ? 'Default' : String(this.quality);
    },
  },
  template: `
    <div
      v-if="showCodec || showQuality || showDither"
      class="flex items-center gap-5 px-4 py-2 border-t border-line bg-surface flex-wrap"
    >
      <!-- A segmented row rather than a <select>: WebView2 draws a native
           select as an OS-shaped grey box (the same reason FormatSelect is a
           popover), and the set is at most four short names. -->
      <div v-if="showCodec" class="flex items-center gap-2">
        <span class="text-xs text-muted whitespace-nowrap" id="flux-codec-label">Codec</span>
        <div
          class="flex items-center gap-1 p-0.5 rounded-lg border border-line"
          role="radiogroup"
          aria-labelledby="flux-codec-label"
        >
          <button
            v-for="option in codecs"
            :key="option.value"
            type="button"
            role="radio"
            :aria-checked="option.value === codec"
            class="px-2 py-1 rounded-md text-xs transition-colors duration-150"
            :class="option.value === codec
              ? 'bg-accent text-on-accent font-semibold'
              : 'text-muted hover:text-fg'"
            :disabled="disabled"
            @click="$emit('update:codec', option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </div>

      <div v-if="showQuality" class="flex items-center gap-2">
        <label for="flux-quality" class="text-xs text-muted whitespace-nowrap">Quality</label>
        <input
          id="flux-quality"
          type="range"
          min="0"
          max="100"
          step="5"
          class="input-range w-32"
          :value="sliderValue"
          :disabled="disabled"
          @input="$emit('update:quality', Number($event.target.value))"
        />
        <span class="text-xs text-fg tabular-nums w-14" aria-live="polite">{{ qualityLabel }}</span>
        <button
          v-if="quality !== null"
          type="button"
          class="btn-ghost text-xs px-2 py-1"
          :disabled="disabled"
          @click="$emit('reset-quality')"
        >
          Reset
        </button>
      </div>

      <div v-if="showDither" class="flex items-center gap-2">
        <input
          id="flux-dither"
          type="checkbox"
          class="input-checkbox"
          :checked="dither"
          :disabled="disabled"
          @change="$emit('update:dither', $event.target.checked)"
        />
        <label for="flux-dither" class="text-xs text-muted whitespace-nowrap">
          Dither colours
        </label>
      </div>
    </div>
  `,
};
