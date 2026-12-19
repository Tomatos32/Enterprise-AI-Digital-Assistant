/**
 * Chat session rewind REST API client.
 * Matches backend POST /api/v1/chat/sessions/{session_id}/rewind.
 */

const PERSISTED_MESSAGE_ID_RE = /^(?:db_msg_)?[1-9]\d*$/;

const extractApiError = (json, fallbackMsg) => {
  if (!json || typeof json !== 'object') return fallbackMsg;
  if (typeof json.message === 'string' && json.message.trim()) return json.message.trim();
  if (typeof json.detail === 'string' && json.detail.trim()) return json.detail.trim();
  if (Array.isArray(json.detail) && json.detail.length > 0) {
    const first = json.detail[0];
    if (first && typeof first.msg === 'string' && first.msg.trim()) {
      return first.msg.trim();
    }
  }
  return fallbackMsg;
};

const resolveAuthHeaders = (headers = {}) => {
  const merged = { ...(headers && typeof headers === 'object' ? headers : {}) };
  if (!merged.Authorization && !merged.authorization && typeof localStorage !== 'undefined') {
    try {
      const raw = localStorage.getItem('enterprise_ai_auth_v1');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && parsed.token) {
          merged.Authorization = `Bearer ${parsed.token}`;
        }
      }
    } catch {
      // ignore storage read failures
    }
  }
  return merged;
};

/**
 * Rewinds a chat session to the target persisted user message so the user can edit and resend.
 *
 * @param {string} sessionId
 * @param {Object} params
 * @param {string|number} params.messageId
 * @param {string} [params.threadId]
 * @param {string} [params.newContent]
 * @param {Object} [options]
 * @param {Object} [options.headers]
 * @param {Function|null} [options.onUnauthorized]
 * @returns {Promise<{ ok: boolean, status: number, data: Object|null, error: string }>}
 */
export async function rewindChatSession(
  sessionId,
  { messageId, threadId = '', newContent = '' } = {},
  { headers = {}, onUnauthorized = null } = {}
) {
  const cleanSessionId = String(sessionId || '').trim();
  if (!cleanSessionId) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '缺少当前会话信息，请刷新后重试。',
    };
  }

  const rawMessageId = messageId !== null && messageId !== undefined ? String(messageId).trim() : '';
  if (!rawMessageId || !PERSISTED_MESSAGE_ID_RE.test(rawMessageId)) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '消息正在保存，请稍候',
    };
  }

  const normalizedMessageId =
    typeof messageId === 'number' && Number.isInteger(messageId) && messageId > 0
      ? messageId
      : rawMessageId;
  const cleanThreadId = String(threadId || cleanSessionId).trim() || cleanSessionId;
  const cleanNewContent = String(newContent || '').trim();

  const body = {
    message_id: normalizedMessageId,
    thread_id: cleanThreadId,
    new_content: cleanNewContent || null,
  };

  try {
    const resp = await fetch(
      `/api/v1/chat/sessions/${encodeURIComponent(cleanSessionId)}/rewind`,
      {
        method: 'POST',
        headers: resolveAuthHeaders({
          'Content-Type': 'application/json',
          ...headers,
        }),
        body: JSON.stringify(body),
      }
    );

    const data = await resp.json().catch(() => ({}));

    if (resp.status === 401) {
      if (typeof onUnauthorized === 'function') {
        onUnauthorized();
      }
      return {
        ok: false,
        status: 401,
        data: null,
        error: extractApiError(data, '登录状态已失效，请重新登录后再试。'),
      };
    }

    if (!resp.ok || (typeof data?.code === 'number' && data.code >= 400)) {
      const errorStatus = !resp.ok ? resp.status : data.code;
      const defaultMsg =
        errorStatus === 403
          ? '当前账号无权修改该会话。'
          : errorStatus === 404
            ? '未找到要编辑的历史消息，请刷新后重试。'
            : errorStatus === 400
              ? '该消息暂不支持编辑重发，请检查后重试。'
              : errorStatus === 422
                ? '提交的问题内容格式有误，请检查后重试。'
                : '暂时无法重新发送该消息，请稍后重试。';
      return {
        ok: false,
        status: errorStatus,
        data: data && typeof data === 'object' ? data : null,
        error: extractApiError(data, defaultMsg),
      };
    }

    return {
      ok: true,
      status: resp.status,
      data: data && typeof data === 'object' ? data : {},
      error: '',
    };
  } catch (err) {
    return {
      ok: false,
      status: 0,
      data: null,
      error: err?.message || '网络请求异常，消息暂未修改，请稍后重试。',
    };
  }
}
