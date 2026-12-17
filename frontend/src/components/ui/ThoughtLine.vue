<script setup>
import { computed, defineComponent, h, onMounted, onUnmounted, ref, useSlots, watch } from 'vue';
import { Check, ChevronDown, Sparkles } from 'lucide-vue-next';

const fmt = (ds) =>
  ds < 600
    ? `${(ds / 10).toFixed(1)}s`
    : `${Math.floor(ds / 600)}m ${((ds % 600) / 10).toFixed(1)}s`;

const spoken = (ds) =>
  ds < 600
    ? `${(ds / 10).toFixed(1)} 秒`
    : `${Math.floor(ds / 600)} 分 ${((ds % 600) / 10).toFixed(1)} 秒`;

const props = defineProps({
  label: { type: String, default: '正在思考' },
  doneLabel: { type: String, default: '思考完成' },
  renderLabel: { type: Function, default: undefined },
  glyph: {
    type: String,
    default: 'dot',
    validator: (v) => ['sparkle', 'dot', 'none'].includes(v),
  },
  steps: { type: Array, default: () => [] },
  preview: { type: String, default: '' },
  collapsible: { type: Boolean, default: true },
  collapseOnSettle: { type: Boolean, default: true },
  color: { type: String, default: '' },
  glyphColor: { type: String, default: '' },
  fontSize: { type: Number, default: 13 },
  breathPeriod: { type: Number, default: 1.6 },
  breathDepth: { type: Number, default: 0.45 },
  shimmer: { type: Boolean, default: true },
  shimmerDuration: { type: Number, default: 1.8 },
  settleDuration: { type: Number, default: 350 },
  settleBlur: { type: Number, default: 2 },
  working: { type: Boolean, default: true },
  settleAfter: { type: Number, default: 0 },
  elapsed: { type: Number, default: undefined },
  showTimer: { type: Boolean, default: true },
  className: { type: String, default: '' },
});

const emit = defineEmits(['settle']);

// 'button' would resolve to any globally registered Button component, so create the element tag manually
const HeadTag = defineComponent({
  name: 'ThoughtLineHeadTag',
  props: {
    tag: { type: String, required: true },
  },
  setup(p, { attrs, slots: headSlots }) {
    return () => h(p.tag, attrs, headSlots.default ? headSlots.default() : undefined);
  },
});

const Rendered = defineComponent({
  name: 'ThoughtLineRendered',
  props: {
    fn: { type: Function, required: true },
    text: { type: String, required: true },
    working: { type: Boolean, required: true },
  },
  setup(p) {
    return () => p.fn(p.text, p.working);
  },
});

const slots = useSlots();
const reduce = ref(false);
const autoSettled = ref(false);
const open = ref(true);
const mounted = ref(false);
const hasLocallyTimed = ref(false);

const stackRef = ref(null);
const workRef = ref(null);
const doneRef = ref(null);
const timerRef = ref(null);

const isValidExternalElapsed = (val) =>
  val !== '' &&
  val != null &&
  typeof val !== 'boolean' &&
  Number.isFinite(Number(val)) &&
  Number(val) >= 0;

let ds = isValidExternalElapsed(props.elapsed) ? Math.round(Number(props.elapsed) * 10) : 0;
const timerText = ref(fmt(ds));
let timerIntervalId = null;
let motionQuery = null;
let widthObserver = null;
let widthSyncedOnce = false;
let hasWorked = props.working;

const isWorking = computed(() => props.working && !autoSettled.value);
const doneText = computed(() => props.doneLabel || '思考完成');
const hasTrace = computed(
  () =>
    (Array.isArray(props.steps) && props.steps.length > 0) ||
    Boolean(props.preview) ||
    Boolean(slots.default)
);
const depth = computed(() => (reduce.value ? Math.min(props.breathDepth, 0.2) : props.breathDepth));
const period = computed(() => (reduce.value ? props.breathPeriod * 1.5 : props.breathPeriod));
const trough = computed(() => Math.max(0.25, 1 - depth.value));
const sheen = computed(() => props.shimmer && !reduce.value);
const toggle = computed(() => hasTrace.value && props.collapsible);
const hasGlyph = computed(() => props.glyph !== 'none' || Boolean(slots.glyph));
const hasExternalElapsed = computed(() => isValidExternalElapsed(props.elapsed));
const displayTimer = computed(
  () => props.showTimer && (isWorking.value || hasExternalElapsed.value || hasLocallyTimed.value)
);

const stopTimerLoop = () => {
  if (timerIntervalId !== null) {
    clearInterval(timerIntervalId);
    timerIntervalId = null;
  }
};

const paint = (next) => {
  ds = Math.max(0, next);
  timerText.value = fmt(ds);
};

const syncStackWidth = (animateWidth) => {
  const stack = stackRef.value;
  const active = isWorking.value ? workRef.value : doneRef.value;
  if (!stack || !active) return;

  const measured = Math.ceil(active.getBoundingClientRect().width || active.offsetWidth || 0);
  if (measured <= 0) return;

  const shouldAnimate = Boolean(animateWidth && widthSyncedOnce && !reduce.value);
  if (!shouldAnimate) {
    stack.style.transition = 'none';
    stack.style.width = `${measured}px`;
    void stack.offsetWidth;
    stack.style.transition = '';
  } else {
    stack.style.transition = '';
    stack.style.width = `${measured}px`;
  }
  widthSyncedOnce = true;
};

const updateMotionPreference = (e) => {
  reduce.value = Boolean(e ? e.matches : motionQuery && motionQuery.matches);
};

onMounted(() => {
  mounted.value = true;
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    updateMotionPreference(motionQuery);
    if (typeof motionQuery.addEventListener === 'function') {
      motionQuery.addEventListener('change', updateMotionPreference);
    } else if (typeof motionQuery.addListener === 'function') {
      motionQuery.addListener(updateMotionPreference);
    }
  }
  if (typeof ResizeObserver === 'function') {
    widthObserver = new ResizeObserver(() => syncStackWidth(true));
    if (workRef.value) widthObserver.observe(workRef.value);
    if (doneRef.value) widthObserver.observe(doneRef.value);
  }
});

onUnmounted(() => {
  mounted.value = false;
  stopTimerLoop();
  if (widthObserver) {
    widthObserver.disconnect();
    widthObserver = null;
  }
  if (motionQuery) {
    if (typeof motionQuery.removeEventListener === 'function') {
      motionQuery.removeEventListener('change', updateMotionPreference);
    } else if (typeof motionQuery.removeListener === 'function') {
      motionQuery.removeListener(updateMotionPreference);
    }
    motionQuery = null;
  }
});

watch(
  () => props.working,
  (on, was) => {
    if (on) {
      autoSettled.value = false;
      if (!was && !hasExternalElapsed.value) {
        hasLocallyTimed.value = false;
        paint(0);
      }
    }
  },
  { flush: 'sync' }
);

watch(
  isWorking,
  (working) => {
    if (!working) {
      stopTimerLoop();
    }
  },
  { flush: 'sync' }
);

watch(
  [isWorking, () => props.collapseOnSettle],
  () => {
    if (isWorking.value) open.value = true;
    else if (props.collapseOnSettle) open.value = false;
  },
  { immediate: true }
);

watch(
  [mounted, isWorking, displayTimer, () => props.elapsed, () => props.settleAfter],
  (_v, _o, onCleanup) => {
    stopTimerLoop();
    if (!mounted.value) return;

    if (hasExternalElapsed.value) {
      paint(Math.round(Number(props.elapsed) * 10));
      return;
    }

    if (!isWorking.value) {
      if (hasLocallyTimed.value) {
        paint(ds);
      }
      return;
    }

    hasLocallyTimed.value = true;
    const startedAt = performance.now();
    paint(0);
    timerIntervalId = setInterval(() => {
      if (!mounted.value || !isWorking.value) {
        stopTimerLoop();
        return;
      }
      const now = Math.floor((performance.now() - startedAt) / 100);
      paint(now);
      if (props.settleAfter > 0 && now >= Math.round(props.settleAfter * 10)) {
        autoSettled.value = true;
      }
    }, 100);

    onCleanup(stopTimerLoop);
  },
  { flush: 'post' }
);

watch(
  [mounted, isWorking, () => props.label, doneText, () => props.fontSize, displayTimer],
  () => {
    if (!mounted.value) return;
    syncStackWidth(widthSyncedOnce);
  },
  { flush: 'post' }
);

const announce = ref(props.label);

watch(
  [mounted, isWorking, () => props.label, doneText, displayTimer],
  ([isMounted, working]) => {
    if (working) {
      hasWorked = true;
      announce.value = props.label;
      return;
    }
    announce.value = displayTimer.value ? `${doneText.value} ${spoken(ds)}` : doneText.value;
    if (isMounted && hasWorked) {
      hasWorked = false;
      emit('settle', ds / 10);
    }
  },
  { flush: 'post' }
);

const headAttrs = computed(() => {
  const baseCls =
    'tl-head relative m-0 inline-flex items-center gap-1.5 max-w-full px-2.5 py-1.5 rounded-lg bg-bg-surface border text-text-main text-left whitespace-nowrap outline-none transition-colors duration-150';
  const stateCls = open.value && hasTrace.value ? 'border-border-card' : 'border-border-subtle';
  const interactiveCls = toggle.value
    ? 'cursor-pointer hover:border-border-card focus-visible:border-border-focus'
    : 'cursor-default';
  const cls = `${baseCls} ${stateCls} ${interactiveCls}`;

  if (!props.collapsible) {
    return { class: cls };
  }

  return {
    class: cls,
    type: 'button',
    'data-toggle': toggle.value ? '' : undefined,
    'aria-expanded': toggle.value ? open.value : undefined,
    tabindex: toggle.value ? 0 : -1,
    onClick: () => {
      if (toggle.value) open.value = !open.value;
    },
  };
});

const rootStyle = computed(() => ({
  '--tl-font': `${props.fontSize}px`,
  '--tl-color': props.color || 'var(--text-main)',
  '--tl-glyph': props.glyphColor || props.color || 'var(--text-main)',
  '--tl-settle': `${props.settleDuration}ms`,
  '--tl-blur': `${props.settleBlur}px`,
  '--tl-shimmer': `${props.shimmerDuration}s`,
  '--tl-done': '0.85',
  '--tl-timer': '0.78',
  '--tl-period': `${period.value}s`,
  '--tl-trough': `${trough.value}`,
}));
</script>

<template>
  <div
    class="tl-root flex flex-col items-start max-w-full font-medium leading-[1.2]"
    :class="className"
    :data-working="isWorking ? '' : undefined"
    :data-open="open && hasTrace ? '' : undefined"
    :data-reduced="reduce ? '' : undefined"
    :style="rootStyle"
  >
    <HeadTag :tag="collapsible ? 'button' : 'div'" v-bind="headAttrs">
      <span
        v-if="hasGlyph"
        class="tl-glyph inline-flex items-center justify-center shrink-0 w-[1.1em] h-[1.1em]"
        :data-working="isWorking ? '' : undefined"
        aria-hidden="true"
      >
        <slot name="glyph">
          <Sparkles v-if="glyph === 'sparkle'" class="w-full h-full" :stroke-width="2" />
          <span
            v-else-if="glyph === 'dot'"
            class="tl-dot block rounded-full w-[0.45em] h-[0.45em] bg-current"
            :data-working="isWorking ? '' : undefined"
          />
        </slot>
      </span>

      <span ref="stackRef" class="tl-stack inline-grid items-center" aria-hidden="true">
        <span
          ref="workRef"
          class="tl-state-label tl-state-label--work max-w-[calc(100vw-11rem)] sm:max-w-[380px] truncate"
          :data-active="isWorking ? '' : undefined"
        >
          <span
            class="inline-block max-w-full truncate align-bottom"
            :class="{
              'tl-label-shimmer': isWorking && sheen,
              'tl-label-breath': isWorking && !sheen && !reduce && depth > 0,
            }"
          >
            <Rendered v-if="renderLabel" :fn="renderLabel" :text="label" :working="true" />
            <template v-else>{{ label }}</template>
          </span>
        </span>

        <span
          ref="doneRef"
          class="tl-state-label tl-state-label--done max-w-[calc(100vw-11rem)] sm:max-w-[380px] truncate"
          :data-active="isWorking ? undefined : ''"
        >
          <Rendered v-if="renderLabel" :fn="renderLabel" :text="doneText" :working="false" />
          <template v-else>{{ doneText }}</template>
        </span>
      </span>

      <span v-if="displayTimer || toggle" class="inline-flex items-center gap-1 shrink-0">
        <span
          v-if="displayTimer"
          ref="timerRef"
          class="tl-timer tabular-nums text-[0.92em]"
          :data-done="isWorking ? undefined : ''"
          aria-hidden="true"
        >
          {{ timerText }}
        </span>
        <ChevronDown
          v-if="toggle"
          class="tl-chevron w-3.5 h-3.5 text-text-secondary shrink-0"
          :data-open="open ? '' : undefined"
          aria-hidden="true"
        />
      </span>

      <span class="sr-only" role="status">{{ announce }}</span>
    </HeadTag>

    <div
      v-if="hasTrace"
      class="tl-accordion w-full max-w-xl"
      :data-open="open ? '' : undefined"
      :aria-hidden="!open"
    >
      <div class="min-h-0 overflow-hidden">
        <div class="pt-1.5">
          <div
            class="inline-flex flex-col min-w-[180px] max-w-full p-2.5 rounded-xl bg-bg-surface border border-border-subtle gap-1.5 font-normal text-xs leading-relaxed"
          >
            <!-- Structured Step Trace -->
            <TransitionGroup
              v-if="steps && steps.length > 0"
              name="thought-step"
              tag="div"
              class="flex flex-col gap-1.5"
            >
              <div
                v-for="(text, i) in steps"
                :key="`${i}-${text}`"
                class="flex items-center gap-2"
              >
                <span
                  class="inline-flex items-center justify-center shrink-0 w-3.5 h-3.5"
                  aria-hidden="true"
                >
                  <Check
                    v-if="!isWorking || i < steps.length - 1"
                    class="w-3.5 h-3.5 text-text-secondary"
                    :stroke-width="2.2"
                  />
                  <span
                    v-else
                    class="tl-dot block rounded-full w-1.5 h-1.5 bg-text-main"
                    data-working=""
                  />
                </span>
                <span
                  class="transition-colors duration-200"
                  :class="
                    !isWorking || i < steps.length - 1
                      ? 'text-text-secondary'
                      : 'text-text-main font-medium'
                  "
                >
                  {{ text }}
                </span>
              </div>
            </TransitionGroup>

            <!-- Raw Reasoning Text -->
            <div
              v-if="preview"
              class="text-[11px] leading-relaxed text-text-secondary font-sans whitespace-pre-wrap pl-3 border-l-2 border-border-strong my-0.5 max-h-48 overflow-y-auto min-w-[220px]"
            >
              {{ preview }}
            </div>

            <slot />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.tl-root {
  font-family: inherit;
  font-size: var(--tl-font);
  color: var(--tl-color);
}

.tl-head[data-toggle] {
  -webkit-tap-highlight-color: transparent;
}

.tl-glyph {
  color: var(--tl-glyph);
  opacity: var(--tl-done);
  transition:
    opacity var(--tl-settle) var(--ease-out),
    transform var(--tl-settle) var(--ease-out);
}

.tl-glyph[data-working] {
  opacity: 1;
}

.tl-dot[data-working],
.tl-glyph[data-working] svg {
  animation: thought-line-pulse var(--tl-period) var(--ease-in-out) infinite;
}

.tl-stack {
  padding-block: 3px;
  margin-block: -3px;
  padding-inline: 1px;
  margin-inline: -1px;
  overflow: hidden;
  transition: width var(--tl-settle) var(--ease-out);
}

.tl-state-label {
  grid-area: 1 / 1;
  width: max-content;
  pointer-events: none;
  opacity: 0;
  filter: blur(var(--tl-blur));
  transition:
    opacity var(--tl-settle) var(--ease-out),
    filter var(--tl-settle) var(--ease-out);
}

.tl-state-label[data-active] {
  opacity: 1;
  filter: blur(0);
}

.tl-state-label--done[data-active] {
  opacity: var(--tl-done);
}

.tl-label-shimmer {
  background-clip: text;
  -webkit-background-clip: text;
  color: transparent;
  -webkit-text-fill-color: transparent;
  background-image: linear-gradient(
    100deg,
    color-mix(in srgb, var(--tl-color) 70%, transparent) 30%,
    var(--tl-color) 50%,
    color-mix(in srgb, var(--tl-color) 70%, transparent) 70%
  );
  background-size: 250% 100%;
  background-position: 125% 0;
  animation: thought-line-shimmer var(--tl-shimmer) linear infinite;
}

.tl-label-breath {
  animation: thought-line-pulse var(--tl-period) var(--ease-in-out) infinite;
}

.tl-timer {
  color: var(--tl-color);
  opacity: var(--tl-timer);
  transition: opacity var(--tl-settle) var(--ease-out);
}

.tl-timer[data-done] {
  opacity: var(--tl-done);
}

.tl-chevron {
  transition: transform 200ms var(--ease-out);
}

.tl-chevron[data-open] {
  transform: rotate(180deg);
}

.tl-accordion {
  display: grid;
  grid-template-rows: 0fr;
  opacity: 0;
  transition:
    grid-template-rows var(--tl-settle) var(--ease-out),
    opacity 200ms var(--ease-out);
}

.tl-accordion[data-open] {
  grid-template-rows: 1fr;
  opacity: 1;
}

.thought-step-enter-active {
  transition:
    opacity 220ms var(--ease-out),
    transform 220ms var(--ease-out);
}

.thought-step-leave-active {
  transition:
    opacity 150ms var(--ease-out),
    transform 150ms var(--ease-out);
}

.thought-step-enter-from {
  opacity: 0;
  transform: translateY(6px);
}

.thought-step-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@keyframes thought-line-pulse {
  0%,
  100% {
    opacity: var(--tl-trough, 0.55);
    transform: scale(0.92);
  }
  50% {
    opacity: 1;
    transform: scale(1);
  }
}

@keyframes thought-line-shimmer {
  to {
    background-position: -125% 0;
  }
}

.tl-root[data-reduced] .tl-dot[data-working],
.tl-root[data-reduced] .tl-glyph[data-working] svg,
.tl-root[data-reduced] .tl-label-shimmer,
.tl-root[data-reduced] .tl-label-breath {
  animation: none;
}

.tl-root[data-reduced] .tl-label-shimmer {
  background: none;
  color: var(--tl-color);
  -webkit-text-fill-color: currentColor;
}

.tl-root[data-reduced] .tl-state-label {
  filter: none;
  transition: opacity 150ms var(--ease-out);
}

.tl-root[data-reduced] .tl-stack,
.tl-root[data-reduced] .tl-chevron,
.tl-root[data-reduced] .tl-accordion {
  transition-duration: 0.01ms;
}

.tl-root[data-reduced] .thought-step-enter-active,
.tl-root[data-reduced] .thought-step-leave-active {
  transition: opacity 120ms var(--ease-out);
}

.tl-root[data-reduced] .thought-step-enter-from,
.tl-root[data-reduced] .thought-step-leave-to {
  transform: none;
}

@media (prefers-reduced-motion: reduce) {
  .tl-dot[data-working],
  .tl-glyph[data-working] svg,
  .tl-label-shimmer,
  .tl-label-breath {
    animation: none;
  }

  .tl-label-shimmer {
    background: none;
    color: var(--tl-color);
    -webkit-text-fill-color: currentColor;
  }

  .tl-state-label {
    filter: none;
    transition: opacity 150ms var(--ease-out);
  }

  .tl-stack,
  .tl-chevron,
  .tl-accordion {
    transition-duration: 0.01ms;
  }

  .thought-step-enter-active,
  .thought-step-leave-active {
    transition: opacity 120ms var(--ease-out);
  }

  .thought-step-enter-from,
  .thought-step-leave-to {
    transform: none;
  }
}
</style>
