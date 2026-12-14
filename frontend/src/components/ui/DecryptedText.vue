<template>
  <span
    ref="containerRef"
    :class="`inline-block whitespace-pre-wrap ${props.parentClassName}`"
    @mouseenter="handleMouseEnter"
    @mouseleave="handleMouseLeave"
  >
    <span class="sr-only">{{ props.text }}</span>
    <span aria-hidden="true">
      <span
        v-for="(char, index) in displayText.split('')"
        :key="index"
        :class="
          revealedIndices.has(index) || !isScrambling
            ? props.className
            : props.encryptedClassName
        "
      >{{ char }}</span>
    </span>
  </span>
</template>

<script setup>
import { ref, onMounted, onUnmounted, watch, nextTick } from 'vue';

const props = defineProps({
  text: { type: String, default: '' },
  speed: { type: Number, default: 50 },
  maxIterations: { type: Number, default: 10 },
  sequential: { type: Boolean, default: false },
  revealDirection: {
    type: String,
    default: 'start',
    validator: (v) => ['start', 'end', 'center'].includes(v),
  },
  useOriginalCharsOnly: { type: Boolean, default: false },
  characters: {
    type: String,
    default: 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!@#$%^&*()_+',
  },
  className: { type: String, default: '' },
  encryptedClassName: { type: String, default: '' },
  parentClassName: { type: String, default: '' },
  animateOn: {
    type: String,
    default: 'hover',
    validator: (v) => ['view', 'hover'].includes(v),
  },
  repeat: { type: Boolean, default: false },
  repeatDelay: { type: Number, default: 2000 },
});

const emit = defineEmits(['animationComplete']);

const containerRef = ref(null);
const displayText = ref(props.text);
const isScrambling = ref(false);
const revealedIndices = ref(new Set());

let interval = null;
let repeatTimeout = null;
let intersectionObserver = null;

const isReducedMotion = () =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const getNextIndex = (revealedSet) => {
  const textLength = props.text.length;
  switch (props.revealDirection) {
    case 'start':
      return revealedSet.size;
    case 'end':
      return textLength - 1 - revealedSet.size;
    case 'center': {
      const middle = Math.floor(textLength / 2);
      const offset = Math.floor(revealedSet.size / 2);
      const nextIndex =
        revealedSet.size % 2 === 0 ? middle + offset : middle - offset - 1;
      if (nextIndex >= 0 && nextIndex < textLength && !revealedSet.has(nextIndex)) {
        return nextIndex;
      }
      for (let i = 0; i < textLength; i += 1) {
        if (!revealedSet.has(i)) return i;
      }
      return 0;
    }
    default:
      return revealedSet.size;
  }
};

const getAvailableChars = () =>
  props.useOriginalCharsOnly
    ? Array.from(new Set(props.text.split(''))).filter((c) => c !== ' ')
    : props.characters.split('');

const shuffleText = (originalText, currentRevealed) => {
  const chars = getAvailableChars();
  if (props.useOriginalCharsOnly) {
    const positions = originalText.split('').map((char, i) => ({
      char,
      isSpace: char === ' ',
      index: i,
      isRevealed: currentRevealed.has(i),
    }));
    const nonSpaceChars = positions
      .filter((p) => !p.isSpace && !p.isRevealed)
      .map((p) => p.char);
    for (let i = nonSpaceChars.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      const tmp = nonSpaceChars[i];
      nonSpaceChars[i] = nonSpaceChars[j];
      nonSpaceChars[j] = tmp;
    }
    let charIndex = 0;
    return positions
      .map((p) => {
        if (p.isSpace) return ' ';
        if (p.isRevealed) return originalText[p.index];
        const nextChar = nonSpaceChars[charIndex] ?? '';
        charIndex += 1;
        return nextChar;
      })
      .join('');
  }

  return originalText
    .split('')
    .map((char, i) => {
      if (char === ' ') return ' ';
      if (currentRevealed.has(i)) return originalText[i];
      return chars[Math.floor(Math.random() * chars.length)] || char;
    })
    .join('');
};

const stopAll = () => {
  if (interval !== null) {
    clearInterval(interval);
    interval = null;
  }
  if (repeatTimeout !== null) {
    clearTimeout(repeatTimeout);
    repeatTimeout = null;
  }
};

const stopAnimation = () => {
  stopAll();
  displayText.value = props.text;
  revealedIndices.value = new Set();
  isScrambling.value = false;
};

const startAnimation = () => {
  stopAll();
  if (!props.text || isReducedMotion()) {
    stopAnimation();
    return;
  }

  revealedIndices.value = new Set();
  displayText.value = shuffleText(props.text, revealedIndices.value);
  isScrambling.value = true;
  let currentIteration = 0;

  const onComplete = () => {
    isScrambling.value = false;
    displayText.value = props.text;
    emit('animationComplete');

    if (props.repeat) {
      repeatTimeout = setTimeout(() => {
        startAnimation();
      }, props.repeatDelay);
    }
  };

  interval = setInterval(() => {
    if (props.sequential) {
      if (revealedIndices.value.size < props.text.length) {
        const nextIndex = getNextIndex(revealedIndices.value);
        const newRevealed = new Set(revealedIndices.value);
        newRevealed.add(nextIndex);
        revealedIndices.value = newRevealed;
        displayText.value = shuffleText(props.text, newRevealed);
      } else {
        if (interval !== null) {
          clearInterval(interval);
          interval = null;
        }
        onComplete();
      }
    } else {
      displayText.value = shuffleText(props.text, revealedIndices.value);
      currentIteration += 1;
      if (currentIteration >= props.maxIterations) {
        if (interval !== null) {
          clearInterval(interval);
          interval = null;
        }
        onComplete();
      }
    }
  }, props.speed);
};

const handleMouseEnter = () => {
  if (props.animateOn === 'hover') {
    startAnimation();
  }
};

const handleMouseLeave = () => {
  if (props.animateOn === 'hover' && !props.repeat) {
    stopAnimation();
  }
};

onMounted(async () => {
  if (isReducedMotion()) {
    stopAnimation();
    return;
  }
  if (props.animateOn === 'view' && typeof IntersectionObserver !== 'undefined') {
    await nextTick();
    intersectionObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            startAnimation();
          } else if (!props.repeat) {
            stopAnimation();
          }
        });
      },
      { root: null, rootMargin: '0px', threshold: 0.1 }
    );
    if (containerRef.value) {
      intersectionObserver.observe(containerRef.value);
    }
  }
});

onUnmounted(() => {
  stopAll();
  if (intersectionObserver) {
    intersectionObserver.disconnect();
    intersectionObserver = null;
  }
});

watch(() => props.text, () => {
  stopAnimation();
});
</script>
