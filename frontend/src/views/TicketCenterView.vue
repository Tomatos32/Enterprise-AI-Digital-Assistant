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
                {{ getTicketTypeDisplayLabel(t.code, t.label) }}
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
            :id="`ticket-card-${ticket.ticket_id}`"
            class="rounded-xl bg-bg-card border p-4 sm:p-5 space-y-4 transition-all duration-200"
            :class="
              highlightedTicketId === ticket.ticket_id
                ? 'border-border-focus ring-1 ring-border-focus bg-bg-surface/40'
                : 'border-border-card'
            "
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
                  {{ getTicketTypeDisplayLabel(ticket.ticket_type, ticket.ticket_type_label) }}
                </span>

                <span class="text-[10px] text-text-muted">
                  {{ ticket.requires_approval ? '需主管审核' : '直接受理' }}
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

            <!-- Real-Time Response/Resolution Countdown & CometDial Progress -->
            <template v-for="sla in [getTicketSlaView(ticket)]" :key="`sla-${ticket.ticket_id}`">
              <div
                v-if="!sla.isTerminal"
                class="p-3 rounded-lg bg-bg-surface border flex items-center justify-between gap-4 flex-wrap"
                :class="sla.boxClass"
              >
                <div class="min-w-0 space-y-1">
                  <div class="flex items-center gap-2 flex-wrap">
                    <span
                      class="inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] font-medium"
                      :class="sla.toneClass"
                    >
                      <Clock class="w-3 h-3" />
                      <span>{{ sla.stageLabel }}</span>
                    </span>
                    <span class="text-[11px] font-medium" :class="sla.isOverdue ? 'text-status-danger' : 'text-text-secondary'">
                      {{ sla.stateTag }} · 预计时限 {{ sla.targetSla }}
                    </span>
                  </div>
                  <div class="flex items-center gap-2">
                    <span class="text-[11px] text-text-muted">
                      {{ sla.isOverdue ? '已超时时长' : '当前阶段剩余' }}
                    </span>
                    <div
                      class="inline-flex items-center font-mono tabular-nums"
                      :class="sla.isOverdue ? 'text-status-danger' : 'text-text-main'"
                      :aria-label="`${sla.stageLabel} ${sla.isOverdue ? '已超时' : '剩余'} ${sla.formatted}`"
                    >
                      <span v-if="sla.isOverdue" class="text-sm font-semibold mr-0.5">+</span>
                      <Counter
                        :value="sla.hours"
                        :min-digits="2"
                        :intro="false"
                        :duration="0.35"
                        :motion-blur="false"
                        :font-size="18"
                        font-weight="600"
                      />
                      <span class="text-sm font-semibold opacity-60 px-0.5">:</span>
                      <Counter
                        :value="sla.minutes"
                        :min-digits="2"
                        :intro="false"
                        :duration="0.35"
                        :motion-blur="false"
                        :font-size="18"
                        font-weight="600"
                      />
                      <span class="text-sm font-semibold opacity-60 px-0.5">:</span>
                      <Counter
                        :value="sla.seconds"
                        :min-digits="2"
                        :intro="false"
                        :duration="0.35"
                        :motion-blur="false"
                        :font-size="18"
                        font-weight="600"
                      />
                    </div>
                  </div>
                </div>

                <div class="flex items-center gap-2.5 shrink-0">
                  <CometDial
                    :value="sla.percent"
                    :min="0"
                    :max="100"
                    :step="1"
                    unit="%"
                    :label="sla.stageLabel"
                    :readonly="true"
                    :size="68"
                    :thickness="6"
                    :sweep="300"
                    :comet-width="4"
                    :comet-reach="90"
                    :tap-bounce="0"
                    theme="auto"
                    :accent="sla.accent"
                    :ink="sla.ink"
                  />
                </div>
              </div>
            </template>

            <!-- Closed-Loop Workflow Stepper (@vue-bits/Stepper) -->
            <template v-for="stepperInfo in [getTicketStepperState(ticket)]" :key="`stepper-wrap-${ticket.ticket_id}`">
              <div class="p-3 rounded-lg bg-bg-surface border border-border-subtle">
                <Stepper
                  :key="`stepper-${ticket.ticket_id}-${ticket.requires_approval ? '5' : '4'}`"
                  :step="stepperInfo.step"
                  :disable-step-indicators="true"
                  :show-footer="false"
                  :frame="false"
                  transition="none"
                  theme="auto"
                  :accent-color="stepperInfo.accentColor"
                >
                  <Step
                    v-for="st in stepperInfo.steps"
                    :key="st.key"
                    :title="st.title"
                    :description="st.detail"
                    :icon="st.icon"
                  >
                    <div class="pt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div class="flex items-center gap-2 min-w-0">
                        <span
                          v-if="stepperInfo.branchBadge"
                          class="inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] font-medium shrink-0"
                          :class="stepperInfo.branchBadge.cls"
                        >
                          <component :is="stepperInfo.branchBadge.icon" class="w-3 h-3" />
                          <span>{{ stepperInfo.branchBadge.label }}</span>
                        </span>
                        <span class="text-text-secondary truncate">{{ st.detail }}</span>
                      </div>
                      <span v-if="!ticket.requires_approval" class="text-[11px] text-text-muted shrink-0">
                        无需前置审批
                      </span>
                    </div>
                  </Step>
                  <template #completed>
                    <div class="pt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span class="inline-flex items-center gap-1.5 font-medium text-status-success">
                        <CheckCircle2 class="w-3.5 h-3.5" />
                        <span>{{ ticket.sla_is_overdue ? '已完成并归档' : '已按时完成并归档' }}</span>
                      </span>
                      <span class="text-[11px] text-text-muted">
                        {{ ticket.closed_at ? `完成时间：${ticket.closed_at}` : '已完成并归档' }}
                      </span>
                    </div>
                  </template>
                </Stepper>
              </div>
            </template>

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
                <span v-if="getTicketMetaTiming(ticket)">{{ getTicketMetaTiming(ticket) }}</span>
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
                  <span>{{ getActionLabel(actionKey, ticket) }}</span>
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
                  :placeholder="getActionPlaceholder(actionPrompt.action, ticket)"
                  class="flex-1 px-3 py-1.5 rounded-lg bg-bg-input border border-border-card text-xs text-text-main placeholder-text-muted focus:outline-none focus:border-border-focus"
                />
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    @click="confirmTicketAction"
                    :disabled="ticketStore.actionLoading"
                    class="btn-primary px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50"
                  >
                    {{ ticketStore.actionLoading ? '提交中...' : `确认${getActionLabel(actionPrompt.action, ticket)}` }}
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
              <div class="text-[11px] font-medium text-text-muted">
                <span>流转记录</span>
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
                      <span class="font-medium text-text-main">{{ getLogActionLabel(log) }}</span>
                      <span
                        v-if="formatLogActor(log)"
                        class="px-1.5 py-0.5 rounded bg-bg-surface border border-border-subtle text-[10px] text-text-secondary"
                      >
                        {{ formatLogActor(log) }}
                      </span>
                    </div>
                    <span class="text-[11px] font-mono text-text-muted">{{ log.timestamp }}</span>
                  </div>
                  <div
                    v-if="getTransferRouteMeta(log)"
                    class="mt-1.5 inline-flex flex-wrap items-center gap-1.5 px-2 py-1 rounded-md bg-bg-surface border border-border-card text-[11px]"
                  >
                    <span class="text-text-muted">{{ getTransferRouteMeta(log).fromText }}</span>
                    <ArrowRight class="w-3 h-3 text-text-secondary shrink-0" />
                    <span class="font-medium text-text-main">{{ getTransferRouteMeta(log).toText }}</span>
                    <span
                      v-if="getTransferRouteMeta(log).priorityTag"
                      class="px-1.5 py-0.5 rounded bg-bg-card border border-border-subtle font-mono text-[10px] text-text-secondary"
                    >
                      {{ getTransferRouteMeta(log).priorityTag }}
                    </span>
                  </div>
                  <p v-if="formatLogComment(log.comment)" class="text-[11px] text-text-secondary mt-1 leading-relaxed">
                    {{ formatLogComment(log.comment) }}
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
                    {{ getTicketTypeDisplayLabel(t.code, t.label) }}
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

            <!-- On-demand Polish Toolbar & Preview (Create Ticket) -->
            <div class="space-y-2 pt-1 border-t border-border-subtle">
              <div class="flex items-center justify-between gap-2 flex-wrap">
                <span class="text-[11px] text-text-secondary">
                  仅优化标题与说明表达，保留部门、优先级及业务信息
                </span>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    v-if="createPolishUndo"
                    type="button"
                    :disabled="ticketStore.actionLoading || createPolishLoading"
                    @click="undoCreatePolish"
                    class="btn-secondary px-2.5 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                  >
                    <Undo2 class="w-3 h-3 text-text-secondary" />
                    <span>撤销</span>
                  </button>
                  <button
                    type="button"
                    :disabled="ticketStore.actionLoading || createPolishLoading || !canPolishCreateForm"
                    @click="requestCreatePolish"
                    class="btn-secondary px-2.5 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                    title="优化工单标题与详细说明文字表达"
                  >
                    <Loader2
                      v-if="createPolishLoading"
                      class="w-3 h-3 animate-spin text-text-main"
                    />
                    <Sparkles v-else class="w-3 h-3 text-text-main" />
                    <span>{{ createPolishLoading ? '整理中...' : 'AI 润色整理' }}</span>
                  </button>
                </div>
              </div>

              <div
                v-if="createPolishError"
                role="alert"
                class="px-3 py-1.5 rounded-lg bg-bg-surface border border-status-danger/40 text-status-danger text-[11px] flex items-start gap-1.5"
              >
                <AlertCircle class="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span>{{ createPolishError }}</span>
              </div>

              <div
                v-if="createPolishPreview"
                class="p-3 rounded-lg bg-bg-surface border border-border-strong space-y-2"
              >
                <div class="flex items-center justify-between gap-2 flex-wrap">
                  <span
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border"
                    :class="
                      createPolishPreview.polish_source === 'llm'
                        ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-700/60 text-emerald-900 dark:text-emerald-200'
                        : 'bg-bg-card border-border-card text-text-main'
                    "
                  >
                    <Sparkles class="w-3 h-3 shrink-0" />
                    <span>
                      {{
                        createPolishPreview.polish_source === 'llm'
                          ? '智能润色建议'
                          : '规范整理建议'
                      }}
                    </span>
                  </span>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <button
                      type="button"
                      :disabled="ticketStore.actionLoading"
                      @click="dismissCreatePolish"
                      class="btn-secondary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                    >
                      <X class="w-3 h-3" />
                      <span>放弃</span>
                    </button>
                    <button
                      type="button"
                      :disabled="ticketStore.actionLoading || isCreatePolishUnchanged"
                      @click="applyCreatePolish"
                      class="btn-primary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <Check class="w-3 h-3" />
                      <span>采用</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="isCreatePolishUnchanged"
                  class="text-[11px] text-text-secondary"
                >
                  当前表述已较清晰，暂无大幅调整建议。
                </div>

                <div v-else class="space-y-1.5 text-[11px]">
                  <div
                    v-if="createPolishPreview.title && createPolishPreview.title !== createForm.title.trim()"
                    class="space-y-0.5"
                  >
                    <div class="text-text-secondary font-medium">建议标题</div>
                    <div class="px-2.5 py-1.5 rounded bg-bg-card border border-border-subtle text-text-main font-medium break-words">
                      {{ createPolishPreview.title }}
                    </div>
                    <div v-if="createForm.title.trim()" class="text-text-secondary break-words">
                      原内容：{{ createForm.title }}
                    </div>
                  </div>

                  <div
                    v-if="createPolishPreview.description && createPolishPreview.description !== createForm.description.trim()"
                    class="space-y-0.5"
                  >
                    <div class="text-text-secondary font-medium">建议说明</div>
                    <div class="px-2.5 py-1.5 rounded bg-bg-card border border-border-subtle text-text-main whitespace-pre-wrap leading-relaxed break-words">
                      {{ createPolishPreview.description }}
                    </div>
                    <div v-if="createForm.description.trim()" class="text-text-secondary whitespace-pre-wrap leading-relaxed break-words">
                      原内容：{{ createForm.description }}
                    </div>
                  </div>
                </div>
              </div>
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

    <!-- Transfer Ticket Modal -->
    <teleport to="body">
      <div
        v-if="showTransferModal && transferTargetTicket"
        class="fixed inset-0 z-50 flex items-center justify-center p-4"
        role="dialog"
        aria-modal="true"
        aria-labelledby="transfer-modal-title"
      >
        <div
          @click="closeTransferModal"
          class="fixed inset-0 bg-black/55"
          aria-hidden="true"
        ></div>

        <div
          class="relative z-10 w-full max-w-lg rounded-xl bg-bg-card border border-border-card shadow-lg p-5 sm:p-6 space-y-4 max-h-[90vh] overflow-y-auto"
        >
          <div class="flex items-center justify-between pb-3 border-b border-border-subtle">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-card flex items-center justify-center text-text-main shrink-0">
                <ArrowRightLeft class="w-4 h-4" />
              </div>
              <div class="min-w-0">
                <h2 id="transfer-modal-title" class="text-sm sm:text-base font-semibold text-text-main">
                  转移工单
                </h2>
                <p class="text-[11px] text-text-muted mt-0.5">
                  保留原工单编号与完整历史记录，无缝跨类型或跨部门流转
                </p>
              </div>
            </div>
            <button
              type="button"
              @click="closeTransferModal"
              aria-label="关闭转移工单弹窗"
              class="btn-pressable p-1.5 rounded-lg text-text-muted hover:text-text-main hover:bg-bg-hover cursor-pointer shrink-0"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <!-- Source Ticket Summary -->
          <div class="p-3 rounded-lg bg-bg-surface border border-border-subtle space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span class="px-2 py-0.5 rounded bg-bg-card border border-border-subtle font-mono text-[11px] font-medium text-text-main">
                  {{ transferTargetTicket.ticket_id }}
                </span>
                <span
                  class="px-1.5 py-0.5 rounded text-[10px] font-mono font-medium border"
                  :class="getPriorityClass(transferTargetTicket.priority)"
                >
                  {{ transferTargetTicket.priority || 'P3' }}
                </span>
              </div>
              <span
                class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded border text-[11px] font-medium"
                :class="getStatusBadgeClass(transferTargetTicket.status)"
              >
                <span class="w-1.5 h-1.5 rounded-full" :class="getStatusDotClass(transferTargetTicket.status)"></span>
                <span>{{ transferTargetTicket.status_label || getStatusLabel(transferTargetTicket.status) }}</span>
              </span>
            </div>

            <div class="text-xs font-semibold text-text-main leading-snug">
              {{ transferTargetTicket.title }}
            </div>

            <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-secondary">
              <span>
                当前部门：{{ getDepartmentDisplayName(transferTargetTicket.department, transferTargetTicket.department_name) }}
              </span>
              <span>
                当前类型：{{ getTicketTypeDisplayLabel(transferTargetTicket.ticket_type, transferTargetTicket.ticket_type_label) }}
              </span>
            </div>
          </div>

          <form @submit.prevent="submitTransferTicket" class="space-y-4">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label for="transfer-ticket-type" class="block text-xs font-medium text-text-secondary mb-1.5">
                  目标工单类型
                </label>
                <select
                  id="transfer-ticket-type"
                  v-model="transferForm.target_ticket_type"
                  @change="handleTransferTypeChange"
                  class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main focus:outline-none focus:border-border-focus"
                >
                  <option
                    v-for="t in ticketStore.ticketTypes"
                    :key="t.code"
                    :value="t.code"
                  >
                    {{ getTicketTypeDisplayLabel(t.code, t.label) }}（{{ t.requires_approval ? '需部门审核' : '免审批直达' }}）
                  </option>
                </select>
              </div>

              <div>
                <label for="transfer-department" class="block text-xs font-medium text-text-secondary mb-1.5">
                  目标受理部门
                </label>
                <select
                  id="transfer-department"
                  v-model="transferForm.target_department"
                  @change="clearTransferError"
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

            <div>
              <label for="transfer-priority" class="block text-xs font-medium text-text-secondary mb-1.5">
                目标优先级（可选调整）
              </label>
              <select
                id="transfer-priority"
                v-model="transferForm.target_priority"
                @change="clearTransferError"
                class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main focus:outline-none focus:border-border-focus"
              >
                <option
                  v-for="prio in TRANSFER_PRIORITY_OPTIONS"
                  :key="prio.value"
                  :value="prio.value"
                >
                  {{ prio.label }}（预计响应 {{ TIME_LIMIT_LABELS[prio.value]?.response || '< 4 小时' }} · 处理时限 {{ TIME_LIMIT_LABELS[prio.value]?.resolve || '< 24 小时' }}）
                </option>
              </select>
            </div>

            <!-- Live Natural-Language Flow Preview -->
            <div
              class="p-3 rounded-lg bg-bg-surface border text-[11px] space-y-1.5"
              :class="transferPreview.isNoOp ? 'border-status-approval/45' : 'border-border-subtle'"
            >
              <div class="flex items-start gap-2">
                <AlertCircle
                  class="w-3.5 h-3.5 shrink-0 mt-0.5"
                  :class="transferPreview.isNoOp ? 'text-status-approval' : 'text-text-secondary'"
                />
                <div class="space-y-1 text-text-secondary leading-relaxed">
                  <div class="font-medium text-text-main">
                    {{ transferPreview.headline }}
                  </div>
                  <div>{{ transferPreview.approvalDetail }}</div>
                  <div>{{ transferPreview.timingDetail }}</div>
                  <div v-if="transferPreview.willLeaveManagerDeptQueue" class="text-status-approval font-medium">
                    {{ transferPreview.queueNotice }}
                  </div>
                </div>
              </div>
            </div>

            <div class="space-y-2">
              <div class="flex items-center justify-between gap-2 flex-wrap">
                <label for="transfer-reason" class="block text-xs font-medium text-text-secondary">
                  转移原因说明 <span class="text-status-danger">*</span>
                </label>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    v-if="transferPolishUndo"
                    type="button"
                    :disabled="ticketStore.actionLoading || transferPolishLoading"
                    @click="undoTransferPolish"
                    class="btn-secondary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                  >
                    <Undo2 class="w-3 h-3 text-text-secondary" />
                    <span>撤销</span>
                  </button>
                  <button
                    type="button"
                    :disabled="ticketStore.actionLoading || transferPolishLoading || !canPolishTransferReason"
                    @click="requestTransferPolish"
                    class="btn-secondary px-2.5 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                    title="优化转移原因说明表达"
                  >
                    <Loader2
                      v-if="transferPolishLoading"
                      class="w-3 h-3 animate-spin text-text-main"
                    />
                    <Sparkles v-else class="w-3 h-3 text-text-main" />
                    <span>{{ transferPolishLoading ? '整理中...' : 'AI 润色整理' }}</span>
                  </button>
                </div>
              </div>
              <textarea
                id="transfer-reason"
                v-model="transferForm.comment"
                @input="clearTransferError"
                rows="3"
                required
                placeholder="请说明转单事由（例如：备用机暂无库存，转为设备故障报修；或事项应由财务部核验处理）"
                class="w-full px-3 py-2 rounded-lg bg-bg-input border border-border-card text-xs text-text-main placeholder-text-muted focus:outline-none focus:border-border-focus resize-y"
              ></textarea>

              <div
                v-if="transferPolishError"
                role="alert"
                class="px-3 py-1.5 rounded-lg bg-bg-surface border border-status-danger/40 text-status-danger text-[11px] flex items-start gap-1.5"
              >
                <AlertCircle class="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span>{{ transferPolishError }}</span>
              </div>

              <div
                v-if="transferPolishPreview"
                class="p-3 rounded-lg bg-bg-surface border border-border-strong space-y-2"
              >
                <div class="flex items-center justify-between gap-2 flex-wrap">
                  <span
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border"
                    :class="
                      transferPolishPreview.polish_source === 'llm'
                        ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-700/60 text-emerald-900 dark:text-emerald-200'
                        : 'bg-bg-card border-border-card text-text-main'
                    "
                  >
                    <Sparkles class="w-3 h-3 shrink-0" />
                    <span>
                      {{
                        transferPolishPreview.polish_source === 'llm'
                          ? '智能润色建议'
                          : '规范整理建议'
                      }}
                    </span>
                  </span>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <button
                      type="button"
                      :disabled="ticketStore.actionLoading"
                      @click="dismissTransferPolish"
                      class="btn-secondary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                    >
                      <X class="w-3 h-3" />
                      <span>放弃</span>
                    </button>
                    <button
                      type="button"
                      :disabled="ticketStore.actionLoading || isTransferPolishUnchanged"
                      @click="applyTransferPolish"
                      class="btn-primary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <Check class="w-3 h-3" />
                      <span>采用</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="isTransferPolishUnchanged"
                  class="text-[11px] text-text-secondary"
                >
                  当前表述已较清晰，暂无大幅调整建议。
                </div>

                <div v-else class="space-y-1 text-[11px]">
                  <div class="text-text-secondary font-medium">建议原因说明</div>
                  <div class="px-2.5 py-1.5 rounded bg-bg-card border border-border-subtle text-text-main whitespace-pre-wrap leading-relaxed break-words">
                    {{ transferPolishPreview.reason }}
                  </div>
                  <div v-if="transferForm.comment.trim()" class="text-text-secondary whitespace-pre-wrap leading-relaxed break-words">
                    原内容：{{ transferForm.comment }}
                  </div>
                </div>
              </div>
            </div>

            <div
              v-if="transferFormError"
              class="px-3 py-2 rounded-lg bg-bg-surface border border-status-danger/40 text-status-danger text-xs"
            >
              {{ transferFormError }}
            </div>

            <div class="flex items-center justify-end gap-2 pt-2 border-t border-border-subtle">
              <button
                type="button"
                @click="closeTransferModal"
                class="btn-secondary px-3.5 py-2 rounded-lg text-xs font-medium cursor-pointer"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="ticketStore.actionLoading"
                class="btn-primary px-4 py-2 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              >
                <ArrowRightLeft class="w-3.5 h-3.5" />
                <span>{{ ticketStore.actionLoading ? '转移中...' : '确认转移工单' }}</span>
              </button>
            </div>
          </form>
        </div>
      </div>
    </teleport>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted, nextTick, h } from 'vue';
import { useRoute } from 'vue-router';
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
  ArrowRightLeft,
  Sparkles,
  Loader2,
  Undo2,
} from 'lucide-vue-next';
import { polishTicketContent } from '../api/tickets';
import { useAuthStore } from '../stores/authStore';
import { useTicketStore } from '../stores/ticketStore';
import Counter from '../components/ui/Counter.vue';
import CometDial from '../components/ui/CometDial.vue';
import Stepper, { Step } from '../components/ui/Stepper.vue';

const STATUS_OPTIONS = [
  { value: 'PENDING_APPROVAL', label: '待部门审核' },
  { value: 'OPEN', label: '待接单' },
  { value: 'APPROVED', label: '已审核通过' },
  { value: 'IN_PROGRESS', label: '处理中' },
  { value: 'RESOLVED', label: '待验收确认' },
  { value: 'CLOSED', label: '已闭环归档' },
  { value: 'REOPENED', label: '退回重办' },
  { value: 'REJECTED', label: '已驳回' },
  { value: 'CANCELLED', label: '已取消' },
];

const STATUS_LABEL_MAP = Object.fromEntries(STATUS_OPTIONS.map((s) => [s.value, s.label]));

const ACTOR_ROLE_LABELS = {
  employee: '员工',
  manager: '主管',
  admin: '管理员',
  system: '系统',
};

const ACTION_META = {
  create: { label: '提交创建', placeholder: '' },
  approve: { label: '审核通过', placeholder: '请输入审批意见（可选，如：同意办理）' },
  reject: { label: '驳回', placeholder: '请说明驳回原因（可选）' },
  start: { label: '开始执行', placeholder: '请输入接单与排查说明（可选）' },
  resolve: { label: '处理完成', placeholder: '请输入处理结果与交付说明（可选）' },
  close: { label: '确认验收闭环', placeholder: '请输入验收确认备注（可选）' },
  reopen: { label: '退回重办', placeholder: '请说明退回原因与需补充事项（可选）' },
  cancel: { label: '取消工单', placeholder: '请说明取消原因（可选）' },
  transfer: { label: '转移工单', placeholder: '请说明转移原因与目标处理事项' },
};

const PRIORITY_OPTIONS = [
  { value: 'P1', label: 'P1 紧急' },
  { value: 'P2', label: 'P2 高' },
  { value: 'P3', label: 'P3 普通' },
  { value: 'P4', label: 'P4 低' },
];

const TRANSFER_PRIORITY_OPTIONS = [
  { value: 'P0', label: 'P0 特急' },
  ...PRIORITY_OPTIONS,
];

const TIME_LIMIT_LABELS = {
  P0: { response: '< 5 分钟', resolve: '< 30 分钟' },
  P1: { response: '< 15 分钟', resolve: '< 2 小时' },
  P2: { response: '< 1 小时', resolve: '< 8 小时' },
  P3: { response: '< 4 小时', resolve: '< 24 小时' },
  P4: { response: '< 8 小时', resolve: '< 48 小时' },
};

const authStore = useAuthStore();
const ticketStore = useTicketStore();
const route = useRoute();

const activeTab = ref('mine');
const selectedDepartment = ref('ALL');
const selectedStatus = ref('ALL');
const selectedType = ref('ALL');
const searchQuery = ref('');
const feedbackMessage = ref('');
const expandedLogs = ref({});
const actionPrompt = ref(null);
const highlightedTicketId = ref('');
const nowMs = ref(Date.now());
const alignedNowMs = computed(() => nowMs.value + (ticketStore.serverClockOffsetMs || 0));

const TIME_LIMIT_FALLBACK_SECONDS = {
  P0: { response: 300, resolve: 1800 },
  P1: { response: 900, resolve: 7200 },
  P2: { response: 3600, resolve: 28800 },
  P3: { response: 14400, resolve: 86400 },
  P4: { response: 28800, resolve: 172800 },
};

const showCreateModal = ref(false);
const createFormError = ref('');
const createForm = ref({
  ticket_type: 'ASSET_LOAN',
  department: 'IT',
  priority: 'P3',
  title: '',
  description: '',
});
const createPolishLoading = ref(false);
const createPolishError = ref('');
const createPolishPreview = ref(null);
const createPolishUndo = ref(null);
let createPolishEpoch = 0;

const showTransferModal = ref(false);
const transferTargetTicket = ref(null);
const transferFormError = ref('');
const transferForm = ref({
  target_ticket_type: 'GENERAL',
  target_department: 'IT',
  target_priority: 'P3',
  comment: '',
});
const transferPolishLoading = ref(false);
const transferPolishError = ref('');
const transferPolishPreview = ref(null);
const transferPolishUndo = ref(null);
let transferPolishEpoch = 0;

let searchDebounceTimer = null;
let slaTimer = null;
let highlightTimer = null;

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

const transferSelectedTypeMeta = computed(() =>
  ticketStore.ticketTypes.find((item) => item.code === transferForm.value.target_ticket_type) || null
);

const getDepartmentDisplayName = (code, fallbackName = '') => {
  const cleanFallback = String(fallbackName || '').trim();
  const cleanCode = String(code || '').trim().toUpperCase();
  const matched = ticketStore.departments.find((item) => item.code === cleanCode);
  return matched?.name || cleanFallback || cleanCode || '受理部门';
};

const TICKET_TYPE_FALLBACK_LABELS = {
  ASSET_LOAN: '设备租借',
  REPAIR: '故障报修',
  HR_SERVICE: '行政人事服务',
  LEAVE_REQUEST: '请休假申请',
  ATTENDANCE_CORRECTION: '考勤补卡',
  PROCUREMENT_SERVICE: '采购与验收服务',
  FINANCE_REQUEST: '财务特批与报销',
  SECURITY_REVIEW: '安全合规审核',
  CS_SUPPORT: '客户售后协同',
  GENERAL: '综合事务工单',
};

const getTicketTypeDisplayLabel = (code, fallbackLabel = '') => {
  const cleanFallback = String(fallbackLabel || '').trim();
  const cleanCode = String(code || '').trim().toUpperCase();
  const matched = ticketStore.ticketTypes.find((item) => item.code === cleanCode);
  return matched?.label || cleanFallback || TICKET_TYPE_FALLBACK_LABELS[cleanCode] || cleanCode || '工单类型';
};

const transferPreview = computed(() => {
  const src = transferTargetTicket.value;
  const sourceType = String(src?.ticket_type || '').trim().toUpperCase();
  const sourceDept = String(src?.department || '').trim().toUpperCase();
  const targetType = String(transferForm.value.target_ticket_type || sourceType || 'GENERAL')
    .trim()
    .toUpperCase();
  const targetDept = String(transferForm.value.target_department || sourceDept || 'IT')
    .trim()
    .toUpperCase();
  const targetPriority = String(transferForm.value.target_priority || src?.priority || 'P3')
    .trim()
    .toUpperCase();

  const targetTypeLabel = getTicketTypeDisplayLabel(targetType);
  const targetDeptName = getDepartmentDisplayName(targetDept);
  const requiresApproval = Boolean(transferSelectedTypeMeta.value?.requires_approval);
  const isNoOp = Boolean(src) && targetType === sourceType && targetDept === sourceDept;
  const limits = TIME_LIMIT_LABELS[targetPriority] || TIME_LIMIT_LABELS.P3;

  const willLeaveManagerDeptQueue =
    authStore.currentRole === 'manager' &&
    Boolean(targetDept) &&
    targetDept !== authStore.departmentCode;

  if (isNoOp) {
    return {
      isNoOp: true,
      targetDeptName,
      targetTypeLabel,
      willLeaveManagerDeptQueue: false,
      headline: '当前目标类型与目标部门均与原工单相同',
      approvalDetail: '请至少变更目标工单类型或目标受理部门中的一项后再提交转移。',
      timingDetail: `当前优先级 ${targetPriority}（预计响应 ${limits.response} · 处理时限 ${limits.resolve}）`,
      queueNotice: '',
    };
  }

  return {
    isNoOp: false,
    targetDeptName,
    targetTypeLabel,
    willLeaveManagerDeptQueue,
    headline: requiresApproval
      ? `将转交「${targetDeptName}」按「${targetTypeLabel}」办理，并进入「部门审核」环节`
      : `将转交「${targetDeptName}」按「${targetTypeLabel}」办理，免审批直接进入「待受理」`,
    approvalDetail: requiresApproval
      ? '目标类型需前置主管审批，转单后将重置已有指派与办理进度，等待目标部门主管审核。'
      : '目标类型无需前置审批，转单后将重置既有指派与阶段状态，并由目标部门直接接单办理。',
    timingDetail: `预计响应与处理时限将自转单完成时刻起重新计时（${targetPriority}：预计响应 ${limits.response} · 处理时限 ${limits.resolve}）。`,
    queueNotice: willLeaveManagerDeptQueue
      ? `跨部门提示：工单转移至「${targetDeptName}」后，将离开您当前本部门待办队列。`
      : '',
  };
});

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

const parseUtcMs = (raw) => {
  if (!raw) return Number.NaN;
  const str = String(raw).trim();
  if (!str) return Number.NaN;
  if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(str)) {
    return Date.parse(`${str.replace(' ', 'T')}Z`);
  }
  return Date.parse(str);
};

const pad2 = (n) => String(Math.max(0, Math.floor(n))).padStart(2, '0');

const LEGACY_ASSIGN_PAREN_RE = new RegExp(
  '[\\uFF08(]\\s*\\u5f52\\u53e3\\s*[\\uFF1A:]\\s*([^\\uFF09)]+)\\s*[\\uFF09)]',
  'g'
);
const LEGACY_ASSIGN_COLON_RE = new RegExp('\\u5f52\\u53e3\\s*[\\uFF1A:]\\s*', 'g');
const LEGACY_ASSIGN_WORD_RE = new RegExp('\\u5f52\\u53e3', 'g');

const getLatestWorkflowLog = (ticket, actions = []) => {
  const logs = Array.isArray(ticket?.workflow_logs) ? ticket.workflow_logs : [];
  const targets = new Set(
    (Array.isArray(actions) ? actions : [actions])
      .map((item) => String(item || '').trim().toLowerCase())
      .filter(Boolean)
  );
  for (let i = logs.length - 1; i >= 0; i -= 1) {
    const entry = logs[i];
    if (!entry || typeof entry !== 'object') continue;
    const actionKey = String(entry.action || '').trim().toLowerCase();
    if (targets.size === 0 || targets.has(actionKey)) {
      return entry;
    }
  }
  return null;
};

const resolveLogActorLabel = (log) => {
  if (!log || typeof log !== 'object') return '';
  const actorName = String(log.actor_name || '').trim();
  if (actorName) return actorName;
  const actorUsername = String(log.actor_username || '').trim();
  if (!actorUsername) return '';
  const lowerUser = actorUsername.toLowerCase();
  if (lowerUser === 'system') return '';
  if (ACTOR_ROLE_LABELS[lowerUser]) return ACTOR_ROLE_LABELS[lowerUser];
  return actorUsername;
};

const formatLogActor = (log) => {
  if (!log || typeof log !== 'object') return '';
  const actorLabel = resolveLogActorLabel(log);
  const roleKey = String(log.actor_role || '').trim().toLowerCase();
  const roleLabel = ACTOR_ROLE_LABELS[roleKey] || '';
  if (actorLabel && roleLabel) {
    if (actorLabel === roleLabel || (actorLabel === '系统管理员' && roleLabel === '管理员')) {
      return actorLabel;
    }
    return `${actorLabel} · ${roleLabel}`;
  }
  return actorLabel || roleLabel || '';
};

const formatLogComment = (comment) => {
  const raw = String(comment || '').trim();
  if (!raw) return '';
  let normalized = raw.replace(
    LEGACY_ASSIGN_PAREN_RE,
    (_, dept) => `，分配至${String(dept || '').trim()}`
  );
  normalized = normalized.replace(/^发起([^，,]*工单)/, '提交$1');
  normalized = normalized.replace(LEGACY_ASSIGN_COLON_RE, '分配至');
  normalized = normalized.replace(LEGACY_ASSIGN_WORD_RE, '分配部门');
  return normalized;
};

const getTicketMetaTiming = (ticket) => {
  const statusUpper = String(ticket?.status || '').trim().toUpperCase();
  if (['CLOSED', 'DONE', 'COMPLETED'].includes(statusUpper)) {
    return ticket?.sla_is_overdue ? '已完成' : '已按时完成';
  }
  if (['CANCELLED', 'REJECTED'].includes(statusUpper)) {
    return '';
  }
  const resp = String(ticket?.response_sla || '').trim();
  const res = String(ticket?.resolution_sla || '').trim();
  if (resp && res) return `预计响应 ${resp} · 处理时限 ${res}`;
  if (resp) return `预计响应 ${resp}`;
  if (res) return `处理时限 ${res}`;
  return '';
};

const getTicketSlaView = (ticket) => {
  const statusUpper = String(ticket?.status || 'OPEN').trim().toUpperCase();
  let stage = String(ticket?.sla_stage || '').trim().toLowerCase();
  if (!['response', 'resolve', 'completed', 'cancelled'].includes(stage)) {
    if (statusUpper === 'CANCELLED') stage = 'cancelled';
    else if (['RESOLVED', 'CLOSED', 'REJECTED', 'DONE', 'COMPLETED'].includes(statusUpper)) stage = 'completed';
    else if (['IN_PROGRESS', 'REOPENED'].includes(statusUpper)) stage = 'resolve';
    else stage = 'response';
  }

  if (stage === 'cancelled' || statusUpper === 'CANCELLED') {
    const cancelLog = getLatestWorkflowLog(ticket, ['cancel']);
    const cancelActor = resolveLogActorLabel(cancelLog);
    const cancelLabel = cancelActor ? `已由${cancelActor}取消` : '已取消';
    return {
      isTerminal: true,
      stage: 'cancelled',
      icon: Ban,
      iconClass: 'text-text-muted',
      badgeLabel: cancelLabel,
      summaryText: cancelLabel,
    };
  }

  if (stage === 'completed' || ['RESOLVED', 'CLOSED', 'REJECTED', 'DONE', 'COMPLETED'].includes(statusUpper)) {
    if (statusUpper === 'REJECTED') {
      const rejectLog = getLatestWorkflowLog(ticket, ['reject']);
      const rejectActor = resolveLogActorLabel(rejectLog);
      const rejectLabel = rejectActor ? `已由${rejectActor}驳回` : '已驳回';
      return {
        isTerminal: true,
        stage: 'completed',
        icon: XCircle,
        iconClass: 'text-status-danger',
        badgeLabel: rejectLabel,
        summaryText: ticket?.review_comment ? `${rejectLabel}：${ticket.review_comment}` : rejectLabel,
      };
    }
    if (statusUpper === 'RESOLVED' || statusUpper === 'PENDING_CONFIRM') {
      return {
        isTerminal: true,
        stage: 'completed',
        icon: CheckCircle2,
        iconClass: 'text-status-success',
        badgeLabel: '已办结待验收',
        summaryText: `处理阶段已完结（预计响应 ${ticket?.response_sla || '< 4 小时'} · 处理时限 ${ticket?.resolution_sla || '< 24 小时'}）`,
      };
    }
    return {
      isTerminal: true,
      stage: 'completed',
      icon: CheckCircle2,
      iconClass: 'text-status-success',
      badgeLabel: ticket?.sla_is_overdue ? '已完成归档' : '已按时完成',
      summaryText: `${ticket?.sla_is_overdue ? '已完成并归档' : '已按时完成并归档'}（响应 ${ticket?.response_sla || '< 4 小时'} · 处理 ${ticket?.resolution_sla || '< 24 小时'}）`,
    };
  }

  const priority = String(ticket?.priority || 'P3').trim().toUpperCase();
  const fallbackDur = TIME_LIMIT_FALLBACK_SECONDS[priority] || TIME_LIMIT_FALLBACK_SECONDS.P3;
  const totalSec = Math.max(
    1,
    Number(
      stage === 'resolve'
        ? ticket?.sla_resolve_total_seconds || ticket?.sla_total_seconds || fallbackDur.resolve
        : ticket?.sla_response_total_seconds || ticket?.sla_total_seconds || fallbackDur.response
    )
  );
  const rawDeadline = stage === 'resolve' ? ticket?.sla_resolve_deadline : ticket?.sla_response_deadline;
  let deadlineMs = parseUtcMs(rawDeadline);
  if (!Number.isFinite(deadlineMs)) {
    const createdMs = parseUtcMs(ticket?.created_at);
    const transferredMs = parseUtcMs(ticket?.last_transferred_at);
    const anchoredMs =
      Number.isFinite(createdMs) && Number.isFinite(transferredMs)
        ? Math.max(createdMs, transferredMs)
        : Number.isFinite(transferredMs)
          ? transferredMs
          : createdMs;
    const baseMs =
      stage === 'resolve' && Number.isFinite(parseUtcMs(ticket?.started_at))
        ? parseUtcMs(ticket?.started_at)
        : anchoredMs;
    deadlineMs = (Number.isFinite(baseMs) ? baseMs : alignedNowMs.value) + totalSec * 1000;
  }

  const diffSec = Math.floor((deadlineMs - alignedNowMs.value) / 1000);
  const isOverdue = diffSec <= 0;
  const absSec = Math.abs(diffSec);
  const hours = Math.floor(absSec / 3600);
  const minutes = Math.floor((absSec % 3600) / 60);
  const seconds = absSec % 60;
  const percent = isOverdue ? 0 : Math.max(0, Math.min(100, Math.round((diffSec / totalSec) * 100)));
  const formatted = `${pad2(hours)}:${pad2(minutes)}:${pad2(seconds)}`;
  const targetSla =
    stage === 'resolve' ? ticket?.resolution_sla || '< 24 小时' : ticket?.response_sla || '< 4 小时';

  if (isOverdue) {
    return {
      isTerminal: false,
      stage,
      isOverdue: true,
      hours,
      minutes,
      seconds,
      percent: 0,
      formatted,
      targetSla,
      stageLabel: stage === 'resolve' ? '处理已超时' : '响应已超时',
      stateTag: '已超时',
      accent: 'var(--status-danger)',
      ink: 'var(--status-danger)',
      toneClass: 'bg-bg-card border-status-danger/45 text-status-danger',
      boxClass: 'border-status-danger/45',
    };
  }

  if (stage === 'resolve') {
    const nearDeadline = percent <= 20;
    return {
      isTerminal: false,
      stage,
      isOverdue: false,
      hours,
      minutes,
      seconds,
      percent,
      formatted,
      targetSla,
      stageLabel: '处理倒计时',
      stateTag: nearDeadline ? '即将到期' : '处理中',
      accent: nearDeadline ? 'var(--status-approval)' : 'var(--status-success)',
      ink: 'var(--text-main)',
      toneClass: nearDeadline
        ? 'bg-bg-card border-status-approval/45 text-status-approval'
        : 'bg-bg-card border-status-success/40 text-status-success',
      boxClass: 'border-border-subtle',
    };
  }

  const nearResponse = percent <= 20;
  return {
    isTerminal: false,
    stage: 'response',
    isOverdue: false,
    hours,
    minutes,
    seconds,
    percent,
    formatted,
    targetSla,
    stageLabel: '响应倒计时',
    stateTag: nearResponse ? '即将到期' : '待响应',
    accent: nearResponse ? 'var(--status-danger)' : 'var(--status-approval)',
    ink: 'var(--text-main)',
    toneClass: nearResponse
      ? 'bg-bg-card border-status-danger/45 text-status-danger'
      : 'bg-bg-card border-status-approval/45 text-status-approval',
    boxClass: 'border-border-subtle',
  };
};

const getTicketStepperState = (ticket) => {
  const s = String(ticket?.status || 'OPEN').trim().toUpperCase();
  const requiresApproval = Boolean(ticket?.requires_approval);
  const createdHint = ticket?.created_at ? `提交于 ${String(ticket.created_at).slice(0, 16)}` : '已受理建单';
  const reviewerHint = ticket?.reviewer_name ? `${ticket.reviewer_name} 已核准` : '主管已核准';
  const assigneeLabel = ticket?.assignee_name || ticket?.assignee_username || '部门专员';

  const cancelLog = s === 'CANCELLED' ? getLatestWorkflowLog(ticket, ['cancel']) : null;
  const cancelActor = resolveLogActorLabel(cancelLog);
  const cancelActorLabel = cancelActor ? `已由${cancelActor}取消` : '已取消';

  const rejectLog = s === 'REJECTED' ? getLatestWorkflowLog(ticket, ['reject']) : null;
  const rejectActor = resolveLogActorLabel(rejectLog);
  const rejectActorLabel = rejectActor ? `已由${rejectActor}驳回` : '已驳回';

  let branchBadge = null;
  let accentColor = undefined;
  let activeIcon = undefined;

  if (s === 'REOPENED') {
    branchBadge = {
      icon: RotateCcw,
      label: '退回重办',
      cls: 'bg-bg-card border-status-danger/45 text-status-danger',
    };
    activeIcon = h(RotateCcw, { size: 12, strokeWidth: 2.2 });
  } else if (s === 'REJECTED') {
    branchBadge = {
      icon: XCircle,
      label: rejectActorLabel,
      cls: 'bg-bg-card border-status-danger/45 text-status-danger',
    };
    accentColor = 'var(--status-danger)';
    activeIcon = h(XCircle, { size: 12, strokeWidth: 2.2 });
  } else if (s === 'CANCELLED') {
    branchBadge = {
      icon: Ban,
      label: cancelActorLabel,
      cls: 'bg-bg-card border-border-strong text-text-muted',
    };
    activeIcon = h(Ban, { size: 12, strokeWidth: 2.2 });
  }

  if (requiresApproval) {
    let step = 2;
    if (s === 'SUBMITTED') step = 1;
    else if (s === 'PENDING_APPROVAL') step = 2;
    else if (['OPEN', 'APPROVED', 'ASSIGNED', 'IN_PROGRESS', 'REOPENED'].includes(s)) step = 3;
    else if (['RESOLVED', 'PENDING_CONFIRM'].includes(s)) step = 4;
    else if (['CLOSED', 'DONE', 'COMPLETED'].includes(s)) step = 6;
    else if (s === 'REJECTED') step = 2;
    else if (s === 'CANCELLED') step = ticket?.approved_at || ticket?.started_at ? 3 : 2;

    const approvalDetail =
      s === 'PENDING_APPROVAL'
        ? '等待部门主管审核'
        : s === 'REJECTED'
          ? ticket?.review_comment || (rejectActor ? `${rejectActorLabel}，工单已终止` : '审批未通过，工单已终止')
          : s === 'CANCELLED' && step === 2
            ? cancelActor
              ? `审批阶段${cancelActorLabel}`
              : '审批阶段已取消'
            : reviewerHint;

    const execDetail =
      s === 'REOPENED'
        ? `${assigneeLabel} 正在重新核查处理`
        : s === 'IN_PROGRESS'
          ? `${assigneeLabel} 正在执行处理`
          : ['OPEN', 'APPROVED', 'ASSIGNED'].includes(s)
            ? '待责任部门接单处理'
            : s === 'CANCELLED' && step === 3
              ? cancelActor
                ? `办理阶段${cancelActorLabel}`
                : '办理阶段已取消'
              : `${assigneeLabel} 已处理完成`;

    const confirmDetail = ['RESOLVED', 'PENDING_CONFIRM'].includes(s)
      ? '处理已完成，待发起人验收确认'
      : '已验收确认';

    return {
      step,
      branchBadge,
      accentColor,
      steps: [
        { key: 'submitted', title: '已提交', detail: createdHint, icon: step === 1 ? activeIcon : undefined },
        { key: 'approval', title: '主管审批', detail: approvalDetail, icon: step === 2 ? activeIcon : undefined },
        { key: 'execution', title: '部门受理', detail: execDetail, icon: step === 3 ? activeIcon : undefined },
        { key: 'confirm', title: '验收确认', detail: confirmDetail, icon: step === 4 ? activeIcon : undefined },
        { key: 'closed', title: '已闭环', detail: '归档完成', icon: undefined },
      ],
    };
  }

  let step = 2;
  if (s === 'SUBMITTED') step = 1;
  else if (['OPEN', 'APPROVED', 'ASSIGNED', 'IN_PROGRESS', 'REOPENED'].includes(s)) step = 2;
  else if (['RESOLVED', 'PENDING_CONFIRM'].includes(s)) step = 3;
  else if (['CLOSED', 'DONE', 'COMPLETED'].includes(s)) step = 5;
  else if (s === 'REJECTED') step = 2;
  else if (s === 'CANCELLED') step = ticket?.started_at ? 2 : 1;

  const execDetail =
    s === 'REOPENED'
      ? `${assigneeLabel} 正在重新核查处理`
      : s === 'IN_PROGRESS'
        ? `${assigneeLabel} 正在执行处理`
        : ['OPEN', 'APPROVED', 'ASSIGNED'].includes(s)
          ? '无需前置审批，待部门接单处理'
          : s === 'REJECTED'
            ? ticket?.review_comment || rejectActorLabel
            : s === 'CANCELLED'
              ? cancelActorLabel
              : `${assigneeLabel} 已处理完成`;

  return {
    step,
    branchBadge,
    accentColor,
    steps: [
      { key: 'submitted', title: '已提交', detail: createdHint, icon: step === 1 ? activeIcon : undefined },
      { key: 'execution', title: '部门受理', detail: execDetail, icon: step === 2 ? activeIcon : undefined },
      { key: 'confirm', title: '验收确认', detail: '等待发起人验收确认', icon: step === 3 ? activeIcon : undefined },
      { key: 'closed', title: '已闭环', detail: '归档完成', icon: undefined },
    ],
  };
};

const isSelfApplicant = (ticket) =>
  Boolean(
    authStore.currentUsername &&
    ticket?.applicant_username &&
    ticket.applicant_username === authStore.currentUsername
  );

const getActionLabel = (actionKey, ticket = null) => {
  if (actionKey === 'cancel' && ticket && isSelfApplicant(ticket)) {
    return '撤回工单';
  }
  return ACTION_META[actionKey]?.label || actionKey;
};

const getActionPlaceholder = (actionKey, ticket = null) => {
  if (actionKey === 'cancel' && ticket && isSelfApplicant(ticket)) {
    return '请说明撤回原因（可选）';
  }
  return ACTION_META[actionKey]?.placeholder || '请输入操作备注（可选）';
};

const getLogActionLabel = (log) => {
  const actionKey = String(log?.action || '').trim();
  if (actionKey === 'cancel') {
    const roleKey = String(log?.actor_role || '').trim().toLowerCase();
    return roleKey === 'employee' ? '撤回' : '取消';
  }
  return ACTION_META[actionKey]?.label || actionKey;
};

const getTransferRouteMeta = (log) => {
  if (!log || typeof log !== 'object') return null;
  if (String(log.action || '').trim().toLowerCase() !== 'transfer') return null;
  const hasRouteFields =
    log.from_department ||
    log.to_department ||
    log.from_type ||
    log.to_type ||
    log.from_department_name ||
    log.to_department_name;
  if (!hasRouteFields) return null;

  const fromDept = getDepartmentDisplayName(log.from_department, log.from_department_name);
  const fromType = getTicketTypeDisplayLabel(log.from_type, log.from_type_label);
  const toDept = getDepartmentDisplayName(log.to_department, log.to_department_name);
  const toType = getTicketTypeDisplayLabel(log.to_type, log.to_type_label);
  const fromPriority = String(log.from_priority || '').trim().toUpperCase();
  const toPriority = String(log.to_priority || '').trim().toUpperCase();

  return {
    fromText: [fromDept, fromType].filter(Boolean).join(' · '),
    toText: [toDept, toType].filter(Boolean).join(' · '),
    priorityTag:
      fromPriority && toPriority && fromPriority !== toPriority
        ? `${fromPriority} -> ${toPriority}`
        : '',
  };
};

const getActionIcon = (actionKey) => {
  if (actionKey === 'approve' || actionKey === 'close') return CheckCircle2;
  if (actionKey === 'reject') return XCircle;
  if (actionKey === 'start') return Play;
  if (actionKey === 'resolve') return FileCheck2;
  if (actionKey === 'reopen') return RotateCcw;
  if (actionKey === 'cancel') return Ban;
  if (actionKey === 'transfer') return ArrowRightLeft;
  return Check;
};

const getActionBtnClass = (actionKey) => {
  if (actionKey === 'approve' || actionKey === 'start' || actionKey === 'resolve' || actionKey === 'close') {
    return 'bg-action-primary border-action-primary text-action-primary-fg hover:bg-action-primary-hover';
  }
  if (actionKey === 'reject' || actionKey === 'reopen') {
    return 'bg-bg-surface border-status-danger/40 text-status-danger hover:bg-bg-hover';
  }
  if (actionKey === 'transfer') {
    return 'bg-bg-surface border-border-strong text-text-main hover:bg-bg-hover';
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

const canPolishCreateForm = computed(() =>
  Boolean(createForm.value.title.trim() || createForm.value.description.trim())
);

const isCreatePolishUnchanged = computed(() => {
  const preview = createPolishPreview.value;
  if (!preview) return true;
  const curTitle = createForm.value.title.trim();
  const curDesc = createForm.value.description.trim();
  const nextTitle = preview.title || curTitle;
  const nextDesc = preview.description || curDesc;
  return nextTitle === curTitle && nextDesc === curDesc;
});

const canPolishTransferReason = computed(() =>
  Boolean(transferForm.value.comment.trim())
);

const isTransferPolishUnchanged = computed(() => {
  const preview = transferPolishPreview.value;
  if (!preview) return true;
  const curReason = transferForm.value.comment.trim();
  const nextReason = preview.reason || curReason;
  return nextReason === curReason;
});

const resetCreatePolishState = () => {
  createPolishEpoch += 1;
  createPolishLoading.value = false;
  createPolishError.value = '';
  createPolishPreview.value = null;
  createPolishUndo.value = null;
};

const resetTransferPolishState = () => {
  transferPolishEpoch += 1;
  transferPolishLoading.value = false;
  transferPolishError.value = '';
  transferPolishPreview.value = null;
  transferPolishUndo.value = null;
};

const requestCreatePolish = async () => {
  if (ticketStore.actionLoading || createPolishLoading.value) return;
  if (!canPolishCreateForm.value) {
    createPolishError.value = '请先填写工单标题或详细说明后再进行润色整理。';
    return;
  }
  const reqEpoch = ++createPolishEpoch;
  createPolishLoading.value = true;
  createPolishError.value = '';

  const res = await polishTicketContent(
    {
      mode: 'new_ticket',
      title: String(createForm.value.title || ''),
      description: String(createForm.value.description || ''),
      department: String(createForm.value.department || ''),
      ticket_type: String(createForm.value.ticket_type || ''),
      priority: String(createForm.value.priority || ''),
    },
    {
      headers: authStore.getAuthHeaders(),
      onUnauthorized: () => authStore.handleUnauthorized(),
    }
  );

  if (reqEpoch !== createPolishEpoch || !showCreateModal.value) return;
  createPolishLoading.value = false;

  if (!res.ok) {
    createPolishError.value = res.error || '文字润色整理失败，请稍后重试。';
    return;
  }

  createPolishPreview.value = {
    title: String(res.data?.title ?? '').trim(),
    description: String(res.data?.description ?? '').trim(),
    polish_source: res.data?.polish_source === 'llm' ? 'llm' : 'local_fallback',
    changed: Boolean(res.data?.changed),
  };
};

const applyCreatePolish = () => {
  const preview = createPolishPreview.value;
  if (!preview || ticketStore.actionLoading) return;
  if (isCreatePolishUnchanged.value) {
    createPolishPreview.value = null;
    createPolishError.value = '';
    return;
  }
  createPolishUndo.value = {
    title: String(createForm.value.title || ''),
    description: String(createForm.value.description || ''),
  };
  if (preview.title) createForm.value.title = preview.title;
  if (preview.description) createForm.value.description = preview.description;
  createPolishPreview.value = null;
  createPolishError.value = '';
  createFormError.value = '';
};

const dismissCreatePolish = () => {
  createPolishPreview.value = null;
  createPolishError.value = '';
};

const undoCreatePolish = () => {
  const snapshot = createPolishUndo.value;
  if (!snapshot || ticketStore.actionLoading) return;
  createForm.value.title = snapshot.title;
  createForm.value.description = snapshot.description;
  createPolishUndo.value = null;
  createPolishError.value = '';
};

const requestTransferPolish = async () => {
  if (ticketStore.actionLoading || transferPolishLoading.value) return;
  if (!canPolishTransferReason.value) {
    transferPolishError.value = '请先填写转移原因说明后再进行润色整理。';
    return;
  }
  const src = transferTargetTicket.value;
  const reqEpoch = ++transferPolishEpoch;
  transferPolishLoading.value = true;
  transferPolishError.value = '';

  const res = await polishTicketContent(
    {
      mode: 'transfer_reason',
      reason: String(transferForm.value.comment || ''),
      title: String(src?.title || ''),
      description: String(src?.description || ''),
      department: String(src?.department || ''),
      ticket_type: String(src?.ticket_type || ''),
      target_department: String(transferForm.value.target_department || ''),
      target_ticket_type: String(transferForm.value.target_ticket_type || ''),
    },
    {
      headers: authStore.getAuthHeaders(),
      onUnauthorized: () => authStore.handleUnauthorized(),
    }
  );

  if (reqEpoch !== transferPolishEpoch || !showTransferModal.value) return;
  transferPolishLoading.value = false;

  if (!res.ok) {
    transferPolishError.value = res.error || '文字润色整理失败，请稍后重试。';
    return;
  }

  transferPolishPreview.value = {
    reason: String(res.data?.reason ?? '').trim(),
    polish_source: res.data?.polish_source === 'llm' ? 'llm' : 'local_fallback',
    changed: Boolean(res.data?.changed),
  };
};

const applyTransferPolish = () => {
  const preview = transferPolishPreview.value;
  if (!preview || ticketStore.actionLoading) return;
  if (isTransferPolishUnchanged.value) {
    transferPolishPreview.value = null;
    transferPolishError.value = '';
    return;
  }
  transferPolishUndo.value = {
    comment: String(transferForm.value.comment || ''),
  };
  if (preview.reason) transferForm.value.comment = preview.reason;
  transferPolishPreview.value = null;
  transferPolishError.value = '';
  transferFormError.value = '';
};

const dismissTransferPolish = () => {
  transferPolishPreview.value = null;
  transferPolishError.value = '';
};

const undoTransferPolish = () => {
  const snapshot = transferPolishUndo.value;
  if (!snapshot || ticketStore.actionLoading) return;
  transferForm.value.comment = snapshot.comment;
  transferPolishUndo.value = null;
  transferPolishError.value = '';
};

const openTransferModal = (ticket) => {
  if (!ticket) return;
  resetTransferPolishState();
  transferTargetTicket.value = ticket;
  transferFormError.value = '';
  const currentType = String(ticket.ticket_type || 'GENERAL').trim().toUpperCase();
  const currentDept = String(ticket.department || 'IT').trim().toUpperCase();
  const currentPriority = String(ticket.priority || 'P3').trim().toUpperCase();
  transferForm.value = {
    target_ticket_type: currentType,
    target_department: currentDept,
    target_priority: TRANSFER_PRIORITY_OPTIONS.some((item) => item.value === currentPriority)
      ? currentPriority
      : 'P3',
    comment: '',
  };
  showTransferModal.value = true;
};

const closeTransferModal = () => {
  resetTransferPolishState();
  showTransferModal.value = false;
  transferTargetTicket.value = null;
  transferFormError.value = '';
};

const clearTransferError = () => {
  if (transferFormError.value) {
    transferFormError.value = '';
  }
};

const handleTransferTypeChange = () => {
  clearTransferError();
  if (transferSelectedTypeMeta.value?.default_department) {
    transferForm.value.target_department = transferSelectedTypeMeta.value.default_department;
  }
};

const submitTransferTicket = async () => {
  const src = transferTargetTicket.value;
  if (!src?.ticket_id) return;

  const targetType = String(transferForm.value.target_ticket_type || '').trim().toUpperCase();
  const targetDept = String(transferForm.value.target_department || '').trim().toUpperCase();
  const targetPriority = String(transferForm.value.target_priority || src.priority || 'P3')
    .trim()
    .toUpperCase();
  const comment = String(transferForm.value.comment || '').trim();

  if (!comment) {
    transferFormError.value = '请填写转移原因说明，便于接收部门快速了解上下文';
    return;
  }

  const sourceType = String(src.ticket_type || '').trim().toUpperCase();
  const sourceDept = String(src.department || '').trim().toUpperCase();
  if (targetType === sourceType && targetDept === sourceDept) {
    transferFormError.value = '请至少变更目标工单类型或目标受理部门中的一项';
    return;
  }

  transferFormError.value = '';
  const ticketId = src.ticket_id;
  const res = await ticketStore.transferTicket(ticketId, {
    target_ticket_type: targetType,
    target_department: targetDept,
    target_priority: targetPriority,
    comment,
    scope: currentScope.value,
    refreshStats: false,
  });

  if (!res.success) {
    transferFormError.value = res.error || '工单转移失败，请检查流转参数后重试';
    return;
  }

  const updated = res.data || {};
  const nextDeptName = getDepartmentDisplayName(updated.department || targetDept, updated.department_name);
  const nextTypeLabel = getTicketTypeDisplayLabel(
    updated.ticket_type || targetType,
    updated.ticket_type_label
  );
  const nextStatusLabel = updated.status_label || getStatusLabel(updated.status);

  closeTransferModal();
  await fetchTicketList();

  const stillVisible = ticketStore.tickets.some((item) => item.ticket_id === ticketId);
  if (stillVisible) {
    expandedLogs.value = {
      ...expandedLogs.value,
      [ticketId]: true,
    };
    highlightedTicketId.value = ticketId;
    if (highlightTimer) clearTimeout(highlightTimer);
    highlightTimer = setTimeout(() => {
      if (highlightedTicketId.value === ticketId) {
        highlightedTicketId.value = '';
      }
    }, 4200);
    feedbackMessage.value = `工单 ${ticketId} 已成功转移至「${nextDeptName}」（${nextTypeLabel}），当前状态：${nextStatusLabel}。`;
  } else {
    feedbackMessage.value = `工单 ${ticketId} 已成功转移至「${nextDeptName}」（${nextTypeLabel}），已从当前队列视图移出。`;
  }
};

const startActionPrompt = (ticketId, action) => {
  if (action === 'transfer') {
    actionPrompt.value = null;
    const targetTicket = ticketStore.tickets.find((item) => item.ticket_id === ticketId) || null;
    if (targetTicket) {
      openTransferModal(targetTicket);
    }
    return;
  }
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
  const targetTicket = ticketStore.tickets.find((item) => item.ticket_id === ticketId) || null;
  const res = await ticketStore.performAction(ticketId, action, comment);
  if (res.success) {
    feedbackMessage.value = `工单 ${ticketId} 已完成「${getActionLabel(action, targetTicket)}」流转。`;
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
  resetCreatePolishState();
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
  resetCreatePolishState();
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
    closeCreateModal();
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

const focusTicketFromQuery = async (rawTicketId) => {
  const targetId = String(rawTicketId || '').trim();
  if (!targetId || !authStore.isAuthenticated) return;

  ticketStore.markTicketNotificationsRead(targetId);

  if (activeTab.value === 'my_approvals') {
    activeTab.value = roleTabs.value[0]?.key || 'mine';
  }

  let found = ticketStore.tickets.some((item) => item.ticket_id === targetId);
  if (!found) {
    const hasNarrowingFilter =
      selectedDepartment.value !== 'ALL' ||
      selectedStatus.value !== 'ALL' ||
      selectedType.value !== 'ALL' ||
      Boolean(searchQuery.value.trim());
    if (hasNarrowingFilter) {
      selectedDepartment.value = 'ALL';
      selectedStatus.value = 'ALL';
      selectedType.value = 'ALL';
      searchQuery.value = '';
    }
    await fetchTicketList();
    found = ticketStore.tickets.some((item) => item.ticket_id === targetId);
  }

  if (!found) {
    const detail = await ticketStore.fetchTicketDetail(targetId);
    if (detail && !ticketStore.tickets.some((item) => item.ticket_id === targetId)) {
      ticketStore.tickets.unshift(detail);
    }
  }

  highlightedTicketId.value = targetId;
  expandedLogs.value = {
    ...expandedLogs.value,
    [targetId]: true,
  };

  await nextTick();
  if (typeof document !== 'undefined') {
    const el = document.getElementById(`ticket-card-${targetId}`);
    if (el && typeof el.scrollIntoView === 'function') {
      const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
      el.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
    }
  }

  if (highlightTimer) clearTimeout(highlightTimer);
  highlightTimer = setTimeout(() => {
    if (highlightedTicketId.value === targetId) {
      highlightedTicketId.value = '';
    }
  }, 4200);
};

const handleKeydown = (e) => {
  if (e.key !== 'Escape') return;
  if (showTransferModal.value) {
    closeTransferModal();
    return;
  }
  if (showCreateModal.value) {
    closeCreateModal();
  }
};

const handleSlaVisibilitySync = () => {
  if (typeof document !== 'undefined' && !document.hidden) {
    nowMs.value = Date.now();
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
    showCreateModal.value = false;
    closeTransferModal();
    feedbackMessage.value = '';
    await loadCurrentView();
    if (route.query?.ticket_id) {
      await focusTicketFromQuery(route.query.ticket_id);
    }
  },
  { immediate: true }
);

watch(
  () => route.query?.ticket_id,
  async (nextId) => {
    if (nextId) {
      await focusTicketFromQuery(nextId);
    }
  }
);

onMounted(() => {
  document.addEventListener('keydown', handleKeydown);
  document.addEventListener('visibilitychange', handleSlaVisibilitySync);
  slaTimer = setInterval(() => {
    nowMs.value = Date.now();
  }, 1000);
});

onUnmounted(() => {
  document.removeEventListener('keydown', handleKeydown);
  document.removeEventListener('visibilitychange', handleSlaVisibilitySync);
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = null;
  }
  if (slaTimer) {
    clearInterval(slaTimer);
    slaTimer = null;
  }
  if (highlightTimer) {
    clearTimeout(highlightTimer);
    highlightTimer = null;
  }
});
</script>
