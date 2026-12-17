import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { useAuthStore } from './authStore';
import { useChatStore } from './chatStore';

export const useApprovalStore = defineStore('approval', () => {
  const authStore = useAuthStore();
  const chatStore = useChatStore();

  const approvals = ref([]);
  const loading = ref(false);
  const error = ref(null);

  const pendingApprovals = computed(() =>
    approvals.value.filter((item) => item.status === 'PENDING')
  );

  const approvalHistory = computed(() =>
    approvals.value.filter((item) => item.status !== 'PENDING')
  );

  const pendingCount = computed(() => pendingApprovals.value.length);

  const syncSidebarBadge = () => {
    if (chatStore) {
      chatStore.pendingApprovalsCount = pendingCount.value;
    }
  };

  const resolveApprovalCategory = (item) => {
    const tid = String(item?.thread_id || '').trim().toLowerCase();
    if (tid.startsWith('perm_')) return 'permission';
    if (tid.startsWith('reimb_')) return 'reimbursement';
    return 'purchase';
  };

  const APPROVAL_CATEGORY_META = {
    permission: {
      defaultTitle: '系统权限审批',
      defaultReason: '系统访问权限申请',
      defaultPolicyRef: '《信息安全与访问控制管理规范》',
      defaultApproveComment: '同意权限申请',
      defaultRejectComment: '暂不满足权限申请条件',
    },
    reimbursement: {
      defaultTitle: '费用报销审批',
      defaultReason: '日常业务费用报销',
      defaultPolicyRef: '《企业财务报销与差旅管理规范》',
      defaultApproveComment: '同意报销申请',
      defaultRejectComment: '暂不满足报销条件',
    },
    purchase: {
      defaultTitle: '企业大额采购审批确认单',
      defaultReason: '业务必需物资采购',
      defaultPolicyRef: '《企业IT资产采购与固定资产管理制度》第三章第十二条',
      defaultApproveComment: '同意采购申请',
      defaultRejectComment: '暂不满足采购条件',
    },
  };

  const mapApprovalItem = (item = {}) => {
    const category = resolveApprovalCategory(item);
    const meta = APPROVAL_CATEGORY_META[category] || APPROVAL_CATEGORY_META.purchase;
    const rawAmount = Number(item.total_price ?? item.amount ?? 0);
    const safeAmount = Number.isFinite(rawAmount) ? rawAmount : 0;
    const rawUnitPrice =
      item.unit_price !== undefined && item.unit_price !== null
        ? Number(item.unit_price)
        : null;
    return {
      id: item.approval_id || item.id,
      approval_id: item.approval_id || item.id,
      thread_id: item.thread_id || '',
      ticket_id: item.ticket_id || null,
      purchase_id: item.purchase_id || null,
      approval_category: category,
      title: item.title || meta.defaultTitle,
      item_name: item.item_name,
      unit_price: Number.isFinite(rawUnitPrice) ? rawUnitPrice : null,
      total_price: safeAmount,
      amount: safeAmount,
      quantity: item.quantity || 1,
      department: item.department || '业务部门',
      applicant:
        item.applicant ||
        item.applicant_name ||
        item.applicant_username ||
        `${item.department || '业务部门'}申请人`,
      reason: item.reason || meta.defaultReason,
      status: item.status || 'PENDING',
      approver: item.approver || item.approver_name || item.approver_username || '',
      comment: item.comment || '',
      created_at: item.created_at || new Date().toLocaleDateString('zh-CN'),
      policy_ref: item.policy_ref || meta.defaultPolicyRef,
    };
  };

  const fetchApprovals = async () => {
    if (!authStore.isAuthenticated || !authStore.canApprove) {
      approvals.value = [];
      error.value = null;
      syncSidebarBadge();
      return;
    }

    loading.value = true;
    error.value = null;
    try {
      const resp = await fetch('/api/v1/approval/list', {
        headers: authStore.getAuthHeaders(),
      });
      if (resp.status === 403) {
        approvals.value = [];
        error.value = '当前身份无权访问审批列表';
        syncSidebarBadge();
        return;
      }
      if (resp.status === 401) {
        authStore.handleUnauthorized();
        return;
      }
      if (resp.ok) {
        const json = await resp.json();
        if (json.data && Array.isArray(json.data)) {
          approvals.value = json.data.map(mapApprovalItem);
          syncSidebarBadge();
        }
      }
    } catch (err) {
      console.warn('[ApprovalStore] fetchApprovals failed:', err);
    } finally {
      loading.value = false;
    }
  };

  const fetchPendingApprovals = async () => {
    await fetchApprovals();
  };

  const initPresetData = async () => {
    await fetchApprovals();
  };

  const addPendingApproval = (data) => {
    if (!data) return;
    const approvalId = data.approval_id || data.id || `APR-${Date.now().toString().slice(-6)}`;
    const existing = approvals.value.find(
      (a) => a.approval_id === approvalId || a.id === approvalId
    );
    if (!existing) {
      approvals.value.unshift(
        mapApprovalItem({
          ...data,
          approval_id: approvalId,
          status: data.status || 'PENDING',
        })
      );
      syncSidebarBadge();
    }
  };

  const submitDecision = async (approvalId, action, comment = '') => {
    if (!authStore.canApprove) {
      const denyMsg = '当前身份为普通员工，无权执行审批决策';
      error.value = denyMsg;
      return { success: false, error: denyMsg };
    }

    loading.value = true;
    error.value = null;
    const normalizedAction = action.toLowerCase();
    const targetItem = approvals.value.find(
      (a) => a.approval_id === approvalId || a.id === approvalId
    );
    const category = resolveApprovalCategory(targetItem);
    const meta = APPROVAL_CATEGORY_META[category] || APPROVAL_CATEGORY_META.purchase;
    const resolvedComment =
      comment.trim() ||
      (normalizedAction === 'approve' ? meta.defaultApproveComment : meta.defaultRejectComment);

    try {
      const resp = await fetch('/api/v1/approval/action', {
        method: 'POST',
        headers: authStore.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          approval_id: approvalId,
          action: normalizedAction,
          comment: resolvedComment,
        }),
      });

      const data = await resp.json();
      if (!resp.ok || data.code >= 400) {
        const errMsg = data.message || data.detail || '审批决策提交失败';
        error.value = errMsg;
        return { success: false, error: errMsg };
      }

      const nextStatus = normalizedAction === 'approve' ? 'APPROVED' : 'REJECTED';
      const approverName = data.approver || authStore.approverSignature;

      const idx = approvals.value.findIndex(
        (a) => a.approval_id === approvalId || a.id === approvalId
      );
      if (idx !== -1) {
        approvals.value[idx] = {
          ...approvals.value[idx],
          status: nextStatus,
          comment: resolvedComment,
          approver: approverName,
          decision_time: new Date().toLocaleTimeString('zh-CN'),
        };
        syncSidebarBadge();
      }

      return {
        success: true,
        status: nextStatus,
        approver: approverName,
        graph_output: data.graph_output,
      };
    } catch (err) {
      console.error('[ApprovalStore] Action Error:', err);
      error.value = err.message || '审批决策提交失败';
      return { success: false, error: error.value };
    } finally {
      loading.value = false;
    }
  };

  const batchApproveAll = async (customComment = '') => {
    if (!authStore.canApprove) return;
    const targets = [...pendingApprovals.value];
    const commentText =
      customComment.trim() || `${authStore.displayName} (${authStore.roleLabel}) 批量同意核准`;
    for (const item of targets) {
      await submitDecision(item.approval_id || item.id, 'approve', commentText);
    }
  };

  const handleIdentityChange = async () => {
    approvals.value = [];
    error.value = null;
    syncSidebarBadge();
    if (authStore.isAuthenticated && authStore.canApprove) {
      await fetchApprovals();
    }
  };

  return {
    approvals,
    pendingApprovals,
    approvalHistory,
    pendingCount,
    loading,
    error,
    fetchApprovals,
    fetchPendingApprovals,
    initPresetData,
    addPendingApproval,
    submitDecision,
    batchApproveAll,
    syncSidebarBadge,
    handleIdentityChange,
  };
});
