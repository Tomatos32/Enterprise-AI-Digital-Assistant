<template>
  <span ref="rootRef" :class="rootClass" :style="[rootBaseStyle, style]">
    <span :class="SR">
      <slot name="prefix">{{ prefix }}</slot>
      <span>{{ label }}</span>
      <slot name="suffix">{{ suffix }}</slot>
    </span>
    <span ref="rowRef" :class="ROW" aria-hidden="true">
      <span v-if="hasPrefix" :class="AFFIX">
        <slot name="prefix">{{ prefix }}</slot>
      </span>
      <template v-for="cell in list" :key="cell.key">
        <span v-if="cell.kind === 'digit'" :data-slot="cell.key" :class="DIGIT" :style="digitStyle">
          <span :class="SIZER">{{ digits[cell.digit] }}</span>
          <span :class="WINDOW" :style="WINDOW_STYLE">
            <span :class="STRIP" data-strip="">
              <span
                v-for="(char, n) in digits"
                :key="n"
                :class="NUMERAL"
                data-numeral=""
                :style="`transform: translateY(${wrap(n - cell.start) * 100}%)`"
              >
                {{ char }}
              </span>
            </span>
          </span>
          <svg v-if="motionBlur" :class="BLUR" aria-hidden="true">
            <filter
              :id="`${blurId}-${cell.key}`"
              x="-10%"
              y="-50%"
              width="120%"
              height="200%"
              color-interpolation-filters="sRGB"
            >
              <feGaussianBlur stdDeviation="0 0" />
            </filter>
          </svg>
        </span>
        <span v-else :data-slot="cell.key" :class="SYMBOL">
          <span :class="SYMBOL_TEXT">{{ cell.text }}</span>
        </span>
      </template>
      <span v-if="hasSuffix" :class="AFFIX">
        <slot name="suffix">{{ suffix }}</slot>
      </span>
    </span>
    <span ref="measureRef" :class="MEASURE" aria-hidden="true">
      <span v-for="(char, n) in digits" :key="n">{{ char }}</span>
    </span>
  </span>
</template>

<script>
let counterBlurSeq = 0;
</script>

<script setup>
import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  useSlots,
  watch,
} from 'vue';

const ROOT = 'counter';
const SR = 'counter__sr';
const ROW = 'counter__row';
const AFFIX = 'counter__affix';
const DIGIT = 'counter__digit';
const SIZER = 'counter__sizer';
const WINDOW = 'counter__window';
const STRIP = 'counter__strip';
const NUMERAL = 'counter__numeral';
const SYMBOL = 'counter__symbol';
const SYMBOL_TEXT = 'counter__symbol-text';
const BLUR = 'counter__blur';
const MEASURE = 'counter__measure';

const TAU = Math.PI * 2;
const NUMERIC = new Set(['integer', 'group', 'decimal', 'fraction']);
const DIRECTIONS = ['auto', 'up', 'down', 'shortest'];
const MASK =
  'linear-gradient(to bottom, rgba(0, 0, 0, 0) 0, rgba(0, 0, 0, 0.0355) calc(var(--counter-fade, 0em) * 0.1667), rgba(0, 0, 0, 0.2099) calc(var(--counter-fade, 0em) * 0.3333), rgba(0, 0, 0, 0.5) calc(var(--counter-fade, 0em) * 0.5), rgba(0, 0, 0, 0.7901) calc(var(--counter-fade, 0em) * 0.6667), rgba(0, 0, 0, 0.9645) calc(var(--counter-fade, 0em) * 0.8333), #000 var(--counter-fade, 0em), #000 calc(100% - var(--counter-fade, 0em)), rgba(0, 0, 0, 0.9645) calc(100% - var(--counter-fade, 0em) * 0.8333), rgba(0, 0, 0, 0.7901) calc(100% - var(--counter-fade, 0em) * 0.6667), rgba(0, 0, 0, 0.5) calc(100% - var(--counter-fade, 0em) * 0.5), rgba(0, 0, 0, 0.2099) calc(100% - var(--counter-fade, 0em) * 0.3333), rgba(0, 0, 0, 0.0355) calc(100% - var(--counter-fade, 0em) * 0.1667), rgba(0, 0, 0, 0) 100%)';
const WINDOW_STYLE = { maskImage: MASK, WebkitMaskImage: MASK };

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

const mod = (value, base) => ((value % base) + base) % base;

const wrap = (offset) => mod(offset + 5, 10) - 5;

const prefersReduced = () =>
  typeof window !== 'undefined' && (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false);

const stepBetween = (from, to, direction) => {
  const up = mod(to - from, 10);
  if (direction === 'up') return up;
  if (direction === 'down') return up === 0 ? 0 : up - 10;
  return up > 5 ? up - 10 : up;
};

const createFormatter = (locale, options) => {
  try {
    return new Intl.NumberFormat(locale, options);
  } catch {
    return new Intl.NumberFormat('en-US');
  }
};

const digitsFor = (formatter) => {
  const { locale, numberingSystem } = formatter.resolvedOptions();
  const plain = createFormatter(locale, { numberingSystem, useGrouping: false });
  return Array.from({ length: 10 }, (_, digit) => plain.format(digit));
};

const slotsFor = (formatter, digits, value) => {
  const parts = formatter.formatToParts(value);
  let first = -1;
  let last = -1;
  let place = 0;
  parts.forEach((part, index) => {
    if (!NUMERIC.has(part.type)) return;
    if (first < 0) first = index;
    last = index;
    if (part.type === 'integer') place += [...part.value].length;
  });
  let fraction = 0;
  const counts = {};
  const result = [];
  parts.forEach((part, index) => {
    if (part.type === 'integer' || part.type === 'fraction') {
      [...part.value].forEach((char) => {
        const digit = Math.max(0, digits.indexOf(char));
        if (part.type === 'integer') {
          place -= 1;
          result.push({ key: `i${place}`, kind: 'digit', digit, text: '', rank: -2 * place });
        } else {
          result.push({ key: `f${fraction}`, kind: 'digit', digit, text: '', rank: 1 + fraction });
          fraction += 1;
        }
      });
    } else if (part.type === 'group') {
      result.push({ key: `g${place}`, kind: 'symbol', digit: 0, text: part.value, rank: 1 - 2 * place });
    } else if (part.type === 'decimal') {
      result.push({ key: 'd', kind: 'symbol', digit: 0, text: part.value, rank: 0.5 });
    } else {
      const before = first < 0 || index < first;
      const name = `${before ? 'p' : 's'}-${part.type}`;
      counts[name] = (counts[name] || 0) + 1;
      result.push({
        key: `${name}-${counts[name]}`,
        kind: 'symbol',
        digit: 0,
        text: part.value,
        rank: before ? -10000 - (first - index) : 10000 + (index - last),
      });
    }
  });
  return result;
};

const makeItem = (slot, position, shown) => ({
  kind: slot.kind,
  rank: slot.rank,
  pos: position,
  vel: 0,
  target: position,
  shown,
  shownVel: 0,
  shownTarget: shown,
  wait: 0,
  exiting: false,
  natural: 0,
  el: null,
  numerals: null,
  strip: null,
  blur: null,
  filter: '',
  blurred: false,
});

const props = defineProps({
  value: {
    type: [Number, String],
    default: 0,
  },
  locale: {
    type: [String, Array],
    default: 'en-US',
  },
  format: {
    type: Object,
    default: undefined,
  },
  decimals: {
    type: Number,
    default: undefined,
  },
  minDigits: {
    type: Number,
    default: 1,
  },
  prefix: {
    type: [String, Number],
    default: undefined,
  },
  suffix: {
    type: [String, Number],
    default: undefined,
  },
  direction: {
    type: String,
    default: 'auto',
    validator: (v) => ['auto', 'up', 'down', 'shortest'].includes(v),
  },
  duration: {
    type: Number,
    default: 0.7,
  },
  bounce: {
    type: Number,
    default: 0.2,
  },
  stagger: {
    type: Number,
    default: 0.04,
  },
  motionBlur: {
    type: Boolean,
    default: true,
  },
  intro: {
    type: Boolean,
    default: true,
  },
  fade: {
    type: Number,
    default: 0.3,
  },
  fontSize: {
    type: [Number, String],
    default: 100,
  },
  fontWeight: {
    type: [Number, String],
    default: 'inherit',
  },
  textColor: {
    type: String,
    default: 'inherit',
  },
  gap: {
    type: Number,
    default: 0,
  },
  padding: {
    type: Number,
    default: 0,
  },
  tabular: {
    type: Boolean,
    default: true,
  },
  digitStyle: {
    type: [Object, Array, String],
    default: undefined,
  },
  className: {
    type: String,
    default: '',
  },
  style: {
    type: [Object, Array, String],
    default: undefined,
  },
});

const slotsApi = useSlots();
const rootRef = ref(null);
const rowRef = ref(null);
const measureRef = ref(null);
const blurId = `counter-blur-${++counterBlurSeq}`;

const amount = computed(() => {
  const raw = typeof props.value === 'number' ? props.value : Number(props.value);
  if (!Number.isFinite(raw)) return 0;
  return Object.is(raw, -0) ? 0 : raw;
});
const formatKey = computed(() => JSON.stringify(props.format ?? {}));

const formatter = computed(() => {
  const options = { ...JSON.parse(formatKey.value) };
  if (props.decimals !== undefined) {
    const fixed = clamp(Math.round(props.decimals), 0, 20);
    options.minimumFractionDigits = fixed;
    options.maximumFractionDigits = fixed;
  }
  if (props.minDigits > 1) options.minimumIntegerDigits = clamp(Math.round(props.minDigits), 1, 21);
  return createFormatter(props.locale, options);
});

const digits = computed(() => digitsFor(formatter.value));
const slots = computed(() => slotsFor(formatter.value, digits.value, amount.value));
const label = computed(() => formatter.value.format(amount.value));
const list = shallowRef(
  slots.value.map((slot) => ({ ...slot, start: slot.kind === 'digit' ? slot.digit : 0 }))
);

const hasPrefix = computed(() => Boolean(slotsApi.prefix) || (props.prefix !== undefined && props.prefix !== null));
const hasSuffix = computed(() => Boolean(slotsApi.suffix) || (props.suffix !== undefined && props.suffix !== null));

const rootClass = computed(() => [ROOT, props.className].filter(Boolean).join(' '));
const rootBaseStyle = computed(() => ({
  fontSize: typeof props.fontSize === 'number' ? `${props.fontSize}px` : props.fontSize,
  fontWeight: props.fontWeight,
  color: props.textColor,
  fontVariantNumeric: props.tabular ? 'tabular-nums' : undefined,
  '--counter-fade': `${Math.max(0, props.fade)}em`,
  '--counter-gap': `${Math.max(0, props.gap)}px`,
  '--counter-padding': `${Math.max(0, props.padding)}px`,
}));

const engine = {
  items: new Map(),
  raf: 0,
  last: 0,
  ready: false,
  value: amount.value,
  widths: [],
  em: 16,
};

const settings = () => ({
  direction: DIRECTIONS.includes(props.direction) ? props.direction : 'auto',
  duration: Math.max(0.05, props.duration),
  bounce: clamp(props.bounce, 0, 0.9),
  stagger: Math.max(0, props.stagger),
  motionBlur: props.motionBlur,
  tabular: props.tabular,
});

const paint = (item) => {
  const el = item.el;
  if (!el) return;
  const e = engine;
  const s = settings();
  const shown = clamp(item.shown, 0, 1);
  const resting = item.pos === item.target && item.vel === 0;
  if (item.kind === 'digit') {
    item.numerals?.forEach((numeral, n) => {
      numeral.style.transform = `translateY(${(wrap(n - item.pos) * 100).toFixed(3)}%)`;
    });
    if (shown >= 1 && (s.tabular || resting)) {
      el.style.width = '';
    } else {
      const at = mod(item.pos, 10);
      const low = Math.floor(at);
      const from = e.widths[low % 10] ?? 0;
      const to = e.widths[(low + 1) % 10] ?? from;
      el.style.width = `${((from + (to - from) * (at - low)) * shown).toFixed(2)}px`;
    }
    if (item.blur && item.strip) {
      const radius = s.motionBlur ? clamp((Math.abs(item.vel) - 3) * 0.006, 0, 0.09) * e.em : 0;
      if (radius > 0.25) {
        item.blur.setAttribute('stdDeviation', `0 ${radius.toFixed(2)}`);
        if (!item.blurred) {
          item.strip.style.filter = `url(#${item.filter})`;
          item.blurred = true;
        }
      } else if (item.blurred) {
        item.strip.style.filter = '';
        item.blurred = false;
      }
    }
  } else {
    el.style.width = shown >= 1 ? '' : `${(item.natural * shown).toFixed(2)}px`;
  }
  el.style.setProperty('--counter-shown', shown >= 1 ? '' : shown.toFixed(3));
};

const frame = (now) => {
  const e = engine;
  e.raf = 0;
  const s = settings();
  const elapsed = clamp((now - e.last) / 1000, 0, 1 / 20);
  e.last = now;
  const reduced = prefersReduced();
  const omega = TAU / s.duration;
  const zeta = 1 - s.bounce;
  const presence = TAU / (s.duration * 0.85);
  const done = [];
  let busy = false;
  e.items.forEach((item, key) => {
    if (reduced) {
      item.wait = 0;
      item.pos = item.target;
      item.vel = 0;
      item.shown = item.shownTarget;
      item.shownVel = 0;
    } else {
      let left = elapsed;
      if (item.wait > 0) {
        const used = Math.min(item.wait, left);
        item.wait -= used;
        left -= used;
      }
      if (left > 0) {
        const steps = Math.ceil(left * 240);
        const dt = left / steps;
        for (let i = 0; i < steps; i++) {
          item.vel += (-omega * omega * (item.pos - item.target) - 2 * zeta * omega * item.vel) * dt;
          item.pos += item.vel * dt;
          item.shownVel += (-presence * presence * (item.shown - item.shownTarget) - 2 * presence * item.shownVel) * dt;
          item.shown += item.shownVel * dt;
        }
      }
    }
    const settled =
      item.wait <= 0 &&
      Math.abs(item.pos - item.target) < 0.002 &&
      Math.abs(item.vel) < 0.02 &&
      Math.abs(item.shown - item.shownTarget) < 0.002 &&
      Math.abs(item.shownVel) < 0.02;
    if (settled) {
      item.target = mod(Math.round(item.target), 10);
      item.pos = item.target;
      item.vel = 0;
      item.shown = item.shownTarget;
      item.shownVel = 0;
      if (item.exiting) done.push(key);
    } else {
      busy = true;
    }
    paint(item);
  });
  if (done.length) {
    done.forEach((key) => e.items.delete(key));
    list.value = list.value.filter((slot) => !done.includes(slot.key));
  }
  if (busy) e.raf = requestAnimationFrame(frame);
};

const kick = () => {
  const e = engine;
  if (e.raf || typeof window === 'undefined') return;
  e.last = performance.now();
  e.raf = requestAnimationFrame(frame);
};

slots.value.forEach((slot) => engine.items.set(slot.key, makeItem(slot, slot.kind === 'digit' ? slot.digit : 0, 1)));
engine.ready = true;
engine.value = amount.value;

watch(slots, (next) => {
  const e = engine;
  const s = settings();
  const value = amount.value;
  const previous = e.value;
  e.value = value;
  const trend =
    s.direction !== 'auto'
      ? s.direction
      : Math.abs(value) > Math.abs(previous)
        ? 'up'
        : Math.abs(value) < Math.abs(previous)
          ? 'down'
          : 'shortest';
  const keys = new Set(next.map((slot) => slot.key));
  const moving = [];
  next.forEach((slot) => {
    let item = e.items.get(slot.key);
    if (!item) {
      item = makeItem(slot, 0, 0);
      e.items.set(slot.key, item);
    }
    item.exiting = false;
    item.shownTarget = 1;
    item.rank = slot.rank;
    if (slot.kind !== 'digit') return;
    const step = stepBetween(mod(Math.round(item.target), 10), slot.digit, trend);
    if (step !== 0 || item.shown < 1) {
      item.target += step;
      moving.push(item);
    }
  });
  e.items.forEach((item, key) => {
    if (keys.has(key) || item.exiting) return;
    item.exiting = true;
    item.shownTarget = 0;
    if (item.kind !== 'digit') return;
    item.target += stepBetween(mod(Math.round(item.target), 10), 0, trend);
    moving.push(item);
  });
  moving
    .sort((a, b) => b.rank - a.rank)
    .forEach((item, order) => {
      item.wait = order * s.stagger;
    });
  e.items.forEach((item, key) => {
    if (item.kind !== 'symbol' || key[0] !== 'g') return;
    const owner = e.items.get(`i${key.slice(1)}`);
    if (owner && (owner.shown < 1 || owner.shownTarget < 1)) item.wait = owner.wait;
  });
  const previousList = list.value;
  const known = new Map(previousList.map((slot) => [slot.key, slot]));
  const merged = next.map((slot) => ({ ...slot, start: known.get(slot.key)?.start ?? 0 }));
  previousList.forEach((slot) => {
    if (!keys.has(slot.key)) merged.push(slot);
  });
  merged.sort((a, b) => a.rank - b.rank);
  const same =
    merged.length === previousList.length &&
    merged.every(
      (slot, index) =>
        slot.key === previousList[index].key &&
        slot.digit === previousList[index].digit &&
        slot.text === previousList[index].text
    );
  if (!same) list.value = merged;
  kick();
});

const bind = () => {
  const row = rowRef.value;
  if (!row) return;
  const e = engine;
  row.querySelectorAll('[data-slot]').forEach((el) => {
    const item = e.items.get(el.dataset.slot ?? '');
    if (!item) return;
    item.el = el;
    if (item.kind === 'digit') {
      item.numerals = [...el.querySelectorAll('[data-numeral]')];
      item.strip = el.querySelector('[data-strip]');
      item.blur = el.querySelector('feGaussianBlur');
      item.filter = el.querySelector('filter')?.id ?? '';
      if (!item.blur && item.strip) item.strip.style.filter = '';
      item.blurred = Boolean(item.blur && item.strip?.style.filter);
    } else if (item.shown < 1 || item.shownTarget < 1) {
      item.natural = el.firstElementChild?.getBoundingClientRect().width ?? 0;
    }
    paint(item);
  });
};

watch([list, () => props.motionBlur], bind, { flush: 'post' });

let stopMeasure = null;
let stopIntro = null;

const startMeasure = () => {
  const row = measureRef.value;
  const root = rootRef.value;
  if (!row || !root) return null;
  let alive = true;
  const measure = () => {
    if (!alive) return;
    engine.widths = [...row.children].map((child) => child.getBoundingClientRect().width);
    engine.em = parseFloat(getComputedStyle(root).fontSize) || 16;
  };
  measure();
  document.fonts?.ready?.then(measure).catch(() => {});
  if (typeof ResizeObserver === 'undefined') {
    return () => {
      alive = false;
    };
  }
  const observer = new ResizeObserver(measure);
  observer.observe(row);
  return () => {
    alive = false;
    observer.disconnect();
  };
};

const startIntro = () => {
  const root = rootRef.value;
  if (!props.intro || !root || prefersReduced()) return null;
  const spin = () => {
    const s = settings();
    const turn = s.direction === 'down' ? -10 : 10;
    [...engine.items.values()]
      .filter((item) => item.kind === 'digit' && !item.exiting)
      .sort((a, b) => a.rank - b.rank)
      .forEach((item, order) => {
        item.target += turn;
        item.wait = order * s.stagger;
      });
    kick();
  };
  if (typeof IntersectionObserver === 'undefined') {
    spin();
    return null;
  }
  const observer = new IntersectionObserver(
    (entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      observer.disconnect();
      spin();
    },
    { threshold: 0.5 }
  );
  observer.observe(root);
  return () => observer.disconnect();
};

watch(
  () => props.intro,
  () => {
    stopIntro?.();
    stopIntro = startIntro();
  }
);

onMounted(() => {
  bind();
  stopMeasure = startMeasure();
  stopIntro = startIntro();
});

onBeforeUnmount(() => {
  stopMeasure?.();
  stopIntro?.();
  cancelAnimationFrame(engine.raf);
  engine.raf = 0;
});
</script>

<style>
.counter {
  position: relative;
  display: inline-flex;
  align-items: baseline;
  line-height: 1;
  white-space: nowrap;
  direction: ltr;
  unicode-bidi: isolate;
}

.counter__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}

.counter__row {
  display: inline-flex;
  align-items: baseline;
  margin: 0 calc(var(--counter-gap, 0px) / -2);
  user-select: none;
  -webkit-user-select: none;
}

.counter__affix,
.counter__digit,
.counter__symbol {
  margin: 0 calc(var(--counter-gap, 0px) / 2 * var(--counter-shown, 1));
  opacity: var(--counter-shown, 1);
}

.counter__affix {
  white-space: pre;
}

.counter__digit {
  position: relative;
  display: inline-block;
  box-sizing: content-box;
  line-height: calc(1em + var(--counter-padding, 0px));
  text-align: center;
}

.counter__sizer {
  visibility: hidden;
}

.counter__window {
  position: absolute;
  top: calc(var(--counter-fade, 0em) * -1);
  right: 0;
  bottom: calc(var(--counter-fade, 0em) * -1);
  left: 0;
  overflow: hidden;
  pointer-events: none;
}

.counter__strip {
  position: absolute;
  inset: 0;
}

.counter__numeral {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  will-change: transform;
}

.counter__symbol {
  position: relative;
  display: inline-flex;
  justify-content: center;
  clip-path: inset(-0.5em 0);
}

.counter__symbol-text {
  display: inline-block;
  white-space: pre;
}

.counter__blur {
  position: absolute;
  width: 0;
  height: 0;
  overflow: hidden;
}

.counter__measure {
  position: absolute;
  top: 0;
  left: 0;
  height: 0;
  overflow: hidden;
  white-space: nowrap;
  visibility: hidden;
  pointer-events: none;
}

.counter__measure > span {
  display: inline-block;
}
</style>
