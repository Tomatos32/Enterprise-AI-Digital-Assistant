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

