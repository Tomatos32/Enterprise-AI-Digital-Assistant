<script setup>
import { Notification03Icon, NotificationOff03Icon } from '@hugeicons/core-free-icons';
import { HugeiconsIcon } from '@hugeicons/vue';
import {
  animate,
  motion,
  useMotionValue,
  useReducedMotion,
  useTransform,
} from 'motion-v';
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { usePreferencesStore } from '../../stores/preferencesStore';

const SPRING_UI = { type: 'spring', duration: 0.3, bounce: 0 };
const SEG_EASE = 'cubic-bezier(0.77, 0, 0.175, 1)';
const WARP = 0.6;
const SIZES = {
  sm: [32, 12, 15, 11, 6],
  md: [40, 13, 16, 15, 8],
  lg: [48, 14.5, 18, 19, 9],
};
const WOBBLE = { amplitude: 0.4, passes: 3, duration: 420 };
const BELL_BODY = 'M6 16.5V10a6 6 0 0 1 12 0v6.5l1.6 2.3H4.4L6 16.5z';

const THEMES = {
  dark: {
    color: 'var(--text-secondary, #a1a1aa)',
    background: 'var(--bg-surface, #1c1c1f)',
    onColor: 'var(--action-primary-fg, #09090b)',
    onBackground: 'var(--action-primary-bg, #fafafa)',
    badgeColor: 'var(--status-danger, #ef4444)',
    badgeTextColor: '#ffffff',
    borderColor: 'var(--border-card, rgba(255, 255, 255, 0.13))',
  },
  light: {
    color: 'var(--text-secondary, #52525b)',
    background: 'var(--bg-surface, #f4f4f5)',
    onColor: 'var(--action-primary-fg, #fafafa)',
    onBackground: 'var(--action-primary-bg, #09090b)',
    badgeColor: 'var(--status-danger, #b91c1c)',
    badgeTextColor: '#ffffff',
    borderColor: 'var(--border-card, rgba(24, 24, 27, 0.13))',
  },
};

const passOffset = (k, passes) => 1 - Math.pow(1 - (k + 2 / 3) / (passes + 1), WARP);
const ringKeyframes = (from, amplitude, passes, decay) => {
  const frames = [{ transform: `rotate(${from}deg)`, offset: 0, easing: SEG_EASE }];
  for (let k = 0; k < passes; k++) {
    const angle = amplitude * Math.pow(1 - k / passes, decay) * (k % 2 ? 1 : -1);
    frames.push({ transform: `rotate(${angle.toFixed(2)}deg)`, offset: passOffset(k, passes), easing: SEG_EASE });
  }
  frames.push({ transform: 'rotate(0deg)', offset: 1 });
  return frames;
};
const liveAngle = (el) => {
  const tf = getComputedStyle(el).transform;
  if (!tf || tf === 'none') return 0;
  const m = new DOMMatrix(tf);
  return (Math.atan2(m.b, m.a) * 180) / Math.PI;
};

const props = defineProps({
  offLabel: {
    type: String,
    default: '勿扰',
  },
  onLabel: {
    type: String,
    default: '提醒',
  },
  label: {
    type: String,
    default: undefined,
  },
  showLabel: {
    type: Boolean,
    default: true,
  },
  compact: {
    type: Boolean,
    default: false,
  },
  theme: {
    type: String,
    default: 'auto',
    validator: (v) => ['auto', 'dark', 'light'].includes(v),
  },
  color: {
    type: String,
    default: undefined,
  },
  background: {
    type: String,
    default: undefined,
  },
  onColor: {
    type: String,
    default: undefined,
  },
  onBackground: {
    type: String,
    default: undefined,
  },
  size: {
    type: String,
    default: 'md',
    validator: (v) => ['sm', 'md', 'lg'].includes(v),
  },
  radius: {
    type: Number,
    default: 10,
  },
  ringAmplitude: {
    type: Number,
    default: 17,
  },
  ringPasses: {
    type: Number,
    default: 5,
  },
  ringDecay: {
    type: Number,
    default: 1,
  },
  ringDuration: {
    type: Number,
    default: 820,
  },
  ringPivot: {
    type: Number,
    default: 16,
  },
  crossfadeMs: {
    type: Number,
    default: 200,
  },
  revealBounce: {
    type: Number,
    default: 0,
  },
  count: {
    type: Number,
    default: 0,
  },
  badge: {
    type: Boolean,
    default: true,
  },
  badgeAlways: {
    type: Boolean,
    default: false,
  },
  badgeColor: {
    type: String,
    default: undefined,
  },
  badgeTextColor: {
    type: String,
    default: undefined,
  },
  waves: {
    type: Boolean,
    default: true,
  },
  clapper: {
    type: Boolean,
    default: false,
  },
  pressed: {
    type: Boolean,
    default: undefined,
  },
  defaultPressed: {
    type: Boolean,
    default: false,
  },
  disabled: {
    type: Boolean,
    default: false,
  },
  className: {
    type: String,
    default: '',
  },
});

const emit = defineEmits(['change']);

const preferencesStore = usePreferencesStore();
const inner = ref(props.defaultPressed);
const on = computed(() => (props.pressed !== undefined ? props.pressed : inner.value));
const reduce = useReducedMotion();

const resolvedTheme = computed(() => {
  if (props.theme === 'dark' || props.theme === 'light') return props.theme;
  return preferencesStore.isDark ? 'dark' : 'light';
});
const palette = computed(() => THEMES[resolvedTheme.value] || THEMES.dark);

const rootRef = ref(null);
const glyphRef = ref(null);
const clapperRef = ref(null);
const waveLeft = ref(null);
const waveRight = ref(null);
const offRef = ref(null);
const onRef = ref(null);

let lastInput = 'pointer';
let pending = null;
let spring = null;
let prevCount = props.count;

const sizeValues = computed(() => SIZES[props.size] ?? SIZES.md);
const isCompact = computed(() => props.compact || !props.showLabel);

const t = useMotionValue(on.value ? 1 : 0);
const wOff = useMotionValue(0);
const wOn = useMotionValue(0);
const clip = useTransform([t, wOff, wOn], ([v, a, b]) =>
  isCompact.value ? '0px' : `${Math.max(a, b) - (a + (b - a) * v)}px`
);

let widthObserver = null;

const measureWidths = () => {
  if (!props.showLabel) {
    wOff.set(0);
    wOn.set(0);
    return;
  }
  if (offRef.value) wOff.set(offRef.value.offsetWidth);
  if (onRef.value) wOn.set(onRef.value.offsetWidth);
};

const setupWidthObserver = () => {
  widthObserver?.disconnect();
  widthObserver = null;
  measureWidths();
  if (!props.showLabel || typeof ResizeObserver === 'undefined') return;
  widthObserver = new ResizeObserver(measureWidths);
  if (offRef.value) widthObserver.observe(offRef.value);
  if (onRef.value) widthObserver.observe(onRef.value);
  document.fonts?.ready?.then(measureWidths).catch(() => {});
};

onMounted(() => setupWidthObserver());
onUnmounted(() => {
  widthObserver?.disconnect();
  widthObserver = null;
  spring?.stop();
  spring = null;
  t.stop();
  wOff.stop();
  wOn.stop();
  [glyphRef.value, clapperRef.value, waveLeft.value, waveRight.value].forEach((el) => {
    el?.getAnimations?.().forEach((a) => a.cancel());
  });
});

watch(
  () => [props.offLabel, props.onLabel, props.size, props.showLabel, props.compact],
  () => setupWidthObserver(),
  { flush: 'post' }
);

const swing = (amplitude, passes, duration) => {
  const el = glyphRef.value;
  if (!el || typeof el.animate !== 'function') return;
  el.getAnimations?.().forEach((a) => a.cancel());
  el.animate(ringKeyframes(liveAngle(el), amplitude, passes, props.ringDecay), { duration, easing: 'linear' });
  const c = clapperRef.value;
  if (c && typeof c.animate === 'function') {
    c.getAnimations?.().forEach((a) => a.cancel());
    c.animate(ringKeyframes(liveAngle(c), amplitude * 1.6, passes, props.ringDecay), {
      duration,
      delay: 70,
      easing: 'linear',
    });
  }
  if (!props.waves) return;
  for (let k = 0; k < passes; k++) {
    const side = k % 2 ? waveRight.value : waveLeft.value;
    if (!side || typeof side.animate !== 'function') continue;
    const strength = Math.pow(1 - k / passes, props.ringDecay);
    side.animate(
      [
        { opacity: 0, transform: 'scale(0.55)' },
        { opacity: 0.9 * strength, offset: 0.3 },
        { opacity: 0, transform: 'scale(1.25)' },
      ],
      { duration: 380, delay: passOffset(k, passes) * duration, easing: 'ease-out' }
    );
  }
};

watch(on, () => {
  const pointer = pending === 'pointer' && !reduce.value;
  pending = null;
  spring?.stop();
  if (pointer) spring = animate(t, on.value ? 1 : 0, { ...SPRING_UI, bounce: props.revealBounce });
  else t.jump(on.value ? 1 : 0);
  if (on.value && pointer) swing(props.ringAmplitude, props.ringPasses, props.ringDuration);
});

watch(
  () => props.count,
  () => {
    const was = prevCount;
    prevCount = props.count;
    if (props.count > was && on.value && !reduce.value) {
      swing(props.ringAmplitude * WOBBLE.amplitude, WOBBLE.passes, WOBBLE.duration);
    }
  }
);

const rootElement = () => rootRef.value?.$el || rootRef.value;

const toggle = () => {
  pending = lastInput;
  const wasOn = on.value;
  if (props.pressed === undefined) inner.value = !wasOn;
  emit('change', !wasOn);
};
const press = (e) => {
  lastInput = 'pointer';
  const el = rootElement();
  if (e.button === 0 && !props.disabled && el?.dataset) el.dataset.pressed = '';
};
const release = () => {
  const el = rootElement();
  if (el?.dataset) delete el.dataset.pressed;
};
const key = (e) => {
  if (e.key === 'Enter' || e.key === ' ') lastInput = 'keyboard';
};

const showBadge = computed(
  () => props.badge && props.count > 0 && (props.badgeAlways || on.value)
);
const iconSize = computed(() => sizeValues.value[2]);
const activeBellIcon = computed(() => (on.value ? Notification03Icon : NotificationOff03Icon));

const rootStyle = computed(() => ({
  '--bt-clip': clip,
  '--bt-color': props.color || palette.value.color,
  '--bt-bg': props.background || palette.value.background,
  '--bt-on-color': props.onColor || palette.value.onColor,
  '--bt-on-bg': props.onBackground || palette.value.onBackground,
  '--bt-badge': props.badgeColor || palette.value.badgeColor,
  '--bt-badge-ink': props.badgeTextColor || palette.value.badgeTextColor,
  '--bt-border': palette.value.borderColor,
  '--bt-radius': `${props.radius}px`,
  '--bt-fade': `${props.crossfadeMs}ms`,
  '--bt-pivot': `${props.ringPivot}%`,
  '--bt-h': `${sizeValues.value[0]}px`,
  '--bt-fs': `${sizeValues.value[1]}px`,
  '--bt-icon': `${sizeValues.value[2]}px`,
  '--bt-px': isCompact.value ? '0px' : `${sizeValues.value[3]}px`,
  '--bt-gap': isCompact.value ? '0px' : `${sizeValues.value[4]}px`,
}));
</script>

<template>
  <motion.span
    ref="rootRef"
    class="group inline-grid relative grid-cols-[max-content] data-[disabled]:opacity-55 data-[disabled]:data-[pressed]:[transform:none] data-[pressed]:[transform:scale(0.97)] motion-reduce:data-[pressed]:![transform:none] [-webkit-touch-callout:none] select-none [transition:transform_160ms_cubic-bezier(0.23,1,0.32,1)]"
    :class="className"
    :data-on="on ? 'true' : 'false'"
    :data-compact="isCompact ? 'true' : 'false'"
    :data-disabled="disabled ? '' : undefined"
    :style="rootStyle"
  >
    <button
      type="button"
      class="inline-flex items-center m-0 outline-none font-medium leading-none tracking-[0.01em] whitespace-nowrap touch-manipulation cursor-pointer disabled:cursor-default [-webkit-tap-highlight-color:transparent] [font-family:inherit] [grid-area:1/1] [gap:var(--bt-gap)] [height:var(--bt-h)] group-data-[compact=true]:[width:var(--bt-h)] group-data-[compact=true]:justify-center [padding:0_var(--bt-px)] [border-radius:var(--bt-radius)] [border:1px_solid_var(--bt-border)] [background:var(--bt-bg)] [color:var(--bt-color)] [font-size:var(--bt-fs)] group-data-[compact=false]:[clip-path:inset(0_var(--bt-clip)_0_0_round_var(--bt-radius))] [transition:background-color_var(--bt-fade)_ease,color_var(--bt-fade)_ease,border-color_var(--bt-fade)_ease] group-data-[on=true]:[background:var(--bt-on-bg)] group-data-[on=true]:[color:var(--bt-on-color)] group-data-[on=true]:[border-color:transparent] [@media(hover:hover)_and_(pointer:fine)]:enabled:hover:[background:color-mix(in_srgb,var(--bt-color)_8%,var(--bt-bg))] [@media(hover:hover)_and_(pointer:fine)]:group-data-[on=true]:enabled:hover:[background:color-mix(in_srgb,var(--bt-on-color)_10%,var(--bt-on-bg))]"
      :aria-pressed="on"
      :aria-label="label ?? (on ? onLabel : offLabel)"
      :title="label ?? (on ? onLabel : offLabel)"
      :disabled="disabled"
      @pointerdown="press"
      @pointerup="release"
      @pointercancel="release"
      @pointerleave="release"
      @keydown="key"
      @click.stop="toggle"
    >
      <span class="inline-grid relative flex-none [width:var(--bt-icon)] [height:var(--bt-icon)]" aria-hidden="true">
        <span
          ref="glyphRef"
          class="inline-grid place-items-center [&_svg]:w-full [&_svg]:h-full [grid-area:1/1] [width:var(--bt-icon)] [height:var(--bt-icon)] [transform-origin:50%_var(--bt-pivot)]"
        >
          <svg
            v-if="clapper"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
          >
            <path :d="BELL_BODY" />
            <path d="M12 2.5V4" />
          </svg>
          <slot v-else name="icon">
            <HugeiconsIcon :icon="activeBellIcon" :size="iconSize" :stroke-width="2" />
          </slot>
        </span>
        <span
          v-if="clapper"
          ref="clapperRef"
          class="[&_svg]:block absolute inset-0 [&_svg]:w-full [&_svg]:h-full pointer-events-none [transform-origin:50%_var(--bt-pivot)]"
        >
          <svg viewBox="0 0 24 24">
            <circle cx="12" cy="20.4" r="1.7" fill="currentColor" />
          </svg>
        </span>
        <template v-if="waves">
          <svg
            ref="waveLeft"
            class="-top-[3px] right-[calc(100%-2px)] absolute opacity-0 fill-none stroke-current w-3.5 h-3.5 origin-bottom-right pointer-events-none [stroke-linecap:round] [stroke-width:1.6]"
            viewBox="0 0 14 14"
          >
            <path d="M14 8a6 6 0 0 0-6 6" />
            <path d="M14 4A10 10 0 0 0 4 14" />
          </svg>
          <svg
            ref="waveRight"
            class="-top-[3px] left-[calc(100%-2px)] absolute opacity-0 fill-none stroke-current w-3.5 h-3.5 origin-bottom-left pointer-events-none [stroke-linecap:round] [stroke-width:1.6]"
            viewBox="0 0 14 14"
          >
            <path d="M0 8a6 6 0 0 1 6 6" />
            <path d="M0 4a10 10 0 0 1 10 10" />
          </svg>
        </template>
        <span
          v-if="badge"
          class="-top-1.5 -right-[7px] box-border absolute place-items-center grid opacity-0 data-[show]:opacity-100 px-[3px] rounded-[7px] min-w-3.5 h-3.5 font-semibold text-[9.5px] leading-none pointer-events-none [background:var(--bt-badge)] [color:var(--bt-badge-ink)] [transform:translateY(5px)_scale(0.6)] [transition:transform_180ms_cubic-bezier(0.23,1,0.32,1),opacity_140ms_ease] data-[show]:[transform:translateY(0)_scale(1)] data-[show]:[transition:transform_280ms_cubic-bezier(0.34,1.56,0.64,1),opacity_120ms_ease] motion-reduce:![transform:none] motion-reduce:![transition:opacity_140ms_ease]"
          :data-show="showBadge ? '' : undefined"
        >
          <span
            :key="count"
            class="block opacity-100 [transform:translateY(0)] [transition:opacity_200ms_ease,transform_200ms_cubic-bezier(0.23,1,0.32,1)] motion-reduce:![transform:none] motion-reduce:![transition:opacity_200ms_ease]"
          >
            {{ count > 9 ? '9+' : count }}
          </span>
        </span>
      </span>
      <span v-if="showLabel" class="inline-grid grid-cols-[max-content] h-[18px] leading-[18px]" aria-hidden="true">
        <span
          ref="offRef"
          class="justify-self-start opacity-0 group-data-[on=false]:opacity-100 blur-[2px] motion-reduce:!blur-none group-data-[on=false]:blur-none [grid-area:1/1] [transition:opacity_var(--bt-fade)_ease,filter_var(--bt-fade)_ease] motion-reduce:[transition:opacity_var(--bt-fade)_ease]"
        >
          {{ offLabel }}
        </span>
        <span
          ref="onRef"
          class="justify-self-start opacity-0 group-data-[on=true]:opacity-100 blur-[2px] motion-reduce:!blur-none group-data-[on=true]:blur-none [grid-area:1/1] [transition:opacity_var(--bt-fade)_ease,filter_var(--bt-fade)_ease] motion-reduce:[transition:opacity_var(--bt-fade)_ease]"
        >
          {{ onLabel }}
        </span>
      </span>
    </button>
  </motion.span>
</template>
