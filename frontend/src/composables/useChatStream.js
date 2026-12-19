import { ref, watch, onMounted, onUnmounted } from 'vue';
import { useApprovalStore } from '../stores/approvalStore';
import { useAuthStore } from '../stores/authStore';
import { useChatStore } from '../stores/chatStore';
import { useTicketStore } from '../stores/ticketStore';
import { confirmTicketDrafts } from '../api/tickets';
import { rewindChatSession } from '../api/chat';

export function useChatStream(clientId = 'vue3_client_stream') {
  const authStore = useAuthStore();
  const chatStore = useChatStore();
  const isConnected = ref(false);
  const isStreaming = ref(false);
  const isRewinding = ref(false);
  const messages = ref([]);
  const currentThreadId = ref(`thread_ws_${Date.now().toString().slice(-6)}`);
  const activeNodes = ref([]);

  let ws = null;
  let heartbeatTimer = null;
  let reconnectTimer = null;
  let isIntentionalClose = false;
  let activeRequestId = '';
  const abortedRequestIds = new Set();
  let pendingTokenBuffer = '';
  let pendingThoughtBuffer = '';
  let pendingTargetMsg = null;
  let pendingTargetSessionId = '';
  let pendingTargetThreadId = '';
  let rafId = null;
  let rafIsTimeout = false;

  const STOP_NOTICE_TEXT = '> *已响应您的操作，停止当前生成。*';
  const PERSISTED_MSG_ID_RE = /^(?:db_msg_)?([1-9]\d*)$/;

  const parsePersistedDbMessageId = (rawId) => {
    const text = String(rawId || '').trim();
    const match = text.match(PERSISTED_MSG_ID_RE);
    return match ? `db_msg_${match[1]}` : '';
  };

  const generateLocalMsgId = (prefix) =>
    `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;

  const backfillStartUserMessageId = (event = {}) => {
    const normalizedDbId = parsePersistedDbMessageId(event.user_message_id);
    if (!normalizedDbId) return;
    const evReqId = String(event.request_id || '').trim();
    const list = messages.value || [];

    let aiIdx = -1;
    if (evReqId) {
      for (let i = list.length - 1; i >= 0; i -= 1) {
        const candidate = list[i];
        if (candidate && candidate.sender === 'ai' && candidate.requestId === evReqId) {
          aiIdx = i;
          break;
        }
      }
    } else {
      for (let i = list.length - 1; i >= 0; i -= 1) {
        const candidate = list[i];
        if (candidate && candidate.sender === 'ai') {
          aiIdx = i;
          break;
        }
      }
    }

    let aiMsg = aiIdx !== -1 ? list[aiIdx] : null;
    let targetUserMsg = null;
    if (aiMsg) {
      const originAfterId = String(aiMsg._originAfterMessageId || '').trim();
      if (originAfterId) {
        targetUserMsg =
          list.find(
            (m) =>
              m &&
              (m.role === 'user' || m.sender === 'user') &&
              (String(m.id || '') === originAfterId || String(m.dbMessageId || '') === originAfterId)
          ) || null;
      }
      if (!targetUserMsg) {
        for (let i = aiIdx - 1; i >= 0; i -= 1) {
          const candidate = list[i];
          if (candidate && (candidate.role === 'user' || candidate.sender === 'user')) {
            targetUserMsg = candidate;
            break;
          }
        }
      }
    } else if (!evReqId) {
      for (let i = list.length - 1; i >= 0; i -= 1) {
        const candidate = list[i];
        if (candidate && (candidate.role === 'user' || candidate.sender === 'user')) {
          targetUserMsg = candidate;
          break;
        }
      }
    }

    if (targetUserMsg) {
      targetUserMsg.dbMessageId = normalizedDbId;
      if (aiMsg) {
        aiMsg._originAfterMessageId = normalizedDbId;
      }
      const targetSid = String(
        event.session_id || chatStore.activeSessionId || currentThreadId.value || ''
      ).trim();
      if (targetSid) {
        chatStore.setUserMessageDbId(targetSid, targetUserMsg.id, normalizedDbId);
      }
    }
  };

  const recordAbortedRequestId = (reqId) => {
    const normalized = String(reqId || '').trim();
    if (!normalized) return;
    if (abortedRequestIds.has(normalized)) {
      abortedRequestIds.delete(normalized);
    }
    abortedRequestIds.add(normalized);
    while (abortedRequestIds.size > 50) {
      const oldest = abortedRequestIds.values().next().value;
      if (!oldest) break;
      abortedRequestIds.delete(oldest);
    }
  };

  const freezeMessageThoughtState = (msg, { lockTimer = true } = {}) => {
    if (!msg) return;
    if (lockTimer && msg.thoughtStartTime && msg.durationSeconds == null) {
      msg.durationSeconds = Number(
        Math.max(0, (Date.now() - msg.thoughtStartTime) / 1000).toFixed(1)
      );
    }
    msg.isThinking = false;
    msg.isStreaming = false;
    msg.completed = true;
  };

  const appendStopNotice = (msg) => {
    if (!msg || msg._stopNoticeAppended) return;
    msg._stopNoticeAppended = true;
    const existing = String(msg.content || '');
    if (existing.includes('已响应您的操作，停止当前生成')) return;
    msg.content = existing.trim() ? `${existing}\n\n${STOP_NOTICE_TEXT}` : STOP_NOTICE_TEXT;
  };

  const cancelPendingStreamRaf = () => {
    if (rafId !== null) {
      if (rafIsTimeout) {
        clearTimeout(rafId);
      } else if (typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(rafId);
      } else {
        clearTimeout(rafId);
      }
      rafId = null;
      rafIsTimeout = false;
    }
  };

  const flushPendingStreamBuffers = () => {
    const tokenChunk = pendingTokenBuffer;
    const thoughtChunk = pendingThoughtBuffer;
    const targetMsg = pendingTargetMsg;
    const targetSessionId = pendingTargetSessionId;
    const targetThreadId = pendingTargetThreadId;

    pendingTokenBuffer = '';
    pendingThoughtBuffer = '';
    pendingTargetMsg = null;
    pendingTargetSessionId = '';
    pendingTargetThreadId = '';

    if (!targetMsg || (!tokenChunk && !thoughtChunk)) {
      return;
    }

    // Cross-session isolation: never mutate messages belonging to another session after switching
    const activeSid = String(chatStore.activeSessionId || '').trim();
    const activeTid = String(currentThreadId.value || '').trim();
    const isSameSession =
      (!targetSessionId || !activeSid || targetSessionId === activeSid) &&
      (!targetThreadId || !activeTid || targetThreadId === activeTid);
    const stillInMessages = messages.value.includes(targetMsg);

    if (!stillInMessages && !isSameSession) {
      return;
    }

    if (thoughtChunk) {
      if (!targetMsg.thought) targetMsg.thought = '';
      targetMsg.thought += thoughtChunk;
    }
    if (tokenChunk) {
      targetMsg.content += tokenChunk;
    }
  };

  const scheduleStreamFlush = () => {
    if (rafId !== null) return;
    const useRaf =
      typeof requestAnimationFrame === 'function' &&
      (typeof document === 'undefined' || !document.hidden);
    if (useRaf) {
      rafIsTimeout = false;
      rafId = requestAnimationFrame(() => {
        rafId = null;
        rafIsTimeout = false;
        flushPendingStreamBuffers();
      });
    } else {
      rafIsTimeout = true;
      rafId = setTimeout(() => {
        rafId = null;
        rafIsTimeout = false;
        flushPendingStreamBuffers();
      }, 16);
    }
  };

  const nodeNaturalMapping = {
    router: '理解问题',
    retrieve: '查阅制度',
    rerank: '筛选依据',
    agent: '拆解任务',
    tool: '查询数据',
    approval: '准备审批',
    ticket_confirm: '整理工单',
    generate: '组织回复',
  };

  const mergeCreatedTickets = (existingTickets = [], incomingTickets = []) => {
    const result = [];
    const seen = new Map();
    const appendItem = (item) => {
      if (!item || typeof item !== 'object') return;
      const key = String(item.ticket_id || item.id || '').trim();
      if (key) {
        if (seen.has(key)) {
          const idx = seen.get(key);
          result[idx] = { ...result[idx], ...item };
        } else {
          seen.set(key, result.length);
          result.push({ ...item });
        }
      } else {
        result.push({ ...item });
      }
    };
    for (const item of Array.isArray(existingTickets) ? existingTickets : []) appendItem(item);
    for (const item of Array.isArray(incomingTickets) ? incomingTickets : []) appendItem(item);
    return result;
  };

  const isForeignSessionEvent = (event = {}) => {
    const evTid = String(event.thread_id || '').trim();
    const evSid = String(event.session_id || '').trim();
    const activeSid = String(chatStore.activeSessionId || '').trim();
    const activeTid = String(currentThreadId.value || '').trim();
    if (evSid && activeSid && evSid !== activeSid && (!evTid || evTid !== activeTid)) {
      return true;
    }
    if (evTid && activeTid && evTid !== activeTid && (!evSid || evSid !== activeSid)) {
      return true;
    }
    return false;
  };

  const resolveMessageOriginContext = (msg) => {
    const list = messages.value || [];
    const idx = list.findIndex((m) => m === msg || (msg?.id && m.id === msg.id));
    let afterId = String(msg?._originAfterMessageId || '').trim();
    let promptSnippet = String(msg?._originUserPrompt || '').trim();
    if ((!afterId || !promptSnippet) && idx > 0) {
      for (let i = idx - 1; i >= 0; i -= 1) {
        const candidate = list[i];
        if (candidate && (candidate.role === 'user' || candidate.sender === 'user')) {
          if (!afterId) afterId = String(candidate.id || '').trim();
          if (!promptSnippet) promptSnippet = String(candidate.content || '').trim();
          break;
        }
      }
    }
    return {
      afterMessageId: afterId,
      userPromptSnippet: promptSnippet.slice(0, 120),
    };
  };

  const syncDraftMessageToStore = (msg) => {
    if (!msg || !msg.ticketDraftData) return;
    const resolvedSid =
      String(msg.ticketDraftData.session_id || '').trim() ||
      String(chatStore.activeSessionId || '').trim() ||
      String(currentThreadId.value || '').trim();
    if (!resolvedSid) return;
    const origin = resolveMessageOriginContext(msg);
    chatStore.upsertSessionTicketDraft(resolvedSid, msg.ticketDraftData, {
      cacheKey: msg.ticketDraftData._cacheKey || msg.id,
      messageId: String(msg.id || '').startsWith('db_msg_') ? '' : String(msg.id || ''),
      dbMessageId: String(msg.id || '').startsWith('db_msg_')
        ? String(msg.id || '')
        : String(msg.dbMessageId || ''),
      threadId: String(msg.ticketDraftData.thread_id || currentThreadId.value || ''),
      requestId: String(msg.requestId || msg.ticketDraftData.request_id || ''),
      afterMessageId: origin.afterMessageId,
      userPromptSnippet: origin.userPromptSnippet,
      content: msg.content,
      thought: msg.thought,
      thoughtTitle: msg.thoughtTitle,
      durationSeconds: msg.durationSeconds,
      nodeSteps: msg.nodeSteps,
      sources: msg.sources,
      toolLogs: msg.toolLogs,
      timestamp: msg.timestamp,
    });
  };

  const expireLocalPendingDrafts = ({
    threadId = '',
    requestId = '',
    draftIds = [],
    expiredMessage = '先前的工单确认草稿已过期失效。',
  } = {}) => {
    const targetTid = String(threadId || '').trim();
    const targetReqId = String(requestId || '').trim();
    const targetDraftIds = Array.isArray(draftIds)
      ? draftIds.map((id) => String(id || '').trim()).filter(Boolean)
      : [];
    const hasFilter = Boolean(targetTid || targetReqId || targetDraftIds.length > 0);

    for (const msg of messages.value) {
      if (!msg || !msg.ticketDraftData) continue;
      if (String(msg.ticketDraftData.status || 'PENDING').toUpperCase() !== 'PENDING') continue;

      if (hasFilter) {
        const msgTid = String(msg.ticketDraftData.thread_id || '').trim();
        const msgReqId = String(msg.requestId || msg.ticketDraftData.request_id || '').trim();
        const msgDraftIds = (Array.isArray(msg.ticketDraftData.drafts) ? msg.ticketDraftData.drafts : [])
          .map((d) => String(d?.draft_id || d?.id || '').trim())
          .filter(Boolean);

        if (targetReqId && msgReqId && targetReqId !== msgReqId) continue;
        if (targetTid && msgTid && targetTid !== msgTid) continue;
        const reqMatched = Boolean(targetReqId && msgReqId && targetReqId === msgReqId);
        if (
          targetDraftIds.length > 0 &&
          msgDraftIds.length > 0 &&
          !msgDraftIds.some((id) => targetDraftIds.includes(id)) &&
          !reqMatched
        ) {
          continue;
        }
      }

      msg.ticketDraftData = null;
      msg.ticketConfirmSubmitting = false;
      msg.ticketConfirmError = '';
      if (!String(msg.content || '').trim()) {
        msg.content = expiredMessage;
      }
      freezeMessageThoughtState(msg, { lockTimer: false });
    }
  };

  const handleTicketDraftExpiredEvent = (event) => {
    if (isForeignSessionEvent(event)) return;
    const expiredTid = String(event.expired_thread_id || event.thread_id || '').trim();
    const expiredSid = String(
      event.expired_session_id || event.session_id || chatStore.activeSessionId || currentThreadId.value || ''
    ).trim();
    const expiredReqId = String(event.expired_request_id || '').trim();
    const expiredDraftIds = Array.isArray(event.draft_ids) ? event.draft_ids : [];
    const expiredMsgText =
      typeof event.message === 'string' && event.message.trim()
        ? event.message.trim()
        : '先前的工单确认草稿已过期失效。';

    expireLocalPendingDrafts({
      threadId: expiredTid,
      requestId: expiredReqId,
      draftIds: expiredDraftIds,
      expiredMessage: expiredMsgText,
    });

    const filterOpts = {
      threadId: expiredTid,
      requestId: expiredReqId,
      draftIds: expiredDraftIds,
    };
    if (expiredSid) {
      chatStore.expireSessionTicketDrafts(expiredSid, filterOpts);
    }
    const activeSid = String(chatStore.activeSessionId || '').trim();
    if (activeSid && activeSid !== expiredSid) {
      chatStore.expireSessionTicketDrafts(activeSid, filterOpts);
    }
  };

  const handleTicketCreatedEvent = (event) => {
    const incomingTickets = Array.isArray(event.tickets) ? event.tickets : [];
    if (incomingTickets.length > 0) {
      try {
        const ticketStore = useTicketStore();
        ticketStore.ingestTicketEvents(incomingTickets, { source: 'ws', notify: true });
      } catch (e) {
        console.warn('[ChatStream] Ingest ticket_created event failed:', e);
      }
    }

    if (isForeignSessionEvent(event)) return;
    const evTid = String(event.thread_id || '').trim();
    const evSid = String(event.session_id || '').trim();

    const targetMsg = [...messages.value].reverse().find(
      (m) =>
        m &&
        m.ticketDraftData &&
        (!evTid || m.ticketDraftData.thread_id === evTid) &&
        (!evSid || !m.ticketDraftData.session_id || m.ticketDraftData.session_id === evSid)
    );
    if (!targetMsg || !targetMsg.ticketDraftData) return;
    if (targetMsg.ticketDraftData.status === 'CANCELLED') return;

    targetMsg.ticketDraftData.status = 'CONFIRMED';
    if (!targetMsg.ticketDraftData.action) {
      targetMsg.ticketDraftData.action = 'confirm';
    }
    targetMsg.ticketDraftData.createdTickets = mergeCreatedTickets(
      targetMsg.ticketDraftData.createdTickets,
      incomingTickets
    );
    targetMsg.ticketDraftData.submittedAt =
      targetMsg.ticketDraftData.submittedAt || new Date().toLocaleTimeString('zh-CN');

    const rtMsg = typeof event.message === 'string' ? event.message.trim() : '';
    if (rtMsg) {
      if (!targetMsg.ticketDraftData.resultMessage) {
        targetMsg.ticketDraftData.resultMessage = rtMsg;
      }
      if (!targetMsg.content) {
        targetMsg.content = rtMsg;
      }
    }
    targetMsg.ticketConfirmError = '';
    targetMsg.ticketDraftData._statsRefreshed = true;
    syncDraftMessageToStore(targetMsg);
  };

  const startHeartbeat = () => {
    stopHeartbeat();
    heartbeatTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: 'ping', timestamp: Date.now() }));
        } catch (e) {
          console.warn('[ChatStream] Heartbeat failed:', e);
        }
      }
    }, 30000);
  };

  const stopHeartbeat = () => {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  };

  const clearReconnectTimer = () => {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  };

  let isConnecting = false;

  const connect = () => {
    if (!authStore.token) return;
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    if (isConnecting) return;
    isConnecting = true;
    isIntentionalClose = false;
    clearReconnectTimer();

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    const tokenQuery = `?token=${encodeURIComponent(authStore.token)}`;
    const wsUrl = `${protocol}//${host}/api/v1/ws/chat/${clientId}${tokenQuery}`;

    try {
      ws = new WebSocket(wsUrl);
    } catch (e) {
      isConnecting = false;
      return;
    }

    ws.onopen = () => {
      isConnecting = false;
      isConnected.value = true;
      startHeartbeat();
      console.log('[ChatStream] WebSocket Connected:', `${protocol}//${host}/api/v1/ws/chat/${clientId}`);
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === 'pong') return;
        handleWsEvent(data);
      } catch (err) {
        console.error('[ChatStream] Message Parse Error:', err);
      }
    };

    ws.onerror = (err) => {
      console.error('[ChatStream] Error:', err);
      isConnecting = false;
      isConnected.value = false;
    };

    ws.onclose = (event) => {
      isConnecting = false;
      isConnected.value = false;
      stopHeartbeat();
      cancelPendingStreamRaf();
      flushPendingStreamBuffers();
      if (isStreaming.value) {
        const trailingAi = [...messages.value].reverse().find((m) => m && m.sender === 'ai');
        if (trailingAi && !trailingAi.completed) {
          freezeMessageThoughtState(trailingAi);
        }
        activeRequestId = '';
        isStreaming.value = false;
        activeNodes.value = [];
      }
      if (isIntentionalClose) return;
      if (event && event.code === 4401) {
        authStore.handleUnauthorized();
        return;
      }
      if (authStore.token) {
        console.log('[ChatStream] Disconnected. Silent auto-reconnect in 3s...');
        reconnectTimer = setTimeout(connect, 3000);
      }
    };
  };

  const disconnect = () => {
    isIntentionalClose = true;
    clearReconnectTimer();
    stopHeartbeat();
    cancelPendingStreamRaf();
    flushPendingStreamBuffers();
    isConnecting = false;
    if (ws) {
      ws.close();
      ws = null;
    }
    isConnected.value = false;
  };

  const handleWsEvent = (event) => {
    const {
      type,
      thread_id,
      session_id,
      node,
      content,
      tool,
      status,
      input,
      output,
      approval_data,
      final_answer,
      message,
      message_id,
    } = event;

    if (type === 'ticket_created') {
      handleTicketCreatedEvent(event);
      return;
    }

    if (isForeignSessionEvent(event)) {
      return;
    }

    if (type === 'ticket_draft_expired') {
      handleTicketDraftExpiredEvent(event);
      return;
    }

    if (type === 'start' && event.user_message_id) {
      backfillStartUserMessageId(event);
    }

    const evReqId = String(event.request_id || '').trim();
    if (evReqId && abortedRequestIds.has(evReqId)) {
      return;
    }
    if (evReqId && activeRequestId && evReqId !== activeRequestId) {
      return;
    }

    let currentMsg = null;
    if (evReqId) {
      currentMsg =
        [...messages.value].reverse().find((m) => m && m.sender === 'ai' && m.requestId === evReqId) ||
        null;
    }
    if (!currentMsg) {
      const tail = messages.value[messages.value.length - 1];
      if (tail && tail.sender === 'ai') {
        if (!evReqId || !tail.requestId || tail.requestId === evReqId) {
          currentMsg = tail;
        }
      }
    }

    if (!currentMsg || currentMsg.sender !== 'ai') {
      if (type !== 'start') return;
    }

    if (currentMsg && (currentMsg.aborted || currentMsg.completed) && type !== 'start') {
      return;
    }
    if (type === 'start' && currentMsg && currentMsg.aborted) {
      return;
    }

    // 终态安全守护：收到终态事件时立即解除输入锁，防止发送按钮卡在停止方块
    if (['complete', 'cancelled', 'error', 'interrupt', 'ticket_draft_confirm'].includes(type)) {
      isStreaming.value = false;
      activeNodes.value = [];
    }

    switch (type) {
      case 'start':
        if (pendingTargetMsg && pendingTargetMsg !== currentMsg) {
          cancelPendingStreamRaf();
          flushPendingStreamBuffers();
        }
        if (evReqId && !activeRequestId) {
          activeRequestId = evReqId;
        }
        isStreaming.value = true;
        activeNodes.value = ['router'];
        if (currentMsg && currentMsg.sender === 'ai') {
          if (evReqId && !currentMsg.requestId) {
            currentMsg.requestId = evReqId;
          }
          currentMsg.aborted = false;
          currentMsg._stopNoticeAppended = false;
          currentMsg.isStreaming = true;
          currentMsg.isThinking = true;
          currentMsg.thoughtStartTime = Date.now();
          currentMsg.thoughtTitle = '正在思考';
        }
        break;

      case 'node_start':
        if (node && currentMsg) {
          const naturalTitle = event.title || nodeNaturalMapping[node] || '处理中';
          currentMsg.thoughtTitle = naturalTitle;
          if (!currentMsg.nodeSteps.includes(naturalTitle)) {
            currentMsg.nodeSteps.push(naturalTitle);
          }
        }
        activeNodes.value = [node];
        break;

      case 'thought_step':
        if (currentMsg) {
          const stepText = event.title || event.detail;
          if (stepText && !currentMsg.nodeSteps.includes(stepText)) {
            currentMsg.nodeSteps.push(stepText);
          }
          currentMsg.thoughtTitle = event.title || currentMsg.thoughtTitle;
        }
        break;

      case 'sources':
        if (currentMsg && event.sources && Array.isArray(event.sources)) {
          currentMsg.sources = event.sources;
        }
        break;

      case 'thought':
        if (currentMsg) {
          const thoughtChunk =
            typeof content === 'string'
              ? content
              : content != null
                ? String(content)
                : '';
          if (thoughtChunk) {
            if (pendingTargetMsg && pendingTargetMsg !== currentMsg) {
              cancelPendingStreamRaf();
              flushPendingStreamBuffers();
            }
            pendingTargetMsg = currentMsg;
            pendingTargetSessionId = String(chatStore.activeSessionId || '').trim();
            pendingTargetThreadId = String(currentThreadId.value || '').trim();
            pendingThoughtBuffer += thoughtChunk;
            scheduleStreamFlush();
          }
          currentMsg.isStreaming = true;
          currentMsg.isThinking = true;
        }
        break;

      case 'token':
        if (currentMsg) {
          // 首个正文 token 输出时，立即锁定实际思考耗时秒数（不等待 rAF 刷新）
          if (currentMsg.isThinking) {
            currentMsg.isThinking = false;
            if (currentMsg.thoughtStartTime && currentMsg.durationSeconds == null) {
              currentMsg.durationSeconds = Number(
                Math.max(0, (Date.now() - currentMsg.thoughtStartTime) / 1000).toFixed(1)
              );
            }
          }
          const tokenChunk =
            typeof content === 'string'
              ? content
              : content != null
                ? String(content)
                : '';
          if (tokenChunk) {
            if (pendingTargetMsg && pendingTargetMsg !== currentMsg) {
              cancelPendingStreamRaf();
              flushPendingStreamBuffers();
            }
            pendingTargetMsg = currentMsg;
            pendingTargetSessionId = String(chatStore.activeSessionId || '').trim();
            pendingTargetThreadId = String(currentThreadId.value || '').trim();
            pendingTokenBuffer += tokenChunk;
            scheduleStreamFlush();
          }
          currentMsg.isStreaming = true;
        }
        break;

      case 'tool_log':
        if (currentMsg) {
          currentMsg.toolLogs.push({
            tool,
            status,
            input,
            output,
            timestamp: new Date().toLocaleTimeString()
          });

          // 结构化转译为业务知识来源卡片
          if (tool === 'rag_retrieval' || tool === 'knowledge_search' || output) {
            const docTitle = (input && typeof input === 'object' && input.query)
              ? `《企业规章知识检索：${input.query}》`
              : (typeof input === 'string' ? `《制度条款：${input}》` : '《企业协同管理制度指南》');

            const snippetText = typeof output === 'string'
              ? output.slice(0, 160)
              : JSON.stringify(output).slice(0, 160);

            currentMsg.sources.push({
              doc_id: `SOP-2026-0${currentMsg.sources.length + 1}`,
              title: docTitle,
              snippet: snippetText,
              tag: tool || '制度核验',
            });
          }
        }
        break;

      case 'interrupt':
        cancelPendingStreamRaf();
        flushPendingStreamBuffers();
        if (currentMsg) {
          currentMsg.interruptData = approval_data;
          freezeMessageThoughtState(currentMsg);
        }
        if (!evReqId || activeRequestId === evReqId) {
          activeRequestId = '';
        }
        try {
          const approvalStore = useApprovalStore();
          approvalStore.addPendingApproval(approval_data);
        } catch (e) {
          console.warn('[ChatStream] Sync to approvalStore failed:', e);
        }
        isStreaming.value = false;
        activeNodes.value = [];
        break;

      case 'ticket_draft_confirm': {
        cancelPendingStreamRaf();
        flushPendingStreamBuffers();
        const draftTargetMsg =
          currentMsg && currentMsg.sender === 'ai'
            ? currentMsg
            : [...messages.value].reverse().find((m) => m && m.sender === 'ai');
        if (draftTargetMsg && !draftTargetMsg.aborted) {
          freezeMessageThoughtState(draftTargetMsg);
          draftTargetMsg.ticketConfirmSubmitting = false;
          draftTargetMsg.ticketConfirmError = '';

          const resolvedThreadId = String(thread_id || currentThreadId.value || '').trim();
          const resolvedSessionId = String(
            session_id || chatStore.activeSessionId || resolvedThreadId
          ).trim();

          draftTargetMsg.ticketDraftData = {
            thread_id: resolvedThreadId,
            session_id: resolvedSessionId,
            request_id: evReqId || draftTargetMsg.requestId || '',
            status: 'PENDING',
            action: null,
            drafts: Array.isArray(event.drafts) ? event.drafts : [],
            editable_fields: Array.isArray(event.editable_fields)
              ? event.editable_fields
              : ['title', 'description', 'department', 'ticket_type', 'priority'],
            sla_metadata:
              event.sla_metadata && typeof event.sla_metadata === 'object'
                ? event.sla_metadata
                : {},
            department_options: Array.isArray(event.department_options)
              ? event.department_options
              : [],
            ticket_type_options: Array.isArray(event.ticket_type_options)
              ? event.ticket_type_options
              : [],
            priority_options: Array.isArray(event.priority_options)
              ? event.priority_options
              : [],
            createdTickets: [],
            resultMessage: '',
            comment: '',
            submittedAt: null,
            _statsRefreshed: false,
            _cacheKey: draftTargetMsg.id,
          };
          syncDraftMessageToStore(draftTargetMsg);
        }
        if (!evReqId || activeRequestId === evReqId) {
          activeRequestId = '';
        }
        isStreaming.value = false;
        activeNodes.value = [];
        break;
      }

      case 'complete':
        cancelPendingStreamRaf();
        flushPendingStreamBuffers();
        if (currentMsg) {
          if (final_answer && !currentMsg.content) {
            currentMsg.content = final_answer;
          }
          if (message_id) {
            currentMsg.dbMessageId = String(message_id);
          }
          freezeMessageThoughtState(currentMsg);
          if (currentMsg.toolLogs && currentMsg.toolLogs.some((l) => l.tool === 'create_ticket')) {
            try {
              const ticketStore = useTicketStore();
              ticketStore.fetchStats('auto');
            } catch (e) {
              console.warn('[ChatStream] Sync to ticketStore failed:', e);
            }
          }
        }
        if (!evReqId || activeRequestId === evReqId) {
          activeRequestId = '';
        }
        isStreaming.value = false;
        activeNodes.value = [];
        break;

      case 'cancelled':
        cancelPendingStreamRaf();
        flushPendingStreamBuffers();
        if (evReqId) {
          recordAbortedRequestId(evReqId);
        }
        if (currentMsg) {
          freezeMessageThoughtState(currentMsg);
          currentMsg.aborted = true;
          appendStopNotice(currentMsg);
        }
        if (!evReqId || activeRequestId === evReqId) {
          activeRequestId = '';
        }
        isStreaming.value = false;
        activeNodes.value = [];
        break;

      case 'error':
        cancelPendingStreamRaf();
        flushPendingStreamBuffers();
        if (currentMsg) {
          const detailText = event.status === 403
            ? (message || '当前账号无权操作该会话。')
            : '系统服务暂时繁忙，已为您自动转入离线工单保障状态。';
          const existing = String(currentMsg.content || '');
          currentMsg.content = existing.trim() ? `${existing}\n\n> *${detailText}*` : `> *${detailText}*`;
          freezeMessageThoughtState(currentMsg);
        }
        if (!evReqId || activeRequestId === evReqId) {
          activeRequestId = '';
        }
        isStreaming.value = false;
        activeNodes.value = [];
        break;

      default:
        break;
    }
  };

  const sendMessage = (text, customMetadata = {}, explicitSessionId = null) => {
    if (!text.trim() || !isConnected.value || isStreaming.value) return;
    cancelPendingStreamRaf();
    flushPendingStreamBuffers();

    const targetSessionId = explicitSessionId || currentThreadId.value;
    const storeSessionId = String(
      explicitSessionId || chatStore.activeSessionId || currentThreadId.value || ''
    ).trim();

    expireLocalPendingDrafts();
    if (storeSessionId) {
      chatStore.expireSessionTicketDrafts(storeSessionId);
    }

    const userMsg = {
      id: generateLocalMsgId('msg_u'),
      dbMessageId: null,
      sender: 'user',
      role: 'user',
      content: text,
      timestamp: new Date().toLocaleTimeString(),
    };
    messages.value.push(userMsg);

    const requestId = `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    activeRequestId = requestId;

    const aiMsg = {
      id: generateLocalMsgId('msg_ai'),
      sender: 'ai',
      role: 'assistant',
      requestId,
      aborted: false,
      _stopNoticeAppended: false,
      _originAfterMessageId: String(userMsg.id || ''),
      _originUserPrompt: text,
      content: '',
      thought: '',
      thoughtStartTime: Date.now(),
      durationSeconds: undefined,
      thoughtTitle: '正在思考',
      thoughts: [],
      sources: [],
      nodeSteps: [],
      toolLogs: [],
      interruptData: null,
      ticketDraftData: null,
      ticketConfirmSubmitting: false,
      ticketConfirmError: '',
      dbMessageId: null,
      feedbackScore: null,
      feedbackSubmitting: false,
      feedbackError: '',
      feedbackUserCorrection: '',
      isStreaming: true,
      isThinking: true,
      completed: false,
      timestamp: new Date().toLocaleTimeString(),
    };
    messages.value.push(aiMsg);

    const payload = {
      message: text,
      thread_id: currentThreadId.value,
      user_id: authStore.currentUsername || 'employee',
      session_id: targetSessionId,
      request_id: requestId,
      metadata: {
        ...customMetadata,
        user_role: authStore.currentRole,
        department: authStore.department,
        department_code: authStore.departmentCode,
        display_name: authStore.displayName,
      },
    };

    isStreaming.value = true;
    try {
      ws.send(JSON.stringify(payload));
    } catch (err) {
      console.error('[ChatStream] Send Error:', err);
      if (activeRequestId === requestId) activeRequestId = '';
      freezeMessageThoughtState(aiMsg);
      isStreaming.value = false;
      activeNodes.value = [];
    }
  };

  const abortChat = async () => {
    const trailingAi = [...messages.value].reverse().find((m) => m && m.sender === 'ai');
    const hasInFlightMsg = Boolean(
      trailingAi &&
        !trailingAi.completed &&
        !trailingAi.aborted &&
        (trailingAi.isStreaming || trailingAi.isThinking)
    );
    if (!isStreaming.value && !activeRequestId && !hasInFlightMsg) return;

    const targetReqId = String(activeRequestId || trailingAi?.requestId || '').trim();
    const targetThreadId = String(currentThreadId.value || '').trim();
    const targetSessionId = String(chatStore.activeSessionId || targetThreadId).trim();

    // Optimistic local freeze FIRST (before any WS/HTTP I/O)
    cancelPendingStreamRaf();
    flushPendingStreamBuffers();

    if (targetReqId) {
      recordAbortedRequestId(targetReqId);
      if (activeRequestId === targetReqId) {
        activeRequestId = '';
      }
    } else {
      activeRequestId = '';
    }

    const targetMsg =
      (targetReqId &&
        [...messages.value]
          .reverse()
          .find((m) => m && m.sender === 'ai' && m.requestId === targetReqId)) ||
      (messages.value.length > 0 && messages.value[messages.value.length - 1]?.sender === 'ai'
        ? messages.value[messages.value.length - 1]
        : trailingAi);

    if (targetMsg) {
      freezeMessageThoughtState(targetMsg);
      targetMsg.aborted = true;
      appendStopNotice(targetMsg);
    }

    isStreaming.value = false;
    activeNodes.value = [];

    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(
          JSON.stringify({
            type: 'abort',
            thread_id: targetThreadId,
            session_id: targetSessionId,
            request_id: targetReqId,
          })
        );
      } catch (wsErr) {
        console.warn('[ChatStream] WS Abort Send Warning:', wsErr);
      }
    }

    try {
      await fetch('/api/v1/chat/abort', {
        method: 'POST',
        headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          thread_id: targetThreadId,
          request_id: targetReqId || null,
        }),
      });
    } catch (err) {
      console.error('[ChatStream] Abort Error:', err);
    }
  };

  const editAndResendMessage = async ({ messageId, newContent } = {}) => {
    const cleanContent = String(newContent || '').trim();
    if (!cleanContent) {
      return { ok: false, error: '请输入提问内容' };
    }
    if (isStreaming.value) {
      return { ok: false, error: '请先暂停当前回复' };
    }
    if (isRewinding.value) {
      return { ok: false, error: '重新发送中...' };
    }
    if (!isConnected.value || !ws || ws.readyState !== WebSocket.OPEN) {
      return { ok: false, error: '连接已断开，请稍后重试。' };
    }

    const rawId = String(messageId || '').trim();
    const list = messages.value || [];
    const targetIdx = list.findIndex(
      (m) =>
        m &&
        (m.role === 'user' || m.sender === 'user') &&
        (String(m.id || '') === rawId || String(m.dbMessageId || '') === rawId)
    );
    if (targetIdx === -1) {
      return { ok: false, error: '未找到要编辑的历史消息，请刷新后重试。' };
    }

    const targetMsg = list[targetIdx];
    const persistedId = parsePersistedDbMessageId(targetMsg.dbMessageId || targetMsg.id || rawId);
    if (!persistedId) {
      return { ok: false, error: '消息正在保存，请稍候' };
    }

    const sessionId = String(chatStore.activeSessionId || currentThreadId.value || '').trim();
    const threadId = String(currentThreadId.value || sessionId).trim();
    if (!sessionId) {
      return { ok: false, error: '缺少当前会话信息，请刷新后重试。' };
    }

    isRewinding.value = true;
    try {
      const rewindRes = await rewindChatSession(
        sessionId,
        {
          messageId: persistedId,
          threadId,
          newContent: cleanContent,
        },
        {
          headers: authStore.getAuthHeaders(),
          onUnauthorized: () => authStore.handleUnauthorized(),
        }
      );

      if (!rewindRes.ok) {
        return {
          ok: false,
          status: rewindRes.status,
          error: rewindRes.error || '暂时无法重新发送该消息，请稍后重试。',
        };
      }

      const activeSidAfterAwait = String(
        chatStore.activeSessionId || currentThreadId.value || ''
      ).trim();
      if (activeSidAfterAwait && activeSidAfterAwait !== sessionId) {
        chatStore.rewindSessionLocal(sessionId, persistedId, {
          truncatedMessageIds: [persistedId],
          newTitle: rewindRes.data?.title || null,
        });
        return { ok: false, error: '已切换会话，修改已同步至原会话。' };
      }

      const freshList = messages.value || [];
      let freshTargetIdx = freshList.findIndex(
        (m) =>
          m &&
          (m.role === 'user' || m.sender === 'user') &&
          (m === targetMsg ||
            String(m.dbMessageId || '') === persistedId ||
            String(m.id || '') === String(targetMsg.id || '') ||
            String(m.id || '') === persistedId)
      );
      if (freshTargetIdx === -1) {
        freshTargetIdx = targetIdx;
      }

      const truncatedMessageIds = [persistedId];
      for (const item of freshList.slice(freshTargetIdx)) {
        if (!item) continue;
        if (item.id) truncatedMessageIds.push(String(item.id));
        if (item.dbMessageId) truncatedMessageIds.push(String(item.dbMessageId));
        if (item.requestId) recordAbortedRequestId(item.requestId);
      }

      // Discard buffered tokens without flushing into truncated messages
      cancelPendingStreamRaf();
      pendingTokenBuffer = '';
      pendingThoughtBuffer = '';
      pendingTargetMsg = null;
      pendingTargetSessionId = '';
      pendingTargetThreadId = '';

      if (activeRequestId) {
        recordAbortedRequestId(activeRequestId);
        activeRequestId = '';
      }
      isStreaming.value = false;
      activeNodes.value = [];

      messages.value = freshList.slice(0, freshTargetIdx);
      chatStore.rewindSessionLocal(sessionId, persistedId, {
        truncatedMessageIds,
        newTitle: rewindRes.data?.title || null,
      });

      if (!isConnected.value || !ws || ws.readyState !== WebSocket.OPEN) {
        return { ok: false, error: '连接已断开，历史已更新，请重新发送。' };
      }

      sendMessage(cleanContent, {}, sessionId);
      return { ok: true, data: rewindRes.data || null, error: '' };
    } finally {
      isRewinding.value = false;
    }
  };

  const submitApprovalAction = async (approvalId, action, comment = '') => {
    if (!authStore.canApprove) {
      authStore.setPermissionNotice('当前身份为普通员工，无权直接批复大额采购单，请切换至部门主管或系统管理员身份处理。');
      return;
    }
    try {
      const approvalStore = useApprovalStore();
      const res = await approvalStore.submitDecision(approvalId, action, comment);
      if (!res || !res.success) {
        return;
      }

      const msg = messages.value.find(
        (m) =>
          m.interruptData &&
          (m.interruptData.approval_id === approvalId || m.interruptData.id === approvalId)
      );
      if (msg) {
        msg.interruptData.status = action.toUpperCase() === 'APPROVE' ? 'APPROVED' : 'REJECTED';
        msg.interruptData.comment = comment;
        msg.interruptData.approver = res.approver || authStore.approverSignature;
        msg.interruptData.decision_time = new Date().toLocaleTimeString('zh-CN');
        if (res && res.graph_output && res.graph_output !== 'Resumed') {
          msg.content = res.graph_output;
        } else {
          msg.content =
            action.toUpperCase() === 'APPROVE'
              ? '已核准采购申请。审批单已归档，后续采购流程与 ERP 工单已下发推进。'
              : '采购申请已被驳回，审批流程已终止。';
        }
      }
    } catch (err) {
      console.error('[ChatStream] Approval Action Error:', err);
    }
  };

  const submitTicketConfirmAction = async (targetMsg, payload = {}) => {
    const msg =
      messages.value.find((m) => m === targetMsg || (targetMsg?.id && m.id === targetMsg.id)) ||
      targetMsg;
    if (!msg || !msg.ticketDraftData) {
      return { ok: false, error: '未找到待确认的工单草稿。' };
    }
    if (msg.ticketConfirmSubmitting) {
      return { ok: false, error: '正在提交确认，请勿重复操作。' };
    }
    if (msg.ticketDraftData.status !== 'PENDING') {
      return { ok: false, error: '该工单草稿已完成处理。' };
    }

    const action = String(payload.action || 'confirm').trim().toLowerCase();
    const comment = typeof payload.comment === 'string' ? payload.comment.trim() : '';
    const threadId = String(msg.ticketDraftData.thread_id || currentThreadId.value || '').trim();

    msg.ticketConfirmSubmitting = true;
    msg.ticketConfirmError = '';

    try {
      const res = await confirmTicketDrafts(
        {
          threadId,
          action,
          drafts: action === 'edit' ? payload.drafts : null,
          comment,
        },
        {
          headers: authStore.getAuthHeaders(),
          onUnauthorized: () => authStore.handleUnauthorized(),
        }
      );

      if (!res.ok) {
        msg.ticketConfirmError = res.error || '工单确认请求失败，请稍后重试。';
        return { ok: false, error: msg.ticketConfirmError, status: res.status };
      }

      const data = res.data || {};
      const finalAction = String(data.action || action).toLowerCase();
      const isCancel = finalAction === 'cancel';

      msg.ticketDraftData.status = isCancel ? 'CANCELLED' : 'CONFIRMED';
      msg.ticketDraftData.action = finalAction;
      msg.ticketDraftData.comment = comment;
      msg.ticketDraftData.submittedAt =
        msg.ticketDraftData.submittedAt || new Date().toLocaleTimeString('zh-CN');

      let confirmedTickets = [];
      if (!isCancel) {
        if (finalAction === 'edit' && Array.isArray(payload.drafts) && payload.drafts.length > 0) {
          msg.ticketDraftData.drafts = payload.drafts.map((d) => ({ ...d }));
        }
        confirmedTickets = Array.isArray(data.tickets) ? data.tickets : [];
        msg.ticketDraftData.createdTickets = mergeCreatedTickets(
          msg.ticketDraftData.createdTickets,
          confirmedTickets
        );
      } else {
        msg.ticketDraftData.createdTickets = [];
      }

      const resultMessage =
        (typeof data.message === 'string' && data.message.trim()) ||
        (isCancel
          ? '好的，已为您取消本次工单草稿，未创建任何工单记录。'
          : '已为您提交工单申请，您可以在「工单中心」随时查看进展。');
      msg.ticketDraftData.resultMessage = resultMessage;
      msg.content = resultMessage;
      msg.ticketConfirmError = '';

      if (!isCancel && !msg.ticketDraftData._statsRefreshed) {
        msg.ticketDraftData._statsRefreshed = true;
        try {
          const ticketStore = useTicketStore();
          if (confirmedTickets.length > 0) {
            ticketStore.ingestTicketEvents(confirmedTickets, { source: 'confirm', notify: true });
          } else {
            ticketStore.fetchStats('auto');
          }
        } catch (e) {
          console.warn('[ChatStream] Sync to ticketStore failed:', e);
        }
      }

      syncDraftMessageToStore(msg);
      return { ok: true, data };
    } catch (err) {
      console.error('[ChatStream] Ticket Confirm Error:', err);
      msg.ticketConfirmError = '网络请求异常，工单确认暂未提交，请稍后重试。';
      return { ok: false, error: msg.ticketConfirmError };
    } finally {
      msg.ticketConfirmSubmitting = false;
    }
  };

  const submitMessageFeedback = async (
    message,
    { score, userCorrection = null, sessionId = null, prompt = '' } = {}
  ) => {
    const numericScore = Number(score);
    if (!message || ![1, -1].includes(numericScore)) {
      return { ok: false, error: '无效的评价参数。' };
    }

    const targetMsg =
      messages.value.find((m) => m === message || (message.id && m.id === message.id)) || message;

    if (targetMsg.feedbackSubmitting) {
      return { ok: false, error: '正在提交评价，请稍候。' };
    }

    targetMsg.feedbackSubmitting = true;
    targetMsg.feedbackError = '';

    const resolvedSessionId = sessionId || currentThreadId.value || '';
    const resolvedThreadId = currentThreadId.value || resolvedSessionId || 'default';
    const resolvedMessageId =
      String(targetMsg.dbMessageId || targetMsg.id || '').trim() || `msg_ai_${Date.now()}`;
    const normalizedCorrection =
      typeof userCorrection === 'string' && userCorrection.trim() ? userCorrection.trim() : null;

    const normalizedSources = Array.isArray(targetMsg.sources)
      ? targetMsg.sources.slice(0, 8).map((src) =>
          typeof src === 'string'
            ? src
            : {
                title: src?.title || src?.source_file || '',
                doc_id: src?.doc_id || '',
                tag: src?.tag || '',
              }
        )
      : [];

    const contextSnapshot = {};
    if (resolvedSessionId) contextSnapshot.session_id = resolvedSessionId;
    if (typeof prompt === 'string' && prompt.trim()) contextSnapshot.prompt = prompt.trim();
    if (targetMsg.content) contextSnapshot.llm_output = String(targetMsg.content);
    if (normalizedSources.length > 0) contextSnapshot.sources = normalizedSources;

    try {
      const resp = await fetch('/api/v1/chat/feedback', {
        method: 'POST',
        headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          thread_id: resolvedThreadId,
          message_id: resolvedMessageId,
          score: numericScore,
          user_correction: normalizedCorrection,
          context_snapshot: Object.keys(contextSnapshot).length > 0 ? contextSnapshot : null,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        if (resp.status === 401) {
          authStore.handleUnauthorized();
          targetMsg.feedbackError = '登录状态已失效，请重新登录后再试。';
        } else {
          targetMsg.feedbackError = data?.detail || data?.message || '反馈提交失败，请稍后重试。';
        }
        return { ok: false, error: targetMsg.feedbackError };
      }

      targetMsg.feedbackScore = numericScore;
      targetMsg.feedbackUserCorrection = normalizedCorrection || '';
      targetMsg.feedbackError = '';
      return { ok: true, id: data?.id ?? null };
    } catch (err) {
      console.error('[ChatStream] Feedback Submit Error:', err);
      targetMsg.feedbackError = '网络请求异常，反馈暂未保存，请稍后重试。';
      return { ok: false, error: targetMsg.feedbackError };
    } finally {
      targetMsg.feedbackSubmitting = false;
    }
  };

  const freezeInFlightStreamOnSwitch = () => {
    cancelPendingStreamRaf();
    flushPendingStreamBuffers();
    if (activeRequestId) {
      recordAbortedRequestId(activeRequestId);
      activeRequestId = '';
    }
    for (const msg of messages.value) {
      if (msg && msg.sender === 'ai' && (msg.isStreaming || msg.isThinking || !msg.completed)) {
        freezeMessageThoughtState(msg);
      }
    }
    isStreaming.value = false;
    activeNodes.value = [];
  };

  const resetThread = () => {
    freezeInFlightStreamOnSwitch();
    messages.value = [];
    currentThreadId.value = `thread_ws_${Date.now().toString().slice(-6)}`;
  };

  watch(
    () => chatStore.activeSessionId,
    (newSessionId, oldSessionId) => {
      if (newSessionId === oldSessionId) return;
      freezeInFlightStreamOnSwitch();
    },
    { flush: 'sync' }
  );

  watch(
    () => authStore.token,
    (newToken, oldToken) => {
      if (newToken === oldToken) return;
      disconnect();
      if (newToken) {
        connect();
      }
    }
  );

  onMounted(() => {
    if (authStore.token) {
      connect();
    }
  });

  onUnmounted(() => {
    disconnect();
  });

  return {
    isConnected,
    isStreaming,
    isRewinding,
    messages,
    currentThreadId,
    activeNodes,
    sendMessage,
    abortChat,
    editAndResendMessage,
    submitApprovalAction,
    submitTicketConfirmAction,
    submitMessageFeedback,
    resetThread,
  };
}
