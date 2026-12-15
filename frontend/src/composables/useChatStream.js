import { ref, watch, onMounted, onUnmounted } from 'vue';
import { useApprovalStore } from '../stores/approvalStore';
import { useAuthStore } from '../stores/authStore';
import { useChatStore } from '../stores/chatStore';
import { useTicketStore } from '../stores/ticketStore';
import { confirmTicketDrafts } from '../api/tickets';

export function useChatStream(clientId = 'vue3_client_stream') {
  const authStore = useAuthStore();
  const chatStore = useChatStore();
  const isConnected = ref(false);
  const isStreaming = ref(false);
  const messages = ref([]);
  const currentThreadId = ref(`thread_ws_${Date.now().toString().slice(-6)}`);
  const activeNodes = ref([]);

  let ws = null;
  let heartbeatTimer = null;
  let reconnectTimer = null;
  let isIntentionalClose = false;
  let pendingTokenBuffer = '';
  let pendingThoughtBuffer = '';
  let pendingTargetMsg = null;
  let pendingTargetSessionId = '';
  let pendingTargetThreadId = '';
  let rafId = null;
  let rafIsTimeout = false;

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
    router: '意图理解与咨询范畴分析',
    retrieve: '调取企业规章与制度知识库',
    rerank: '语义重排并匹配核心条款',
    tool: '核验业务系统实时数据',
    approval: '生成人机协同审批确认单据',
    ticket_confirm: '整理工单草稿并等待您的确认',
    generate: '依据核验条款组织回复建议',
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

  const syncDraftMessageToStore = (msg) => {
    if (!msg || !msg.ticketDraftData) return;
    const resolvedSid =
      String(msg.ticketDraftData.session_id || '').trim() ||
      String(chatStore.activeSessionId || '').trim() ||
      String(currentThreadId.value || '').trim();
    if (!resolvedSid) return;
    chatStore.upsertSessionTicketDraft(resolvedSid, msg.ticketDraftData, {
      cacheKey: msg.ticketDraftData._cacheKey || msg.id,
      messageId: String(msg.id || '').startsWith('db_msg_') ? '' : String(msg.id || ''),
      dbMessageId: String(msg.id || '').startsWith('db_msg_')
        ? String(msg.id || '')
        : String(msg.dbMessageId || ''),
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

    // 终态安全守护：收到终态事件时立即解除输入锁，防止发送按钮卡在停止方块
    if (['complete', 'cancelled', 'error', 'interrupt', 'ticket_draft_confirm'].includes(type)) {
      isStreaming.value = false;
      activeNodes.value = [];
    }

    let currentMsg = messages.value[messages.value.length - 1];
    if (!currentMsg || currentMsg.sender !== 'ai') {
      if (type !== 'start') return;
    }

    switch (type) {
      case 'start':
        if (pendingTargetMsg && pendingTargetMsg !== currentMsg) {
          cancelPendingStreamRaf();
          flushPendingStreamBuffers();
        }
        isStreaming.value = true;
        activeNodes.value = ['router'];
        if (currentMsg && currentMsg.sender === 'ai') {
          currentMsg.isStreaming = true;
          currentMsg.isThinking = true;
          currentMsg.thoughtStartTime = Date.now();
          currentMsg.thoughtTitle = '正在分析业务意图...';
        }
        break;

      case 'node_start':
        if (node && currentMsg) {
          const naturalTitle = event.title || nodeNaturalMapping[node] || '正在协同企业数字员工处理中...';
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
          if (currentMsg.isThinking && currentMsg.thoughtStartTime) {
            currentMsg.isThinking = false;
            currentMsg.durationSeconds = Number(((Date.now() - currentMsg.thoughtStartTime) / 1000).toFixed(1));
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
          currentMsg.completed = true;
          currentMsg.isStreaming = false;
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
        if (draftTargetMsg) {
          if (draftTargetMsg.thoughtStartTime && !draftTargetMsg.durationSeconds) {
            draftTargetMsg.durationSeconds = Number(
              ((Date.now() - draftTargetMsg.thoughtStartTime) / 1000).toFixed(1)
            );
          }
          draftTargetMsg.isThinking = false;
          draftTargetMsg.completed = true;
          draftTargetMsg.isStreaming = false;
          draftTargetMsg.ticketConfirmSubmitting = false;
          draftTargetMsg.ticketConfirmError = '';

          const resolvedThreadId = String(thread_id || currentThreadId.value || '').trim();
          const resolvedSessionId = String(
            session_id || chatStore.activeSessionId || resolvedThreadId
          ).trim();

          draftTargetMsg.ticketDraftData = {
            thread_id: resolvedThreadId,
            session_id: resolvedSessionId,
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
          if (currentMsg.thoughtStartTime && !currentMsg.durationSeconds) {
            currentMsg.durationSeconds = Number(((Date.now() - currentMsg.thoughtStartTime) / 1000).toFixed(1));
          }
          currentMsg.isThinking = false;
          currentMsg.completed = true;
          currentMsg.isStreaming = false;
          if (currentMsg.toolLogs && currentMsg.toolLogs.some((l) => l.tool === 'create_ticket')) {
            try {
              const ticketStore = useTicketStore();
              ticketStore.fetchStats('auto');
            } catch (e) {
              console.warn('[ChatStream] Sync to ticketStore failed:', e);
            }
          }
        }
        isStreaming.value = false;
        activeNodes.value = [];
        break;

      case 'cancelled':
        cancelPendingStreamRaf();
        flushPendingStreamBuffers();
        if (currentMsg) {
          currentMsg.content += '\n\n> *已响应您的操作，停止当前生成。*';
          currentMsg.completed = true;
          currentMsg.isStreaming = false;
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
          currentMsg.content += `\n\n> *${detailText}*`;
          currentMsg.completed = true;
          currentMsg.isStreaming = false;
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

    const userMsg = {
      id: `msg_u_${Date.now()}`,
      sender: 'user',
      role: 'user',
      content: text,
      timestamp: new Date().toLocaleTimeString(),
    };
    messages.value.push(userMsg);

    const aiMsg = {
      id: `msg_ai_${Date.now()}`,
      sender: 'ai',
      role: 'assistant',
      content: '',
      thought: '',
      thoughtStartTime: Date.now(),
      durationSeconds: undefined,
      thoughtTitle: '正在分析业务意图并匹配专职数字员工...',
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

    const targetSessionId = explicitSessionId || currentThreadId.value;

    const payload = {
      message: text,
      thread_id: currentThreadId.value,
      user_id: authStore.currentUsername || 'employee',
      session_id: targetSessionId,
      metadata: {
        ...customMetadata,
        user_role: authStore.currentRole,
        department: authStore.department,
        department_code: authStore.departmentCode,
        display_name: authStore.displayName,
      },
    };

    ws.send(JSON.stringify(payload));
  };

  const abortChat = async () => {
    if (!isStreaming.value) return;
    cancelPendingStreamRaf();
    flushPendingStreamBuffers();
    try {
      await fetch('/api/v1/chat/abort', {
        method: 'POST',
        headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ thread_id: currentThreadId.value })
      });
      // 客户端主动停止状态
      cancelPendingStreamRaf();
      flushPendingStreamBuffers();
      isStreaming.value = false;
      activeNodes.value = [];
      const currentMsg = messages.value[messages.value.length - 1];
      if (currentMsg && currentMsg.sender === 'ai' && !currentMsg.completed) {
        currentMsg.completed = true;
        currentMsg.isStreaming = false;
        currentMsg.content += '\n\n> *已响应您的操作，停止当前生成。*';
      }
    } catch (err) {
      console.error('[ChatStream] Abort Error:', err);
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

  const resetThread = () => {
    cancelPendingStreamRaf();
    flushPendingStreamBuffers();
    isStreaming.value = false;
    activeNodes.value = [];
    messages.value = [];
    currentThreadId.value = `thread_ws_${Date.now().toString().slice(-6)}`;
  };

  watch(
    () => chatStore.activeSessionId,
    (newSessionId, oldSessionId) => {
      if (newSessionId === oldSessionId) return;
      cancelPendingStreamRaf();
      flushPendingStreamBuffers();
      isStreaming.value = false;
      activeNodes.value = [];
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
    messages,
    currentThreadId,
    activeNodes,
    sendMessage,
    abortChat,
    submitApprovalAction,
    submitTicketConfirmAction,
    submitMessageFeedback,
    resetThread,
  };
}
