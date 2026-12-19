import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { useAuthStore } from './authStore';

const STORAGE_PREFIX = 'enterprise_ai_sessions_v2_';

export const useChatStore = defineStore('chat', () => {
  const authStore = useAuthStore();

  const sessions = ref([]);
  const activeSessionId = ref('');
  const isOnline = ref(true);
  const selectedMode = ref('general'); // Default enterprise general assistant mode
  const pendingApprovalsCount = ref(0);
  const sessionTicketDrafts = ref({});
  let inFlightFetch = null;
  let inFlightOwner = '';

  const cloneDraftState = (data) => {
    if (!data || typeof data !== 'object') return null;
    try {
      return JSON.parse(JSON.stringify(data));
    } catch {
      return { ...data };
    }
  };

  const upsertSessionTicketDraft = (sessionId, draftData, meta = {}) => {
    const sid = String(sessionId || '').trim();
    if (!sid || !draftData || typeof draftData !== 'object') return;
    const owner = String(meta.owner || authStore.currentUsername || '').trim();
    const existingBucket = sessionTicketDrafts.value[sid];
    const entries =
      existingBucket && existingBucket.owner === owner && Array.isArray(existingBucket.entries)
        ? [...existingBucket.entries]
        : [];

    const cacheKey = String(
      draftData._cacheKey || meta.cacheKey || meta.messageId || draftData.thread_id || `draft_${Date.now()}`
    ).trim();
    const clonedDraft = cloneDraftState(draftData);
    clonedDraft._cacheKey = cacheKey;

    const candidateMessageId = String(meta.messageId || '');
    const candidateDbMessageId = String(meta.dbMessageId || '');
    const existingIdx = entries.findIndex(
      (item) =>
        item.key === cacheKey ||
        (candidateMessageId && item.messageId === candidateMessageId) ||
        (candidateDbMessageId && item.dbMessageId === candidateDbMessageId)
    );
    const prev = existingIdx !== -1 ? entries[existingIdx] : null;

    const entry = {
      key: cacheKey,
      owner,
      threadId: String(meta.threadId || clonedDraft.thread_id || prev?.threadId || '').trim(),
      requestId: String(meta.requestId || clonedDraft.request_id || prev?.requestId || '').trim(),
      afterMessageId: String(meta.afterMessageId || prev?.afterMessageId || '').trim(),
      userPromptSnippet: String(meta.userPromptSnippet || prev?.userPromptSnippet || '')
        .trim()
        .slice(0, 120),
      expired: false,
      messageId: candidateMessageId,
      dbMessageId: candidateDbMessageId,
      content: String(meta.content || clonedDraft.resultMessage || ''),
      thought: String(meta.thought || ''),
      thoughtTitle: String(meta.thoughtTitle || ''),
      durationSeconds: meta.durationSeconds,
      nodeSteps: Array.isArray(meta.nodeSteps) ? [...meta.nodeSteps] : [],
      sources: Array.isArray(meta.sources) ? cloneDraftState(meta.sources) : [],
      toolLogs: Array.isArray(meta.toolLogs) ? cloneDraftState(meta.toolLogs) : [],
      timestamp: meta.timestamp || new Date().toLocaleTimeString(),
      draftData: clonedDraft,
      updatedAt: Date.now(),
    };

    if (existingIdx !== -1) {
      entries[existingIdx] = { ...prev, ...entry };
    } else {
      entries.push(entry);
    }

    sessionTicketDrafts.value = {
      ...sessionTicketDrafts.value,
      [sid]: {
        owner,
        entries,
      },
    };
  };

  const getSessionTicketDrafts = (sessionId) => {
    const sid = String(sessionId || '').trim();
    if (!sid) return [];
    const bucket = sessionTicketDrafts.value[sid];
    if (!bucket) return [];
    if (bucket.owner && authStore.currentUsername && bucket.owner !== authStore.currentUsername) {
      return [];
    }
    return Array.isArray(bucket.entries) ? bucket.entries : [];
  };

  const getSessionTicketDraft = (sessionId) => {
    const entries = getSessionTicketDrafts(sessionId);
    return entries.length > 0 ? entries[entries.length - 1] : null;
  };

  const clearSessionTicketDraft = (sessionId) => {
    const sid = String(sessionId || '').trim();
    if (!sid || !sessionTicketDrafts.value[sid]) return;
    const next = { ...sessionTicketDrafts.value };
    delete next[sid];
    sessionTicketDrafts.value = next;
  };

  const expireSessionTicketDrafts = (
    sessionId,
    { threadId = '', requestId = '', draftIds = [] } = {}
  ) => {
    const sid = String(sessionId || '').trim();
    if (!sid || !sessionTicketDrafts.value[sid]) return 0;
    const bucket = sessionTicketDrafts.value[sid];
    if (!bucket || !Array.isArray(bucket.entries) || bucket.entries.length === 0) return 0;
    if (bucket.owner && authStore.currentUsername && bucket.owner !== authStore.currentUsername) {
      return 0;
    }

    const targetTid = String(threadId || '').trim();
    const targetReqId = String(requestId || '').trim();
    const targetDraftIds = Array.isArray(draftIds)
      ? draftIds.map((id) => String(id || '').trim()).filter(Boolean)
      : [];
    const hasAnyFilter = Boolean(targetTid || targetReqId || targetDraftIds.length > 0);

    let removedCount = 0;
    const remainingEntries = bucket.entries.filter((entry) => {
      if (!entry || !entry.draftData) {
        removedCount += 1;
        return false;
      }
      const status = String(entry.draftData.status || 'PENDING').toUpperCase();
      // Preserve finalized CONFIRMED / CANCELLED receipts
      if (status !== 'PENDING') {
        return true;
      }
      if (!hasAnyFilter) {
        removedCount += 1;
        return false;
      }

      const entryTid = String(entry.threadId || entry.draftData.thread_id || '').trim();
      const entryReqId = String(entry.requestId || entry.draftData.request_id || '').trim();
      const entryDraftIds = (Array.isArray(entry.draftData.drafts) ? entry.draftData.drafts : [])
        .map((d) => String(d?.draft_id || d?.id || '').trim())
        .filter(Boolean);

      if (targetReqId && entryReqId && entryReqId !== targetReqId) {
        return true;
      }
      if (targetTid && entryTid && entryTid !== targetTid) {
        return true;
      }
      const reqMatches = Boolean(targetReqId && entryReqId && entryReqId === targetReqId);
      if (targetDraftIds.length > 0 && entryDraftIds.length > 0) {
        const intersects = entryDraftIds.some((id) => targetDraftIds.includes(id));
        if (!intersects && !reqMatches) {
          return true;
        }
      }

      removedCount += 1;
      return false;
    });

    if (removedCount === 0) return 0;

    const next = { ...sessionTicketDrafts.value };
    if (remainingEntries.length === 0) {
      delete next[sid];
    } else {
      next[sid] = {
        ...bucket,
        entries: remainingEntries,
      };
    }
    sessionTicketDrafts.value = next;
    return removedCount;
  };

  const syncSessionRuntimeMessages = (sessionId, runtimeMessages = []) => {
    const sid = String(sessionId || '').trim();
    if (!sid || !Array.isArray(runtimeMessages)) return;
    const target = sessions.value.find((s) => s.id === sid);
    if (target) {
      target.messages = [...runtimeMessages];
    }
    for (let idx = 0; idx < runtimeMessages.length; idx += 1) {
      const msg = runtimeMessages[idx];
      if (!msg || !msg.ticketDraftData) continue;

      let prevUser = null;
      for (let j = idx - 1; j >= 0; j -= 1) {
        const candidate = runtimeMessages[j];
        if (candidate && (candidate.role === 'user' || candidate.sender === 'user')) {
          prevUser = candidate;
          break;
        }
      }

      upsertSessionTicketDraft(sid, msg.ticketDraftData, {
        cacheKey: msg.ticketDraftData._cacheKey || msg.id,
        messageId: String(msg.id || '').startsWith('db_msg_') ? '' : String(msg.id || ''),
        dbMessageId: String(msg.id || '').startsWith('db_msg_')
          ? String(msg.id || '')
          : String(msg.dbMessageId || ''),
        threadId: String(msg.ticketDraftData.thread_id || sid),
        requestId: String(msg.requestId || msg.ticketDraftData.request_id || ''),
        afterMessageId: String(msg._originAfterMessageId || prevUser?.id || ''),
        userPromptSnippet: String(msg._originUserPrompt || prevUser?.content || '')
          .trim()
          .slice(0, 120),
        content: msg.content,
        thought: msg.thought,
        thoughtTitle: msg.thoughtTitle,
        durationSeconds: msg.durationSeconds,
        nodeSteps: msg.nodeSteps,
        sources: msg.sources,
        toolLogs: msg.toolLogs,
        timestamp: msg.timestamp,
      });
    }
  };

  const findOriginUserIdx = (list, entry) => {
    const afterId = String(entry.afterMessageId || '').trim();
    if (afterId) {
      const byIdIdx = list.findIndex(
        (m) =>
          m &&
          (m.role === 'user' || m.sender === 'user') &&
          (String(m.id || '') === afterId || String(m.dbMessageId || '') === afterId)
      );
      if (byIdIdx !== -1) return byIdIdx;
    }

    const snippet = String(entry.userPromptSnippet || '').trim();
    if (snippet) {
      for (let i = list.length - 1; i >= 0; i -= 1) {
        const candidate = list[i];
        if (!candidate || (candidate.role !== 'user' && candidate.sender !== 'user')) continue;
        const text = String(candidate.content || '').trim();
        if (!text) continue;
        if (text === snippet || text.slice(0, 120) === snippet || text.startsWith(snippet)) {
          return i;
        }
      }
    }
    return -1;
  };

  const buildDraftReconcileMessage = (entry, draftClone) => ({
    id: entry.messageId || `draft_msg_${draftClone.thread_id || Date.now()}`,
    sender: 'ai',
    role: 'assistant',
    requestId: String(entry.requestId || draftClone.request_id || ''),
    content: entry.content || (draftClone.status === 'PENDING' ? '' : draftClone.resultMessage || ''),
    thought: entry.thought || '',
    thoughtTitle: entry.thoughtTitle || '',
    durationSeconds: entry.durationSeconds,
    nodeSteps: Array.isArray(entry.nodeSteps) ? [...entry.nodeSteps] : [],
    sources: Array.isArray(entry.sources) ? cloneDraftState(entry.sources) : [],
    toolLogs: Array.isArray(entry.toolLogs) ? cloneDraftState(entry.toolLogs) : [],
    ticketDraftData: draftClone,
    ticketConfirmSubmitting: false,
    ticketConfirmError: '',
    completed: true,
    isStreaming: false,
    isThinking: false,
    timestamp: entry.timestamp || new Date().toLocaleTimeString(),
  });

  const reconcileSessionDraftMessages = (sessionId, baseMessages = []) => {
    const list = Array.isArray(baseMessages) ? [...baseMessages] : [];
    const entries = getSessionTicketDrafts(sessionId);
    if (entries.length === 0) return list;
    const currentUser = String(authStore.currentUsername || '').trim();

    for (const entry of entries) {
      if (!entry || !entry.draftData) continue;
      if (entry.owner && (!currentUser || entry.owner !== currentUser)) continue;

      const draftStatus = String(entry.draftData.status || 'PENDING').toUpperCase();
      if (draftStatus === 'EXPIRED' || entry.expired === true) continue;

      const key = entry.key;
      const alreadyAttached = list.some(
        (m) =>
          m &&
          m.ticketDraftData &&
          ((key && m.ticketDraftData._cacheKey === key) ||
            (entry.dbMessageId && m.id === entry.dbMessageId))
      );
      if (alreadyAttached) continue;

      const draftClone = cloneDraftState(entry.draftData);
      draftClone._cacheKey = key;
      const originUserIdx = findOriginUserIdx(list, entry);

      if (draftStatus === 'PENDING') {
        const hasOriginAnchor = Boolean(
          String(entry.afterMessageId || '').trim() || String(entry.userPromptSnippet || '').trim()
        );
        if (originUserIdx !== -1) {
          let laterUserExists = false;
          let laterTerminalAiExists = false;
          for (let i = originUserIdx + 1; i < list.length; i += 1) {
            const candidate = list[i];
            if (!candidate) continue;
            if (candidate.role === 'user' || candidate.sender === 'user') {
              laterUserExists = true;
              break;
            }
            if (
              (candidate.role === 'assistant' || candidate.sender === 'ai') &&
              (candidate.aborted || (candidate.completed && !candidate.ticketDraftData))
            ) {
              laterTerminalAiExists = true;
            }
          }
          if (laterUserExists || laterTerminalAiExists) {
            continue;
          }
        } else if (hasOriginAnchor) {
          if (list.length > 0) {
            continue;
          }
        } else if (list.length > 0) {
          const tail = list[list.length - 1];
          const tailIsTerminalAi = Boolean(
            tail &&
              (tail.role === 'assistant' || tail.sender === 'ai') &&
              (tail.aborted || tail.completed || !tail.isStreaming)
          );
          const userCount = list.filter((m) => m && (m.role === 'user' || m.sender === 'user')).length;
          if (tailIsTerminalAi || userCount > 1) {
            continue;
          }
        }

        list.push(buildDraftReconcileMessage(entry, draftClone));
        continue;
      }

      // CONFIRMED or CANCELLED: prefer matching the assistant message following originUserIdx, else snippet match
      const snippet = String(draftClone.resultMessage || entry.content || '').trim().slice(0, 14);
      let targetIdx = -1;
      let turnEndIdx = list.length;

      if (originUserIdx !== -1) {
        let fallbackInTurnIdx = -1;
        for (let i = originUserIdx + 1; i < list.length; i += 1) {
          const candidate = list[i];
          if (!candidate) continue;
          if (candidate.role === 'user' || candidate.sender === 'user') {
            turnEndIdx = i;
            break;
          }
          if (
            (candidate.role === 'assistant' || candidate.sender === 'ai') &&
            !candidate.ticketDraftData
          ) {
            if (snippet && candidate.content && candidate.content.includes(snippet)) {
              targetIdx = i;
              break;
            }
            if (fallbackInTurnIdx === -1) {
              fallbackInTurnIdx = i;
            }
          }
        }
        if (targetIdx === -1 && fallbackInTurnIdx !== -1) {
          targetIdx = fallbackInTurnIdx;
        }
      }

      if (targetIdx === -1 && snippet) {
        for (let i = list.length - 1; i >= 0; i -= 1) {
          const candidate = list[i];
          if (
            candidate &&
            (candidate.role === 'assistant' || candidate.sender === 'ai') &&
            !candidate.ticketDraftData &&
            candidate.content &&
            candidate.content.includes(snippet)
          ) {
            targetIdx = i;
            break;
          }
        }
      }

      if (targetIdx !== -1) {
        entry.dbMessageId = String(list[targetIdx].id || '');
        list[targetIdx] = {
          ...list[targetIdx],
          ticketDraftData: draftClone,
          ticketConfirmSubmitting: false,
          ticketConfirmError: '',
        };
      } else if (originUserIdx !== -1) {
        list.splice(turnEndIdx, 0, buildDraftReconcileMessage(entry, draftClone));
      } else {
        list.push(buildDraftReconcileMessage(entry, draftClone));
      }
    }
    return list;
  };

  const getStorageKey = () => `${STORAGE_PREFIX}${authStore.currentUsername || 'guest'}`;

  // 时间维度基准动态计算
  const getStartOfDay = (d) => {
    const date = new Date(d);
    date.setHours(0, 0, 0, 0);
    return date.getTime();
  };

  const getTime = (s) => {
    const t = s.updatedAt || s.createdAt;
    if (!t) return 0;
    return typeof t === 'number' ? t : new Date(t).getTime();
  };

  // 活跃会话对象
  const activeSession = computed(() => {
    return sessions.value.find((s) => s.id === activeSessionId.value) || sessions.value[0] || null;
  });

  // 按时间维度动态计算分组
  const todaySessions = computed(() => {
    const startOfToday = getStartOfDay(Date.now());
    return sessions.value.filter((s) => getTime(s) >= startOfToday);
  });

  const yesterdaySessions = computed(() => {
    const startOfToday = getStartOfDay(Date.now());
    const startOfYesterday = startOfToday - 86400000;
    return sessions.value.filter((s) => {
      const time = getTime(s);
      return time >= startOfYesterday && time < startOfToday;
    });
  });

  const previous7DaysSessions = computed(() => {
    const startOfToday = getStartOfDay(Date.now());
    const startOfYesterday = startOfToday - 86400000;
    const startOf7DaysAgo = startOfToday - 7 * 86400000;
    return sessions.value.filter((s) => {
      const time = getTime(s);
      return time >= startOf7DaysAgo && time < startOfYesterday;
    });
  });

  const olderSessions = computed(() => {
    const startOfToday = getStartOfDay(Date.now());
    const startOf7DaysAgo = startOfToday - 7 * 86400000;
    return sessions.value.filter((s) => {
      const time = getTime(s);
      return time > 0 && time < startOf7DaysAgo;
    });
  });

  const saveToStorage = () => {
    if (!authStore.currentUsername) return;
    try {
      localStorage.setItem(
        getStorageKey(),
        JSON.stringify({
          sessions: sessions.value,
          activeSessionId: activeSessionId.value,
        })
      );
    } catch (e) {
      console.warn('[ChatStore] localStorage write failed:', e);
    }
  };

  const createSession = async (initialTitle = '新对话') => {
    let newSessionId = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const ownerId = authStore.currentUsername;
    if (ownerId && authStore.token) {
      try {
        const res = await fetch('/api/v1/chat/sessions', {
          method: 'POST',
          headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ title: initialTitle, user_id: ownerId }),
        });
        if (res.ok) {
          const s = await res.json();
          if (s && s.session_id) {
            newSessionId = s.session_id;
          }
        }
      } catch (e) {
        console.warn('[ChatStore] createSession API failed, fallback to local ID:', e);
      }
    }

    const newSession = {
      id: newSessionId,
      title: initialTitle,
      createdAt: Date.now(),
      updatedAt: Date.now(),
      messages: [],
    };
    sessions.value.unshift(newSession);
    activeSessionId.value = newSession.id;
    saveToStorage();
    return newSession;
  };

  const switchSession = (sessionId) => {
    if (activeSessionId.value === sessionId) return;
    const target = sessions.value.find((s) => s.id === sessionId);
    if (target) {
      activeSessionId.value = sessionId;
      saveToStorage();
    }
  };

  const deleteSession = async (sessionId) => {
    const idx = sessions.value.findIndex((s) => s.id === sessionId);
    if (idx === -1) return;

    if (authStore.token) {
      try {
        await fetch(`/api/v1/chat/sessions/${sessionId}`, {
          method: 'DELETE',
          headers: authStore.getAuthHeaders(),
        });
      } catch (e) {
        console.warn('[ChatStore] deleteSession API error:', e);
      }
    }

    sessions.value.splice(idx, 1);
    clearSessionTicketDraft(sessionId);
    if (activeSessionId.value === sessionId) {
      if (sessions.value.length > 0) {
        activeSessionId.value = sessions.value[0].id;
      } else {
        await createSession('新对话');
      }
    }
    saveToStorage();
  };

  const renameSession = async (sessionId, newTitle) => {
    const target = sessions.value.find((s) => s.id === sessionId);
    if (!target || !newTitle.trim()) return;
    target.title = newTitle.trim();
    target.updatedAt = Date.now();
    saveToStorage();

    if (authStore.token) {
      try {
        await fetch(`/api/v1/chat/sessions/${sessionId}/title`, {
          method: 'PUT',
          headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ title: newTitle.trim() }),
        });
      } catch (e) {
        console.warn('[ChatStore] renameSession API error:', e);
      }
    }
  };

  const loadSessionMessages = async (sessionId) => {
    if (!sessionId || !authStore.token) return [];
    const targetSession = sessions.value.find((s) => s.id === sessionId);
    try {
      const res = await fetch(`/api/v1/chat/sessions/${sessionId}/messages`, {
        headers: authStore.getAuthHeaders(),
      });
      if (res.ok) {
        const msgs = await res.json();
        if (Array.isArray(msgs)) {
          const formatted = msgs.map((m) => {
            let parsedSources = [];
            if (m.sources) {
              try {
                const raw = JSON.parse(m.sources);
                if (Array.isArray(raw)) {
                  parsedSources = raw.map((name, idx) =>
                    typeof name === 'string'
                      ? { doc_id: `DB-REF-${idx + 1}`, title: `《${name}》`, tag: '历史引用' }
                      : name
                  );
                }
              } catch {
                // ignore malformed sources JSON
              }
            }

            let parsedSteps = [];
            if (m.thought_steps) {
              try {
                const rawSteps = JSON.parse(m.thought_steps);
                if (Array.isArray(rawSteps)) parsedSteps = rawSteps;
              } catch {
                // ignore malformed thought steps JSON
              }
            }

            return {
              id: `db_msg_${m.id}`,
              dbMessageId: `db_msg_${m.id}`,
              sender: m.role === 'user' ? 'user' : 'ai',
              role: m.role,
              content: m.content,
              thought: m.thought || '',
              durationSeconds: m.duration_seconds !== null ? m.duration_seconds : undefined,
              nodeSteps: parsedSteps,
              sources: parsedSources,
              completed: true,
              isStreaming: false,
              timestamp: new Date(m.created_at).toLocaleTimeString(),
            };
          });
          const reconciled = reconcileSessionDraftMessages(sessionId, formatted);
          if (targetSession) {
            targetSession.messages = reconciled;
          }
          return reconciled;
        }
      } else if (res.status === 401) {
        authStore.handleUnauthorized();
        return [];
      } else if (res.status === 403) {
        return [];
      } else if (res.status === 404 && authStore.currentUsername) {
        try {
          const created = await fetch('/api/v1/chat/sessions', {
            method: 'POST',
            headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
            body: JSON.stringify({
              title: targetSession?.title || '新对话',
              user_id: authStore.currentUsername,
            }),
          });
          if (created.ok && targetSession) {
            const createdData = await created.json();
            if (createdData?.session_id) {
              targetSession.id = createdData.session_id;
              activeSessionId.value = createdData.session_id;
              saveToStorage();
            }
          }
        } catch {
          // ignore offline fallback
        }
        return reconcileSessionDraftMessages(
          targetSession ? targetSession.id : sessionId,
          targetSession ? targetSession.messages : []
        );
      }
    } catch (e) {
      console.warn(`[ChatStore] loadSessionMessages failed for ${sessionId}:`, e);
    }
    return reconcileSessionDraftMessages(sessionId, targetSession ? targetSession.messages : []);
  };

  const initSessions = () => {
    selectedMode.value = 'general';
    if (!authStore.currentUsername) {
      sessions.value = [];
      activeSessionId.value = '';
      return;
    }
    try {
      const raw = localStorage.getItem(getStorageKey());
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed.sessions) && parsed.sessions.length > 0) {
          sessions.value = parsed.sessions;
          activeSessionId.value = parsed.activeSessionId || parsed.sessions[0].id;
          return;
        }
      }
    } catch (e) {
      console.warn('[ChatStore] localStorage read failed:', e);
    }

    sessions.value = [
      {
        id: `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        title: '新对话',
        createdAt: Date.now(),
        updatedAt: Date.now(),
        messages: [],
      },
    ];
    activeSessionId.value = sessions.value[0].id;
    saveToStorage();
  };

  const fetchSessions = async () => {
    const ownerId = authStore.currentUsername;
    if (!ownerId || !authStore.token) {
      sessions.value = [];
      activeSessionId.value = '';
      return;
    }
    if (inFlightFetch && inFlightOwner === ownerId) {
      return inFlightFetch;
    }
    inFlightOwner = ownerId;
    inFlightFetch = (async () => {
      try {
        const res = await fetch(
          `/api/v1/chat/sessions?user_id=${encodeURIComponent(ownerId)}`,
          { headers: authStore.getAuthHeaders() }
        );
        if (res.ok) {
          const data = await res.json();
          if (Array.isArray(data)) {
            if (authStore.currentUsername !== ownerId) return;
            if (data.length > 0) {
              sessions.value = data.map((s) => ({
                id: s.session_id,
                title: s.title,
                createdAt: new Date(s.created_at).getTime(),
                updatedAt: new Date(s.updated_at).getTime(),
                messages: [],
              }));
              if (!sessions.value.some((s) => s.id === activeSessionId.value)) {
                activeSessionId.value = sessions.value[0].id;
              }
              saveToStorage();
              return;
            }
            // Authenticated user has no DB sessions yet -> initialize one clean session
            sessions.value = [];
            activeSessionId.value = '';
            await createSession('新对话');
            return;
          }
        } else if (res.status === 401) {
          authStore.handleUnauthorized();
          return;
        }
      } catch (e) {
        console.warn('[ChatStore] fetchSessions error, using per-user cached sessions:', e);
      }
      if (authStore.currentUsername === ownerId) {
        initSessions();
      }
    })().finally(() => {
      if (inFlightOwner === ownerId) {
        inFlightFetch = null;
      }
    });
    return inFlightFetch;
  };

  const handleIdentityChange = async () => {
    sessions.value = [];
    activeSessionId.value = '';
    sessionTicketDrafts.value = {};
    if (authStore.isAuthenticated) {
      await fetchSessions();
    }
  };

  const addMessageToActiveSession = (msg) => {
    if (!activeSession.value) {
      createSession();
    }
    const session = activeSession.value;
    if (!session) return;
    session.messages.push(msg);
    session.updatedAt = Date.now();

    if (msg.sender === 'user' && (session.title === '新对话' || !session.title)) {
      const summary = msg.content.trim().slice(0, 18);
      session.title = summary ? (summary.length >= 18 ? summary + '...' : summary) : '新对话';
    }

    saveToStorage();
  };

  const parseDbMessageNumericId = (rawId) => {
    const text = String(rawId || '').trim();
    const match = text.match(/^(?:db_msg_)?([1-9]\d*)$/);
    return match ? Number(match[1]) : null;
  };

  const setUserMessageDbId = (sessionId, localMsgId, dbMessageId) => {
    const sid = String(sessionId || '').trim();
    const localId = String(localMsgId || '').trim();
    const numId = parseDbMessageNumericId(dbMessageId);
    if (!sid || !localId || numId === null) return false;
    const normalizedDbId = `db_msg_${numId}`;
    const targetSession = sessions.value.find((s) => s.id === sid);
    if (!targetSession || !Array.isArray(targetSession.messages)) return false;
    const targetMsg = targetSession.messages.find(
      (m) =>
        m &&
        (m.role === 'user' || m.sender === 'user') &&
        (String(m.id || '') === localId || String(m.dbMessageId || '') === normalizedDbId)
    );
    if (!targetMsg) return false;
    targetMsg.dbMessageId = normalizedDbId;
    saveToStorage();
    return true;
  };

  const rewindSessionLocal = (
    sessionId,
    targetMessageId,
    { truncatedMessageIds = [], newTitle = null } = {}
  ) => {
    const sid = String(sessionId || '').trim();
    if (!sid) return;
    const targetRaw = String(targetMessageId || '').trim();
    const targetNumericId = parseDbMessageNumericId(targetRaw);
    const removedIdSet = new Set();
    const recordRemovedId = (raw) => {
      const text = String(raw || '').trim();
      if (!text) return;
      removedIdSet.add(text);
      const num = parseDbMessageNumericId(text);
      if (num !== null) {
        removedIdSet.add(`db_msg_${num}`);
        removedIdSet.add(String(num));
      }
    };

    recordRemovedId(targetRaw);
    if (Array.isArray(truncatedMessageIds)) {
      for (const id of truncatedMessageIds) recordRemovedId(id);
    }

    const targetSession = sessions.value.find((s) => s.id === sid);
    if (targetSession && Array.isArray(targetSession.messages)) {
      const targetIdx = targetSession.messages.findIndex((m) => {
        if (!m) return false;
        const mid = String(m.id || '').trim();
        const mdb = String(m.dbMessageId || '').trim();
        if (targetRaw && (mid === targetRaw || mdb === targetRaw)) return true;
        if (targetNumericId !== null) {
          if (parseDbMessageNumericId(mid) === targetNumericId) return true;
          if (parseDbMessageNumericId(mdb) === targetNumericId) return true;
        }
        return false;
      });

      if (targetIdx !== -1) {
        for (const m of targetSession.messages.slice(targetIdx)) {
          if (!m) continue;
          recordRemovedId(m.id);
          recordRemovedId(m.dbMessageId);
        }
        targetSession.messages = targetSession.messages.slice(0, targetIdx);
      } else if (targetNumericId !== null) {
        const kept = [];
        for (const m of targetSession.messages) {
          if (!m) continue;
          const mNum = parseDbMessageNumericId(m.dbMessageId || m.id);
          if (mNum !== null && mNum >= targetNumericId) {
            recordRemovedId(m.id);
            recordRemovedId(m.dbMessageId);
            continue;
          }
          kept.push(m);
        }
        targetSession.messages = kept;
      }
    }

    const bucket = sessionTicketDrafts.value[sid];
    if (bucket && Array.isArray(bucket.entries) && bucket.entries.length > 0) {
      const remainingEntries = bucket.entries.filter((entry) => {
        if (!entry || !entry.draftData) return false;
        const draftStatus = String(entry.draftData.status || 'PENDING').toUpperCase();
        if (draftStatus === 'PENDING') return false;

        const linkedIds = [entry.afterMessageId, entry.messageId, entry.dbMessageId]
          .map((id) => String(id || '').trim())
          .filter(Boolean);
        for (const linkedId of linkedIds) {
          if (removedIdSet.has(linkedId)) return false;
          if (targetNumericId !== null) {
            const linkedNum = parseDbMessageNumericId(linkedId);
            if (linkedNum !== null && linkedNum >= targetNumericId) return false;
          }
        }
        return true;
      });

      const nextDrafts = { ...sessionTicketDrafts.value };
      if (remainingEntries.length === 0) {
        delete nextDrafts[sid];
      } else {
        nextDrafts[sid] = {
          ...bucket,
          entries: remainingEntries,
        };
      }
      sessionTicketDrafts.value = nextDrafts;
    }

    if (targetSession) {
      if (typeof newTitle === 'string' && newTitle.trim()) {
        targetSession.title = newTitle.trim();
      }
      targetSession.updatedAt = Date.now();
    }

    saveToStorage();
  };

  initSessions();

  return {
    sessions,
    activeSessionId,
    activeSession,
    isOnline,
    selectedMode,
    pendingApprovalsCount,
    sessionTicketDrafts,
    todaySessions,
    yesterdaySessions,
    previous7DaysSessions,
    olderSessions,
    createSession,
    switchSession,
    deleteSession,
    renameSession,
    addMessageToActiveSession,
    setUserMessageDbId,
    rewindSessionLocal,
    upsertSessionTicketDraft,
    getSessionTicketDraft,
    getSessionTicketDrafts,
    clearSessionTicketDraft,
    expireSessionTicketDrafts,
    reconcileSessionDraftMessages,
    syncSessionRuntimeMessages,
    initSessions,
    loadSessionMessages,
    fetchSessions,
    handleIdentityChange,
  };
});
