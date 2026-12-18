/**
 * Ticket draft HITL confirmation REST API client.
 * Matches backend POST /api/v1/tickets/confirm (`TicketConfirmPayload`).
 */

const normalizeDraftItemForConfirm = (draft = {}, index = 0) => ({
  draft_id: String(draft.draft_id || `draft_${index + 1}`).trim() || `draft_${index + 1}`,
  title: String(draft.title || '').trim(),
  description: String(draft.description || '').trim(),
  department: String(draft.department || 'IT').trim().toUpperCase(),
  ticket_type: String(draft.ticket_type || 'GENERAL').trim().toUpperCase(),
  priority: String(draft.priority || 'P3').trim().toUpperCase(),
  requires_approval:
    typeof draft.requires_approval === 'boolean' ? draft.requires_approval : null,
});

const extractApiError = (json, fallbackMsg) => {
  if (!json || typeof json !== 'object') return fallbackMsg;
  if (typeof json.detail === 'string' && json.detail.trim()) return json.detail.trim();
  if (Array.isArray(json.detail) && json.detail.length > 0) {
    const first = json.detail[0];
    if (first && typeof first.msg === 'string' && first.msg.trim()) {
      return first.msg.trim();
    }
  }
  if (typeof json.message === 'string' && json.message.trim()) return json.message.trim();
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
 * Submits user confirmation, edits, or cancellation for pending ticket drafts.
 *
 * @param {Object} params
 * @param {string} params.threadId
 * @param {'confirm'|'edit'|'cancel'} params.action
 * @param {Array<Object>|null} [params.drafts]
 * @param {string} [params.comment]
 * @param {Object} [options]
 * @param {Object} [options.headers]
 * @param {Function|null} [options.onUnauthorized]
 * @returns {Promise<{ ok: boolean, status: number, data: Object|null, error: string }>}
 */
export async function confirmTicketDrafts(
  { threadId, action, drafts = null, comment = '' } = {},
  { headers = {}, onUnauthorized = null } = {}
) {
  const cleanThreadId = String(threadId || '').trim();
  const cleanAction = String(action || '').trim().toLowerCase();
  const cleanComment = String(comment || '').trim();

  if (!cleanThreadId) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '缺少关联的会话线程标识，请刷新后重试。',
    };
  }

  if (!['confirm', 'edit', 'cancel'].includes(cleanAction)) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '不支持的工单确认操作。',
    };
  }

  let payloadDrafts = null;
  if (cleanAction === 'edit') {
    if (!Array.isArray(drafts) || drafts.length === 0) {
      return {
        ok: false,
        status: 400,
        data: null,
        error: '编辑确认时至少需要保留一张有效工单草稿。',
      };
    }
    payloadDrafts = drafts.map((item, idx) => normalizeDraftItemForConfirm(item, idx));
  }

  const body = {
    thread_id: cleanThreadId,
    action: cleanAction,
    drafts: payloadDrafts,
    comment: cleanComment,
  };

  try {
    const resp = await fetch('/api/v1/tickets/confirm', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(body),
    });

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

    if (!resp.ok) {
      const defaultMsg =
        resp.status === 403
          ? '当前身份无权确认或取消该工单草稿。'
          : resp.status === 404
            ? '待确认工单草稿不存在或已过期，请重新发起申请。'
            : '工单确认提交失败，请检查草稿内容后重试。';
      return {
        ok: false,
        status: resp.status,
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
      error: err?.message || '网络请求异常，工单确认暂未提交，请稍后重试。',
    };
  }
}

/**
 * Executes a closed-loop state transition or transfer action on a ticket.
 * Matches backend POST /api/v1/tickets/{ticket_id}/action (`TicketActionPayload`).
 *
 * @param {string} ticketId
 * @param {Object} payload
 * @param {string} payload.action
 * @param {string} [payload.comment]
 * @param {string|null} [payload.assignee_username]
 * @param {string|null} [payload.target_ticket_type]
 * @param {string|null} [payload.target_department]
 * @param {string|null} [payload.target_priority]
 * @param {Object} [options]
 * @param {Object} [options.headers]
 * @param {Function|null} [options.onUnauthorized]
 * @returns {Promise<{ ok: boolean, status: number, data: Object|null, error: string }>}
 */
export async function executeTicketAction(
  ticketId,
  payload = {},
  { headers = {}, onUnauthorized = null } = {}
) {
  const cleanTicketId = String(ticketId || '').trim();
  const cleanAction = String(payload?.action || '').trim().toLowerCase();

  if (!cleanTicketId) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '缺少工单编号，无法执行流转操作。',
    };
  }

  if (!cleanAction) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '缺少工单操作类型，请刷新后重试。',
    };
  }

  const body = {
    action: cleanAction,
    comment: String(payload?.comment || '').trim(),
    assignee_username: payload?.assignee_username
      ? String(payload.assignee_username).trim()
      : null,
  };

  if (payload?.target_ticket_type !== undefined && payload?.target_ticket_type !== null) {
    const cleanType = String(payload.target_ticket_type).trim().toUpperCase();
    if (cleanType) body.target_ticket_type = cleanType;
  }

  if (payload?.target_department !== undefined && payload?.target_department !== null) {
    const cleanDept = String(payload.target_department).trim().toUpperCase();
    if (cleanDept) body.target_department = cleanDept;
  }

  if (payload?.target_priority !== undefined && payload?.target_priority !== null) {
    const cleanPriority = String(payload.target_priority).trim().toUpperCase();
    if (cleanPriority) body.target_priority = cleanPriority;
  }

  try {
    const resp = await fetch(`/api/v1/tickets/${encodeURIComponent(cleanTicketId)}/action`, {
      method: 'POST',
      headers: resolveAuthHeaders({
        'Content-Type': 'application/json',
        ...headers,
      }),
      body: JSON.stringify(body),
    });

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
          ? '当前身份无权对该工单执行此操作，请确认所属部门与权限。'
          : errorStatus === 404
            ? '未找到对应工单，请刷新列表后再试。'
            : errorStatus === 400
              ? '工单流转参数有误或当前状态不支持此操作，请检查后重试。'
              : '工单流转操作失败，请稍后重试。';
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
      error: err?.message || '网络请求异常，工单流转暂未提交，请稍后重试。',
    };
  }
}

/**
 * Transfers an active ticket across ticket types and/or departments while preserving ticket_id and logs.
 *
 * @param {string} ticketId
 * @param {Object} params
 * @param {string} [params.target_ticket_type]
 * @param {string} [params.target_department]
 * @param {string|null} [params.target_priority]
 * @param {string} [params.comment]
 * @param {Object} [options]
 * @returns {Promise<{ ok: boolean, status: number, data: Object|null, error: string }>}
 */
export async function transferTicket(
  ticketId,
  {
    target_ticket_type = '',
    target_department = '',
    target_priority = '',
    comment = '',
  } = {},
  options = {}
) {
  return executeTicketAction(
    ticketId,
    {
      action: 'transfer',
      target_ticket_type,
      target_department,
      target_priority,
      comment,
    },
    options
  );
}

const VALID_POLISH_MODES = ['ticket_draft', 'new_ticket', 'transfer_reason'];

/**
 * Polishes ticket title/description or transfer reason text without altering business metadata.
 * Matches backend POST /api/v1/tickets/polish (`TicketPolishRequest`).
 *
 * @param {Object} [payload]
 * @param {'ticket_draft'|'new_ticket'|'transfer_reason'} [payload.mode]
 * @param {string} [payload.title]
 * @param {string} [payload.description]
 * @param {string} [payload.reason]
 * @param {string} [payload.department]
 * @param {string} [payload.ticket_type]
 * @param {string} [payload.priority]
 * @param {string} [payload.target_department]
 * @param {string} [payload.target_ticket_type]
 * @param {string} [payload.raw_context]
 * @param {Object} [options]
 * @param {Object} [options.headers]
 * @param {Function|null} [options.onUnauthorized]
 * @returns {Promise<{ ok: boolean, status: number, data: Object|null, error: string }>}
 */
export async function polishTicketContent(
  payload = {},
  { headers = {}, onUnauthorized = null } = {}
) {
  const cleanMode = String(payload?.mode || 'ticket_draft').trim().toLowerCase();
  if (!VALID_POLISH_MODES.includes(cleanMode)) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '不支持的文字润色场景，请刷新后重试。',
    };
  }

  const title = String(payload?.title || '').trim();
  const description = String(payload?.description || '').trim();
  const reason = String(payload?.reason || '').trim();

  if (cleanMode === 'transfer_reason') {
    if (!reason && !description) {
      return {
        ok: false,
        status: 400,
        data: null,
        error: '请先填写转移原因说明后再进行润色整理。',
      };
    }
  } else if (!title && !description) {
    return {
      ok: false,
      status: 400,
      data: null,
      error: '请先填写工单标题或详细描述后再进行润色整理。',
    };
  }

  const body = {
    mode: cleanMode,
    title,
    description,
    reason,
    department: String(payload?.department || '').trim().toUpperCase(),
    ticket_type: String(payload?.ticket_type || '').trim().toUpperCase(),
    priority: String(payload?.priority || '').trim().toUpperCase(),
    target_department: String(payload?.target_department || '').trim().toUpperCase(),
    target_ticket_type: String(payload?.target_ticket_type || '').trim().toUpperCase(),
    raw_context: String(payload?.raw_context || '').trim(),
  };

  try {
    const resp = await fetch('/api/v1/tickets/polish', {
      method: 'POST',
      headers: resolveAuthHeaders({
        'Content-Type': 'application/json',
        ...headers,
      }),
      body: JSON.stringify(body),
    });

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
        errorStatus === 400
          ? '润色内容不符合要求，请检查输入后重试。'
          : errorStatus === 422
            ? '输入内容过长或格式有误，请精简后重试。'
            : errorStatus === 403
              ? '当前身份暂无权使用文字润色功能。'
              : '文字润色服务暂时不可用，请稍后重试。';
      const detailText =
        errorStatus === 422 && Array.isArray(data?.detail)
          ? defaultMsg
          : extractApiError(data, defaultMsg);
      return {
        ok: false,
        status: errorStatus,
        data: data && typeof data === 'object' ? data : null,
        error: detailText,
      };
    }

    return {
      ok: true,
      status: resp.status,
      data: data && typeof data === 'object' ? data : {},
      error: '',
    };
  } catch {
    return {
      ok: false,
      status: 0,
      data: null,
      error: '网络请求异常，暂未完成润色整理，请稍后重试。',
    };
  }
}

