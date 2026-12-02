import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { useAuthStore } from './authStore';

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
    description: '客户投诉升级、售后SLA处置与退款核验协同',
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

  const activeCount = computed(() => Number(stats.value?.active_count || 0));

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
        tickets.value.unshift(json.data);
        totalTickets.value += 1;
        activeTicket.value = json.data;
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

  const performAction = async (ticketId, action, comment = '', assigneeUsername = null) => {
    if (!authStore.isAuthenticated) {
      return { success: false, error: '请先登录后再操作工单' };
    }
    actionLoading.value = true;
    error.value = '';
    try {
      const resp = await fetch(`/api/v1/tickets/${encodeURIComponent(ticketId)}/action`, {
        method: 'POST',
        headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          action,
          comment: String(comment || '').trim(),
          assignee_username: assigneeUsername || null,
        }),
      });
      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return { success: false, error: '会话凭证已失效' };
      }
      const json = await resp.json();
      if (!resp.ok || json.code >= 400) {
        const msg = extractErrorMessage(json, '工单流转操作失败');
        error.value = msg;
        return { success: false, error: msg };
      }
      if (json.data) {
        const idx = tickets.value.findIndex((item) => item.ticket_id === ticketId);
        if (idx !== -1) {
          tickets.value[idx] = json.data;
        }
        if (activeTicket.value && activeTicket.value.ticket_id === ticketId) {
          activeTicket.value = json.data;
        }
      }
      return { success: true, data: json.data };
    } catch (err) {
      const msg = err.message || '工单流转请求失败';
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

  const handleIdentityChange = async () => {
    tickets.value = [];
    totalTickets.value = 0;
    stats.value = createEmptyStats();
    myApprovals.value = [];
    activeTicket.value = null;
    error.value = '';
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
    clearError,
    fetchTickets,
    fetchStats,
    fetchTicketDetail,
    createTicket,
    performAction,
    fetchMyApprovals,
    handleIdentityChange,
  };
});
