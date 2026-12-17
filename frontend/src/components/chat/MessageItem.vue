<template>
  <div
    class="flex w-full gap-2.5 sm:gap-3 group"
    :class="isUser ? 'flex-row-reverse justify-start' : 'justify-start'"
  >
    <!-- Avatar -->
    <div class="shrink-0 mt-0.5 select-none">
      <div
        v-if="isUser"
        class="w-7 h-7 sm:w-8 sm:h-8 rounded-full bg-action-primary text-action-primary-fg flex items-center justify-center"
        title="当前用户"
      >
        <User class="w-3.5 h-3.5 sm:w-4 sm:h-4" />
      </div>

      <div
        v-else
        class="w-7 h-7 sm:w-8 sm:h-8 rounded-full bg-bg-surface border border-border-card flex items-center justify-center text-text-main"
        title="企业数字员工"
      >
        <Bot class="w-3.5 h-3.5 sm:w-4 sm:h-4" />
      </div>
    </div>

    <!-- Message Body -->
    <div
      class="flex flex-col gap-1.5 max-w-[88%] sm:max-w-2xl min-w-0"
      :class="isUser ? 'items-end' : 'items-start'"
    >
      <div class="flex items-center gap-2 text-[11px] text-text-muted px-0.5 select-none">
        <span class="font-medium text-text-secondary">
          {{ isUser ? '我' : '企业数字员工' }}
        </span>
        <span v-if="message.timestamp" class="tabular-nums">{{ message.timestamp }}</span>
      </div>

      <!-- Thought & Sources Accordion -->
      <div v-if="!isUser && showThoughtBadge" class="w-full">
        <ThoughtBadge
          :status="thoughtStatus"
          :title="thoughtTitle"
          :phase-title="activeThoughtPhaseTitle"
          :sources="message.sources || []"
          :thought-text="message.thought || ''"
          :duration-seconds="message.durationSeconds"
          :thought-steps="message.nodeSteps || []"
          :tool-calls="message.toolLogs || []"
        />
      </div>

      <!-- Bubble Card -->
      <div
        class="rounded-xl text-xs sm:text-sm leading-relaxed break-words"
        :class="[
          isUser
            ? (preferencesStore.chatDensity === 'compact'
                ? 'bg-action-primary text-action-primary-fg rounded-tr-sm px-3 py-2'
                : 'bg-action-primary text-action-primary-fg rounded-tr-sm px-4 py-2.5')
            : (preferencesStore.chatDensity === 'compact'
                ? 'bg-bg-surface border border-border-subtle text-text-main rounded-tl-sm p-3'
                : 'bg-bg-surface border border-border-subtle text-text-main rounded-tl-sm p-4')
        ]"
      >
        <div v-if="isUser" class="whitespace-pre-wrap font-sans">
          {{ message.content }}
        </div>

        <div v-else class="space-y-3 font-sans">
          <div
            v-if="renderedHtml"
            v-html="renderedHtml"
            class="markdown-body leading-relaxed space-y-2 text-text-main"
            :class="{ 'typing-cursor': isActivelyTyping }"
          ></div>

          <div
            v-else-if="isActivelyTyping"
            class="typing-cursor text-xs text-text-secondary py-0.5"
          >
            <span>正在生成回复...</span>
          </div>

          <div
            v-else-if="message.ticketDraftData?.status === 'PENDING'"
            class="text-xs sm:text-sm text-text-main leading-relaxed"
          >
            已为您整理好以下工单草稿，请核对信息后确认提交：
          </div>

          <div v-if="message.interruptData" class="mt-3">
            <ApprovalCard
              :approvalData="message.interruptData"
              @action="(id, act, cmt) => $emit('approvalAction', id, act, cmt)"
            />
          </div>

          <div v-if="message.ticketDraftData" class="mt-3">
            <TicketDraftCard
              :draft-data="message.ticketDraftData"
              :submitting="Boolean(message.ticketConfirmSubmitting)"
              :error-message="message.ticketConfirmError || ''"
              @submit="(payload) => $emit('ticketConfirmAction', message, payload)"
            />
          </div>
        </div>
      </div>

      <!-- Micro Action Bar -->
      <div
        v-if="!isUser && message.content && (message.completed || !message.isStreaming)"
        class="transition-opacity duration-150 flex items-center flex-wrap gap-1 px-0.5 text-[11px] text-text-muted select-none"
        :class="
          hasFeedback || showCorrectionBox || message.feedbackSubmitting || message.feedbackError
            ? 'opacity-100'
            : 'opacity-90 sm:opacity-0 sm:group-hover:opacity-100'
        "
      >
        <button
          type="button"
          @click="copyContent"
          class="btn-pressable px-2 py-1 min-h-[28px] rounded-md hover:bg-bg-hover hover:text-text-main inline-flex items-center gap-1 cursor-pointer"
          :title="copied ? '已复制' : '复制回答'"
        >
          <component :is="copied ? Check : Copy" class="w-3.5 h-3.5" />
          <span class="text-[11px]">{{ copied ? '已复制' : '复制' }}</span>
        </button>

        <button
          type="button"
          @click="handleThumbsUp"
          :disabled="Boolean(message.feedbackSubmitting)"
          :aria-pressed="message.feedbackScore === 1"
          class="btn-pressable px-2 py-1 min-w-[28px] min-h-[28px] flex items-center justify-center gap-1 rounded-md border transition-colors duration-150 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          :class="
            message.feedbackScore === 1
              ? 'bg-bg-surface border-border-strong text-text-main font-medium'
              : 'border-transparent hover:bg-bg-hover hover:text-text-main'
          "
          title="有帮助"
        >
          <ThumbsUp
            class="w-3.5 h-3.5"
            :class="message.feedbackScore === 1 ? 'text-status-success' : ''"
          />
          <span v-if="message.feedbackScore === 1" class="text-[11px]">有帮助</span>
        </button>

        <button
          type="button"
          @click="toggleThumbsDown"
          :disabled="Boolean(message.feedbackSubmitting)"
          :aria-pressed="message.feedbackScore === -1"
          :aria-expanded="showCorrectionBox"
          class="btn-pressable px-2 py-1 min-w-[28px] min-h-[28px] flex items-center justify-center gap-1 rounded-md border transition-colors duration-150 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          :class="
            message.feedbackScore === -1 || showCorrectionBox
              ? 'bg-bg-surface border-border-strong text-text-main font-medium'
              : 'border-transparent hover:bg-bg-hover hover:text-text-main'
          "
          title="不准确"
        >
          <ThumbsDown
            class="w-3.5 h-3.5"
            :class="message.feedbackScore === -1 ? 'text-status-danger' : ''"
          />
          <span v-if="message.feedbackScore === -1" class="text-[11px]">不准确</span>
        </button>

        <span
          v-if="hasFeedback && !showCorrectionBox && !message.feedbackError"
          class="px-1.5 text-[11px] text-text-secondary"
        >
          已记录反馈
        </span>
      </div>

      <!-- Inline Negative Feedback Correction Box (Compact & Neutral) -->
      <div
        v-if="!isUser && showCorrectionBox"
        class="w-full max-w-md rounded-lg bg-bg-surface border border-border-card p-2.5 space-y-2"
      >
        <div class="flex items-center justify-between text-[11px] text-text-secondary">
          <span class="font-medium text-text-main">补充改进建议（可选）</span>
          <span class="tabular-nums text-text-muted">{{ correctionText.length }}/500</span>
        </div>
        <textarea
          ref="correctionInputRef"
          v-model="correctionText"
          rows="2"
          maxlength="500"
          :disabled="Boolean(message.feedbackSubmitting)"
          @keydown.esc.prevent="cancelCorrection"
          placeholder="例如：期望的准确结论或遗漏的条款说明（可直接点击提交）"
          class="w-full rounded-md bg-bg-input border border-border-subtle focus:border-border-focus px-2.5 py-1.5 text-xs text-text-main placeholder:text-text-muted resize-none focus:outline-none disabled:opacity-60"
        ></textarea>
        <p v-if="message.feedbackError" class="text-[11px] text-status-danger">
          {{ message.feedbackError }}
        </p>
        <div class="flex items-center justify-end gap-1.5">
          <button
            type="button"
            @click="cancelCorrection"
            :disabled="Boolean(message.feedbackSubmitting)"
            class="btn-pressable px-2.5 py-1 rounded-md text-[11px] bg-bg-card border border-border-subtle text-text-secondary hover:text-text-main hover:bg-bg-hover cursor-pointer disabled:opacity-50"
          >
            取消
          </button>
          <button
            type="button"
            @click="submitThumbsDown"
            :disabled="Boolean(message.feedbackSubmitting)"
            class="btn-pressable px-3 py-1 rounded-md text-[11px] font-medium bg-action-primary text-action-primary-fg hover:bg-action-primary-hover cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {{ message.feedbackSubmitting ? '提交中...' : '提交' }}
          </button>
        </div>
      </div>

      <p
        v-else-if="!isUser && message.feedbackError"
        class="px-0.5 text-[11px] text-status-danger"
      >
        {{ message.feedbackError }}
      </p>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from 'vue';
import {
  User,
  Bot,
  Copy,
  Check,
  ThumbsUp,
  ThumbsDown,
} from 'lucide-vue-next';
import ThoughtBadge from './ThoughtBadge.vue';
import ApprovalCard from '../ApprovalCard.vue';
import TicketDraftCard from './TicketDraftCard.vue';
import { renderMarkdown } from '../../utils/markdown';
import { usePreferencesStore } from '../../stores/preferencesStore';

const props = defineProps({
  message: {
    type: Object,
    required: true,
  },
});

const emit = defineEmits(['approvalAction', 'ticketConfirmAction', 'feedback']);

const preferencesStore = usePreferencesStore();
const copied = ref(false);
const showCorrectionBox = ref(false);
const correctionText = ref('');
const correctionInputRef = ref(null);

const hasFeedback = computed(
  () => props.message.feedbackScore === 1 || props.message.feedbackScore === -1
);

const isUser = computed(() => props.message.role === 'user');

const isActivelyTyping = computed(
  () =>
    !isUser.value &&
    props.message.isStreaming &&
    !props.message.completed &&
    !props.message.aborted
);

const isTerminalMessage = computed(() =>
  Boolean(
    props.message.aborted ||
      props.message.completed ||
      !props.message.isStreaming ||
      props.message.interruptData ||
      props.message.ticketDraftData
  )
);

const showThoughtBadge = computed(() => {
  if (isUser.value) return false;
  return (
    props.message.isThinking ||
    (props.message.isStreaming && !props.message.content) ||
    !!props.message.thought ||
    (props.message.nodeSteps && props.message.nodeSteps.length > 0) ||
    (props.message.sources && props.message.sources.length > 0) ||
    (props.message.toolLogs && props.message.toolLogs.length > 0)
  );
});

const thoughtStatus = computed(() => {
  if (isTerminalMessage.value) {
    return 'completed';
  }
  if (props.message.isThinking || (props.message.isStreaming && !props.message.content)) {
    return 'thinking';
  }
  return 'completed';
});

const activeThoughtPhaseTitle = computed(() => {
  const rawTitle =
    typeof props.message.thoughtTitle === 'string' ? props.message.thoughtTitle.trim() : '';
  if (rawTitle) return rawTitle;
  const steps = props.message.nodeSteps;
  if (Array.isArray(steps) && steps.length > 0) {
    const latest = steps[steps.length - 1];
    const latestText =
      typeof latest === 'string'
        ? latest.trim()
        : String(latest?.title || latest?.detail || '').trim();
    if (latestText) return latestText;
  }
  return '正在思考';
});

const thoughtTitle = computed(() => {
  if (thoughtStatus.value === 'thinking') {
    return activeThoughtPhaseTitle.value;
  }
  const count = (props.message.sources || []).length;
  return count > 0 ? `参考了 ${count} 篇制度` : '';
});

const RENDER_INTERVAL_MS = 64;
const throttledContent = ref(props.message.content || '');
let renderThrottleTimer = null;
let lastRenderTimestamp = props.message.content ? Date.now() : 0;

const clearRenderThrottleTimer = () => {
  if (renderThrottleTimer !== null) {
    clearTimeout(renderThrottleTimer);
    renderThrottleTimer = null;
  }
};

const syncThrottledContentNow = (nextText) => {
  clearRenderThrottleTimer();
  const normalized = nextText || '';
  if (throttledContent.value !== normalized) {
    throttledContent.value = normalized;
  }
  lastRenderTimestamp = normalized ? Date.now() : 0;
};

watch(
  [() => props.message.content, isActivelyTyping],
  ([nextContent, activeTyping]) => {
    const normalized = nextContent || '';

    // Not actively typing: cancel pending timer and sync immediately to avoid tail flash.
    if (!activeTyping) {
      syncThrottledContentNow(normalized);
      return;
    }

    // First non-empty chunk (or cleared content) renders immediately at 0ms.
    if (!normalized || !throttledContent.value) {
      syncThrottledContentNow(normalized);
      return;
    }

    if (normalized === throttledContent.value) {
      return;
    }

    // Leading + trailing 64ms throttle while actively streaming.
    const elapsed = Date.now() - lastRenderTimestamp;
    if (elapsed >= RENDER_INTERVAL_MS) {
      syncThrottledContentNow(normalized);
    } else if (renderThrottleTimer === null) {
      const remaining = Math.max(1, RENDER_INTERVAL_MS - elapsed);
      renderThrottleTimer = setTimeout(() => {
        renderThrottleTimer = null;
        syncThrottledContentNow(props.message.content);
      }, remaining);
    }
  }
);

onUnmounted(() => {
  clearRenderThrottleTimer();
});

const renderedHtml = computed(() => {
  if (!throttledContent.value) return '';
  return renderMarkdown(throttledContent.value);
});

const copyContent = async () => {
  if (!props.message.content) return;
  try {
    await navigator.clipboard.writeText(props.message.content);
    copied.value = true;
    setTimeout(() => {
      copied.value = false;
    }, 2000);
  } catch {
    // ignore clipboard error
  }
};

const handleThumbsUp = () => {
  if (props.message.feedbackSubmitting) return;
  showCorrectionBox.value = false;
  emit('feedback', props.message, { score: 1, userCorrection: null });
};

const toggleThumbsDown = async () => {
  if (props.message.feedbackSubmitting) return;
  showCorrectionBox.value = !showCorrectionBox.value;
  if (showCorrectionBox.value) {
    correctionText.value = props.message.feedbackUserCorrection || '';
    await nextTick();
    correctionInputRef.value?.focus();
  }
};

const cancelCorrection = () => {
  if (props.message.feedbackSubmitting) return;
  showCorrectionBox.value = false;
  correctionText.value = props.message.feedbackUserCorrection || '';
};

const submitThumbsDown = () => {
  if (props.message.feedbackSubmitting) return;
  const trimmed = correctionText.value.trim();
  emit('feedback', props.message, {
    score: -1,
    userCorrection: trimmed || null,
  });
};

watch(
  () => props.message.feedbackSubmitting,
  (isSubmitting, wasSubmitting) => {
    if (
      wasSubmitting &&
      !isSubmitting &&
      !props.message.feedbackError &&
      props.message.feedbackScore === -1
    ) {
      showCorrectionBox.value = false;
    }
  }
);
</script>
