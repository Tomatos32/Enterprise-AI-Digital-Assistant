<template>
  <div
    ref="rootRef"
    :class="['spotlight-card', className]"
    :style="[cardVarsStyle, style]"
  >
    <span ref="lightRef" class="spotlight-card__light" aria-hidden="true" />
    <span
      ref="grainRef"
      class="spotlight-card__grain"
      :style="{ backgroundImage: NOISE }"
      aria-hidden="true"
    />
    <slot />
    <span class="spotlight-card__border" aria-hidden="true" />
    <span ref="edgeRef" class="spotlight-card__edge" aria-hidden="true" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { usePreferencesStore } from '../../stores/preferencesStore';

const THEMES = {
  dark: {
    surface: 'var(--bg-card, #141416)',
    border: 'var(--border-card, rgba(255, 255, 255, 0.13))',
    shadow: '0 16px 36px -22px rgba(0, 0, 0, 0.65)',
    light: '#fafafa',
    fill: 0.72,
    edge: 0.85,
  },
  light: {
    surface: 'var(--bg-card, #ffffff)',
    border: 'var(--border-card, rgba(24, 24, 27, 0.13))',
    shadow: '0 1px 2px rgba(24, 24, 27, 0.04), 0 14px 32px -20px rgba(24, 24, 27, 0.12)',
    light: '#18181b',
    fill: 0.28,
    edge: 0.65,
  },
};

const SHAPES = ['circle', 'beam'];

const NOISE =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E\")";

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

const falloff = (color, softness) => {
  const soft = clamp(softness, 0, 1);
  const core = (1 - soft) ** 1.5 * 0.85;
  const stop = (alpha, at) =>
    `color-mix(in srgb, ${color} ${(alpha * 100).toFixed(2)}%, transparent) ${(at * 100).toFixed(2)}%`;
  const list = [stop(1, 0)];
  for (let i = 0; i <= 14; i += 1) {
    const t = core + ((1 - core) * i) / 14;
    const g = (t - core) / (1 - core);
    const smooth = 1 - g * g * (3 - 2 * g);
    const glow = Math.exp(-4.6 * g * g) * (1 - g ** 6);
    list.push(stop(smooth + (glow - smooth) * soft, t));
  }
  return list.join(', ');
};

const props = defineProps({
  className: {
    type: String,
    default: '',
  },
  style: {
    type: [Object, Array, String],
    default: undefined,
  },
  padding: {
    type: [String, Number],
    default: undefined,
  },
  spotlightColor: {
    type: String,
    default: undefined,
  },
  intensity: {
    type: Number,
    default: 0.07,
  },
  spotlightSize: {
    type: Number,
    default: 240,
  },
  softness: {
    type: Number,
    default: 0.7,
  },
  shape: {
    type: String,
    default: 'circle',
    validator: (v) => ['circle', 'beam'].includes(v),
  },
  borderGlow: {
    type: Number,
    default: 0.5,
  },
  proximity: {
    type: Number,
    default: 80,
  },
  smoothing: {
    type: Number,
    default: 0.3,
  },
  ambient: {
    type: Boolean,
    default: false,
  },
  flare: {
    type: Boolean,
    default: true,
  },
  grain: {
    type: Number,
    default: 0,
  },
  theme: {
    type: String,
    default: 'auto',
    validator: (v) => ['auto', 'dark', 'light'].includes(v),
  },
});

const preferencesStore = usePreferencesStore();

const rootRef = ref(null);
const lightRef = ref(null);
const grainRef = ref(null);
const edgeRef = ref(null);

const resolvedTheme = computed(() => {
  if (props.theme === 'dark' || props.theme === 'light') return props.theme;
  return preferencesStore.isDark ? 'dark' : 'light';
});

const palette = computed(() => THEMES[resolvedTheme.value] || THEMES.dark);

const cardVarsStyle = computed(() => {
  const vars = {
    '--spotlight-card-surface': palette.value.surface,
    '--spotlight-card-border': palette.value.border,
    '--spotlight-card-shadow': palette.value.shadow,
  };
  if (props.padding !== undefined && props.padding !== null && props.padding !== '') {
    vars['--spotlight-card-padding'] =
      typeof props.padding === 'number' ? `${props.padding}px` : String(props.padding);
  }
  return vars;
});

const settings = computed(() => {
  const color = props.spotlightColor ?? palette.value.light;
  const form = SHAPES.includes(props.shape) ? props.shape : 'circle';
  return {
    shape: form,
    fill: falloff(color, props.softness),
    edge: falloff(color, 1),
    size: Math.max(20, props.spotlightSize),
    intensity: clamp(props.intensity, 0, 1) * palette.value.fill,
    borderGlow: clamp(props.borderGlow, 0, 1) * palette.value.edge,
    proximity: Math.max(0, props.proximity),
    smoothing: clamp(props.smoothing, 0, 1),
    ambient: props.ambient,
    flare: props.flare,
    grain: clamp(props.grain, 0, 1),
  };
});

let wakeFn = null;
let cleanup = null;

watch(settings, () => {
  wakeFn?.();
});

onMounted(() => {
  const root = rootRef.value;
  const light = lightRef.value;
  const noise = grainRef.value;
  const edge = edgeRef.value;
  if (!root || !light || !noise || !edge || typeof window === 'undefined') return;

  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  const state = { x: 0, y: 0, presence: 0, flare: 0, time: Math.random() * 60, pressed: false, visible: true };
  const pointer = { x: 0, y: 0, active: false };
  const drawn = { light: '', edge: '', noise: '' };
  let focus = null;
  let raf = 0;
  let last = 0;
  let alive = true;

  const gradient = (s, size, x, y, stops) => {
    if (s.shape === 'beam') {
      const reach = Math.max(size * 0.6, y + size * 0.55);
      return `radial-gradient(${(size * 0.55).toFixed(1)}px ${reach.toFixed(1)}px at ${x.toFixed(1)}px 0px, ${stops})`;
    }
    return `radial-gradient(circle ${size.toFixed(1)}px at ${x.toFixed(1)}px ${y.toFixed(1)}px, ${stops})`;
  };

  const paint = (s) => {
    const size = s.size * (1 + 0.2 * state.flare);
    const boost = 1 + 0.7 * state.flare;
    const fill = gradient(s, size, state.x, state.y, s.fill);
    const rim = gradient(s, size * 0.6, state.x, s.shape === 'beam' ? 0 : state.y, s.edge);
    if (fill !== drawn.light) {
      drawn.light = fill;
      light.style.background = fill;
    }
    if (rim !== drawn.edge) {
      drawn.edge = rim;
      edge.style.background = rim;
    }
    light.style.opacity = String(Math.min(1, state.presence * s.intensity * boost));
    edge.style.opacity = String(Math.min(1, state.presence * s.borderGlow * boost));
    const grainy = s.grain > 0 ? gradient(s, size, state.x, state.y, '#000 0%, transparent 100%') : 'none';
    if (grainy !== drawn.noise) {
      drawn.noise = grainy;
      noise.style.webkitMaskImage = grainy;
      noise.style.maskImage = grainy;
    }
    noise.style.opacity = String(state.presence * s.grain);
  };

  const tick = (now) => {
    raf = 0;
    if (!alive) return;
    const s = settings.value;
    const dt = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
    last = now;
    const rect = root.getBoundingClientRect();
    let tx = state.x;
    let ty = state.y;
    let target = 0;
    if (focus && root.contains(focus)) {
      const box = focus.getBoundingClientRect();
      tx = box.left + box.width / 2 - rect.left;
      ty = box.top + box.height / 2 - rect.top;
      target = 1;
    } else if (pointer.active) {
      tx = pointer.x - rect.left;
      ty = pointer.y - rect.top;
      const gap = Math.hypot(Math.max(0, -tx, tx - rect.width), Math.max(0, -ty, ty - rect.height));
      if (gap === 0) target = 1;
      else if (s.proximity > 0) target = Math.max(0, 1 - gap / s.proximity) ** 2;
    }
    if (target < 0.6 && s.ambient && state.visible) {
      if (!reduce) state.time += dt;
      const drift = 0.6 - target;
      tx += (rect.width * (0.5 + 0.34 * Math.sin(state.time * 0.43)) - tx) * (drift / 0.6);
      ty += (rect.height * (0.5 + 0.3 * Math.sin(state.time * 0.61 + 1.3)) - ty) * (drift / 0.6);
      target = 0.6;
    }
    if (state.presence < 0.02 && target > 0 && !s.ambient) {
      state.x = tx;
      state.y = ty;
    }
    const follow = reduce || s.smoothing === 0 ? 1 : 1 - Math.exp(-dt / (0.015 + s.smoothing * 0.22));
    state.x += (tx - state.x) * follow;
    state.y += (ty - state.y) * follow;
    const fade = reduce ? 1 : 1 - Math.exp(-dt / (target > state.presence ? 0.1 : 0.32));
    state.presence += (target - state.presence) * fade;
    if (Math.abs(target - state.presence) < 0.002) state.presence = target;
    const press = state.pressed && s.flare && !reduce ? 1 : 0;
    state.flare += (press - state.flare) * (1 - Math.exp(-dt / (press ? 0.05 : 0.28)));
    if (Math.abs(press - state.flare) < 0.002) state.flare = press;
    paint(s);
    const moving = Math.abs(tx - state.x) > 0.1 || Math.abs(ty - state.y) > 0.1;
    const settled = !moving && state.presence === target && state.flare === press;
    if (!settled || (s.ambient && state.visible && !reduce)) raf = requestAnimationFrame(tick);
  };

  const wake = () => {
    if (raf || !alive) return;
    last = performance.now();
    raf = requestAnimationFrame(tick);
  };
  wakeFn = wake;

  const onMove = (event) => {
    pointer.x = event.clientX;
    pointer.y = event.clientY;
    pointer.active = true;
    if (state.presence > 0 || settings.value.proximity > 0 || (event.target instanceof Node && root.contains(event.target))) {
      wake();
    }
  };
  const onOut = (event) => {
    if (event.relatedTarget) return;
    pointer.active = false;
    wake();
  };
  const onDown = (event) => {
    pointer.x = event.clientX;
    pointer.y = event.clientY;
    pointer.active = true;
    state.pressed = true;
    wake();
  };
  const onUp = (event) => {
    if (event.pointerType !== 'mouse') pointer.active = false;
    if (!state.pressed && event.pointerType === 'mouse') return;
    state.pressed = false;
    wake();
  };
  const onFocusIn = (event) => {
    if (!(event.target instanceof Element) || !event.target.matches(':focus-visible')) return;
    focus = event.target;
    wake();
  };
  const onFocusOut = (event) => {
    if (event.relatedTarget instanceof Node && root.contains(event.relatedTarget)) return;
    focus = null;
    wake();
  };
  const onScroll = () => {
    if (pointer.active || state.presence > 0) wake();
  };

  let observer = null;
  if (typeof IntersectionObserver !== 'undefined') {
    observer = new IntersectionObserver((entries) => {
      state.visible = entries.some((entry) => entry.isIntersecting);
      if (state.visible) wake();
    });
    observer.observe(root);
  }
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp);
  window.addEventListener('pointercancel', onUp);
  window.addEventListener('scroll', onScroll, { capture: true, passive: true });
  document.addEventListener('pointerout', onOut);
  root.addEventListener('pointerdown', onDown);
  root.addEventListener('focusin', onFocusIn);
  root.addEventListener('focusout', onFocusOut);
  wake();

  cleanup = () => {
    alive = false;
    cancelAnimationFrame(raf);
    observer?.disconnect();
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    window.removeEventListener('pointercancel', onUp);
    window.removeEventListener('scroll', onScroll, { capture: true });
    document.removeEventListener('pointerout', onOut);
    root.removeEventListener('pointerdown', onDown);
    root.removeEventListener('focusin', onFocusIn);
    root.removeEventListener('focusout', onFocusOut);
    wakeFn = null;
  };
});

onBeforeUnmount(() => {
  cleanup?.();
  cleanup = null;
});
</script>

<style>
.spotlight-card {
  position: relative;
  isolation: isolate;
  overflow: hidden;
  padding: var(--spotlight-card-padding, 1rem);
  border-radius: var(--radius-card, 0.75rem);
  background-color: var(--spotlight-card-surface);
  color: var(--text-main);
  box-shadow: var(--spotlight-card-shadow);
}

.spotlight-card__light,
.spotlight-card__grain,
.spotlight-card__border,
.spotlight-card__edge {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  pointer-events: none;
}

.spotlight-card__light,
.spotlight-card__grain {
  z-index: -1;
  opacity: 0;
}

.spotlight-card__grain {
  background-size: 160px 160px;
  mix-blend-mode: overlay;
}

.spotlight-card__border,
.spotlight-card__edge {
  z-index: 1;
  padding: 1px;
  -webkit-mask:
    linear-gradient(#000 0 0) content-box,
    linear-gradient(#000 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#000 0 0) content-box exclude,
    linear-gradient(#000 0 0);
}

.spotlight-card__border {
  background: var(--spotlight-card-border);
}

.spotlight-card__edge {
  opacity: 0;
}

@media (prefers-reduced-motion: reduce) {
  .spotlight-card__light,
  .spotlight-card__edge {
    transition: none;
  }
}
</style>

