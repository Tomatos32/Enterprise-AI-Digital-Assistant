<template>
  <div class="h-full flex-1 flex flex-col bg-bg-main overflow-y-auto select-none p-4 sm:p-6 lg:p-8 transition-colors duration-180">
    <div class="max-w-5xl w-full mx-auto space-y-6 pb-10">
      <!-- Top Header -->
      <header class="flex flex-col md:flex-row md:items-center justify-between pb-5 border-b border-border-subtle gap-4">
        <div class="flex items-center gap-3">
          <div class="w-10 h-10 rounded-xl bg-bg-surface border border-border-card flex items-center justify-center text-text-main shrink-0">
            <Ticket class="w-5 h-5" />
          </div>
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h1 class="text-base sm:text-lg font-semibold text-text-main tracking-tight">工单协同中心</h1>
              <span class="px-2 py-0.5 rounded-md text-[11px] font-medium bg-bg-surface text-text-secondary border border-border-subtle tabular-nums">
                {{ ticketStore.activeCount }} 项进行中
              </span>
            </div>
            <p class="text-xs text-text-muted mt-0.5">
              {{ authStore.displayName }} · {{ authStore.department }} ({{ authStore.roleLabel }}) · 六大制度域闭环流转
            </p>
          </div>
        </div>

        <div class="flex items-center gap-2 flex-wrap">
          <router-link
            to="/"
            class="btn-secondary px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <MessageSquare class="w-3.5 h-3.5 text-text-secondary" />
            <span>返回对话</span>
          </router-link>

          <button
            type="button"
            @click="loadCurrentView"
            :disabled="isBusy"
            class="btn-secondary px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw class="w-3.5 h-3.5 text-text-secondary" :class="{ 'animate-spin': isBusy }" />
            <span>刷新</span>
          </button>

          <button
            type="button"
            @click="openCreateModal"
            class="btn-primary px-3.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>新建工单</span>
          </button>
        </div>
      </header>

      <!-- KPI Summary Cards -->
      <section class="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div class="p-4 rounded-xl bg-bg-card border border-border-card flex items-center justify-between">
          <div>
            <div class="flex items-center gap-1.5">
              <span class="w-1.5 h-1.5 rounded-full bg-status-approval"></span>
              <span class="text-[11px] text-text-muted">待部门审核</span>
            </div>
            <span class="text-2xl font-semibold font-mono tabular-nums text-text-main mt-1.5 block">
              {{ ticketStore.stats.pending_approval }}
            </span>
          </div>
          <Clock class="w-4 h-4 text-text-muted shrink-0" />
        </div>

        <div class="p-4 rounded-xl bg-bg-card border border-border-card flex items-center justify-between">
          <div>
            <div class="flex items-center gap-1.5">
              <span class="w-1.5 h-1.5 rounded-full bg-text-main"></span>
              <span class="text-[11px] text-text-muted">队列与执行中</span>
            </div>
            <span class="text-2xl font-semibold font-mono tabular-nums text-text-main mt-1.5 block">
              {{ processingCount }}
            </span>
          </div>
          <Play class="w-4 h-4 text-text-muted shrink-0" />
        </div>

        <div class="p-4 rounded-xl bg-bg-card border border-border-card flex items-center justify-between">
          <div>
            <div class="flex items-center gap-1.5">
              <span class="w-1.5 h-1.5 rounded-full bg-status-success"></span>
              <span class="text-[11px] text-text-muted">待验收确认</span>
            </div>
            <span class="text-2xl font-semibold font-mono tabular-nums text-text-main mt-1.5 block">
              {{ ticketStore.stats.resolved }}
            </span>
          </div>
          <CheckCircle2 class="w-4 h-4 text-text-muted shrink-0" />
        </div>

        <div class="p-4 rounded-xl bg-bg-card border border-border-card flex items-center justify-between">
          <div>
            <div class="flex items-center gap-1.5">
              <span class="w-1.5 h-1.5 rounded-full bg-text-muted"></span>
              <span class="text-[11px] text-text-muted">已闭环归档</span>
            </div>
            <div class="flex items-baseline gap-2 mt-1.5">
              <span class="text-2xl font-semibold font-mono tabular-nums text-text-main">
                {{ archivedCount }}
              </span>
              <span class="text-[10px] font-mono text-text-muted">
                / 共 {{ ticketStore.stats.total }}
              </span>
            </div>
          </div>
          <FileCheck2 class="w-4 h-4 text-text-muted shrink-0" />
        </div>
      </section>

      <!-- Role-Adaptive Tabs & Toolbar -->
      <section class="space-y-3">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 bg-bg-card p-2 rounded-xl border border-border-card">
          <!-- Scope Tabs -->
          <div class="flex items-center gap-1 overflow-x-auto bg-bg-surface p-0.5 rounded-lg border border-border-subtle">
            <button
              v-for="tab in roleTabs"
              :key="tab.key"
              type="button"
              @click="selectTab(tab.key)"
              class="btn-pressable px-3 py-1.5 rounded-md text-xs font-medium cursor-pointer shrink-0 flex items-center gap-1.5 border"
              :class="
                activeTab === tab.key
                  ? 'bg-bg-card text-text-main border-border-card font-semibold'
                  : 'border-transparent text-text-secondary hover:text-text-main'
              "
            >
              <span>{{ tab.label }}</span>
              <span
                v-if="tab.key === 'my_approvals' && ticketStore.myApprovals.length > 0"
                class="text-[10px] font-mono tabular-nums text-text-muted"
              >
                {{ ticketStore.myApprovals.length }}
              </span>
            </button>
          </div>

          <!-- Search & Dropdown Filters (Ticket Tabs) -->
          <div v-if="activeTab !== 'my_approvals'" class="flex items-center gap-2 flex-wrap">
            <select
              v-model="selectedType"
              @change="fetchTicketList"
              class="bg-bg-input border border-border-card text-text-secondary text-xs rounded-lg px-2.5 py-1.5 focus:outline-none focus:border-border-focus transition-colors duration-150"
            >
              <option value="ALL">全部类型</option>
              <option v-for="t in ticketStore.ticketTypes" :key="t.code" :value="t.code">
                {{ t.label }}
              </option>
            </select>

            <select
              v-model="selectedStatus"
              @change="fetchTicketList"
              class="bg-bg-input border border-border-card text-text-secondary text-xs rounded-lg px-2.5 py-1.5 focus:outline-none focus:border-border-focus transition-colors duration-150"
            >
              <option value="ALL">全部状态</option>
              <option v-for="st in STATUS_OPTIONS" :key="st.value" :value="st.value">
                {{ st.label }}
              </option>
            </select>

            <div class="relative w-44 sm:w-56">
              <Search class="w-3.5 h-3.5 text-text-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="searchQuery"
                type="text"
                @input="handleSearchInput"
                placeholder="搜索工单号、标题或描述..."
                class="w-full pl-8 pr-7 py-1.5 bg-bg-input border border-border-card text-text-main placeholder-text-muted text-xs rounded-lg focus:outline-none focus:border-border-focus transition-colors duration-150"
              />
              <button
                v-if="searchQuery"
                type="button"
                @click="clearSearch"
                title="清空搜索"
                class="absolute right-2 top-1/2 -translate-y-1/2 text-text-muted hover:text-text-main cursor-pointer"
              >
                <X class="w-3 h-3" />
              </button>
            </div>
          </div>

          <!-- Purchase Approvals Tab Secondary Link -->
          <div v-else class="flex items-center gap-2 px-1">
            <span class="text-[11px] text-text-muted">仅展示本人提交的大额采购申请记录</span>
            <router-link
              v-if="authStore.canApprove"
              to="/approvals"
              class="btn-secondary px-2.5 py-1 rounded-lg text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer"
            >
              <span>前往审批工作台</span>
              <ArrowRight class="w-3 h-3" />
            </router-link>
          </div>
        </div>

        <!-- 6-Department Filter Pills (Ticket Tabs) -->
        <div
          v-if="activeTab !== 'my_approvals'"
          class="flex items-center gap-1.5 overflow-x-auto pb-0.5"
        >
          <button
            type="button"
            @click="selectDepartment('ALL')"
            class="btn-pressable px-2.5 py-1 rounded-lg text-xs border cursor-pointer shrink-0 inline-flex items-center gap-1.5"
            :class="
              selectedDepartment === 'ALL'
                ? 'bg-action-primary border-action-primary text-action-primary-fg font-medium'
                : 'bg-bg-card border-border-card text-text-secondary hover:text-text-main hover:bg-bg-hover'
            "
          >
            <Building2 class="w-3 h-3" />
            <span>全部责任部门</span>
            <span class="font-mono text-[10px] opacity-80">{{ ticketStore.stats.total }}</span>
          </button>

          <button
            v-for="dept in ticketStore.departments"
            :key="dept.code"
            type="button"
            @click="selectDepartment(dept.code)"
            class="btn-pressable px-2.5 py-1 rounded-lg text-xs border cursor-pointer shrink-0 inline-flex items-center gap-1.5"
            :class="
              selectedDepartment === dept.code
                ? 'bg-action-primary border-action-primary text-action-primary-fg font-medium'
                : 'bg-bg-card border-border-card text-text-secondary hover:text-text-main hover:bg-bg-hover'
            "
          >
            <span>{{ dept.name }}</span>
            <span class="font-mono text-[10px] opacity-80">
              {{ ticketStore.stats.by_department?.[dept.code] ?? 0 }}
            </span>
          </button>
        </div>
      </section>

      <!-- Feedback / Error Banner -->
      <transition name="banner-slide">
        <div
          v-if="feedbackMessage || ticketStore.error"
          role="alert"
          class="px-4 py-2.5 rounded-xl bg-bg-surface border text-xs flex items-center justify-between gap-3"
          :class="ticketStore.error ? 'border-status-danger/40 text-status-danger' : 'border-border-strong text-text-main'"
        >
          <div class="flex items-center gap-2 min-w-0">
            <span
              class="w-1.5 h-1.5 rounded-full shrink-0"
              :class="ticketStore.error ? 'bg-status-danger' : 'bg-status-success'"
            ></span>
            <span class="leading-relaxed">{{ ticketStore.error || feedbackMessage }}</span>
          </div>
          <button
            type="button"
            @click="dismissFeedback"
            class="text-text-secondary hover:text-text-main cursor-pointer shrink-0"
          >
            关闭
          </button>
        </div>
      </transition>

      <!-- Tab Content 1: Ticket Queue & Closed-Loop Workspace -->
      <section v-if="activeTab !== 'my_approvals'" class="space-y-3.5">
        <div v-if="ticketStore.loading && ticketStore.tickets.length === 0" class="py-16 text-center rounded-xl border border-border-subtle bg-bg-card">
          <RefreshCw class="w-5 h-5 text-text-muted animate-spin mx-auto mb-2" />
          <p class="text-xs text-text-muted">正在加载工单协同队列...</p>
        </div>

        <div v-else-if="ticketStore.tickets.length > 0" class="space-y-3">
          <article
            v-for="ticket in ticketStore.tickets"
            :key="ticket.ticket_id"
            class="rounded-xl bg-bg-card border border-border-card p-4 sm:p-5 space-y-4 transition-colors duration-150"
          >
            <!-- Top Row: ID, Badges & Status -->
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="px-2 py-0.5 rounded-md bg-bg-surface border border-border-subtle font-mono text-[11px] font-medium text-text-main">
                  {{ ticket.ticket_id }}
                </span>

                <span
                  class="px-1.5 py-0.5 rounded text-[10px] font-mono font-medium border"
                  :class="getPriorityClass(ticket.priority)"
                >
                  {{ ticket.priority || 'P3' }}
                </span>

                <span class="px-2 py-0.5 rounded-md bg-bg-surface border border-border-subtle text-[11px] text-text-secondary">
                  {{ ticket.department_name || ticket.department }}
                </span>

                <span class="px-2 py-0.5 rounded-md bg-bg-surface border border-border-subtle text-[11px] text-text-secondary">
                  {{ ticket.ticket_type_label || ticket.ticket_type }}
                </span>

                <span class="text-[10px] text-text-muted">
                  {{ ticket.requires_approval ? '需主管审核' : '直办工单' }}
                </span>
              </div>

              <div class="flex items-center gap-2 shrink-0">
                <span
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-[11px] font-medium"
                  :class="getStatusBadgeClass(ticket.status)"
                >
                  <span class="w-1.5 h-1.5 rounded-full" :class="getStatusDotClass(ticket.status)"></span>
                  <span>{{ ticket.status_label || getStatusLabel(ticket.status) }}</span>
                </span>
              </div>
            </div>

            <!-- Title & Description -->
            <div class="space-y-1.5">
              <h2 class="text-sm font-semibold text-text-main leading-snug">
                {{ ticket.title }}
              </h2>
              <p class="text-xs text-text-secondary leading-relaxed whitespace-pre-line">
                {{ ticket.description }}
              </p>
            </div>

            <!-- Review / Resolution Notes Callouts -->
            <div
              v-if="ticket.review_comment || ticket.resolution_note"
              class="grid grid-cols-1 sm:grid-cols-2 gap-2.5"
            >
              <div
                v-if="ticket.review_comment"
                class="p-2.5 rounded-lg bg-bg-surface border border-border-subtle text-xs space-y-0.5"
              >
                <div class="text-[10px] font-medium text-text-muted">
                  审核意见 · {{ ticket.reviewer_name || ticket.reviewer_username || '部门主管' }}
                </div>
                <div class="text-text-main leading-relaxed">{{ ticket.review_comment }}</div>
              </div>

              <div
                v-if="ticket.resolution_note"
                class="p-2.5 rounded-lg bg-bg-surface border border-border-subtle text-xs space-y-0.5"
              >
                <div class="text-[10px] font-medium text-text-muted">
                  处理结果 · {{ ticket.assignee_name || ticket.assignee_username || '执行专员' }}
                </div>
                <div class="text-text-main leading-relaxed">{{ ticket.resolution_note }}</div>
              </div>
            </div>

            <!-- 4-Stage Closed-Loop Progress Indicator -->
            <div class="p-3 rounded-lg bg-bg-surface border border-border-subtle">
              <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div
                  v-for="(stage, idx) in getWorkflowStages(ticket)"
                  :key="stage.key"
                  class="flex items-start gap-2 min-w-0"
                >
                  <div
                    class="w-5 h-5 rounded-full border flex items-center justify-center shrink-0 mt-0.5 text-[10px] font-mono"
                    :class="getStageIconClass(stage.state)"
                  >
                    <Check v-if="stage.state === 'done'" class="w-3 h-3" />
                    <X v-else-if="stage.state === 'rejected'" class="w-3 h-3" />
                    <Ban v-else-if="stage.state === 'cancelled'" class="w-3 h-3" />
                    <Clock v-else-if="stage.state === 'active'" class="w-3 h-3" />
                    <span v-else>{{ idx + 1 }}</span>
                  </div>
                  <div class="min-w-0">
                    <div
                      class="text-[11px] font-medium truncate"
                      :class="
                        stage.state === 'pending' || stage.state === 'skipped'
                          ? 'text-text-muted'
                          : 'text-text-main'
                      "
                    >
                      {{ stage.label }}
                    </div>
                    <div class="text-[10px] text-text-muted truncate">{{ stage.subLabel }}</div>
                  </div>
                </div>
              </div>
            </div>

            <!-- Metadata Attribution Row -->
            <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-text-muted pt-1">
              <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
                <span class="inline-flex items-center gap-1">
                  <User class="w-3 h-3" />
                  <span>
                    申请人：{{ ticket.applicant_name || ticket.applicant_username || '企业成员' }}
                    <template v-if="ticket.applicant_department">({{ ticket.applicant_department }})</template>
                  </span>
                </span>
                <span v-if="ticket.assignee_name || ticket.assignee_username">
                  处理人：{{ ticket.assignee_name || ticket.assignee_username }}
                </span>
                <span>创建：{{ ticket.created_at }}</span>
                <span v-if="ticket.response_sla">SLA：{{ ticket.response_sla }} / {{ ticket.resolution_sla }}</span>
              </div>

              <button
                type="button"
                @click="toggleLogs(ticket.ticket_id)"
                class="btn-pressable inline-flex items-center gap-1 px-2 py-1 rounded-md hover:bg-bg-hover text-text-secondary hover:text-text-main cursor-pointer"
              >
                <History class="w-3.5 h-3.5" />
                <span>流转记录 ({{ (ticket.workflow_logs || []).length }})</span>
                <ChevronUp v-if="expandedLogs[ticket.ticket_id]" class="w-3.5 h-3.5" />
                <ChevronDown v-else class="w-3.5 h-3.5" />
              </button>
            </div>

            <!-- Role / Department-Gated Action Bar -->
            <div
              v-if="Array.isArray(ticket.allowed_actions) && ticket.allowed_actions.length > 0"
              class="pt-3 border-t border-border-subtle space-y-2.5"
            >
              <div class="flex flex-wrap items-center gap-2">
                <button
                  v-for="actionKey in ticket.allowed_actions"
                  :key="actionKey"
                  type="button"
                  :disabled="ticketStore.actionLoading"
                  @click="startActionPrompt(ticket.ticket_id, actionKey)"
                  class="btn-pressable px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer border disabled:opacity-50"
                  :class="getActionBtnClass(actionKey)"
                >
                  <component :is="getActionIcon(actionKey)" class="w-3.5 h-3.5" />
                  <span>{{ getActionLabel(actionKey) }}</span>
                </button>
              </div>

              <!-- Inline Action Remark & Confirmation Bar -->
              <div
                v-if="actionPrompt && actionPrompt.ticketId === ticket.ticket_id"
                class="p-3 rounded-lg bg-bg-surface border border-border-card flex flex-col sm:flex-row sm:items-center gap-2"
              >
                <input
                  v-model="actionPrompt.comment"
                  type="text"
                  @keyup.enter="confirmTicketAction"
                  :placeholder="getActionPlaceholder(actionPrompt.action)"
                  class="flex-1 px-3 py-1.5 rounded-lg bg-bg-input border border-border-card text-xs text-text-main placeholder-text-muted focus:outline-none focus:border-border-focus"
                />
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    @click="confirmTicketAction"
                    :disabled="ticketStore.actionLoading"
                    class="btn-primary px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50"
                  >
                    {{ ticketStore.actionLoading ? '提交中...' : `确认${getActionLabel(actionPrompt.action)}` }}
                  </button>
                  <button
                    type="button"
                    @click="cancelActionPrompt"
                    class="btn-secondary px-2.5 py-1.5 rounded-lg text-xs cursor-pointer"
                  >
                    取消
                  </button>
                </div>
              </div>
            </div>

            <!-- Expandable workflow_logs Timeline -->
            <div
              v-if="expandedLogs[ticket.ticket_id]"
              class="pt-3 border-t border-border-subtle space-y-2.5"
            >
              <div class="text-[11px] font-medium text-text-muted flex items-center justify-between">
                <span>全链路审计时间线</span>
                <span v-if="ticket.action_taken">{{ ticket.action_taken }}</span>
              </div>

              <div v-if="(ticket.workflow_logs || []).length > 0" class="space-y-2 pl-2 border-l border-border-card">
                <div
                  v-for="(log, logIdx) in ticket.workflow_logs"
                  :key="`${ticket.ticket_id}-log-${logIdx}`"
                  class="relative pl-4 py-1 text-xs"
                >
                  <span class="w-2 h-2 rounded-full bg-text-secondary absolute -left-[4.5px] top-2.5"></span>
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex items-center gap-2 flex-wrap">
                      <span class="font-medium text-text-main">{{ getActionLabel(log.action) }}</span>
                      <span class="text-[11px] text-text-muted">
                        <template v-if="log.from_status">{{ getStatusLabel(log.from_status) }} -> </template>
                        {{ getStatusLabel(log.to_status) }}
                      </span>
                      <span class="px-1.5 py-0.5 rounded bg-bg-surface border border-border-subtle text-[10px] text-text-secondary">
                        {{ log.actor_name || log.actor_username }} · {{ log.actor_role }}
                      </span>
                    </div>
                    <span class="text-[11px] font-mono text-text-muted">{{ log.timestamp }}</span>
                  </div>
                  <p v-if="log.comment" class="text-[11px] text-text-secondary mt-1 leading-relaxed">
                    {{ log.comment }}
                  </p>
                </div>
              </div>

              <div v-else class="text-xs text-text-muted py-2">
                暂无流转日志记录
              </div>
            </div>
          </article>
        </div>

        <!-- Empty State (Tickets) -->
        <div
          v-else
          class="py-16 text-center rounded-xl border border-dashed border-border-card bg-bg-card"
        >
          <div class="w-11 h-11 rounded-xl bg-bg-surface border border-border-subtle text-text-muted flex items-center justify-center mx-auto mb-3">
            <Ticket class="w-5 h-5" />
          </div>
          <h3 class="text-sm font-semibold text-text-main mb-1">暂无匹配工单</h3>
          <p class="text-xs text-text-muted mb-5">
            您可以通过右上角「新建工单」发起跨部门协作，或在对话工作台由数字员工自动创建
          </p>
          <button
            type="button"
            @click="openCreateModal"
            class="btn-primary px-4 py-2 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>立即新建工单</span>
          </button>
        </div>
      </section>

      <!-- Tab Content 2: Personal Purchase Approvals Read-Only Tracking -->
      <section v-else class="space-y-3">
        <div
          v-if="ticketStore.approvalsLoading && ticketStore.myApprovals.length === 0"
          class="py-16 text-center rounded-xl border border-border-subtle bg-bg-card"
        >
          <RefreshCw class="w-5 h-5 text-text-muted animate-spin mx-auto mb-2" />
          <p class="text-xs text-text-muted">正在查询大额采购审批记录...</p>
        </div>

        <div v-else-if="ticketStore.myApprovals.length > 0" class="space-y-3">
          <div
            v-for="apr in ticketStore.myApprovals"
            :key="apr.approval_id"
            class="rounded-xl bg-bg-card border border-border-card p-4 sm:p-5 space-y-3"
          >
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="px-2 py-0.5 rounded-md bg-bg-surface border border-border-subtle font-mono text-[11px] font-medium text-text-main">
                  {{ apr.approval_id }}
                </span>
                <span class="px-2 py-0.5 rounded-md bg-bg-surface border border-border-subtle text-[11px] text-text-secondary">
                  {{ apr.department }}
                </span>
              </div>

              <span
                class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-[11px] font-medium w-fit"
                :class="getApprovalStatusClass(apr.status)"
              >
                <span class="w-1.5 h-1.5 rounded-full" :class="getApprovalDotClass(apr.status)"></span>
                <span>{{ getApprovalStatusLabel(apr.status) }}</span>
              </span>
            </div>

            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 p-3 rounded-lg bg-bg-surface border border-border-subtle">
              <div>
                <div class="text-[10px] text-text-muted">采购物资</div>
                <div class="text-xs font-semibold text-text-main mt-0.5">{{ apr.item_name }}</div>
              </div>
              <div>
                <div class="text-[10px] text-text-muted">数量与单价</div>
                <div class="text-xs font-mono text-text-main mt-0.5">
                  {{ apr.quantity }} 件 × ¥{{ formatCurrency(apr.unit_price) }}
                </div>
              </div>
              <div>
                <div class="text-[10px] text-text-muted">申请总金额</div>
                <div class="text-sm font-semibold font-mono text-text-main mt-0.5">
                  ¥{{ formatCurrency(apr.total_price) }}
                </div>
              </div>
            </div>

            <div v-if="apr.reason" class="text-xs text-text-secondary leading-relaxed">
              <span class="text-text-muted">申请事由：</span>{{ apr.reason }}
            </div>

            <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border-subtle text-[11px] text-text-muted">
              <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
                <span>提交时间：{{ apr.created_at }}</span>
                <span v-if="apr.approver_name">审核人：{{ apr.approver_name }}</span>
                <span v-if="apr.comment">审核意见：{{ apr.comment }}</span>
              </div>
              <span v-if="apr.updated_at">更新：{{ apr.updated_at }}</span>
            </div>
          </div>
        </div>

        <div
          v-else
          class="py-16 text-center rounded-xl border border-dashed border-border-card bg-bg-card"
        >
          <div class="w-11 h-11 rounded-xl bg-bg-surface border border-border-subtle text-text-muted flex items-center justify-center mx-auto mb-3">
            <ShoppingBag class="w-5 h-5" />
          </div>
          <h3 class="text-sm font-semibold text-text-main mb-1">暂无个人大额采购记录</h3>
          <p class="text-xs text-text-muted mb-5">
            当您在对话工作台发起超过审批门槛的物资采购申请后，可在此实时追踪审批结果
          </p>
          <router-link
            to="/"
            class="btn-secondary px-4 py-2 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <MessageSquare class="w-3.5 h-3.5" />
            <span>前往对话工作台</span>
          </router-link>
        </div>
      </section>
    </div>

    <!-- Create Ticket Modal -->
    <teleport to="body">
      <div
        v-if="showCreateModal"
        class="fixed inset-0 z-50 flex items-center justify-center p-4"
      >
        <div
          @click="closeCreateModal"
          class="fixed inset-0 bg-black/55"
          aria-hidden="true"
        ></div>

        <div
          class="relative z-10 w-full max-w-lg rounded-xl bg-bg-card border border-border-card shadow-lg p-5 sm:p-6 space-y-4 max-h-[90vh] overflow-y-auto"
        >
          <div class="flex items-center justify-between pb-3 border-b border-border-subtle">
            <div>
              <h2 class="text-sm sm:text-base font-semibold text-text-main">新建协同工单</h2>
              <p class="text-[11px] text-text-muted mt-0.5">
                提交后将自动派发至对应制度责任部门队列
              </p>
            </div>
            <button
              type="button"
              @click="closeCreateModal"
              class="btn-pressable p-1.5 rounded-lg text-text-muted hover:text-text-main hover:bg-bg-hover cursor-pointer"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <form @submit.prevent="submitNewTicket" class="space-y-4">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-xs font-medium text-text-secondary mb-1.5">
                  工单类型
                </label>
                <select
                  v-model="createForm.ticket_type"
                  @change="handleTicketTypeChange"
                  class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main focus:outline-none focus:border-border-focus"
                >
                  <option
                    v-for="t in ticketStore.ticketTypes"
                    :key="t.code"
                    :value="t.code"
                  >
                    {{ t.label }}
                  </option>
                </select>
              </div>

              <div>
                <label class="block text-xs font-medium text-text-secondary mb-1.5">
                  责任部门
                </label>
                <select
                  v-model="createForm.department"
                  class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main focus:outline-none focus:border-border-focus"
                >
                  <option
                    v-for="d in ticketStore.departments"
                    :key="d.code"
                    :value="d.code"
                  >
                    {{ d.name }}
                  </option>
                </select>
              </div>
            </div>

            <!-- Dynamic Routing & Approval Hint -->
            <div class="p-2.5 rounded-lg bg-bg-surface border border-border-subtle text-[11px] text-text-secondary flex items-start gap-2">
              <AlertCircle class="w-3.5 h-3.5 text-text-muted shrink-0 mt-0.5" />
              <div class="space-y-0.5">
                <div class="font-medium text-text-main">
                  {{
                    selectedTypeMeta?.requires_approval
                      ? '需前置主管审核（已提交 -> 部门审核 -> 执行处理 -> 闭环归档）'
                      : '免除前置审批（已提交 -> 部门接单处理 -> 验收闭环）'
                  }}
                </div>
                <div v-if="selectedTypeMeta?.description" class="text-text-muted">
                  {{ selectedTypeMeta.description }}
                </div>
              </div>
            </div>

            <div>
              <label class="block text-xs font-medium text-text-secondary mb-1.5">
                优先级
              </label>
              <div class="grid grid-cols-4 gap-2">
                <button
                  v-for="prio in PRIORITY_OPTIONS"
                  :key="prio.value"
                  type="button"
                  @click="createForm.priority = prio.value"
                  class="btn-pressable py-1.5 px-2 rounded-lg text-xs border cursor-pointer text-center"
                  :class="
                    createForm.priority === prio.value
                      ? 'bg-action-primary border-action-primary text-action-primary-fg font-medium'
                      : 'bg-bg-surface border-border-card text-text-secondary hover:text-text-main'
                  "
                >
                  {{ prio.label }}
                </button>
              </div>
            </div>

            <div>
              <label for="ticket-title" class="block text-xs font-medium text-text-secondary mb-1.5">
                工单标题
              </label>
              <input
                id="ticket-title"
                v-model="createForm.title"
                type="text"
                required
                placeholder="请简明描述需要协助的事项"
                class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main placeholder-text-muted focus:outline-none focus:border-border-focus"
              />
            </div>

            <div>
              <label for="ticket-desc" class="block text-xs font-medium text-text-secondary mb-1.5">
                详细说明
              </label>
              <textarea
                id="ticket-desc"
                v-model="createForm.description"
                rows="4"
                required
                placeholder="请补充具体事由、期望处理时间及涉及的业务单据信息"
                class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main placeholder-text-muted focus:outline-none focus:border-border-focus resize-y"
              ></textarea>
            </div>

            <div
              v-if="createFormError"
              class="px-3 py-2 rounded-lg bg-bg-surface border border-status-danger/40 text-status-danger text-xs"
            >
              {{ createFormError }}
            </div>

            <div class="flex items-center justify-end gap-2 pt-2 border-t border-border-subtle">
              <button
                type="button"
                @click="closeCreateModal"
                class="btn-secondary px-3.5 py-2 rounded-lg text-xs font-medium cursor-pointer"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="ticketStore.actionLoading"
                class="btn-primary px-4 py-2 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>{{ ticketStore.actionLoading ? '提交中...' : '提交工单' }}</span>
              </button>
            </div>
          </form>
        </div>
      </div>
    </teleport>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import {
  Ticket,
  Plus,
  Search,
  RefreshCw,
  CheckCircle2,
  XCircle,
  Clock,
  Play,
  RotateCcw,
  Ban,
  ChevronDown,
  ChevronUp,
  Building2,
  User,
  MessageSquare,
  FileCheck2,
  AlertCircle,
  X,
  Check,
  ShoppingBag,
  History,
  ArrowRight,
} from 'lucide-vue-next';
import { useAuthStore } from '../stores/authStore';
import { useTicketStore } from '../stores/ticketStore';

const STATUS_OPTIONS = [
  { value: 'PENDING_APPROVAL', label: '待部门审核' },
  { value: 'OPEN', label: '待接单' },
  { value: 'APPROVED', label: '已审核通过' },
  { value: 'IN_PROGRESS', label: '处理中' },
  { value: 'RESOLVED', label: '待验收确认' },
  { value: 'CLOSED', label: '已闭环归档' },
  { value: 'REOPENED', label: '退回重办' },
  { value: 'REJECTED', label: '已驳回' },
  { value: 'CANCELLED', label: '已撤回' },
];

const STATUS_LABEL_MAP = Object.fromEntries(STATUS_OPTIONS.map((s) => [s.value, s.label]));

const ACTION_META = {
  create: { label: '提交创建', placeholder: '' },
  approve: { label: '审核通过', placeholder: '请输入审批意见（可选，如：同意办理）' },
  reject: { label: '驳回', placeholder: '请说明驳回原因（可选）' },
  start: { label: '开始执行', placeholder: '请输入接单与排查说明（可选）' },
  resolve: { label: '处理完成', placeholder: '请输入处理结果与交付说明（可选）' },
  close: { label: '确认验收闭环', placeholder: '请输入验收确认备注（可选）' },
  reopen: { label: '退回重办', placeholder: '请说明退回原因与需补充事项（可选）' },
  cancel: { label: '撤回', placeholder: '请说明撤回原因（可选）' },
};

const PRIORITY_OPTIONS = [
  { value: 'P1', label: 'P1 紧急' },
  { value: 'P2', label: 'P2 高' },
  { value: 'P3', label: 'P3 普通' },
  { value: 'P4', label: 'P4 低' },
];

const authStore = useAuthStore();
const ticketStore = useTicketStore();

const activeTab = ref('mine');
const selectedDepartment = ref('ALL');
const selectedStatus = ref('ALL');
const selectedType = ref('ALL');
const searchQuery = ref('');
const feedbackMessage = ref('');
const expandedLogs = ref({});
const actionPrompt = ref(null);

const showCreateModal = ref(false);
const createFormError = ref('');
const createForm = ref({
  ticket_type: 'ASSET_LOAN',
  department: 'IT',
  priority: 'P3',
  title: '',
  description: '',
});

let searchDebounceTimer = null;

const roleTabs = computed(() => {
  if (authStore.currentRole === 'admin') {
    return [
      { key: 'all', label: '全部门工单', scope: 'all' },
      { key: 'mine', label: '我发起的工单', scope: 'mine' },
      { key: 'my_approvals', label: '我的大额采购', scope: null },
    ];
  }
  if (authStore.currentRole === 'manager') {
    return [
      { key: 'department', label: '本部门工单', scope: 'department' },
      { key: 'mine', label: '我发起的工单', scope: 'mine' },
      { key: 'my_approvals', label: '我的大额采购', scope: null },
    ];
  }
  return [
    { key: 'mine', label: '我提交的工单', scope: 'mine' },
    { key: 'my_approvals', label: '我的大额采购', scope: null },
  ];
});

const currentScope = computed(() => {
  const matched = roleTabs.value.find((tab) => tab.key === activeTab.value);
  return matched?.scope || 'auto';
});

const isBusy = computed(() => ticketStore.loading || ticketStore.approvalsLoading);

const processingCount = computed(() => {
  const s = ticketStore.stats;
  return (s.open || 0) + (s.approved || 0) + (s.in_progress || 0) + (s.reopened || 0);
});

const archivedCount = computed(() => {
  const s = ticketStore.stats;
  return (s.closed || 0) + (s.rejected || 0) + (s.cancelled || 0);
});

const selectedTypeMeta = computed(() =>
  ticketStore.ticketTypes.find((item) => item.code === createForm.value.ticket_type) || null
);

const getStatusLabel = (status) => STATUS_LABEL_MAP[status] || status || '未知状态';

const getStatusBadgeClass = (status) => {
  if (status === 'PENDING_APPROVAL') return 'bg-bg-surface border-status-approval/40 text-status-approval';
  if (status === 'RESOLVED' || status === 'CLOSED' || status === 'APPROVED') {
    return 'bg-bg-surface border-status-success/40 text-status-success';
  }
  if (status === 'REJECTED' || status === 'REOPENED') {
    return 'bg-bg-surface border-status-danger/40 text-status-danger';
  }
  return 'bg-bg-surface border-border-card text-text-secondary';
};

const getStatusDotClass = (status) => {
  if (status === 'PENDING_APPROVAL') return 'bg-status-approval';
  if (status === 'RESOLVED' || status === 'CLOSED' || status === 'APPROVED') return 'bg-status-success';
  if (status === 'REJECTED' || status === 'REOPENED') return 'bg-status-danger';
  if (status === 'IN_PROGRESS' || status === 'OPEN') return 'bg-text-main';
  return 'bg-text-muted';
};

const getPriorityClass = (priority) => {
  if (priority === 'P0' || priority === 'P1') {
    return 'bg-bg-surface border-status-danger/40 text-status-danger';
  }
  if (priority === 'P2') {
    return 'bg-bg-surface border-status-approval/40 text-status-approval';
  }
  return 'bg-bg-surface border-border-subtle text-text-muted';
};

const getWorkflowStages = (ticket) => {
  const status = ticket.status;
  const requiresApproval = Boolean(ticket.requires_approval);

  // Stage 2: 部门审核
  let stage2State = 'pending';
  let stage2Sub = '等待核准';
  if (!requiresApproval) {
    stage2State = 'skipped';
    stage2Sub = '免审直办';
  } else if (status === 'PENDING_APPROVAL') {
    stage2State = 'active';
    stage2Sub = '主管审核中';
  } else if (status === 'REJECTED') {
    stage2State = 'rejected';
    stage2Sub = '审核已驳回';
  } else if (status === 'CANCELLED' && !ticket.approved_at) {
    stage2State = 'cancelled';
    stage2Sub = '审批前撤回';
  } else {
    stage2State = 'done';
    stage2Sub = ticket.reviewer_name ? `${ticket.reviewer_name} 已核准` : '审核已通过';
  }

  // Stage 3: 执行处理
  let stage3State = 'pending';
  let stage3Sub = '待部门接单';
  if (status === 'REJECTED') {
    stage3State = 'rejected';
    stage3Sub = '流程已终止';
  } else if (status === 'CANCELLED') {
    stage3State = 'cancelled';
    stage3Sub = '工单已撤回';
  } else if (status === 'OPEN' || status === 'APPROVED') {
    stage3State = 'active';
    stage3Sub = '待开始处理';
  } else if (status === 'IN_PROGRESS' || status === 'REOPENED') {
    stage3State = 'active';
    stage3Sub = status === 'REOPENED' ? '退回重办中' : '执行处理中';
  } else if (status === 'RESOLVED' || status === 'CLOSED') {
    stage3State = 'done';
    stage3Sub = ticket.assignee_name ? `${ticket.assignee_name} 已办结` : '处理已完成';
  }

  // Stage 4: 闭环归档
  let stage4State = 'pending';
  let stage4Sub = '待验收归档';
  if (status === 'RESOLVED') {
    stage4State = 'active';
    stage4Sub = '待发起人验收';
  } else if (status === 'CLOSED') {
    stage4State = 'done';
    stage4Sub = '已确认闭环';
  } else if (status === 'REJECTED') {
    stage4State = 'rejected';
    stage4Sub = '已驳回终止';
  } else if (status === 'CANCELLED') {
    stage4State = 'cancelled';
    stage4Sub = '已撤回取消';
  }

  return [
    {
      key: 'submitted',
      label: '已提交',
      subLabel: ticket.created_at ? ticket.created_at.slice(0, 16) : '已受理建单',
      state: 'done',
    },
    {
      key: 'approval',
      label: '部门审核',
      subLabel: stage2Sub,
      state: stage2State,
    },
    {
      key: 'execution',
      label: '执行处理',
      subLabel: stage3Sub,
      state: stage3State,
    },
    {
      key: 'closed',
      label: '闭环归档',
      subLabel: stage4Sub,
      state: stage4State,
    },
  ];
};

const getStageIconClass = (state) => {
  if (state === 'done') return 'bg-action-primary border-action-primary text-action-primary-fg';
  if (state === 'active') return 'bg-bg-card border-border-focus text-text-main';
  if (state === 'rejected') return 'bg-bg-card border-status-danger text-status-danger';
  if (state === 'cancelled') return 'bg-bg-card border-border-strong text-text-muted';
  return 'bg-bg-card border-border-subtle text-text-muted';
};

const getActionLabel = (actionKey) => ACTION_META[actionKey]?.label || actionKey;
const getActionPlaceholder = (actionKey) => ACTION_META[actionKey]?.placeholder || '请输入操作备注（可选）';

const getActionIcon = (actionKey) => {
  if (actionKey === 'approve' || actionKey === 'close') return CheckCircle2;
  if (actionKey === 'reject') return XCircle;
  if (actionKey === 'start') return Play;
  if (actionKey === 'resolve') return FileCheck2;
  if (actionKey === 'reopen') return RotateCcw;
  if (actionKey === 'cancel') return Ban;
  return Check;
};

const getActionBtnClass = (actionKey) => {
  if (actionKey === 'approve' || actionKey === 'start' || actionKey === 'resolve' || actionKey === 'close') {
    return 'bg-action-primary border-action-primary text-action-primary-fg hover:bg-action-primary-hover';
  }
  if (actionKey === 'reject' || actionKey === 'reopen') {
    return 'bg-bg-surface border-status-danger/40 text-status-danger hover:bg-bg-hover';
  }
  return 'bg-bg-surface border-border-card text-text-secondary hover:text-text-main hover:bg-bg-hover';
};

const getApprovalStatusLabel = (status) => {
  if (status === 'APPROVED') return '已核准';
  if (status === 'REJECTED') return '已驳回';
  return '待部门主管审批';
};

const getApprovalStatusClass = (status) => {
  if (status === 'APPROVED') return 'bg-bg-surface border-status-success/40 text-status-success';
  if (status === 'REJECTED') return 'bg-bg-surface border-status-danger/40 text-status-danger';
  return 'bg-bg-surface border-status-approval/40 text-status-approval';
};

const getApprovalDotClass = (status) => {
  if (status === 'APPROVED') return 'bg-status-success';
  if (status === 'REJECTED') return 'bg-status-danger';
  return 'bg-status-approval';
};

const formatCurrency = (val) => {
  const num = Number(val || 0);
  return num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};

const fetchTicketList = async () => {
  const scope = currentScope.value;
  await Promise.all([
    ticketStore.fetchTickets({
      scope,
      department: selectedDepartment.value,
      status: selectedStatus.value,
      ticket_type: selectedType.value,
      q: searchQuery.value,
      limit: 50,
    }),
    ticketStore.fetchStats(scope),
  ]);
};

const loadCurrentView = async () => {
  if (!authStore.isAuthenticated) return;
  if (activeTab.value === 'my_approvals') {
    await Promise.all([ticketStore.fetchMyApprovals(), ticketStore.fetchStats('auto')]);
  } else {
    await fetchTicketList();
  }
};

const selectTab = async (tabKey) => {
  activeTab.value = tabKey;
  actionPrompt.value = null;
  await loadCurrentView();
};

const selectDepartment = async (deptCode) => {
  selectedDepartment.value = deptCode;
  await fetchTicketList();
};

const handleSearchInput = () => {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(() => {
    fetchTicketList();
  }, 260);
};

const clearSearch = () => {
  searchQuery.value = '';
  fetchTicketList();
};

const toggleLogs = (ticketId) => {
  expandedLogs.value = {
    ...expandedLogs.value,
    [ticketId]: !expandedLogs.value[ticketId],
  };
};

const startActionPrompt = (ticketId, action) => {
  if (
    actionPrompt.value &&
    actionPrompt.value.ticketId === ticketId &&
    actionPrompt.value.action === action
  ) {
    actionPrompt.value = null;
    return;
  }
  actionPrompt.value = {
    ticketId,
    action,
    comment: '',
  };
};

const cancelActionPrompt = () => {
  actionPrompt.value = null;
};

const confirmTicketAction = async () => {
  if (!actionPrompt.value) return;
  const { ticketId, action, comment } = actionPrompt.value;
  const res = await ticketStore.performAction(ticketId, action, comment);
  if (res.success) {
    feedbackMessage.value = `工单 ${ticketId} 已完成「${getActionLabel(action)}」流转。`;
    actionPrompt.value = null;
    expandedLogs.value = {
      ...expandedLogs.value,
      [ticketId]: true,
    };
    await ticketStore.fetchStats(currentScope.value);
  }
};

const dismissFeedback = () => {
  feedbackMessage.value = '';
  ticketStore.clearError();
};

const handleTicketTypeChange = () => {
  if (selectedTypeMeta.value?.default_department) {
    createForm.value.department = selectedTypeMeta.value.default_department;
  }
};

const openCreateModal = () => {
  createFormError.value = '';
  createForm.value = {
    ticket_type: 'ASSET_LOAN',
    department: 'IT',
    priority: 'P3',
    title: '',
    description: '',
  };
  showCreateModal.value = true;
};

const closeCreateModal = () => {
  showCreateModal.value = false;
  createFormError.value = '';
};

const submitNewTicket = async () => {
  const title = createForm.value.title.trim();
  const description = createForm.value.description.trim();
  if (!title || !description) {
    createFormError.value = '请填写完整的工单标题和详细说明';
    return;
  }
  createFormError.value = '';
  const res = await ticketStore.createTicket({
    ...createForm.value,
    title,
    description,
    requires_approval: selectedTypeMeta.value ? selectedTypeMeta.value.requires_approval : null,
  });
  if (res.success) {
    showCreateModal.value = false;
    feedbackMessage.value = `已创建工单 ${res.data?.ticket_id || ''}，状态：${res.data?.status_label || '已受理'}`;
    if (activeTab.value === 'my_approvals') {
      activeTab.value = roleTabs.value[0]?.key || 'mine';
    }
    await loadCurrentView();
    if (res.data?.ticket_id) {
      expandedLogs.value = {
        ...expandedLogs.value,
        [res.data.ticket_id]: true,
      };
    }
  } else {
    createFormError.value = res.error || '工单提交失败，请检查输入信息';
  }
};

const handleKeydown = (e) => {
  if (e.key === 'Escape' && showCreateModal.value) {
    closeCreateModal();
  }
};

watch(
  () => [authStore.currentUsername, authStore.currentRole],
  async ([username, role]) => {
    if (!username) return;
    if (role === 'admin') {
      activeTab.value = 'all';
    } else if (role === 'manager') {
      activeTab.value = 'department';
    } else {
      activeTab.value = 'mine';
    }
    selectedDepartment.value = 'ALL';
    selectedStatus.value = 'ALL';
    selectedType.value = 'ALL';
    searchQuery.value = '';
    actionPrompt.value = null;
    feedbackMessage.value = '';
    await loadCurrentView();
  },
  { immediate: true }
);

onMounted(() => {
  document.addEventListener('keydown', handleKeydown);
});

onUnmounted(() => {
  document.removeEventListener('keydown', handleKeydown);
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
});
</script>
