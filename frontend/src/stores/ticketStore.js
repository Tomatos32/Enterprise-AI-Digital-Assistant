import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { useAuthStore } from './authStore';
import { executeTicketAction, transferTicket as transferTicketApi } from '../api/tickets';

export const DEFAULT_DEPARTMENTS = [
  { code: 'IT', name: 'IT运维部', domain: '03_IT · IT服务与资产规范' },
  { code: 'HR', name: '行政人事部', domain: '01_HR · 人力资源与行政制度' },
  { code: 'PROCUREMENT', name: '采购管理部', domain: '02_PROCUREMENT · 物资采购与供应商管理' },
  { code: 'FINANCE', name: '财务部', domain: '04_FINANCE · 财务报销与预算制度' },
  { code: 'SECURITY', name: '信息安全与合规部', domain: '05_SECURITY · 信息安全与合规管理' },
  { code: 'CS', name: '客户服务部', domain: '06_CS · 客户服务与售后规范' },
];

export const DEFAULT_TICKET_TYPES = [
  {
    code: 'ASSET_LOAN',
    label: '设备租借',
    default_department: 'IT',
    requires_approval: true,
    description: '临时领用或借用办公电脑、测试终端与外设，需部门主管审核',
  },
  {
    code: 'REPAIR',
    label: '故障报修',
    default_department: 'IT',
    requires_approval: false,
    description: '办公硬件故障、网络接入及内部办公系统异常报修',
  },
  {
    code: 'HR_SERVICE',
    label: '行政人事服务',
    default_department: 'HR',
    requires_approval: false,
    description: '在职证明、考勤异常核对、工牌补办与入转调离事务',
  },
  {
    code: 'LEAVE_REQUEST',
    label: '请休假申请',
    default_department: 'HR',
    requires_approval: true,
    description: '年假、病假、事假、婚假、产假及调休申请，需按规则由主管审核',
  },
  {
    code: 'ATTENDANCE_CORRECTION',
    label: '考勤补卡',
    default_department: 'HR',
    requires_approval: true,
    description: '漏打卡或异常考勤补卡申请，需直属主管审核确认',
  },
  {
    code: 'PROCUREMENT_SERVICE',
    label: '采购与验收服务',
    default_department: 'PROCUREMENT',
    requires_approval: true,
    description: '采购验收登记、供应商履约协同及资产交付确认，需主管审核',
  },
  {
    code: 'FINANCE_REQUEST',
    label: '财务特批与报销',
    default_department: 'FINANCE',
    requires_approval: true,
    description: '超标差旅特批、预算调整及对公付款协同，需财务主管审核',
  },
  {
    code: 'SECURITY_REVIEW',
    label: '安全合规审核',
    default_department: 'SECURITY',
    requires_approval: true,
    description: '高敏权限开通、外发脱敏授权及安全事件核查，需安全主管审核',
  },
  {
    code: 'CS_SUPPORT',
    label: '客户售后协同',
    default_department: 'CS',
    requires_approval: false,
    description: '客户投诉升级、售后跟进处置与退款核验协同',
  },
  {
    code: 'GENERAL',
    label: '综合事务工单',
    default_department: 'IT',
    requires_approval: false,
    description: '其他跨部门日常办公协助与事务流转',
  },
];

const createEmptyStats = () => ({
  total: 0,
  pending_approval: 0,
  open: 0,
  approved: 0,
  in_progress: 0,
  reopened: 0,
  resolved: 0,
  closed: 0,
  rejected: 0,
  cancelled: 0,
  active_count: 0,
  by_department: {
    IT: 0,
    HR: 0,
    PROCUREMENT: 0,
    FINANCE: 0,
    SECURITY: 0,
    CS: 0,
  },
});

const normalizeDeptMeta = (items) => {
  if (!Array.isArray(items) || items.length === 0) return [...DEFAULT_DEPARTMENTS];
  return items.map((d) => {
    const code = d.code || d.department || 'IT';
    const fallback = DEFAULT_DEPARTMENTS.find((x) => x.code === code);
    return {
      code,
      name: d.name || d.department_name || fallback?.name || code,
      domain: d.domain || d.regulation_title || fallback?.domain || '',
    };
  });
};

const normalizeTypeMeta = (items) => {
  if (!Array.isArray(items) || items.length === 0) return [...DEFAULT_TICKET_TYPES];
  return items.map((t) => {
    const code = t.code || t.ticket_type || 'GENERAL';
    const fallback = DEFAULT_TICKET_TYPES.find((x) => x.code === code);
    return {
      code,
      label: t.label || t.ticket_type_label || fallback?.label || code,
      default_department: t.default_department || t.department || fallback?.default_department || 'IT',
      requires_approval:
        typeof t.requires_approval === 'boolean'
          ? t.requires_approval
          : Boolean(fallback?.requires_approval),
      description: t.description || fallback?.description || '',
    };
  });
};

export const useTicketStore = defineStore('ticket', () => {
  const authStore = useAuthStore();

  const tickets = ref([]);
  const totalTickets = ref(0);
  const stats = ref(createEmptyStats());
  const departments = ref([...DEFAULT_DEPARTMENTS]);
  const ticketTypes = ref([...DEFAULT_TICKET_TYPES]);
  const myApprovals = ref([]);
  const activeTicket = ref(null);
  const loading = ref(false);
  const actionLoading = ref(false);
  const approvalsLoading = ref(false);
  const error = ref('');

  const notifications = ref([]);
  const activeToastNotification = ref(null);
  const serverClockOffsetMs = ref(0);
  const snapshotReady = ref(false);
  const ticketSnapshotMap = new Map();
  const seenEventKeys = new Set();
  let pollInFlight = false;
  let pollSeq = 0;
  let mutationSeq = 0;

  const activeCount = computed(() => Number(stats.value?.active_count || 0));
  const unreadNotifications = computed(() => notifications.value.filter((item) => !item.read));
  const unreadCount = computed(() => unreadNotifications.value.length);

  const parseUtcDateMs = (raw) => {
    if (!raw) return Number.NaN;
    const str = String(raw).trim();
    if (!str) return Number.NaN;
    if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(str)) {
      return Date.parse(`${str.replace(' ', 'T')}Z`);
    }
    return Date.parse(str);
  };

  const syncServerClockFromTickets = (list) => {
    if (!Array.isArray(list)) return;
    for (const item of list) {
      if (item && item.sla_server_now) {
        const parsed = parseUtcDateMs(item.sla_server_now);
        if (Number.isFinite(parsed)) {
          serverClockOffsetMs.value = parsed - Date.now();
          return;
        }
      }
    }
  };

  const rememberSeenKey = (key) => {
    seenEventKeys.add(key);
    if (seenEventKeys.size > 500) {
      const oldest = seenEventKeys.values().next().value;
      if (oldest !== undefined) seenEventKeys.delete(oldest);
    }
  };

  const extractTransferMeta = (ticket) => {
    const logs = Array.isArray(ticket?.workflow_logs) ? ticket.workflow_logs : [];
    let transferCount = 0;
    let latestLog = null;
    for (const entry of logs) {
      if (
        entry &&
        typeof entry === 'object' &&
        String(entry.action || '').trim().toLowerCase() === 'transfer'
      ) {
        transferCount += 1;
        latestLog = entry;
      }
    }
    const latestTransferTs = String(
      latestLog?.timestamp_utc ||
        latestLog?.timestamp ||
        ticket?.last_transferred_at ||
        ''
    ).trim();
    return {
      transferCount,
      latestLog,
      latestTransferTs,
    };
  };

  const buildSnapshotEntry = (ticket) => {
    const { transferCount, latestTransferTs } = extractTransferMeta(ticket);
    return {
      status: String(ticket?.status || 'OPEN').trim().toUpperCase(),
      department: String(ticket?.department || '').trim().toUpperCase(),
      ticket_type: String(ticket?.ticket_type || '').trim().toUpperCase(),
      assignee_username: String(ticket?.assignee_username || '').trim(),
      updated_at: String(ticket?.updated_at || '').trim(),
      transfer_count: transferCount,
      latest_transfer_ts: latestTransferTs,
    };
  };

  const buildTransferDedupKey = (ticketId, entry) =>
    `transfer:${ticketId}:${entry.transfer_count}:${entry.latest_transfer_ts || entry.updated_at}:${entry.department}:${entry.ticket_type}`;

  const applyTicketMutation = (updatedTicket) => {
    if (!updatedTicket || typeof updatedTicket !== 'object') return;
    mutationSeq += 1;
    syncServerClockFromTickets([updatedTicket]);
    const targetId = String(updatedTicket.ticket_id || '').trim();
    if (!targetId) return;
    const idx = tickets.value.findIndex((item) => item.ticket_id === targetId);
    if (idx !== -1) {
      tickets.value[idx] = updatedTicket;
    }
    if (activeTicket.value && activeTicket.value.ticket_id === targetId) {
      activeTicket.value = updatedTicket;
    }
    const entry = buildSnapshotEntry(updatedTicket);
    ticketSnapshotMap.set(targetId, entry);
    rememberSeenKey(`status:${targetId}:${entry.status}:${entry.updated_at}`);
    if (entry.transfer_count > 0 || entry.latest_transfer_ts) {
      rememberSeenKey(buildTransferDedupKey(targetId, entry));
    }
  };

  const recordSnapshotOnly = (list) => {
    if (!Array.isArray(list)) return;
    for (const item of list) {
      const ticketId = String(item?.ticket_id || '').trim();
      if (!ticketId) continue;
      ticketSnapshotMap.set(ticketId, buildSnapshotEntry(item));
    }
    snapshotReady.value = true;
  };

  const pushNotification = ({
    dedupKey,
    ticketId,
    title,
    status,
    statusLabel,
    departmentName,
    summary,
    eventType = 'status_changed',
  }) => {
    if (!dedupKey || seenEventKeys.has(dedupKey)) return null;
    rememberSeenKey(dedupKey);
    const notif = {
      id: dedupKey,
      ticketId: String(ticketId || '').trim(),
      title: String(title || ticketId || '工单动态').trim(),
      status: String(status || 'OPEN').trim().toUpperCase(),
      statusLabel: String(statusLabel || status || '').trim(),
      departmentName: String(departmentName || '').trim(),
      summary: String(summary || '').trim(),
      eventType,
      createdAt: Date.now(),
      read: false,
    };
    notifications.value = [notif, ...notifications.value].slice(0, 25);
    activeToastNotification.value = notif;
    return notif;
  };

  const markNotificationRead = (notificationId) => {
    if (!notificationId) return;
    notifications.value = notifications.value.map((item) =>
      item.id === notificationId ? { ...item, read: true } : item
    );
    if (activeToastNotification.value?.id === notificationId) {
      activeToastNotification.value = null;
    }
  };

  const markTicketNotificationsRead = (ticketId) => {
    const cleanId = String(ticketId || '').trim();
    if (!cleanId) return;
    notifications.value = notifications.value.map((item) =>
      item.ticketId === cleanId ? { ...item, read: true } : item
    );
    if (activeToastNotification.value?.ticketId === cleanId) {
      activeToastNotification.value = null;
    }
  };

  const dismissToast = () => {
    activeToastNotification.value = null;
  };

  const clearAllNotifications = () => {
    notifications.value = notifications.value.map((item) => ({ ...item, read: true }));
    activeToastNotification.value = null;
  };

  const clearError = () => {
    error.value = '';
  };

  const extractErrorMessage = (json, fallbackMsg) => {
    if (!json) return fallbackMsg;
    if (typeof json.detail === 'string' && json.detail) return json.detail;
    if (typeof json.message === 'string' && json.message) return json.message;
    return fallbackMsg;
  };

  const fetchTickets = async (filters = {}) => {
    if (!authStore.isAuthenticated) {
      tickets.value = [];
      totalTickets.value = 0;
      return { success: false, error: '未认证会话' };
    }

    loading.value = true;
    error.value = '';
    try {
      const params = new URLSearchParams();
      if (filters.scope) params.set('scope', filters.scope);
      if (filters.status && filters.status !== 'ALL') params.set('status', filters.status);
      if (filters.department && filters.department !== 'ALL') params.set('department', filters.department);
      if (filters.ticket_type && filters.ticket_type !== 'ALL') params.set('ticket_type', filters.ticket_type);
      if (filters.priority && filters.priority !== 'ALL') params.set('priority', filters.priority);
      if (filters.q && filters.q.trim()) params.set('q', filters.q.trim());
      if (typeof filters.limit === 'number') params.set('limit', String(filters.limit));
      if (typeof filters.offset === 'number') params.set('offset', String(filters.offset));

      const queryString = params.toString();
      const url = queryString ? `/api/v1/tickets?${queryString}` : '/api/v1/tickets';
      const resp = await fetch(url, {
        headers: authStore.getAuthHeaders(),
      });

      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return { success: false, error: '会话凭证已失效' };
      }

      const json = await resp.json();
      if (!resp.ok || json.code >= 400) {
        const msg = extractErrorMessage(json, '工单列表加载失败');
        error.value = msg;
        return { success: false, error: msg };
      }

      tickets.value = Array.isArray(json.data) ? json.data : [];
      totalTickets.value = typeof json.total === 'number' ? json.total : tickets.value.length;
      syncServerClockFromTickets(tickets.value);
      const isUnfiltered =
        !filters.q &&
        (!filters.status || filters.status === 'ALL') &&
        (!filters.department || filters.department === 'ALL') &&
        (!filters.ticket_type || filters.ticket_type === 'ALL');
      if (!snapshotReady.value && isUnfiltered) {
        recordSnapshotOnly(tickets.value);
      }
      if (Array.isArray(json.departments) && json.departments.length > 0) {
        departments.value = normalizeDeptMeta(json.departments);
      }
      if (Array.isArray(json.ticket_types) && json.ticket_types.length > 0) {
        ticketTypes.value = normalizeTypeMeta(json.ticket_types);
      }
      return { success: true, data: tickets.value };
    } catch (err) {
      const msg = err.message || '网络异常，工单列表加载失败';
      error.value = msg;
      return { success: false, error: msg };
    } finally {
      loading.value = false;
    }
  };

  const fetchStats = async (scope = 'auto') => {
    if (!authStore.isAuthenticated) {
      stats.value = createEmptyStats();
      return;
    }
    try {
      const params = new URLSearchParams();
      if (scope) params.set('scope', scope);
      const resp = await fetch(`/api/v1/tickets/stats?${params.toString()}`, {
        headers: authStore.getAuthHeaders(),
      });
      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return;
      }
      if (resp.ok) {
        const json = await resp.json();
        if (json.data) {
          stats.value = {
            ...createEmptyStats(),
            ...json.data,
            by_department: {
              ...createEmptyStats().by_department,
              ...(json.data.by_department || {}),
            },
          };
        }
      }
    } catch (err) {
      console.warn('[TicketStore] fetchStats failed:', err);
    }
  };

  const fetchTicketDetail = async (ticketId) => {
    if (!authStore.isAuthenticated || !ticketId) return null;
    try {
      const resp = await fetch(`/api/v1/tickets/${encodeURIComponent(ticketId)}`, {
        headers: authStore.getAuthHeaders(),
      });
      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return null;
      }
      const json = await resp.json();
      if (!resp.ok || json.code >= 400) {
        error.value = extractErrorMessage(json, '工单详情读取失败');
        return null;
      }
      if (json.data) {
        syncServerClockFromTickets([json.data]);
        activeTicket.value = json.data;
        const idx = tickets.value.findIndex((item) => item.ticket_id === json.data.ticket_id);
        if (idx !== -1) {
          tickets.value[idx] = json.data;
        }
        return json.data;
      }
      return null;
    } catch (err) {
      error.value = err.message || '工单详情读取失败';
      return null;
    }
  };

  const createTicket = async (payload) => {
    if (!authStore.isAuthenticated) {
      return { success: false, error: '请先登录后再创建工单' };
    }
    actionLoading.value = true;
    error.value = '';
    try {
      const body = {
        title: String(payload.title || '').trim(),
        description: String(payload.description || '').trim(),
        department: payload.department || 'IT',
        ticket_type: payload.ticket_type || 'GENERAL',
        priority: payload.priority || 'P3',
        requires_approval:
          typeof payload.requires_approval === 'boolean' ? payload.requires_approval : null,
      };
      const resp = await fetch('/api/v1/tickets', {
        method: 'POST',
        headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(body),
      });
      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return { success: false, error: '会话凭证已失效' };
      }
      const json = await resp.json();
      if (!resp.ok || json.code >= 400) {
        const msg = extractErrorMessage(json, '创建工单失败');
        error.value = msg;
        return { success: false, error: msg };
      }
      if (json.data) {
        mutationSeq += 1;
        syncServerClockFromTickets([json.data]);
        tickets.value.unshift(json.data);
        totalTickets.value += 1;
        activeTicket.value = json.data;
        if (json.data.ticket_id) {
          ticketSnapshotMap.set(json.data.ticket_id, buildSnapshotEntry(json.data));
          rememberSeenKey(`created:${json.data.ticket_id}`);
        }
      }
      return { success: true, data: json.data };
    } catch (err) {
      const msg = err.message || '创建工单请求失败';
      error.value = msg;
      return { success: false, error: msg };
    } finally {
      actionLoading.value = false;
    }
  };

  const performAction = async (
    ticketId,
    action,
    comment = '',
    assigneeUsername = null,
    extra = {}
  ) => {
    if (!authStore.isAuthenticated) {
      return { success: false, error: '请先登录后再操作工单' };
    }
    actionLoading.value = true;
    error.value = '';
    try {
      const payload =
        action && typeof action === 'object'
          ? action
          : {
              action,
              comment,
              assignee_username: assigneeUsername,
              ...(extra && typeof extra === 'object' ? extra : {}),
            };

      const res = await executeTicketAction(ticketId, payload, {
        headers: authStore.getAuthHeaders(),
        onUnauthorized: () => authStore.handleUnauthorized(),
      });

      if (!res.ok) {
        if (res.status === 401) {
          return { success: false, error: res.error || '会话凭证已失效' };
        }
        const msg = res.error || '工单流转操作失败';
        error.value = msg;
        return { success: false, error: msg, status: res.status };
      }

      const updatedTicket = res.data?.data || null;
      if (updatedTicket) {
        applyTicketMutation(updatedTicket);
      }
      return { success: true, data: updatedTicket };
    } catch (err) {
      const msg = err?.message || '工单流转请求失败';
      error.value = msg;
      return { success: false, error: msg };
    } finally {
      actionLoading.value = false;
    }
  };

  const transferTicket = async (
    ticketId,
    {
      target_ticket_type = '',
      target_department = '',
      target_priority = '',
      comment = '',
      scope = 'auto',
      refreshStats = true,
    } = {}
  ) => {
    if (!authStore.isAuthenticated) {
      return { success: false, error: '请先登录后再操作工单' };
    }
    actionLoading.value = true;
    error.value = '';
    try {
      const res = await transferTicketApi(
        ticketId,
        {
          target_ticket_type,
          target_department,
          target_priority,
          comment,
        },
        {
          headers: authStore.getAuthHeaders(),
          onUnauthorized: () => authStore.handleUnauthorized(),
        }
      );

      if (!res.ok) {
        if (res.status === 401) {
          return { success: false, error: res.error || '会话凭证已失效' };
        }
        const msg = res.error || '工单转移操作失败';
        error.value = msg;
        return { success: false, error: msg, status: res.status };
      }

      const updatedTicket = res.data?.data || null;
      if (updatedTicket) {
        applyTicketMutation(updatedTicket);
        if (refreshStats) {
          await fetchStats(scope || 'auto');
        }
      }
      return { success: true, data: updatedTicket };
    } catch (err) {
      const msg = err?.message || '工单转移请求失败';
      error.value = msg;
      return { success: false, error: msg };
    } finally {
      actionLoading.value = false;
    }
  };

  const fetchMyApprovals = async () => {
    if (!authStore.isAuthenticated) {
      myApprovals.value = [];
      return { success: false, error: '未认证会话' };
    }
    approvalsLoading.value = true;
    error.value = '';
    try {
      const resp = await fetch('/api/v1/approval/mine', {
        headers: authStore.getAuthHeaders(),
      });
      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return { success: false, error: '会话凭证已失效' };
      }
      const json = await resp.json();
      if (!resp.ok || json.code >= 400) {
        const msg = extractErrorMessage(json, '大额采购申请记录加载失败');
        error.value = msg;
        return { success: false, error: msg };
      }
      myApprovals.value = Array.isArray(json.data) ? json.data : [];
      return { success: true, data: myApprovals.value };
    } catch (err) {
      const msg = err.message || '大额采购申请记录加载失败';
      error.value = msg;
      return { success: false, error: msg };
    } finally {
      approvalsLoading.value = false;
    }
  };

  const ingestTicketEvents = (ticketList = [], { source = 'ws', notify = true } = {}) => {
    if (!authStore.isAuthenticated || !Array.isArray(ticketList) || ticketList.length === 0) {
      return [];
    }
    syncServerClockFromTickets(ticketList);
    const createdNotifs = [];

    for (const rawTicket of ticketList) {
      if (!rawTicket || typeof rawTicket !== 'object') continue;
      const ticketId = String(rawTicket.ticket_id || rawTicket.id || '').trim();
      if (!ticketId) continue;

      const statusUpper = String(rawTicket.status || 'OPEN').trim().toUpperCase();
      const statusLabel = String(rawTicket.status_label || statusUpper).trim();
      const departmentName = String(rawTicket.department_name || rawTicket.department || '').trim();
      const title = String(rawTicket.title || ticketId).trim();

      const existingIdx = tickets.value.findIndex((item) => item.ticket_id === ticketId);
      if (existingIdx !== -1) {
        tickets.value[existingIdx] = { ...tickets.value[existingIdx], ...rawTicket };
      }

      ticketSnapshotMap.set(ticketId, buildSnapshotEntry(rawTicket));

      if (notify) {
        const summary = departmentName ? `${departmentName} · ${statusLabel}` : `当前状态：${statusLabel}`;
        const notif = pushNotification({
          dedupKey: `created:${ticketId}`,
          ticketId,
          title,
          status: statusUpper,
          statusLabel,
          departmentName,
          summary,
          eventType: source === 'ws' ? 'created' : 'created',
        });
        if (notif) createdNotifs.push(notif);
      }
    }

    snapshotReady.value = true;
    fetchStats('auto');
    return createdNotifs;
  };

  const pollTicketUpdates = async ({ silentBaseline = false } = {}) => {
    if (!authStore.isAuthenticated) return { success: false };
    if (pollInFlight && !silentBaseline) return { success: false };
    const mySeq = ++pollSeq;
    const startMutationSeq = mutationSeq;
    pollInFlight = true;
    const requestUser = authStore.currentUsername;
    try {
      const [listResp, statsResp] = await Promise.all([
        fetch('/api/v1/tickets?scope=auto&limit=30', { headers: authStore.getAuthHeaders() }),
        fetch('/api/v1/tickets/stats?scope=auto', { headers: authStore.getAuthHeaders() }),
      ]);

      if (listResp.status === 401 || statsResp.status === 401) {
        authStore.handleUnauthorized();
        return { success: false };
      }
      if (
        mySeq !== pollSeq ||
        requestUser !== authStore.currentUsername ||
        startMutationSeq !== mutationSeq
      ) {
        return { success: false };
      }

      if (statsResp.ok) {
        const statsJson = await statsResp.json().catch(() => null);
        if (statsJson?.data) {
          stats.value = {
            ...createEmptyStats(),
            ...statsJson.data,
            by_department: {
              ...createEmptyStats().by_department,
              ...(statsJson.data.by_department || {}),
            },
          };
        }
      }

      if (!listResp.ok) return { success: false };
      const listJson = await listResp.json().catch(() => null);
      const items = Array.isArray(listJson?.data) ? listJson.data : [];
      syncServerClockFromTickets(items);

      if (silentBaseline || !snapshotReady.value) {
        recordSnapshotOnly(items);
        return { success: true, baseline: true };
      }

      for (const item of items) {
        const ticketId = String(item?.ticket_id || '').trim();
        if (!ticketId) continue;
        const nextEntry = buildSnapshotEntry(item);
        const statusUpper = nextEntry.status;
        const statusLabel = String(item.status_label || statusUpper).trim();
        const departmentName = String(item.department_name || item.department || '').trim();
        const assignee = nextEntry.assignee_username;
        const assigneeLabel = String(item.assignee_name || assignee).trim();
        const updatedAt = nextEntry.updated_at;
        const { latestLog: latestTransferLog } = extractTransferMeta(item);
        const logs = Array.isArray(item?.workflow_logs) ? item.workflow_logs : [];
        const latestWorkflowEntry = logs.length > 0 ? logs[logs.length - 1] : null;
        const latestIsTransfer =
          Boolean(latestWorkflowEntry && typeof latestWorkflowEntry === 'object') &&
          String(latestWorkflowEntry.action || '').trim().toLowerCase() === 'transfer';
        const prev = ticketSnapshotMap.get(ticketId);

        if (!prev) {
          if (latestIsTransfer) {
            const fromDeptName = String(
              latestWorkflowEntry.from_department_name || latestWorkflowEntry.from_department || ''
            ).trim();
            const toDeptName = String(
              latestWorkflowEntry.to_department_name || departmentName || ''
            ).trim();
            const toTypeLabel = String(
              latestWorkflowEntry.to_type_label || item.ticket_type_label || ''
            ).trim();
            const summaryParts = [];
            if (fromDeptName && toDeptName && fromDeptName !== toDeptName) {
              summaryParts.push(`由${fromDeptName}转入${toDeptName}`);
            } else if (toDeptName) {
              summaryParts.push(`转入${toDeptName}`);
            }
            if (toTypeLabel) summaryParts.push(toTypeLabel);
            summaryParts.push(statusLabel);

            pushNotification({
              dedupKey: buildTransferDedupKey(ticketId, nextEntry),
              ticketId,
              title: `收到转入工单：${item.title || ticketId}`,
              status: statusUpper,
              statusLabel,
              departmentName,
              summary: summaryParts.join(' · '),
              eventType: 'transferred',
            });
          } else {
            pushNotification({
              dedupKey: `created:${ticketId}`,
              ticketId,
              title: item.title || ticketId,
              status: statusUpper,
              statusLabel,
              departmentName,
              summary: departmentName ? `${departmentName} · ${statusLabel}` : `已提交工单（${statusLabel}）`,
              eventType: 'created',
            });
          }
        } else {
          const transferChanged =
            prev.department !== nextEntry.department ||
            prev.ticket_type !== nextEntry.ticket_type ||
            prev.transfer_count !== nextEntry.transfer_count ||
            (nextEntry.latest_transfer_ts && prev.latest_transfer_ts !== nextEntry.latest_transfer_ts);

          if (transferChanged) {
            const toDeptName = String(
              latestTransferLog?.to_department_name || departmentName || nextEntry.department || ''
            ).trim();
            const toTypeLabel = String(
              latestTransferLog?.to_type_label || item.ticket_type_label || nextEntry.ticket_type || ''
            ).trim();
            const summaryParts = [];
            if (toDeptName && toTypeLabel) {
              summaryParts.push(`已转移至${toDeptName}（${toTypeLabel}）`);
            } else if (toDeptName) {
              summaryParts.push(`已转移至${toDeptName}`);
            } else if (toTypeLabel) {
              summaryParts.push(`已转类型为「${toTypeLabel}」`);
            } else {
              summaryParts.push('工单流转已更新');
            }
            summaryParts.push(`当前状态：${statusLabel}`);

            pushNotification({
              dedupKey: buildTransferDedupKey(ticketId, nextEntry),
              ticketId,
              title: `工单已转移：${item.title || ticketId}`,
              status: statusUpper,
              statusLabel,
              departmentName,
              summary: summaryParts.join(' · '),
              eventType: 'transferred',
            });
          } else if (prev.status !== statusUpper) {
            pushNotification({
              dedupKey: `status:${ticketId}:${statusUpper}:${updatedAt}`,
              ticketId,
              title: item.title || ticketId,
              status: statusUpper,
              statusLabel,
              departmentName,
              summary: `状态已更新为「${statusLabel}」`,
              eventType: 'status_changed',
            });
          } else if (assignee && prev.assignee_username !== assignee) {
            pushNotification({
              dedupKey: `assigned:${ticketId}:${assignee}`,
              ticketId,
              title: item.title || ticketId,
              status: statusUpper,
              statusLabel,
              departmentName,
              summary: `已指派给 ${assigneeLabel} 处理`,
              eventType: 'assigned',
            });
          }
        }

        ticketSnapshotMap.set(ticketId, nextEntry);
      }

      return { success: true, data: items };
    } catch (err) {
      console.warn('[TicketStore] pollTicketUpdates failed:', err);
      return { success: false };
    } finally {
      if (mySeq === pollSeq) {
        pollInFlight = false;
      }
    }
  };

  const handleIdentityChange = async () => {
    tickets.value = [];
    totalTickets.value = 0;
    stats.value = createEmptyStats();
    myApprovals.value = [];
    activeTicket.value = null;
    error.value = '';
    notifications.value = [];
    activeToastNotification.value = null;
    serverClockOffsetMs.value = 0;
    snapshotReady.value = false;
    ticketSnapshotMap.clear();
    seenEventKeys.clear();
    if (authStore.isAuthenticated) {
      await fetchStats('auto');
    }
  };

  return {
    tickets,
    totalTickets,
    stats,
    departments,
    ticketTypes,
    myApprovals,
    activeTicket,
    loading,
    actionLoading,
    approvalsLoading,
    error,
    activeCount,
    notifications,
    unreadNotifications,
    unreadCount,
    activeToastNotification,
    serverClockOffsetMs,
    clearError,
    fetchTickets,
    fetchStats,
    fetchTicketDetail,
    createTicket,
    performAction,
    transferTicket,
    fetchMyApprovals,
    ingestTicketEvents,
    pollTicketUpdates,
    markNotificationRead,
    markTicketNotificationsRead,
    dismissToast,
    clearAllNotifications,
    handleIdentityChange,
  };
});
