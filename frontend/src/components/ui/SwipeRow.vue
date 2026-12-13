<script>
let swipeRowIdSeq = 0;
</script>

<script setup>
import { Delete02Icon } from '@hugeicons/core-free-icons';
import { HugeiconsIcon } from '@hugeicons/vue';
import { animate, motionValue, useReducedMotion } from 'motion-v';
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { usePreferencesStore } from '../../stores/preferencesStore';

const HYST = 10;
const FLICK = 110;
const DECEL = 0.998;
const VMAX = 1500;
const EASE_OUT = [0.23, 1, 0.32, 1];
const SPRING_UI = { type: 'spring', duration: 0.3, bounce: 0 };

const THEMES = {
  dark: {
    rowColor: 'var(--bg-card, #141416)',
    textColor: 'var(--text-main, #fafafa)',
    drawerColor: 'var(--bg-surface, #1c1c1f)',
    actionColor: 'var(--status-success, #22c55e)',
    borderColor: 'var(--border-card, rgba(255, 255, 255, 0.13))',
  },
  light: {
    rowColor: 'var(--bg-card, #ffffff)',
    textColor: 'var(--text-main, #09090b)',
    drawerColor: 'var(--bg-surface, #f4f4f5)',
    actionColor: 'var(--status-success, #15803d)',
    borderColor: 'var(--border-card, rgba(24, 24, 27, 0.13))',
  },
};

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const rubber = (o, dim, c) => (o * dim * c) / (dim + c * Math.abs(o));
const unrubber = (y, dim, c) => (y * dim) / (c * Math.max(1, dim - Math.abs(y)));
const project = (v) => ((v / 1000) * DECEL) / (1 - DECEL);
const velocityOf = (hist) => {
  if (hist.length < 2) return 0;
  const a = hist[0];
  const b = hist[hist.length - 1];
  return ((b[1] - a[1]) / Math.max(1, b[0] - a[0])) * 1000;
};

const resolveCssColor = (raw) => {
  const str = String(raw || '').trim();
  const varMatch = /^var\(\s*(--[^,\s)]+)(?:\s*,\s*([^)]+))?\)$/i.exec(str);
  if (!varMatch) return str;
  const varName = varMatch[1];
  const fallback = varMatch[2]?.trim() || '';
  if (typeof window !== 'undefined' && typeof document !== 'undefined') {
    const computedVal = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    if (computedVal) return computedVal;
  }
  return fallback || str;
};

const onColor = (colorVal, themeName = 'dark') => {
  const rawStr = String(colorVal || '').trim();
  if (rawStr.includes('--action-primary-bg') || rawStr.includes('--brand-primary')) {
    return themeName === 'dark' ? '#09090b' : '#fafafa';
  }
  if (rawStr.includes('--bg-surface') || rawStr.includes('--bg-card') || rawStr.includes('--bg-hover') || rawStr.includes('--bg-main')) {
    return themeName === 'dark' ? '#fafafa' : '#09090b';
  }
  const resolved = resolveCssColor(rawStr);
  const hexMatch = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(resolved);
  if (hexMatch) {
    const h = hexMatch[1].length === 3 ? [...hexMatch[1]].map((ch) => ch + ch).join('') : hexMatch[1];
    const r = parseInt(h.slice(0, 2), 16);
    const g = parseInt(h.slice(2, 4), 16);
    const b = parseInt(h.slice(4, 6), 16);
    return (r * 299 + g * 587 + b * 114) / 1000 >= 150 ? '#09090b' : '#ffffff';
  }
  const rgbMatch = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(resolved);
  if (rgbMatch) {
    const r = Number(rgbMatch[1]);
    const g = Number(rgbMatch[2]);
    const b = Number(rgbMatch[3]);
    return (r * 299 + g * 587 + b * 114) / 1000 >= 150 ? '#09090b' : '#ffffff';
  }
  return '#ffffff';
};

const props = defineProps({
  actions: {
    type: Array,
    default: undefined,
  },
  theme: {
    type: String,
    default: 'auto',
    validator: (v) => ['auto', 'dark', 'light'].includes(v),
  },
  actionColor: {
    type: String,
    default: undefined,
  },
  drawerColor: {
    type: String,
    default: undefined,
  },
  rowColor: {
    type: String,
    default: undefined,
  },
  textColor: {
    type: String,
    default: undefined,
  },
  height: {
    type: Number,
    default: 60,
  },
  radius: {
    type: Number,
    default: 12,
  },
  actionWidth: {
    type: Number,
    default: 80,
  },
  direction: {
    type: String,
    default: 'left',
    validator: (v) => ['left', 'right'].includes(v),
  },
  snapBounce: {
    type: Number,
    default: 0.2,
  },
  resistance: {
    type: Number,
    default: 0.55,
  },
  collapseMs: {
    type: Number,
    default: 200,
  },
  commitAt: {
    type: Number,
    default: 0.58,
  },
  fullSwipe: {
    type: Boolean,
    default: true,
  },
  disabled: {
    type: Boolean,
    default: false,
  },
  open: {
    type: Boolean,
    default: undefined,
  },
  closeOnAction: {
    type: Boolean,
    default: true,
  },
  haptic: {
    type: Boolean,
    default: true,
  },
  label: {
    type: String,
    default: '工单通知项',
  },
  className: {
    type: String,
    default: '',
  },
});

const emit = defineEmits(['openChange', 'action', 'commit']);

const preferencesStore = usePreferencesStore();
const uid = `swipe-row-${++swipeRowIdSeq}`;
const reduce = useReducedMotion();

const resolvedTheme = computed(() => {
  if (props.theme === 'dark' || props.theme === 'light') return props.theme;
  return preferencesStore.isDark ? 'dark' : 'light';
});
const palette = computed(() => THEMES[resolvedTheme.value] || THEMES.dark);

const acts = computed(() => (Array.isArray(props.actions) && props.actions.length > 0 ? props.actions : [{ id: 'dismiss', label: '标为已读' }]));
const s = computed(() => (props.direction === 'left' ? -1 : 1));
const A = computed(() => props.actionWidth);
const n = computed(() => acts.value.length);
const D = computed(() => n.value * A.value);
const c = computed(() => clamp(props.resistance, 0.05, 1));
const primary = computed(() => acts.value[0]);

const openState = ref(false);
const phase = ref('idle');
const say = ref('');
const open = computed(() => (props.open !== undefined ? props.open : openState.value));

const rootRef = ref(null);
const surfaceRef = ref(null);
const railRef = ref(null);
const blockRef = ref(null);
const glyphRef = ref(null);

let w = 340;
let grip = null;
let foldTimer = undefined;
let heading = null;
let unwatch = null;
let observer = null;
let lastDragEndedAt = 0;
const offs = [];

const x = motionValue(0);
const spread = motionValue(0);
const landed = motionValue(0);
const exposed = () => s.value * x.get();
const commitPoint = () => Math.max(props.commitAt * w, D.value + A.value / 2);
const canCommit = () => props.fullSwipe && n.value > 0 && commitPoint() <= w;

const paint = () => {
  const sv = s.value;
  const e = exposed();
  const shift = spread.get() * Math.max(0, e - A.value);
  if (surfaceRef.value) surfaceRef.value.style.transform = `translateX(${x.get()}px)`;
  if (railRef.value) railRef.value.style.transform = `translateX(${-sv * Math.max(0, D.value - e)}px)`;
  if (blockRef.value) blockRef.value.style.transform = `translateX(${sv * shift}px)`;
  if (glyphRef.value) {
    glyphRef.value.style.transform = `translateX(${-sv * landed.get() * (shift - (w - A.value) / 2)}px)`;
  }
};

const map = (raw) => {
  const W = w;
  const cc = c.value;
  const d = D.value;
  if (raw < 0) return rubber(raw, W, cc);
  if (raw <= d) return raw;
  if (!canCommit()) return d + rubber(raw - d, W, cc);
  const C = commitPoint();
  const knee = d + (C - d) / cc;
  return raw <= knee ? d + cc * (raw - d) : C + rubber(raw - knee, W, cc);
};
const inv = (ex) => {
  const W = w;
  const cc = c.value;
  const d = D.value;
  if (ex < 0) return unrubber(ex, W, cc);
  if (ex <= d) return ex;
  if (!canCommit()) return d + unrubber(ex - d, W, cc);
  const C = commitPoint();
  const knee = d + (C - d) / cc;
  return ex <= C ? d + (ex - d) / cc : knee + unrubber(ex - C, W, cc);
};

onMounted(() => {
  const el = rootRef.value;
  if (el) {
    w = el.offsetWidth || w;
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver((entries) => {
        const width = entries[0]?.contentRect.width;
        if (width) w = width;
      });
      observer.observe(el);
    }
  }
  paint();
  offs.push(x.on('change', paint), spread.on('change', paint), landed.on('change', paint));
});
watch([s, A, D], paint, { flush: 'post' });
onUnmounted(() => {
  clearTimeout(foldTimer);
  foldTimer = undefined;
  unwatch?.();
  unwatch = null;
  observer?.disconnect();
  observer = null;
  grip = null;
  offs.forEach((off) => off());
  offs.length = 0;
  x.stop();
  spread.stop();
  landed.stop();
});

const setOpen = (next) => {
  if (next === open.value) return;
  openState.value = next;
  emit('openChange', next);
};
const settle = (target, v = 0) => {
  heading = target;
  const sv = s.value;
  if (reduce.value) {
    animate(x, sv * target, { duration: 0.2, ease: EASE_OUT });
    return;
  }
  const flick = Math.abs(v) >= FLICK;
  animate(
    x,
    sv * target,
    flick
      ? { type: 'spring', duration: 0.4, bounce: props.snapBounce, velocity: sv * clamp(v, -VMAX, VMAX) }
      : { ...SPRING_UI, velocity: sv * v }
  );
};
const setSpread = (on) => {
  if ((spread.get() === 1) === on) return;
  if (reduce.value) spread.set(on ? 1 : 0);
  else animate(spread, on ? 1 : 0, SPRING_UI);
  if (on && primary.value) {
    say.value = `松手执行「${primary.value.label}」`;
    if (props.haptic && grip?.touch) navigator.vibrate?.(8);
  }
};
const commit = (a, viaKey, v = 0) => {
  const leap = a === primary.value;
  const sv = s.value;
  phase.value = 'committing';
  say.value = a.label;
  setOpen(false);
  const fold = () => {
    phase.value = 'collapsing';
    foldTimer = setTimeout(() => {
      emit('commit', a);
      a.onSelect?.();
    }, props.collapseMs);
  };
  if (viaKey || reduce.value) {
    if (leap) {
      spread.set(1);
      landed.set(1);
    }
    if (viaKey) {
      x.set(sv * w);
      fold();
    } else animate(x, sv * w, { duration: 0.2, ease: EASE_OUT }).then(fold);
    return;
  }
  if (leap) {
    if (spread.get() < 1) animate(spread, 1, SPRING_UI);
    animate(landed, 1, SPRING_UI);
  }
  animate(x, sv * w, { ...SPRING_UI, velocity: sv * v }).then(fold);
};

watch(
  [open, D],
  () => {
    if (props.open === undefined || grip || phase.value !== 'idle') return;
    const target = open.value ? D.value : 0;
    if (heading === target) return;
    if (Math.abs(exposed() - target) > 0.5) settle(target);
  },
  { flush: 'post' }
);

const move = (e) => {
  const g = grip;
  if (!g || g.id !== e.pointerId) return;
  const sv = s.value;
  if (g.grab === null) {
    const dx = e.clientX - g.x0;
    const dy = e.clientY - g.y0;
    if (Math.abs(dx) < HYST || Math.abs(dx) < Math.abs(dy)) return;
    g.grab = sv * (g.x0 + Math.sign(dx) * HYST) - inv(exposed());
    g.moved = true;
    rootRef.value?.setAttribute('data-dragging', '');
    try {
      surfaceRef.value?.setPointerCapture(e.pointerId);
    } catch {
      // capture unavailable
    }
  }
  const ex = map(sv * e.clientX - g.grab);
  x.set(sv * ex);
  g.hist.push([performance.now(), ex]);
  if (g.hist.length > 4) g.hist.shift();
  setSpread(canCommit() && ex >= commitPoint());
};
const up = (e) => {
  const g = grip;
  if (!g || g.id !== e.pointerId) return;
  grip = null;
  unwatch?.();
  unwatch = null;
  rootRef.value?.removeAttribute('data-dragging');
  try {
    surfaceRef.value?.releasePointerCapture(e.pointerId);
  } catch {
    // already released
  }
  const ex = exposed();
  const v = velocityOf(g.hist);
  if (!g.moved) {
    if (open.value) {
      setOpen(false);
      settle(0);
    }
    return;
  }
  lastDragEndedAt = performance.now();
  if (primary.value && canCommit() && ex >= commitPoint()) {
    commit(primary.value, false, v);
    return;
  }
  const d = D.value;
  const target = Math.abs(v) >= FLICK ? (v > 0 ? d : 0) : ex + project(v) > d / 2 ? d : 0;
  setSpread(false);
  setOpen(target === d);
  settle(target, v);
};
const watchWindow = () => {
  const onMove = (e) => {
    if (e.isTrusted) move(e);
  };
  const onUp = (e) => {
    if (e.isTrusted) up(e);
  };
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp);
  window.addEventListener('pointercancel', onUp);
  return () => {
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    window.removeEventListener('pointercancel', onUp);
  };
};
const down = (e) => {
  if (props.disabled || n.value === 0 || phase.value !== 'idle' || grip || e.button !== 0) return;
  if (e.target?.closest?.('button, [data-swipe-ignore]')) return;
  x.stop();
  heading = null;
  grip = {
    id: e.pointerId,
    x0: e.clientX,
    y0: e.clientY,
    grab: null,
    moved: false,
    hist: [],
    touch: e.pointerType === 'touch',
  };
  unwatch?.();
  unwatch = watchWindow();
};
const onSurfaceClickCapture = (e) => {
  if (performance.now() - lastDragEndedAt < 180) {
    e.stopPropagation();
    e.preventDefault();
  }
};

const act = (a, e) => {
  if (phase.value !== 'idle') return;
  emit('action', a);
  if (a === primary.value || a.dismiss) {
    commit(a, e.detail === 0);
    return;
  }
  a.onSelect?.();
  if (!props.closeOnAction) return;
  setOpen(false);
  if (e.detail === 0) {
    heading = 0;
    x.set(0);
  } else settle(0);
};
const openNow = () => {
  heading = D.value;
  x.set(s.value * D.value);
  setOpen(true);
  say.value = `已展开 ${n.value} 项操作`;
};
const closeNow = () => {
  heading = 0;
  x.set(0);
  setOpen(false);
};
const onToggleKey = (e) => {
  if (props.disabled || phase.value !== 'idle' || n.value === 0) return;
  const left = s.value < 0;
  const openKey = left ? 'ArrowLeft' : 'ArrowRight';
  const closeKey = left ? 'ArrowRight' : 'ArrowLeft';
  const toggle = e.key === 'Enter' || e.key === ' ';
  if (e.key === openKey || (toggle && !open.value)) {
    e.preventDefault();
    openNow();
  } else if (e.key === closeKey || e.key === 'Escape' || (toggle && open.value)) {
    e.preventDefault();
    closeNow();
  } else if ((e.key === 'Delete' || e.key === 'Backspace') && open.value && primary.value && canCommit()) {
    e.preventDefault();
    commit(primary.value, true);
  }
};
const onToggleClick = (e) => {
  if (e.detail !== 0 || props.disabled || phase.value !== 'idle' || n.value === 0) return;
  if (open.value) closeNow();
  else openNow();
};

const railId = computed(() => `${uid}-rail`);
const secondary = computed(() => acts.value.slice(1));
const resolvedDrawer = computed(() => props.drawerColor || palette.value.drawerColor);
const resolvedAction = computed(() => props.actionColor || palette.value.actionColor);
const secondaryStyle = (a, i) => {
  const bg = a.color ?? resolvedDrawer.value;
  return {
    [s.value < 0 ? 'right' : 'left']: `${(i + 1) * A.value}px`,
    background: bg,
    color: onColor(bg, resolvedTheme.value),
  };
};

const rootStyle = computed(() => ({
  '--sr-h': `${props.height}px`,
  '--sr-r': `${props.radius}px`,
  '--sr-a': `${A.value}px`,
  '--sr-row': props.rowColor || palette.value.rowColor,
  '--sr-text': props.textColor || palette.value.textColor,
  '--sr-border': palette.value.borderColor,
  '--sr-drawer': resolvedDrawer.value,
  '--sr-on-drawer': onColor(resolvedDrawer.value, resolvedTheme.value),
  '--sr-action': resolvedAction.value,
  '--sr-on-action': onColor(resolvedAction.value, resolvedTheme.value),
  '--sr-collapse': `${props.collapseMs}ms`,
}));
</script>

<template>
  <div
    ref="rootRef"
    role="group"
    :aria-label="label"
    class="group relative pointer-events-auto data-[disabled]:opacity-55 data-[phase=collapsing]:opacity-0 data-[phase=collapsing]:!mb-0 data-[phase=collapsing]:!h-0 overflow-hidden data-[disabled]:pointer-events-none [height:var(--sr-h)] [transition:height_var(--sr-collapse)_cubic-bezier(0.23,1,0.32,1),margin-bottom_var(--sr-collapse)_cubic-bezier(0.23,1,0.32,1),opacity_var(--sr-collapse)_cubic-bezier(0.23,1,0.32,1)]"
    :class="className"
    :data-direction="direction"
    :data-open="open ? '' : undefined"
    :data-phase="phase"
    :data-disabled="disabled ? '' : undefined"
    :style="rootStyle"
  >
    <div class="relative overflow-hidden shadow-[0_2px_8px_rgba(0,0,0,0.06)] [height:var(--sr-h)] [border-radius:var(--sr-r)] [border:1px_solid_var(--sr-border)] [background:var(--sr-row)]">
      <div
        :id="railId"
        ref="railRef"
        class="absolute inset-0 [background:var(--sr-drawer)]"
        :inert="!open || undefined"
        :aria-hidden="!open"
      >
        <button
          v-for="(a, i) in secondary"
          :key="a.id"
          type="button"
          class="group/action top-0 absolute after:absolute after:inset-0 place-items-center grid after:bg-white after:opacity-0 [@media(hover:hover)_and_(pointer:fine)]:hover:after:opacity-[0.08] p-0 border-0 outline-none h-full after:content-[''] [-webkit-touch-callout:none] touch-manipulation cursor-pointer after:pointer-events-none select-none [font:inherit] [width:var(--sr-a)] [-webkit-tap-highlight-color:transparent] [@media(hover:hover)_and_(pointer:fine)]:after:[transition:opacity_150ms_ease]"
          :style="secondaryStyle(a, i)"
          @click.stop="act(a, $event)"
        >
          <span
            class="justify-items-center gap-1 grid font-medium text-[11px] leading-none tracking-[0.01em] [transition:transform_160ms_cubic-bezier(0.23,1,0.32,1)] group-active/action:[transform:scale(0.97)] motion-reduce:group-active/action:![transform:none]"
          >
            <span v-if="a.icon" class="inline-flex"><component :is="a.icon" class="w-4 h-4" /></span>
            <span>{{ a.label }}</span>
          </span>
        </button>
        <div
          v-if="primary"
          ref="blockRef"
          class="top-0 absolute w-full h-full [background:var(--sr-action)] group-data-[direction=left]:[left:calc(100%-var(--sr-a))] group-data-[direction=right]:[right:calc(100%-var(--sr-a))]"
        >
          <button
            ref="glyphRef"
            type="button"
            class="group/action top-0 group-data-[direction=right]:right-0 group-data-[direction=left]:left-0 absolute after:absolute after:inset-0 place-items-center grid bg-transparent after:bg-white after:opacity-0 [@media(hover:hover)_and_(pointer:fine)]:hover:after:opacity-[0.08] p-0 border-0 outline-none h-full after:content-[''] [-webkit-touch-callout:none] touch-manipulation cursor-pointer after:pointer-events-none select-none [font:inherit] [width:var(--sr-a)] [color:var(--sr-on-action)] [-webkit-tap-highlight-color:transparent] [@media(hover:hover)_and_(pointer:fine)]:after:[transition:opacity_150ms_ease]"
            @click.stop="act(primary, $event)"
          >
            <span
              class="justify-items-center gap-1 grid font-medium text-[11px] leading-none tracking-[0.01em] [transition:transform_160ms_cubic-bezier(0.23,1,0.32,1)] group-active/action:[transform:scale(0.97)] motion-reduce:group-active/action:![transform:none]"
            >
              <span class="inline-flex">
                <component :is="primary.icon" v-if="primary.icon" class="w-4 h-4" />
                <HugeiconsIcon v-else :icon="Delete02Icon" :size="18" :stroke-width="2" />
              </span>
              <span>{{ primary.label }}</span>
            </span>
          </button>
        </div>
      </div>
      <div
        ref="surfaceRef"
        class="z-[1] relative flex items-center gap-2.5 px-3.5 h-full [-webkit-touch-callout:none] touch-pan-y [@media(hover:hover)_and_(pointer:fine)]:cursor-grab [@media(hover:hover)_and_(pointer:fine)]:group-data-[dragging]:cursor-grabbing [@media(pointer:coarse)]:select-none group-data-[dragging]:[&_*]:select-none group-data-[dragging]:select-none [background:var(--sr-row)] [color:var(--sr-text)] [-webkit-tap-highlight-color:transparent]"
        @pointerdown="down"
        @click.capture="onSurfaceClickCapture"
      >
        <slot />
        <button
          type="button"
          class="top-1/2 group-data-[direction=left]:right-3 group-data-[direction=right]:left-3 absolute bg-transparent m-0 p-0 focus-visible:px-2.5 border-0 focus-visible:rounded-xl outline-none w-px focus-visible:w-auto h-px focus-visible:h-6 overflow-hidden focus-visible:overflow-visible focus-visible:text-xs focus-visible:whitespace-nowrap focus-visible:-translate-y-1/2 [font:inherit] [clip-path:inset(50%)] [color:var(--sr-text)] focus-visible:[clip-path:none] focus-visible:[background:color-mix(in_srgb,var(--sr-text)_12%,transparent)]"
          :tabindex="disabled ? -1 : 0"
          :aria-expanded="open"
          :aria-controls="railId"
          :aria-keyshortcuts="s < 0 ? 'ArrowLeft' : 'ArrowRight'"
          @keydown="onToggleKey"
          @click.stop="onToggleClick"
        >
          {{ n }} 项操作
        </button>
      </div>
    </div>
    <span class="sr-only" aria-live="polite">{{ say }}</span>
  </div>
</template>
