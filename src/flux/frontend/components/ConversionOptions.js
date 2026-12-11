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
    // Where the thumb rests while nothing is overridden, as a slider value.
    // The caller derives it from the pending targets, because each encoder's
    // untouched default corresponds to a different slider position - a single
    // rest value would make "touching the slider" a jump rather than a step.
    defaultQuality: {
      type: Number,
      default: 50,
      validator: (value) => value >= 0 && value <= 100,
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
    // it rests where the caller puts it - the value that *is* each pending
    // encoder's untouched default. It reads "Default" while it rests there
    // rather than a number that is not actually in effect.
    sliderValue() {
      return this.quality === null ? this.defaultQuality : this.quality;
    },
    qualityLabel() {
      return this.quality === null ? 'Default' : String(this.quality);
    },
  },
  methods: {
    // role="radio" promises arrow-key navigation and a single tab stop, and
    // neither happens by itself on a set of buttons. Without this a keyboard
    // user tabs through every codec (and the Default entry) to reach the
    // slider, and the arrows do nothing.
    handleCodecKeydown(event) {
      const forward = ['ArrowRight', 'ArrowDown'];
      const backward = ['ArrowLeft', 'ArrowUp'];
      if (!forward.includes(event.key) && !backward.includes(event.key)
          && event.key !== 'Home' && event.key !== 'End') {
        return;
      }
      event.preventDefault();
      const group = this.$refs.codecGroup;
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
      this.$emit('update:codec', target.dataset.value || '');
    },
  },
  template: `
    <div
      v-if="showCodec || showQuality || showDither"
      class="flex items-center gap-5 px-4 py-2 border-t border-line bg-surface flex-wrap"
    >
      <!-- A segmented row rather than a <select>: WebView2 draws a native
           select as an OS-shaped grey box (the same reason FormatSelect is a
           popover), and the set is at most five short names. It is a real
           radio group, so it is one tab stop: Tab moves in and out, the arrow
           keys move the selection. -->
      <div v-if="showCodec" class="flex items-center gap-2">
        <span class="text-xs text-muted whitespace-nowrap" id="flux-codec-label">Codec</span>
        <div
          ref="codecGroup"
          class="flex items-center gap-1 p-0.5 rounded-lg border border-line"
          role="radiogroup"
          aria-labelledby="flux-codec-label"
        >
          <button
            v-for="option in codecs"
            :key="option.value || 'default'"
            type="button"
            role="radio"
            :aria-checked="option.value === codec"
            :tabindex="option.value === codec ? 0 : -1"
            :data-value="option.value"
            class="px-2 py-1 rounded-md text-xs transition-colors duration-150"
            :class="option.value === codec
              ? 'bg-accent text-on-accent font-semibold'
              : 'text-muted hover:text-fg'"
            :disabled="disabled"
            @click="$emit('update:codec', option.value)"
            @keydown="handleCodecKeydown"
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
