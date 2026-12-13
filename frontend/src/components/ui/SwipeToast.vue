<script setup>
import { Cancel01Icon } from '@hugeicons/core-free-icons';
import { HugeiconsIcon } from '@hugeicons/vue';
import { animate, motionValue, useReducedMotion } from 'motion-v';
import { computed, onMounted, onUnmounted, ref, useSlots, watch } from 'vue';
import { usePreferencesStore } from '../../stores/preferencesStore';

const EASE_OUT = [0.23, 1, 0.32, 1];
const FLICK = 0.11;
const DEAD_ZONE = 3;
const RESIST_PX = 24;
const COLLAPSE_MS = 200;
const EXIT = 0.7;
const BURN = [{ transform: 'scaleX(1)' }, { transform: 'scaleX(0)' }];

const THEMES = {
  dark: {
    background: 'var(--bg-card, #141416)',
    color: 'var(--text-main, #fafafa)',
    secondaryColor: 'var(--text-secondary, #a1a1aa)',
    fuseColor: 'var(--status-approval, #eab308)',
    borderColor: 'var(--border-card, rgba(255, 255, 255, 0.13))',
  },
  light: {
    background: 'var(--bg-card, #ffffff)',
    color: 'var(--text-main, #09090b)',
    secondaryColor: 'var(--text-secondary, #52525b)',
    fuseColor: 'var(--status-approval, #a16207)',
    borderColor: 'var(--border-card, rgba(24, 24, 27, 0.13))',
  },
};

const rubberband = (over, dim, c = 0.55) => (over * dim * c) / (dim + c * Math.abs(over));
const velocityOf = (hist) => {
  if (hist.length < 2) return 0;
  const [t0, y0] = hist[0];
  const [t1, y1] = hist[hist.length - 1];
  return performance.now() - t1 > 100 ? 0 : (y1 - y0) / Math.max(1, t1 - t0);
};

const props = defineProps({
  title: {
    type: String,
    default: '工单通知',
  },
  description: {
    type: String,
    default: '',
  },
  actionLabel: {
    type: String,
    default: '',
  },
  open: {
    type: Boolean,
    default: true,
  },
  theme: {
    type: String,
    default: 'auto',
    validator: (v) => ['auto', 'dark', 'light'].includes(v),
  },
  background: {
    type: String,
    default: undefined,
  },
  color: {
    type: String,
    default: undefined,
  },
  fuseColor: {
    type: String,
    default: undefined,
  },
  width: {
    type: Number,
    default: 356,
  },
  radius: {
    type: Number,
    default: 12,
  },
  slideMs: {
    type: Number,
    default: 360,
  },
  settleBounce: {
    type: Number,
    default: 0.2,
  },
  swipeDistance: {
    type: Number,
    default: 40,
  },
  duration: {
    type: Number,
    default: 4000,
  },
  fuse: {
    type: String,
    default: 'bottom',
    validator: (v) => ['bottom', 'top', 'none'].includes(v),
  },
  pauseOnHover: {
    type: Boolean,
    default: true,
  },
  closeButton: {
    type: Boolean,
    default: false,
  },
  inline: {
    type: Boolean,
    default: false,
  },
  dismissible: {
    type: Boolean,
    default: true,
  },
  className: {
    type: String,
    default: '',
  },
});

const emit = defineEmits(['action', 'close']);

const preferencesStore = usePreferencesStore();
const slots = useSlots();
const reduce = useReducedMotion();
const phase = ref('open');
const instant = ref(false);
const mounted = ref(false);
const cardRef = ref(null);
const fuseRef = ref(null);

const resolvedTheme = computed(() => {
  if (props.theme === 'dark' || props.theme === 'light') return props.theme;
  return preferencesStore.isDark ? 'dark' : 'light';
});
const palette = computed(() => THEMES[resolvedTheme.value] || THEMES.dark);

let anim = null;
let drag = null;
const flags = { hover: false, interacting: false, focus: false, hidden: false };
let lastInput = 'pointer';
let pendingClose = null;
let closeTimer = undefined;
let leaving = false;
let frame = 0;
const offs = [];

const refsReady = ref(false);
const y = motionValue(0);
const fade = motionValue(1);

const syncFuse = () => {
  const a = anim;
  if (!a) return;
  if (flags.hover || flags.interacting || flags.focus || flags.hidden) a.pause();
  else if (a.playState === 'paused') a.play();
};
const finish = (why) => {
  phase.value = 'gone';
  leaving = false;
  if (props.inline) closeTimer = setTimeout(() => emit('close', why), COLLAPSE_MS);
  else emit('close', why);
};
const close = (why) => {
  if (phase.value !== 'open' || leaving) return;
  if (drag) {
    pendingClose = why;
    return;
  }
  anim?.pause();
  const now = why === 'escape' || ((why === 'action' || why === 'close') && lastInput === 'keyboard');
  instant.value = now;
  phase.value = 'closing';
  clearTimeout(closeTimer);
  closeTimer = setTimeout(() => finish(why), now ? 0 : props.slideMs * EXIT + 60);
};
const rescue = () => {
  clearTimeout(closeTimer);
  instant.value = false;
  y.set(0);
  fade.set(1);
  phase.value = 'open';
};

watch(
  () => props.open,
  (open) => {
    if (!open) close('programmatic');
    else if (phase.value !== 'open') rescue();
  },
  { immediate: true }
);
watch(
  [phase, () => props.duration, refsReady],
  (_v, _o, onCleanup) => {
    if (phase.value !== 'open' || props.duration <= 0 || !fuseRef.value || typeof fuseRef.value.animate !== 'function') {
      return;
    }
    anim?.cancel();
    const a = fuseRef.value.animate(BURN, { duration: props.duration, easing: 'linear', fill: 'forwards' });
    a.onfinish = () => close('timeout');
    anim = a;
    syncFuse();
    onCleanup(() => {
      a.onfinish = null;
      a.pause();
    });
  },
  { flush: 'post' }
);
watch(
  () => props.pauseOnHover,
  (on) => {
    if (!on) {
      flags.hover = false;
      syncFuse();
    }
  }
);

onMounted(() => {
  refsReady.value = true;
  if (typeof window !== 'undefined') {
    frame = requestAnimationFrame(() => {
      mounted.value = true;
    });
  } else {
    mounted.value = true;
  }
  offs.push(
    y.on('change', (v) => {
      if (cardRef.value) cardRef.value.style.transform = `translateY(${v}px)`;
    }),
    fade.on('change', (v) => {
      if (cardRef.value) cardRef.value.style.opacity = String(v);
    })
  );
  const onVisibility = () => {
    flags.hidden = document.hidden;
    syncFuse();
  };
  document.addEventListener('visibilitychange', onVisibility);
  offs.push(() => document.removeEventListener('visibilitychange', onVisibility));
});
onUnmounted(() => {
  cancelAnimationFrame(frame);
  frame = 0;
  clearTimeout(closeTimer);
  closeTimer = undefined;
  anim?.cancel();
  anim = null;
  drag = null;
  leaving = false;
  offs.forEach((off) => off());
  offs.length = 0;
  y.stop();
  fade.stop();
});

const swipeOut = (dy, v) => {
  anim?.pause();
  leaving = true;
  pendingClose = null;
  if (!reduce.value && cardRef.value) {
    animate(y, dy + cardRef.value.offsetHeight, { type: 'spring', duration: 0.3, bounce: 0, velocity: v * 1000 });
  }
  animate(fade, 0, { duration: 0.2, ease: EASE_OUT }).then(() => finish('swipe'));
};
const onPointerDown = (e) => {
  lastInput = 'pointer';
  if (e.button !== 0 || !props.dismissible || drag || leaving || e.target?.closest?.('button')) return;
  if (phase.value === 'closing') rescue();
  try {
    cardRef.value?.setPointerCapture(e.pointerId);
  } catch {
    // capture unavailable
  }
  y.stop();
  drag = { id: e.pointerId, startY: e.clientY, grab: null, moved: false, hist: [[performance.now(), y.get()]] };
  flags.interacting = true;
  syncFuse();
};
const onPointerMove = (e) => {
  const d = drag;
  if (!d || d.id !== e.pointerId) return;
  if (d.grab === null) {
    if (Math.abs(e.clientY - d.startY) < DEAD_ZONE) return;
    d.grab = e.clientY - y.get();
    if (cardRef.value) cardRef.value.dataset.swiping = '';
  }
  const raw = e.clientY - d.grab;
  const next = raw >= 0 ? raw : rubberband(raw, RESIST_PX);
  y.set(next);
  d.moved = true;
  d.hist.push([performance.now(), next]);
  if (d.hist.length > 4) d.hist.shift();
};
const onPointerUp = (e) => {
  const d = drag;
  if (!d || d.id !== e.pointerId) return;
  drag = null;
  if (cardRef.value) delete cardRef.value.dataset.swiping;
  try {
    cardRef.value?.releasePointerCapture(e.pointerId);
  } catch {
    // already released
  }
  flags.interacting = false;
  const dy = y.get();
  const v = velocityOf(d.hist);
  if (dy > 0 && (v > FLICK || (dy >= props.swipeDistance && v >= 0))) {
    swipeOut(dy, v);
    return;
  }
  if (d.moved) {
    animate(
      y,
      0,
      reduce.value
        ? { duration: 0.2, ease: EASE_OUT }
        : { type: 'spring', duration: 0.5, bounce: props.settleBounce, velocity: v * 1000 }
    );
  }
  const queued = pendingClose;
  pendingClose = null;
  if (queued) close(queued);
  else syncFuse();
};
const onPointerEnter = (e) => {
  if (props.pauseOnHover && e.pointerType === 'mouse') {
    flags.hover = true;
    syncFuse();
  }
};
const onPointerLeave = (e) => {
  if (e.pointerType === 'mouse') {
    flags.hover = false;
    syncFuse();
  }
};
const onFocusIn = () => {
  flags.focus = true;
  syncFuse();
};
const onFocusOut = (e) => {
  if (!e.currentTarget?.contains(e.relatedTarget)) {
    flags.focus = false;
    syncFuse();
  }
};
const onKeyDown = (e) => {
  if (e.key === 'Enter' || e.key === ' ') lastInput = 'keyboard';
  if (e.key === 'Escape' && props.dismissible) {
    e.stopPropagation();
    close('escape');
  }
};
const onAction = () => {
  emit('action');
  close('action');
};

const rootStyle = computed(() => ({
  '--st-bg': props.background || palette.value.background,
  '--st-ink': props.color || palette.value.color,
  '--st-sub': props.color ? 'color-mix(in srgb, var(--st-ink) 74%, transparent)' : palette.value.secondaryColor,
  '--st-fuse': props.fuseColor || palette.value.fuseColor,
  '--st-border': palette.value.borderColor,
  '--st-w': `${props.width}px`,
  '--st-radius': `${props.radius}px`,
  '--st-slide': `${props.slideMs}ms`,
  '--st-gap': '8px',
}));
</script>

<template>
  <div
    class="group pointer-events-auto data-[inline=false]:right-6 max-[600px]:data-[inline=false]:right-4 data-[inline=false]:bottom-[calc(24px+env(safe-area-inset-bottom,0px))] max-[600px]:data-[inline=false]:bottom-[calc(16px+env(safe-area-inset-bottom,0px))] data-[inline=false]:z-[80] data-[inline=false]:fixed grid w-[min(var(--st-w),100%)] max-[600px]:data-[inline=false]:w-[min(var(--st-w),calc(100vw-32px))] data-[inline=false]:w-[min(var(--st-w),calc(100vw-48px))] text-[13px] leading-normal [grid-template-rows:1fr] [color:var(--st-ink)] data-[inline=true]:[transition:grid-template-rows_var(--st-slide)_cubic-bezier(0.23,1,0.32,1)] data-[inline=true]:data-[mounted=false]:[grid-template-rows:0fr] data-[inline=true]:data-[phase=closing]:[grid-template-rows:0fr] data-[inline=true]:data-[phase=gone]:[grid-template-rows:0fr] data-[inline=true]:data-[phase=closing]:[transition-duration:calc(var(--st-slide)*0.7)] data-[inline=true]:data-[phase=gone]:[transition-duration:200ms]"
    :class="className"
    :data-phase="phase"
    :data-inline="inline ? 'true' : 'false'"
    :data-fuse="duration > 0 ? fuse : 'none'"
    :data-dismissible="dismissible ? 'true' : 'false'"
    :data-instant="instant ? '' : undefined"
    :data-mounted="mounted ? 'true' : 'false'"
    :style="rootStyle"
  >
    <div class="min-h-0">
      <div
        class="group-data-[phase=gone]:invisible opacity-100 group-data-[mounted=false]:opacity-0 group-data-[phase=closing]:opacity-0 group-data-[phase=gone]:opacity-0 group-data-[inline=true]:mt-[var(--st-gap)] [transform:translateY(0)] [transition:transform_var(--st-slide)_cubic-bezier(0.23,1,0.32,1),opacity_calc(var(--st-slide)*0.6)_ease] group-data-[mounted=false]:[transform:translateY(100%)] group-data-[phase=closing]:[transform:translateY(100%)] group-data-[phase=closing]:[transition:transform_calc(var(--st-slide)*0.7)_cubic-bezier(0.23,1,0.32,1),opacity_calc(var(--st-slide)*0.5)_ease] group-data-[phase=gone]:[transform:translateY(100%)] group-data-[instant]:[transition-duration:0s] motion-reduce:![transform:none] motion-reduce:[transition:opacity_200ms_ease]"
      >
        <div
          ref="cardRef"
          class="relative flex items-center gap-2.5 shadow-[0_2px_8px_rgba(0,0,0,0.08),0_12px_28px_rgba(0,0,0,0.16)] p-3.5 outline-none overflow-hidden [-webkit-touch-callout:none] touch-none group-data-[dismissible=false]:touch-auto cursor-grab data-[swiping]:cursor-grabbing group-data-[dismissible=false]:cursor-default select-none [-webkit-tap-highlight-color:transparent] [background:var(--st-bg)] [border:1px_solid_var(--st-border)] [border-radius:var(--st-radius)]"
          role="status"
          aria-live="polite"
          aria-atomic="true"
          tabindex="0"
          @pointerdown="onPointerDown"
          @pointermove="onPointerMove"
          @pointerup="onPointerUp"
          @pointercancel="onPointerUp"
          @pointerenter="onPointerEnter"
          @pointerleave="onPointerLeave"
          @focusin="onFocusIn"
          @focusout="onFocusOut"
          @keydown="onKeyDown"
        >
          <span
            v-if="slots.icon"
            class="inline-flex flex-none w-[18px] [&_svg]:w-full h-[18px] [&_svg]:h-full"
            aria-hidden="true"
          >
            <slot name="icon" />
          </span>
          <span class="flex flex-col flex-auto gap-0.5 min-w-0">
            <span class="font-semibold text-[13px] leading-snug truncate">{{ title }}</span>
            <span
              v-if="description"
              class="font-normal text-[12px] leading-[1.4] line-clamp-2 [color:var(--st-sub)]"
            >
              {{ description }}
            </span>
          </span>
          <button
            v-if="actionLabel"
            type="button"
            class="flex-none [@media(hover:hover)_and_(pointer:fine)]:hover:opacity-[0.88] px-2.5 border-0 rounded-md outline-none h-7 font-medium text-xs touch-manipulation cursor-pointer [-webkit-tap-highlight-color:transparent] [background:var(--st-ink)] [color:var(--st-bg)] [font-family:inherit] [transition:transform_160ms_cubic-bezier(0.23,1,0.32,1),opacity_160ms_ease] active:[transform:scale(0.97)] motion-reduce:active:![transform:none]"
            @click="onAction"
          >
            {{ actionLabel }}
          </button>
          <button
            v-if="closeButton"
            type="button"
            class="before:absolute relative before:-inset-2 flex-none place-items-center grid bg-transparent border-0 rounded-md outline-none w-6 h-6 text-inherit before:content-[''] touch-manipulation cursor-pointer [-webkit-tap-highlight-color:transparent] [font-family:inherit] [transition:transform_160ms_cubic-bezier(0.23,1,0.32,1),background-color_160ms_ease] active:[transform:scale(0.97)] motion-reduce:active:![transform:none] [@media(hover:hover)_and_(pointer:fine)]:hover:[background:color-mix(in_srgb,var(--st-ink)_10%,transparent)]"
            aria-label="关闭通知"
            @click="close('close')"
          >
            <HugeiconsIcon :icon="Cancel01Icon" :size="12" :stroke-width="2.5" />
          </button>
          <i
            ref="fuseRef"
            class="group-data-[fuse=top]:top-0 right-0 bottom-0 group-data-[fuse=top]:bottom-auto left-0 absolute group-data-[fuse=none]:opacity-0 h-0.5 origin-left pointer-events-none [background:linear-gradient(90deg,transparent_0%,color-mix(in_srgb,var(--st-fuse)_18%,transparent)_9%,color-mix(in_srgb,var(--st-fuse)_50%,transparent)_18%,color-mix(in_srgb,var(--st-fuse)_84%,transparent)_28%,var(--st-fuse)_38%,var(--st-fuse)_62%,color-mix(in_srgb,var(--st-fuse)_84%,transparent)_72%,color-mix(in_srgb,var(--st-fuse)_50%,transparent)_82%,color-mix(in_srgb,var(--st-fuse)_18%,transparent)_91%,transparent_100%)]"
            aria-hidden="true"
          />
        </div>
      </div>
    </div>
  </div>
</template>
