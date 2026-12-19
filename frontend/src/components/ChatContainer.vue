<template>
  <div class="flex flex-col h-full w-full font-sans relative bg-bg-main overflow-hidden">
    <!-- Chat Messages Full-Bleed Scroll Canvas -->
    <main
      ref="chatBox"
      @scroll="handleScroll"
      class="flex-1 min-h-0 w-full overflow-y-auto relative scroll-smooth overscroll-contain bg-bg-main"
    >
      <!-- Minimalist Empty State with Neutral Architectural DotGridBackdrop -->
      <div
        v-if="messages.length === 0"
        class="min-h-full w-full flex flex-col items-center justify-center text-center p-4 sm:p-8 relative overflow-hidden"
      >
        <DotGridBackdrop :gap="22" :dot-size="1" />

        <div class="relative z-10 flex flex-col items-center max-w-xl">
          <div class="w-11 h-11 rounded-xl bg-action-primary text-action-primary-fg flex items-center justify-center mb-4 shrink-0">
            <Bot class="w-5 h-5" />
          </div>

          <h3 class="text-base sm:text-lg font-semibold text-text-main tracking-tight">
            企业数字员工
          </h3>
          <p class="text-xs sm:text-sm text-text-secondary mt-1.5 mb-6">
            规章检索、工单协同与审批办理
          </p>

          <!-- Preset Quick Sample Prompts -->
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 w-full">
            <button
              v-for="sample in samplePrompts"
              :key="sample"
              type="button"
              @click="sendSamplePrompt(sample)"
              class="btn-pressable px-3.5 py-2.5 text-left text-xs bg-bg-card hover:bg-bg-hover border border-border-card hover:border-border-strong text-text-secondary hover:text-text-main rounded-lg flex items-center justify-between gap-2 cursor-pointer"
            >
              <span class="line-clamp-1">{{ sample }}</span>
              <ArrowUpRight class="w-3.5 h-3.5 text-text-muted shrink-0" />
            </button>
          </div>
        </div>
      </div>

      <!-- Messages List (Centered Column on Seamless Canvas) -->
      <div
        v-else
        class="w-full max-w-4xl mx-auto px-3 sm:px-6 pt-4 sm:pt-6 pb-8 sm:pb-10"
        :class="preferencesStore.chatDensity === 'compact' ? 'space-y-3' : 'space-y-5'"
      >
        <MessageItem
          v-for="(msg, idx) in messages"
          :key="msg.id"
          :message="msg"
          :is-streaming="isStreaming"
          :is-rewinding="isRewinding"
          @approvalAction="submitApprovalAction"
          @ticketConfirmAction="submitTicketConfirmAction"
          @feedback="(targetMsg, payload) => handleMessageFeedback(targetMsg, payload, idx)"
          @editResend="handleEditResend"
        />
      </div>
    </main>

    <!-- Seamless Floating Bottom Input Zone -->
    <footer class="shrink-0 w-full relative z-20 bg-bg-main pt-2 pb-2 sm:pb-3">
      <!-- Soft Edge Feather Over Scroll Canvas -->
      <div
        class="pointer-events-none absolute -top-6 left-0 right-0 h-6 bg-gradient-to-t from-bg-main to-transparent"
        aria-hidden="true"
      ></div>

      <!-- Floating Scroll-To-Bottom Button -->
      <transition name="popover-up">
        <div
          v-if="!isAtBottom && messages.length > 0"
          class="pointer-events-none absolute bottom-full mb-3 left-0 right-0 z-10"
        >
          <div class="w-full max-w-4xl mx-auto px-3 sm:px-6 flex justify-end">
            <button
              type="button"
              @click="scrollToBottomManual"
              class="btn-secondary pointer-events-auto origin-bottom-right px-3 py-1.5 rounded-full text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer shadow-sm"
              title="回到底部"
            >
              <ArrowDown class="w-3.5 h-3.5" />
              <span>最新消息</span>
            </button>
          </div>
        </div>
      </transition>

      <ChatInput
        :is-streaming="isStreaming"
        :disabled="!isConnected"
        @send="handleSend"
        @abort="abortChat"
      />
    </footer>
  </div>
</template>

<script setup>
import { ref, nextTick, watch, onMounted, onBeforeUnmount } from 'vue';
import { Bot, ArrowDown, ArrowUpRight } from 'lucide-vue-next';
import { useChatStream } from '../composables/useChatStream';
import { useChatStore } from '../stores/chatStore';
import { useAuthStore } from '../stores/authStore';
import { usePreferencesStore } from '../stores/preferencesStore';
import MessageItem from './chat/MessageItem.vue';
import ChatInput from './chat/ChatInput.vue';
import DotGridBackdrop from './ui/DotGridBackdrop.vue';

const authStore = useAuthStore();
const chatStore = useChatStore();
const preferencesStore = usePreferencesStore();

const {
  isConnected,
  isStreaming,
  isRewinding,
  messages,
  currentThreadId,
  sendMessage,
  abortChat,
  editAndResendMessage,
  submitApprovalAction,
  submitTicketConfirmAction,
  submitMessageFeedback,
} = useChatStream();

const chatBox = ref(null);
const isAtBottom = ref(true);

watch(
  isConnected,
  (val) => {
    chatStore.isOnline = val;
  },
  { immediate: true }
);

let lastSyncedSessionId = '';

const syncActiveSessionMessages = async (sessionId) => {
  if (!sessionId) return;
  if (lastSyncedSessionId === sessionId && messages.value.length > 0) return;
  if (lastSyncedSessionId && lastSyncedSessionId !== sessionId) {
    chatStore.syncSessionRuntimeMessages(lastSyncedSessionId, messages.value);
  }
  lastSyncedSessionId = sessionId;
  currentThreadId.value = sessionId;
  isStreaming.value = false;
  const history = await chatStore.loadSessionMessages(sessionId);
  if (chatStore.activeSessionId !== sessionId) return;
  messages.value = history || [];
  autoScrollToBottom();
};

onBeforeUnmount(() => {
  if (lastSyncedSessionId) {
    chatStore.syncSessionRuntimeMessages(lastSyncedSessionId, messages.value);
  }
});

watch(
  () => chatStore.activeSessionId,
  async (newId) => {
    if (newId) {
      await syncActiveSessionMessages(newId);
    }
  }
);

watch(
  () => authStore.currentUsername,
  (newUser, oldUser) => {
    if (newUser === oldUser) return;
    lastSyncedSessionId = '';
    isStreaming.value = false;
    messages.value = [];
  }
);

onMounted(async () => {
  await authStore.ensureSession();
  await chatStore.fetchSessions();
  if (chatStore.activeSessionId) {
    await syncActiveSessionMessages(chatStore.activeSessionId);
  }
});

const samplePrompts = [
  '查询采购与审批SOP标准操作流程',
  '查询IT运维部员工张伟的岗位职级与联系方式',
  '创建P1级工单：核心数据库集群CPU打满',
  '申请大额设备采购：MacBook Pro 16 1台，单价 22999 元',
];

const handleScroll = () => {
  if (!chatBox.value) return;
  const { scrollTop, scrollHeight, clientHeight } = chatBox.value;
  const distanceToBottom = scrollHeight - scrollTop - clientHeight;
  isAtBottom.value = distanceToBottom < 60;
};

const autoScrollToBottom = async () => {
  await nextTick();
  if (chatBox.value && isAtBottom.value) {
    chatBox.value.scrollTop = chatBox.value.scrollHeight;
  }
};

const scrollToBottomManual = () => {
  if (chatBox.value) {
    chatBox.value.scrollTo({
      top: chatBox.value.scrollHeight,
      behavior: 'smooth',
    });
    isAtBottom.value = true;
  }
};

watch(messages, autoScrollToBottom, { deep: true });

const handleSend = async (payload) => {
  const text = typeof payload === 'string' ? payload : payload?.text || '';
  if (!text || isStreaming.value) return;

  if (!chatStore.activeSessionId) {
    await chatStore.createSession('新对话');
    if (chatStore.activeSessionId) {
      currentThreadId.value = chatStore.activeSessionId;
    }
  }

  if (
    chatStore.activeSession &&
    (chatStore.activeSession.title === '新对话' || !chatStore.activeSession.title)
  ) {
    const summary = text.slice(0, 18);
    const newTitle = summary.length >= 18 ? summary + '...' : summary;
    chatStore.renameSession(chatStore.activeSessionId, newTitle);
  }

  // Only forward explicit user directives (@data_source, /slash_command, model).
  // All tool & approval business slots are extracted purely on the backend.
  const customMetadata = {};
  if (typeof payload === 'object' && payload.source) {
    customMetadata.data_source = payload.source;
  }
  if (typeof payload === 'object' && payload.sourceId) {
    customMetadata.data_source_id = payload.sourceId;
  }
  if (typeof payload === 'object' && payload.slashCommand) {
    customMetadata.slash_command = payload.slashCommand;
  }
  if (typeof payload === 'object' && payload.model) {
    customMetadata.model = payload.model;
  }

  isAtBottom.value = true;
  sendMessage(text, customMetadata, chatStore.activeSessionId);
};

const sendSamplePrompt = (promptText) => {
  handleSend(promptText);
};

const findPrecedingUserPrompt = (targetMsg, msgIndex) => {
  const list = messages.value || [];
  let idx =
    typeof msgIndex === 'number' && msgIndex >= 0
      ? msgIndex
      : list.findIndex((m) => m === targetMsg || (targetMsg?.id && m.id === targetMsg.id));
  if (idx < 0) idx = list.length - 1;
  for (let i = idx - 1; i >= 0; i -= 1) {
    const candidate = list[i];
    if (candidate && (candidate.role === 'user' || candidate.sender === 'user') && candidate.content) {
      return String(candidate.content);
    }
  }
  return '';
};

const handleMessageFeedback = async (targetMsg, payload = {}, msgIndex = -1) => {
  if (!targetMsg) return;
  const prompt = findPrecedingUserPrompt(targetMsg, msgIndex);
  const sessionId = chatStore.activeSessionId || currentThreadId.value || '';
  await submitMessageFeedback(targetMsg, {
    score: payload.score,
    userCorrection: payload.userCorrection ?? null,
    sessionId,
    prompt,
  });
};

const handleEditResend = async (targetMsg, newContent, done) => {
  try {
    const res = await editAndResendMessage({
      messageId: targetMsg?.dbMessageId || targetMsg?.id,
      newContent,
    });
    if (res?.ok) {
      isAtBottom.value = true;
      autoScrollToBottom();
    }
    if (typeof done === 'function') {
      done(res);
    }
  } catch {
    if (typeof done === 'function') {
      done({ ok: false, error: '暂时无法重新发送该消息，请稍后重试。' });
    }
  }
};
</script>
