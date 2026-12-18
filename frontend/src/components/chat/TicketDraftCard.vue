<template>
  <SpotlightCard
    theme="auto"
    :intensity="0.07"
    :border-glow="0.45"
    padding="0"
    class-name="w-full"
  >
    <!-- Finalized Read-Only Receipt State -->
    <div v-if="isFinalized" class="p-3.5 sm:p-4 space-y-3">
      <div class="flex items-center justify-between gap-2 pb-2.5 border-b border-border-subtle">
        <div class="flex items-center gap-2 min-w-0">
          <div
            class="w-7 h-7 rounded-lg bg-bg-surface border border-border-subtle flex items-center justify-center shrink-0"
          >
            <component
              :is="isConfirmed ? CheckCircle2 : XCircle"
              class="w-4 h-4"
              :class="isConfirmed ? 'text-status-success' : 'text-text-secondary'"
            />
          </div>
          <div class="min-w-0">
            <h4 class="text-xs sm:text-sm font-semibold text-text-main truncate">
              {{ receiptTitle }}
            </h4>
          </div>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <span
            class="px-2 py-0.5 text-[11px] font-medium rounded-md border"
            :class="
              isConfirmed
                ? 'bg-bg-surface border-border-card text-status-success'
                : 'bg-bg-surface border-border-subtle text-text-secondary'
            "
          >
            {{ isConfirmed ? '已提交' : '已取消' }}
          </span>
          <span
            v-if="draftData.submittedAt"
            class="text-[11px] text-text-secondary tabular-nums hidden sm:inline"
          >
            {{ draftData.submittedAt }}
          </span>
        </div>
      </div>

      <!-- Concise Ticket Overview (Hides internal draft IDs & internal dispatch details) -->
      <div v-if="isConfirmed && receiptItems.length > 0" class="space-y-2">
        <div
          v-for="(item, idx) in receiptItems"
          :key="item.ticket_id || idx"
          class="px-3 py-2.5 rounded-lg bg-bg-surface border border-border-subtle flex items-center justify-between gap-3"
        >
          <div class="min-w-0 space-y-0.5">
            <div class="text-xs sm:text-sm font-medium text-text-main truncate" :title="item.title">
              {{ item.title }}
            </div>
            <div class="text-[11px] text-text-secondary flex flex-wrap items-center gap-x-2 gap-y-0.5">
              <span v-if="item.department_name">{{ item.department_name }}</span>
              <span v-if="item.department_name && (item.ticket_type_label || item.ticket_type)">·</span>
              <span v-if="item.ticket_type_label || item.ticket_type">
                {{ item.ticket_type_label || resolveTicketTypeLabel(item) }}
              </span>
            </div>
          </div>

          <span
            v-if="item.status_label"
            class="shrink-0 px-2 py-0.5 text-[11px] font-medium rounded-md bg-bg-card border border-border-card text-text-main"
          >
            {{ item.status_label }}
          </span>
        </div>
      </div>

      <p v-else class="text-xs text-text-secondary leading-relaxed">
        {{
          isCancelled
            ? '已取消本次工单申请，未创建任何工单记录。'
            : '工单已进入受理队列，可前往工单中心追踪后续流转状态。'
        }}
      </p>

      <div
        v-if="draftData.comment"
        class="px-3 py-2 rounded-lg bg-bg-surface border border-border-subtle text-[11px] text-text-secondary"
      >
        备注：{{ draftData.comment }}
      </div>

      <div class="pt-1 flex items-center justify-end">
        <button
          type="button"
          @click="goToTickets"
          class="btn-pressable px-3.5 py-2 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          :class="isConfirmed ? 'btn-primary' : 'btn-secondary'"
        >
          <span>查看工单进度</span>
          <ArrowRight class="w-3.5 h-3.5" />
        </button>
      </div>
    </div>

    <!-- Pending Interactive HITL Confirmation State -->
    <div v-else class="p-3.5 sm:p-4 space-y-3.5">
      <!-- Card Header -->
      <div class="flex items-center justify-between gap-2 pb-2.5 border-b border-border-subtle">
        <div class="flex items-center gap-2 min-w-0">
          <div
            class="w-7 h-7 rounded-lg bg-bg-surface border border-border-subtle flex items-center justify-center shrink-0"
          >
            <component
              :is="isMultiMode ? ClipboardList : ClipboardCheck"
              class="w-4 h-4 text-text-main"
            />
          </div>
          <div class="min-w-0">
            <h4 class="text-xs sm:text-sm font-semibold text-text-main truncate">
              {{ isMultiMode ? '多工单拆单核对' : '工单草稿核对确认' }}
            </h4>
          </div>
        </div>

        <div class="flex items-center gap-1.5 shrink-0 flex-wrap justify-end">
          <span
            v-if="isMultiMode"
            class="px-2 py-0.5 text-[11px] font-medium rounded-md bg-bg-surface border border-border-card text-text-main tabular-nums"
          >
            共 {{ localDrafts.length }} 张
          </span>
          <span
            v-if="hasDraftEdits"
            class="px-2 py-0.5 text-[11px] font-medium rounded-md bg-bg-surface border border-border-strong text-text-main"
          >
            已修改
          </span>
          <span
            v-else
            class="px-2 py-0.5 text-[11px] font-medium rounded-md bg-bg-surface border border-border-subtle text-text-secondary"
          >
            待确认
          </span>

          <button
            v-if="!isMultiMode && hasAnyEditableField"
            type="button"
            :disabled="submitting"
            @click="toggleSingleEdit"
            class="btn-secondary px-2 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
            :title="isSingleEditing ? '收起行内编辑' : '行内编辑草稿'"
          >
            <Pencil class="w-3 h-3 text-text-secondary" />
            <span>{{ isSingleEditing ? '收起' : '编辑' }}</span>
          </button>

          <button
            type="button"
            :disabled="submitting"
            @click="openModalForIndex(isMultiMode ? activeStep - 1 : 0)"
            class="btn-secondary px-2 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
            title="展开大窗核对"
          >
            <Maximize2 class="w-3 h-3 text-text-secondary" />
            <span class="hidden sm:inline">展开核对</span>
          </button>
        </div>
      </div>

      <!-- Single Draft Mode -->
      <div v-if="!isMultiMode && singleDraft" class="space-y-3">
        <!-- Read/Preview Mode -->
        <div
          v-if="!isSingleEditing"
          class="p-3 rounded-lg bg-bg-surface border border-border-subtle space-y-2.5"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="text-xs sm:text-sm font-semibold text-text-main leading-snug break-words">
              {{ singleDraft.title || '未命名工单' }}
            </div>
            <span
              class="shrink-0 inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-medium rounded-md border"
              :class="
                singleDraft.requires_approval
                  ? 'bg-amber-50 dark:bg-amber-950/40 border-amber-300 dark:border-amber-700/60 text-amber-900 dark:text-amber-200'
                  : 'bg-bg-card border-border-card text-text-main'
              "
            >
              <component
                :is="singleDraft.requires_approval ? ShieldCheck : CheckCircle2"
                class="w-3 h-3 shrink-0"
              />
              <span>{{ singleDraft.requires_approval ? '需主管审批' : '确认即受理' }}</span>
            </span>
          </div>

          <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-text-main font-medium">
              {{ resolveDepartmentName(singleDraft) }}
            </span>
            <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-text-secondary">
              {{ resolveTicketTypeLabel(singleDraft) }}
            </span>
            <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-text-secondary font-mono tabular-nums">
              {{ singleDraft.priority }}
            </span>
          </div>

          <p class="text-xs text-text-secondary whitespace-pre-wrap leading-relaxed">
            {{ singleDraft.description || '暂无详细描述' }}
          </p>
        </div>

        <!-- Inline Edit Mode -->
        <div
          v-else
          class="p-3 rounded-lg bg-bg-surface border border-border-card space-y-3"
        >
          <div v-if="canEditField('title')" class="space-y-1">
            <div class="flex items-center justify-between text-[11px] text-text-secondary">
              <label class="font-medium text-text-main">工单标题</label>
              <span class="tabular-nums">{{ (singleDraft.title || '').length }}/200</span>
            </div>
            <input
              v-model="singleDraft.title"
              type="text"
              maxlength="200"
              :disabled="submitting"
              placeholder="请输入清晰简洁的工单标题"
              class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus disabled:opacity-60"
            />
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <div v-if="canEditField('department')" class="space-y-1">
              <label class="text-[11px] font-medium text-text-main block">受理部门</label>
              <select
                v-model="singleDraft.department"
                :disabled="submitting"
                @change="syncDepartmentMeta(singleDraft)"
                class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
              >
                <option v-for="dept in departmentOptions" :key="dept.code" :value="dept.code">
                  {{ dept.name }}
                </option>
              </select>
            </div>

            <div v-if="canEditField('ticket_type')" class="space-y-1">
              <label class="text-[11px] font-medium text-text-main block">工单类型</label>
              <select
                v-model="singleDraft.ticket_type"
                :disabled="submitting"
                @change="syncTicketTypeMeta(singleDraft)"
                class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
              >
                <option v-for="tOpt in ticketTypeOptions" :key="tOpt.code" :value="tOpt.code">
                  {{ tOpt.label }}
                </option>
              </select>
            </div>

            <div v-if="canEditField('priority')" class="space-y-1">
              <label class="text-[11px] font-medium text-text-main block">优先级</label>
              <select
                v-model="singleDraft.priority"
                :disabled="submitting"
                class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
              >
                <option v-for="prio in priorityOptions" :key="prio" :value="prio">
                  {{ prio }}
                </option>
              </select>
            </div>
          </div>

          <div v-if="canEditField('description')" class="space-y-1">
            <label class="text-[11px] font-medium text-text-main block">详细描述</label>
            <textarea
              v-model="singleDraft.description"
              rows="3"
              :disabled="submitting"
              placeholder="请补充现象说明、设备或地点信息"
              class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus resize-y disabled:opacity-60"
            ></textarea>
          </div>

          <!-- On-demand Polish Toolbar & Preview (Single Draft) -->
          <div
            v-if="canEditField('title') || canEditField('description')"
            class="space-y-2 pt-1 border-t border-border-subtle"
          >
            <div class="flex items-center justify-between gap-2 flex-wrap">
              <span class="text-[11px] text-text-secondary">
                仅优化标题与描述，保留部门、类型及业务日期信息
              </span>
              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  v-if="hasUndoSnapshot(singleDraft)"
                  type="button"
                  :disabled="submitting || getPolishState(singleDraft).loading"
                  @click="undoDraftPolish(singleDraft)"
                  class="btn-secondary px-2 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                >
                  <Undo2 class="w-3 h-3 text-text-secondary" />
                  <span>撤销</span>
                </button>
                <button
                  type="button"
                  :disabled="submitting || getPolishState(singleDraft).loading || !canTriggerPolish(singleDraft)"
                  @click="requestDraftPolish(singleDraft)"
                  class="btn-secondary px-2.5 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  title="优化标题与描述文字表达"
                >
                  <Loader2
                    v-if="getPolishState(singleDraft).loading"
                    class="w-3 h-3 animate-spin text-text-main"
                  />
                  <Sparkles v-else class="w-3 h-3 text-text-main" />
                  <span>{{ getPolishState(singleDraft).loading ? '整理中...' : 'AI 润色整理' }}</span>
                </button>
              </div>
            </div>

            <div
              v-if="getPolishState(singleDraft).error"
              role="alert"
              class="px-2.5 py-1.5 rounded-lg bg-bg-card border border-status-danger/50 text-status-danger text-[11px] flex items-start gap-1.5"
            >
              <AlertCircle class="w-3.5 h-3.5 shrink-0 mt-0.5" />
              <span>{{ getPolishState(singleDraft).error }}</span>
            </div>

            <div
              v-if="getPolishState(singleDraft).preview"
              class="p-2.5 rounded-lg bg-bg-card border border-border-strong space-y-2"
            >
              <div class="flex items-center justify-between gap-2 flex-wrap">
                <span
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border"
                  :class="
                    getPolishState(singleDraft).preview.polish_source === 'llm'
                      ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-700/60 text-emerald-900 dark:text-emerald-200'
                      : 'bg-bg-surface border-border-card text-text-main'
                  "
                >
                  <Sparkles class="w-3 h-3 shrink-0" />
                  <span>
                    {{
                      getPolishState(singleDraft).preview.polish_source === 'llm'
                        ? '智能润色建议'
                        : '规范整理建议'
                    }}
                  </span>
                </span>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    :disabled="submitting"
                    @click="dismissDraftPolish(singleDraft)"
                    class="btn-secondary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                  >
                    <X class="w-3 h-3" />
                    <span>放弃</span>
                  </button>
                  <button
                    type="button"
                    :disabled="submitting || isPolishUnchanged(singleDraft, getPolishState(singleDraft).preview)"
                    @click="applyDraftPolish(singleDraft)"
                    class="btn-primary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <Check class="w-3 h-3" />
                    <span>采用</span>
                  </button>
                </div>
              </div>

              <div
                v-if="isPolishUnchanged(singleDraft, getPolishState(singleDraft).preview)"
                class="text-[11px] text-text-secondary"
              >
                当前表述已较清晰，暂无大幅调整建议。
              </div>

              <div v-else class="space-y-1.5 text-[11px]">
                <div
                  v-if="canEditField('title') && getPolishState(singleDraft).preview.title && getPolishState(singleDraft).preview.title !== String(singleDraft.title || '').trim()"
                  class="space-y-0.5"
                >
                  <div class="text-text-secondary font-medium">建议标题</div>
                  <div class="px-2 py-1 rounded bg-bg-surface border border-border-subtle text-text-main font-medium break-words">
                    {{ getPolishState(singleDraft).preview.title }}
                  </div>
                  <div v-if="String(singleDraft.title || '').trim()" class="text-text-secondary break-words">
                    原内容：{{ singleDraft.title }}
                  </div>
                </div>

                <div
                  v-if="canEditField('description') && getPolishState(singleDraft).preview.description && getPolishState(singleDraft).preview.description !== String(singleDraft.description || '').trim()"
                  class="space-y-0.5"
                >
                  <div class="text-text-secondary font-medium">建议描述</div>
                  <div class="px-2 py-1.5 rounded bg-bg-surface border border-border-subtle text-text-main whitespace-pre-wrap leading-relaxed break-words">
                    {{ getPolishState(singleDraft).preview.description }}
                  </div>
                  <div v-if="String(singleDraft.description || '').trim()" class="text-text-secondary whitespace-pre-wrap leading-relaxed break-words">
                    原内容：{{ singleDraft.description }}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Multi-Draft Compound Mode (@vue-bits/Stepper) -->
      <div v-else class="space-y-3">
        <Stepper
          v-model:step="activeStep"
          :linear="false"
          :frame="false"
          :show-footer="false"
          width="100%"
          theme="auto"
          indicator="numbers"
          transition="slide"
        >
          <Step
            v-for="(draft, idx) in localDrafts"
            :key="draft.draft_id || idx"
            :title="`工单 ${idx + 1}`"
          >
            <div class="p-3 rounded-lg bg-bg-surface border border-border-subtle space-y-3">
              <!-- Per-Draft Step Toolbar -->
              <div class="flex items-center justify-between gap-2 pb-2 border-b border-border-subtle">
                <div class="flex items-center gap-2 min-w-0">
                  <span class="text-[11px] font-semibold text-text-main">
                    第 {{ idx + 1 }} 张 · {{ resolveDepartmentName(draft) }}
                  </span>
                  <span
                    class="inline-flex items-center gap-1 px-1.5 py-0.5 text-[10px] font-medium rounded border"
                    :class="
                      draft.requires_approval
                        ? 'bg-amber-50 dark:bg-amber-950/40 border-amber-300 dark:border-amber-700/60 text-amber-900 dark:text-amber-200'
                        : 'bg-bg-card border-border-card text-text-main'
                    "
                  >
                    <component
                      :is="draft.requires_approval ? ShieldCheck : CheckCircle2"
                      class="w-2.5 h-2.5 shrink-0"
                    />
                    <span>{{ draft.requires_approval ? '需主管审批' : '确认即受理' }}</span>
                  </span>
                </div>

                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    v-if="hasAnyEditableField"
                    type="button"
                    :disabled="submitting"
                    @click="toggleMultiDraftEdit(idx)"
                    class="btn-secondary px-2 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                  >
                    <Pencil class="w-3 h-3 text-text-secondary" />
                    <span>{{ editingStepIndex === idx ? '收起' : '编辑' }}</span>
                  </button>

                  <button
                    type="button"
                    :disabled="submitting || localDrafts.length <= 1"
                    @click="removeDraftAt(idx)"
                    class="btn-secondary px-2 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 text-status-danger cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                    title="移除该张工单草稿"
                  >
                    <Trash2 class="w-3 h-3" />
                    <span>移除</span>
                  </button>
                </div>
              </div>

              <!-- View Mode for Current Step -->
              <div v-if="editingStepIndex !== idx" class="space-y-2">
                <div class="text-xs sm:text-sm font-semibold text-text-main leading-snug break-words">
                  {{ draft.title || '未命名工单' }}
                </div>
                <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-text-main font-medium">
                    {{ resolveDepartmentName(draft) }}
                  </span>
                  <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-text-secondary">
                    {{ resolveTicketTypeLabel(draft) }}
                  </span>
                  <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-text-secondary font-mono tabular-nums">
                    {{ draft.priority }}
                  </span>
                </div>
                <p class="text-xs text-text-secondary whitespace-pre-wrap leading-relaxed">
                  {{ draft.description || '暂无详细描述' }}
                </p>
              </div>

              <!-- Inline Edit Mode for Current Step -->
              <div v-else class="space-y-2.5">
                <div v-if="canEditField('title')" class="space-y-1">
                  <div class="flex items-center justify-between text-[11px] text-text-secondary">
                    <label class="font-medium text-text-main">工单标题</label>
                    <span class="tabular-nums">{{ (draft.title || '').length }}/200</span>
                  </div>
                  <input
                    v-model="draft.title"
                    type="text"
                    maxlength="200"
                    :disabled="submitting"
                    placeholder="请输入工单标题"
                    class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus disabled:opacity-60"
                  />
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <div v-if="canEditField('department')" class="space-y-1">
                    <label class="text-[11px] font-medium text-text-main block">受理部门</label>
                    <select
                      v-model="draft.department"
                      :disabled="submitting"
                      @change="syncDepartmentMeta(draft)"
                      class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
                    >
                      <option v-for="dept in departmentOptions" :key="dept.code" :value="dept.code">
                        {{ dept.name }}
                      </option>
                    </select>
                  </div>

                  <div v-if="canEditField('ticket_type')" class="space-y-1">
                    <label class="text-[11px] font-medium text-text-main block">工单类型</label>
                    <select
                      v-model="draft.ticket_type"
                      :disabled="submitting"
                      @change="syncTicketTypeMeta(draft)"
                      class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
                    >
                      <option v-for="tOpt in ticketTypeOptions" :key="tOpt.code" :value="tOpt.code">
                        {{ tOpt.label }}
                      </option>
                    </select>
                  </div>

                  <div v-if="canEditField('priority')" class="space-y-1">
                    <label class="text-[11px] font-medium text-text-main block">优先级</label>
                    <select
                      v-model="draft.priority"
                      :disabled="submitting"
                      class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
                    >
                      <option v-for="prio in priorityOptions" :key="prio" :value="prio">
                        {{ prio }}
                      </option>
                    </select>
                  </div>
                </div>

                <div v-if="canEditField('description')" class="space-y-1">
                  <label class="text-[11px] font-medium text-text-main block">详细描述</label>
                  <textarea
                    v-model="draft.description"
                    rows="3"
                    :disabled="submitting"
                    placeholder="请补充详细描述"
                    class="w-full px-2.5 py-1.5 text-xs bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus resize-y disabled:opacity-60"
                  ></textarea>
                </div>

                <!-- On-demand Polish Toolbar & Preview (Multi-Draft Stepper) -->
                <div
                  v-if="canEditField('title') || canEditField('description')"
                  class="space-y-2 pt-1 border-t border-border-subtle"
                >
                  <div class="flex items-center justify-between gap-2 flex-wrap">
                    <span class="text-[11px] text-text-secondary">
                      仅优化标题与描述，保留部门、类型及业务日期信息
                    </span>
                    <div class="flex items-center gap-1.5 shrink-0">
                      <button
                        v-if="hasUndoSnapshot(draft)"
                        type="button"
                        :disabled="submitting || getPolishState(draft).loading"
                        @click="undoDraftPolish(draft)"
                        class="btn-secondary px-2 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                      >
                        <Undo2 class="w-3 h-3 text-text-secondary" />
                        <span>撤销</span>
                      </button>
                      <button
                        type="button"
                        :disabled="submitting || getPolishState(draft).loading || !canTriggerPolish(draft)"
                        @click="requestDraftPolish(draft)"
                        class="btn-secondary px-2.5 py-1 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                        title="优化标题与描述文字表达"
                      >
                        <Loader2
                          v-if="getPolishState(draft).loading"
                          class="w-3 h-3 animate-spin text-text-main"
                        />
                        <Sparkles v-else class="w-3 h-3 text-text-main" />
                        <span>{{ getPolishState(draft).loading ? '整理中...' : 'AI 润色整理' }}</span>
                      </button>
                    </div>
                  </div>

                  <div
                    v-if="getPolishState(draft).error"
                    role="alert"
                    class="px-2.5 py-1.5 rounded-lg bg-bg-card border border-status-danger/50 text-status-danger text-[11px] flex items-start gap-1.5"
                  >
                    <AlertCircle class="w-3.5 h-3.5 shrink-0 mt-0.5" />
                    <span>{{ getPolishState(draft).error }}</span>
                  </div>

                  <div
                    v-if="getPolishState(draft).preview"
                    class="p-2.5 rounded-lg bg-bg-card border border-border-strong space-y-2"
                  >
                    <div class="flex items-center justify-between gap-2 flex-wrap">
                      <span
                        class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border"
                        :class="
                          getPolishState(draft).preview.polish_source === 'llm'
                            ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-700/60 text-emerald-900 dark:text-emerald-200'
                            : 'bg-bg-surface border-border-card text-text-main'
                        "
                      >
                        <Sparkles class="w-3 h-3 shrink-0" />
                        <span>
                          {{
                            getPolishState(draft).preview.polish_source === 'llm'
                              ? '智能润色建议'
                              : '规范整理建议'
                          }}
                        </span>
                      </span>
                      <div class="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          :disabled="submitting"
                          @click="dismissDraftPolish(draft)"
                          class="btn-secondary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                        >
                          <X class="w-3 h-3" />
                          <span>放弃</span>
                        </button>
                        <button
                          type="button"
                          :disabled="submitting || isPolishUnchanged(draft, getPolishState(draft).preview)"
                          @click="applyDraftPolish(draft)"
                          class="btn-primary px-2 py-0.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          <Check class="w-3 h-3" />
                          <span>采用</span>
                        </button>
                      </div>
                    </div>

                    <div
                      v-if="isPolishUnchanged(draft, getPolishState(draft).preview)"
                      class="text-[11px] text-text-secondary"
                    >
                      当前表述已较清晰，暂无大幅调整建议。
                    </div>

                    <div v-else class="space-y-1.5 text-[11px]">
                      <div
                        v-if="canEditField('title') && getPolishState(draft).preview.title && getPolishState(draft).preview.title !== String(draft.title || '').trim()"
                        class="space-y-0.5"
                      >
                        <div class="text-text-secondary font-medium">建议标题</div>
                        <div class="px-2 py-1 rounded bg-bg-surface border border-border-subtle text-text-main font-medium break-words">
                          {{ getPolishState(draft).preview.title }}
                        </div>
                        <div v-if="String(draft.title || '').trim()" class="text-text-secondary break-words">
                          原内容：{{ draft.title }}
                        </div>
                      </div>

                      <div
                        v-if="canEditField('description') && getPolishState(draft).preview.description && getPolishState(draft).preview.description !== String(draft.description || '').trim()"
                        class="space-y-0.5"
                      >
                        <div class="text-text-secondary font-medium">建议描述</div>
                        <div class="px-2 py-1.5 rounded bg-bg-surface border border-border-subtle text-text-main whitespace-pre-wrap leading-relaxed break-words">
                          {{ getPolishState(draft).preview.description }}
                        </div>
                        <div v-if="String(draft.description || '').trim()" class="text-text-secondary whitespace-pre-wrap leading-relaxed break-words">
                          原内容：{{ draft.description }}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </Step>
        </Stepper>

        <!-- Step Switcher Controls -->
        <div class="flex items-center justify-between gap-2 text-xs">
          <button
            type="button"
            :disabled="submitting || activeStep <= 1"
            @click="goPrevStep"
            class="btn-secondary px-2.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <ChevronLeft class="w-3.5 h-3.5" />
            <span>上一张</span>
          </button>

          <span class="text-[11px] font-medium text-text-secondary tabular-nums">
            第 {{ activeStep }} / {{ localDrafts.length }} 张
          </span>

          <button
            type="button"
            :disabled="submitting || activeStep >= localDrafts.length"
            @click="goNextStep"
            class="btn-secondary px-2.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <span>下一张</span>
            <ChevronRight class="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      <!-- Optional Comment Input -->
      <div class="pt-1">
        <input
          v-model="commentText"
          type="text"
          maxlength="240"
          :disabled="submitting"
          placeholder="补充备注（可选）"
          class="w-full px-3 py-2 text-xs bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus disabled:opacity-60"
        />
      </div>

      <!-- Inline Validation or Backend Error Banner (Zero native alert()) -->
      <div
        v-if="displayError"
        role="alert"
        class="px-3 py-2 rounded-lg bg-bg-surface border border-status-danger/50 text-status-danger text-xs flex items-start gap-2"
      >
        <AlertCircle class="w-4 h-4 shrink-0 mt-0.5" />
        <span class="leading-relaxed">{{ displayError }}</span>
      </div>

      <!-- Footer Action Bar -->
      <div class="flex flex-col-reverse sm:flex-row items-stretch sm:items-center gap-2 pt-1">
        <button
          type="button"
          :disabled="submitting"
          @click="handleCancelSubmit"
          class="btn-secondary py-2 px-3.5 rounded-lg text-xs font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <X class="w-3.5 h-3.5" />
          <span>{{ isMultiMode ? '取消全部' : '取消提交' }}</span>
        </button>

        <button
          type="button"
          :disabled="submitting || localDrafts.length === 0"
          @click="handleConfirmSubmit"
          class="btn-primary flex-1 py-2 px-4 rounded-lg text-xs font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <Check class="w-3.5 h-3.5" />
          <span>{{ submitCtaLabel }}</span>
        </button>
      </div>
    </div>

    <!-- Expanded Full-Size Review Modal -->
    <teleport to="body">
      <transition name="modal-backdrop">
        <div
          v-if="isModalOpen && !isFinalized"
          class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-[2px] p-0 sm:p-4"
          @click.self="closeModal"
        >
          <transition name="modal-panel" appear>
            <div
              role="dialog"
              aria-modal="true"
              aria-label="工单草稿详细核对"
              class="w-full h-full sm:h-auto sm:max-w-2xl sm:max-h-[90vh] bg-bg-card border-0 sm:border sm:border-border-card rounded-none sm:rounded-2xl shadow-xl flex flex-col overflow-hidden text-text-main"
            >
              <!-- Modal Header -->
              <div class="px-4 sm:px-5 py-3.5 border-b border-border-subtle flex items-center justify-between gap-3 shrink-0">
                <div class="flex items-center gap-2 min-w-0">
                  <ClipboardCheck class="w-4 h-4 text-text-main shrink-0" />
                  <h3 class="text-sm font-semibold text-text-main truncate">
                    {{ isMultiMode ? `核对工单草稿（${modalDraftIndex + 1} / ${localDrafts.length}）` : '核对工单草稿详情' }}
                  </h3>
                </div>
                <button
                  type="button"
                  :disabled="submitting"
                  @click="closeModal"
                  class="btn-secondary p-1.5 rounded-lg cursor-pointer disabled:opacity-50"
                  aria-label="关闭核对窗口"
                >
                  <X class="w-4 h-4" />
                </button>
              </div>

              <!-- Modal Body -->
              <div class="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4">
                <!-- Multi-draft quick tabs inside modal -->
                <div v-if="isMultiMode" class="flex items-center justify-between gap-2 flex-wrap">
                  <div class="flex items-center gap-1.5 flex-wrap">
                    <button
                      v-for="(d, idx) in localDrafts"
                      :key="d.draft_id || idx"
                      type="button"
                      @click="modalDraftIndex = idx"
                      class="btn-pressable px-2.5 py-1 rounded-md text-xs font-medium border cursor-pointer"
                      :class="
                        modalDraftIndex === idx
                          ? 'bg-action-primary text-action-primary-fg border-action-primary'
                          : 'bg-bg-surface text-text-secondary border-border-subtle hover:text-text-main'
                      "
                    >
                      工单 {{ idx + 1 }}
                    </button>
                  </div>

                  <button
                    type="button"
                    :disabled="submitting || localDrafts.length <= 1"
                    @click="removeModalDraft"
                    class="btn-secondary px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1 text-status-danger cursor-pointer disabled:opacity-40"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                    <span>移除当前</span>
                  </button>
                </div>

                <div v-if="modalDraft" class="space-y-3.5">
                  <div v-if="canEditField('title')" class="space-y-1.5">
                    <div class="flex items-center justify-between text-xs text-text-secondary">
                      <label class="font-medium text-text-main">工单标题</label>
                      <span class="tabular-nums">{{ (modalDraft.title || '').length }}/200</span>
                    </div>
                    <input
                      v-model="modalDraft.title"
                      type="text"
                      maxlength="200"
                      :disabled="submitting"
                      placeholder="请输入工单标题"
                      class="w-full px-3 py-2 text-xs sm:text-sm bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus disabled:opacity-60"
                    />
                  </div>

                  <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <div v-if="canEditField('department')" class="space-y-1.5">
                      <label class="text-xs font-medium text-text-main block">受理部门</label>
                      <select
                        v-model="modalDraft.department"
                        :disabled="submitting"
                        @change="syncDepartmentMeta(modalDraft)"
                        class="w-full px-3 py-2 text-xs sm:text-sm bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
                      >
                        <option v-for="dept in departmentOptions" :key="dept.code" :value="dept.code">
                          {{ dept.name }}
                        </option>
                      </select>
                    </div>

                    <div v-if="canEditField('ticket_type')" class="space-y-1.5">
                      <label class="text-xs font-medium text-text-main block">工单类型</label>
                      <select
                        v-model="modalDraft.ticket_type"
                        :disabled="submitting"
                        @change="syncTicketTypeMeta(modalDraft)"
                        class="w-full px-3 py-2 text-xs sm:text-sm bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
                      >
                        <option v-for="tOpt in ticketTypeOptions" :key="tOpt.code" :value="tOpt.code">
                          {{ tOpt.label }}
                        </option>
                      </select>
                    </div>

                    <div v-if="canEditField('priority')" class="space-y-1.5">
                      <label class="text-xs font-medium text-text-main block">优先级</label>
                      <select
                        v-model="modalDraft.priority"
                        :disabled="submitting"
                        class="w-full px-3 py-2 text-xs sm:text-sm bg-bg-input border border-border-card rounded-lg text-text-main focus:outline-none focus:border-border-focus disabled:opacity-60"
                      >
                        <option v-for="prio in priorityOptions" :key="prio" :value="prio">
                          {{ prio }}
                        </option>
                      </select>
                    </div>
                  </div>

                  <div v-if="canEditField('description')" class="space-y-1.5">
                    <label class="text-xs font-medium text-text-main block">详细描述</label>
                    <textarea
                      v-model="modalDraft.description"
                      rows="5"
                      :disabled="submitting"
                      placeholder="请补充现象说明、影响范围与紧急情况"
                      class="w-full px-3 py-2 text-xs sm:text-sm bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus resize-y disabled:opacity-60"
                    ></textarea>
                  </div>

                  <!-- On-demand Polish Toolbar & Preview (Expanded Review Modal) -->
                  <div
                    v-if="canEditField('title') || canEditField('description')"
                    class="space-y-2.5 pt-1 border-t border-border-subtle"
                  >
                    <div class="flex items-center justify-between gap-2 flex-wrap">
                      <span class="text-xs text-text-secondary">
                        仅优化标题与描述，保留部门、类型及业务日期信息
                      </span>
                      <div class="flex items-center gap-2 shrink-0">
                        <button
                          v-if="hasUndoSnapshot(modalDraft)"
                          type="button"
                          :disabled="submitting || getPolishState(modalDraft).loading"
                          @click="undoDraftPolish(modalDraft)"
                          class="btn-secondary px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                        >
                          <Undo2 class="w-3.5 h-3.5 text-text-secondary" />
                          <span>撤销</span>
                        </button>
                        <button
                          type="button"
                          :disabled="submitting || getPolishState(modalDraft).loading || !canTriggerPolish(modalDraft)"
                          @click="requestDraftPolish(modalDraft)"
                          class="btn-secondary px-3 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                          title="优化标题与描述文字表达"
                        >
                          <Loader2
                            v-if="getPolishState(modalDraft).loading"
                            class="w-3.5 h-3.5 animate-spin text-text-main"
                          />
                          <Sparkles v-else class="w-3.5 h-3.5 text-text-main" />
                          <span>{{ getPolishState(modalDraft).loading ? '整理中...' : 'AI 润色整理' }}</span>
                        </button>
                      </div>
                    </div>

                    <div
                      v-if="getPolishState(modalDraft).error"
                      role="alert"
                      class="px-3 py-2 rounded-lg bg-bg-surface border border-status-danger/50 text-status-danger text-xs flex items-start gap-2"
                    >
                      <AlertCircle class="w-4 h-4 shrink-0 mt-0.5" />
                      <span>{{ getPolishState(modalDraft).error }}</span>
                    </div>

                    <div
                      v-if="getPolishState(modalDraft).preview"
                      class="p-3 rounded-lg bg-bg-surface border border-border-strong space-y-2.5"
                    >
                      <div class="flex items-center justify-between gap-2 flex-wrap">
                        <span
                          class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-medium border"
                          :class="
                            getPolishState(modalDraft).preview.polish_source === 'llm'
                              ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-700/60 text-emerald-900 dark:text-emerald-200'
                              : 'bg-bg-card border-border-card text-text-main'
                          "
                        >
                          <Sparkles class="w-3.5 h-3.5 shrink-0" />
                          <span>
                            {{
                              getPolishState(modalDraft).preview.polish_source === 'llm'
                                ? '智能润色建议'
                                : '规范整理建议'
                            }}
                          </span>
                        </span>
                        <div class="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            :disabled="submitting"
                            @click="dismissDraftPolish(modalDraft)"
                            class="btn-secondary px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                          >
                            <X class="w-3.5 h-3.5" />
                            <span>放弃</span>
                          </button>
                          <button
                            type="button"
                            :disabled="submitting || isPolishUnchanged(modalDraft, getPolishState(modalDraft).preview)"
                            @click="applyDraftPolish(modalDraft)"
                            class="btn-primary px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            <Check class="w-3.5 h-3.5" />
                            <span>采用</span>
                          </button>
                        </div>
                      </div>

                      <div
                        v-if="isPolishUnchanged(modalDraft, getPolishState(modalDraft).preview)"
                        class="text-xs text-text-secondary"
                      >
                        当前表述已较清晰，暂无大幅调整建议。
                      </div>

                      <div v-else class="space-y-2 text-xs">
                        <div
                          v-if="canEditField('title') && getPolishState(modalDraft).preview.title && getPolishState(modalDraft).preview.title !== String(modalDraft.title || '').trim()"
                          class="space-y-1"
                        >
                          <div class="text-text-secondary font-medium">建议标题</div>
                          <div class="px-2.5 py-1.5 rounded bg-bg-card border border-border-subtle text-text-main font-medium break-words">
                            {{ getPolishState(modalDraft).preview.title }}
                          </div>
                          <div v-if="String(modalDraft.title || '').trim()" class="text-text-secondary break-words">
                            原内容：{{ modalDraft.title }}
                          </div>
                        </div>

                        <div
                          v-if="canEditField('description') && getPolishState(modalDraft).preview.description && getPolishState(modalDraft).preview.description !== String(modalDraft.description || '').trim()"
                          class="space-y-1"
                        >
                          <div class="text-text-secondary font-medium">建议描述</div>
                          <div class="px-2.5 py-2 rounded bg-bg-card border border-border-subtle text-text-main whitespace-pre-wrap leading-relaxed break-words">
                            {{ getPolishState(modalDraft).preview.description }}
                          </div>
                          <div v-if="String(modalDraft.description || '').trim()" class="text-text-secondary whitespace-pre-wrap leading-relaxed break-words">
                            原内容：{{ modalDraft.description }}
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>

                  <div class="space-y-1.5">
                    <label class="text-xs font-medium text-text-main block">补充备注（可选）</label>
                    <input
                      v-model="commentText"
                      type="text"
                      maxlength="240"
                      :disabled="submitting"
                      placeholder="补充备注信息"
                      class="w-full px-3 py-2 text-xs sm:text-sm bg-bg-input border border-border-card rounded-lg text-text-main placeholder-text-secondary focus:outline-none focus:border-border-focus disabled:opacity-60"
                    />
                  </div>
                </div>

                <div
                  v-if="displayError"
                  role="alert"
                  class="px-3 py-2 rounded-lg bg-bg-surface border border-status-danger/50 text-status-danger text-xs flex items-start gap-2"
                >
                  <AlertCircle class="w-4 h-4 shrink-0 mt-0.5" />
                  <span class="leading-relaxed">{{ displayError }}</span>
                </div>
              </div>

              <!-- Modal Footer -->
              <div class="px-4 sm:px-5 py-3 border-t border-border-subtle flex flex-col-reverse sm:flex-row items-stretch sm:items-center justify-end gap-2 shrink-0 bg-bg-surface">
                <button
                  type="button"
                  :disabled="submitting"
                  @click="closeModal"
                  class="btn-secondary px-4 py-2 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50"
                >
                  完成编辑并返回
                </button>
                <button
                  type="button"
                  :disabled="submitting || localDrafts.length === 0"
                  @click="handleConfirmSubmit"
                  class="btn-primary px-4 py-2 rounded-lg text-xs font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50"
                >
                  <Check class="w-3.5 h-3.5" />
                  <span>{{ submitCtaLabel }}</span>
                </button>
              </div>
            </div>
          </transition>
        </div>
      </transition>
    </teleport>
  </SpotlightCard>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  ClipboardList,
  Loader2,
  Maximize2,
  Pencil,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  X,
  XCircle,
} from 'lucide-vue-next';
import { polishTicketContent } from '../../api/tickets';
import { useAuthStore } from '../../stores/authStore';
import SpotlightCard from '../ui/SpotlightCard.vue';
import Stepper, { Step } from '../ui/Stepper.vue';

const props = defineProps({
  draftData: {
    type: Object,
    required: true,
  },
  submitting: {
    type: Boolean,
    default: false,
  },
  errorMessage: {
    type: String,
    default: '',
  },
});

const emit = defineEmits(['submit']);

const router = useRouter();
const authStore = useAuthStore();

const localDrafts = ref([]);
const originalCount = ref(0);
const originalComparableJson = ref('[]');
const activeStep = ref(1);
const isSingleEditing = ref(false);
const editingStepIndex = ref(-1);
const isModalOpen = ref(false);
const modalDraftIndex = ref(0);
const commentText = ref('');
const validationError = ref('');
const polishStates = ref({});

let polishEpoch = 0;
let polishSeq = 0;
const activePolishSeqByDraft = new Map();

const createEmptyPolishState = () => ({
  loading: false,
  error: '',
  preview: null,
  undoSnapshot: null,
});

const getPolishState = (draft) => {
  const key = String(draft?.draft_id || '').trim();
  if (!key) return createEmptyPolishState();
  return polishStates.value[key] || createEmptyPolishState();
};

const setPolishState = (draftId, patch) => {
  const key = String(draftId || '').trim();
  if (!key) return;
  const prev = polishStates.value[key] || createEmptyPolishState();
  polishStates.value = {
    ...polishStates.value,
    [key]: { ...prev, ...patch },
  };
};

const clearPolishState = (draftId) => {
  const key = String(draftId || '').trim();
  if (!key) return;
  activePolishSeqByDraft.delete(key);
  if (Object.prototype.hasOwnProperty.call(polishStates.value, key)) {
    const next = { ...polishStates.value };
    delete next[key];
    polishStates.value = next;
  }
};

const clearAllPolishStates = () => {
  polishEpoch += 1;
  activePolishSeqByDraft.clear();
  polishStates.value = {};
};

const normalizeDraftItem = (item = {}, idx = 0) => ({
  draft_id: String(item.draft_id || `draft_${idx + 1}`).trim() || `draft_${idx + 1}`,
  title: String(item.title || ''),
  description: String(item.description || ''),
  department: String(item.department || '').trim().toUpperCase(),
  department_name: String(item.department_name || '').trim(),
  ticket_type: String(item.ticket_type || '').trim().toUpperCase(),
  ticket_type_label: String(item.ticket_type_label || '').trim(),
  priority: String(item.priority || '').trim().toUpperCase(),
  requires_approval: Boolean(item.requires_approval),
});

const serializeComparableDrafts = (list) =>
  JSON.stringify(
    (list || []).map((d) => ({
      draft_id: String(d.draft_id || '').trim(),
      title: String(d.title || '').trim(),
      description: String(d.description || '').trim(),
      department: String(d.department || '').trim().toUpperCase(),
      ticket_type: String(d.ticket_type || '').trim().toUpperCase(),
      priority: String(d.priority || '').trim().toUpperCase(),
    }))
  );

const hydrateFromDraftData = () => {
  const sourceDrafts = Array.isArray(props.draftData?.drafts) ? props.draftData.drafts : [];
  const normalized = sourceDrafts.map((item, idx) => normalizeDraftItem(item, idx));
  localDrafts.value = normalized;
  originalCount.value = normalized.length;
  originalComparableJson.value = serializeComparableDrafts(normalized);
  activeStep.value = 1;
  isSingleEditing.value = false;
  editingStepIndex.value = -1;
  isModalOpen.value = false;
  modalDraftIndex.value = 0;
  commentText.value = String(props.draftData?.comment || '');
  validationError.value = '';
  clearAllPolishStates();
};

watch(
  () => [props.draftData?.thread_id, props.draftData?.drafts],
  () => {
    hydrateFromDraftData();
  },
  { immediate: true }
);

watch(
  () => props.draftData?.status,
  (nextStatus) => {
    if (nextStatus && nextStatus !== 'PENDING') {
      isModalOpen.value = false;
      isSingleEditing.value = false;
      editingStepIndex.value = -1;
      validationError.value = '';
      clearAllPolishStates();
    }
  }
);

const currentStatus = computed(() =>
  String(props.draftData?.status || 'PENDING').trim().toUpperCase()
);
const isConfirmed = computed(() => currentStatus.value === 'CONFIRMED');
const isCancelled = computed(() => currentStatus.value === 'CANCELLED');
const isFinalized = computed(() => isConfirmed.value || isCancelled.value);

const isMultiMode = computed(() => localDrafts.value.length > 1);
const singleDraft = computed(() => (localDrafts.value.length === 1 ? localDrafts.value[0] : null));
const modalDraft = computed(
  () => localDrafts.value[modalDraftIndex.value] || localDrafts.value[0] || null
);

const editableFieldSet = computed(() => {
  const raw = props.draftData?.editable_fields;
  if (Array.isArray(raw) && raw.length > 0) {
    return new Set(raw.map((f) => String(f || '').trim()));
  }
  return new Set(['title', 'description', 'department', 'ticket_type', 'priority']);
});

const canEditField = (field) => editableFieldSet.value.has(field);
const hasAnyEditableField = computed(() =>
  ['title', 'description', 'department', 'ticket_type', 'priority'].some((f) =>
    editableFieldSet.value.has(f)
  )
);

const departmentOptions = computed(() => {
  const fromPayload = props.draftData?.department_options;
  if (Array.isArray(fromPayload) && fromPayload.length > 0) {
    return fromPayload.map((d) => ({
      code: String(d.code || '').trim().toUpperCase(),
      name: String(d.name || d.code || '').trim(),
    }));
  }
  const seen = new Map();
  for (const d of localDrafts.value) {
    if (d.department && !seen.has(d.department)) {
      seen.set(d.department, {
        code: d.department,
        name: d.department_name || d.department,
      });
    }
  }
  return Array.from(seen.values());
});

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

const ticketTypeOptions = computed(() => {
  const fromPayload = props.draftData?.ticket_type_options;
  if (Array.isArray(fromPayload) && fromPayload.length > 0) {
    return fromPayload.map((t) => {
      const code = String(t.code || '').trim().toUpperCase();
      return {
        code,
        label: String(t.label || TICKET_TYPE_FALLBACK_LABELS[code] || code).trim(),
        requires_approval: Boolean(t.requires_approval),
      };
    });
  }
  const seen = new Map();
  for (const d of localDrafts.value) {
    if (d.ticket_type && !seen.has(d.ticket_type)) {
      seen.set(d.ticket_type, {
        code: d.ticket_type,
        label: d.ticket_type_label || TICKET_TYPE_FALLBACK_LABELS[d.ticket_type] || d.ticket_type,
        requires_approval: Boolean(d.requires_approval),
      });
    }
  }
  return Array.from(seen.values());
});

const priorityOptions = computed(() => {
  const fromPayload = props.draftData?.priority_options;
  if (Array.isArray(fromPayload) && fromPayload.length > 0) {
    return fromPayload.map((p) => String(p || '').trim().toUpperCase()).filter(Boolean);
  }
  const set = new Set();
  for (const d of localDrafts.value) {
    if (d.priority) set.add(d.priority);
  }
  return Array.from(set);
});

const resolveDepartmentName = (draft) => {
  if (!draft) return '';
  const match = departmentOptions.value.find((opt) => opt.code === draft.department);
  return match?.name || draft.department_name || draft.department;
};

const resolveTicketTypeLabel = (draft) => {
  if (!draft) return '';
  const code = String(draft.ticket_type || '').trim().toUpperCase();
  const match = ticketTypeOptions.value.find((opt) => opt.code === code);
  return (
    match?.label ||
    draft.ticket_type_label ||
    TICKET_TYPE_FALLBACK_LABELS[code] ||
    code
  );
};

const syncDepartmentMeta = (draft) => {
  if (!draft) return;
  const match = departmentOptions.value.find((opt) => opt.code === draft.department);
  if (match) {
    draft.department_name = match.name;
  }
};

const syncTicketTypeMeta = (draft) => {
  if (!draft) return;
  const match = ticketTypeOptions.value.find((opt) => opt.code === draft.ticket_type);
  if (match) {
    draft.ticket_type_label = match.label;
    draft.requires_approval = Boolean(match.requires_approval);
  }
};

const hasDraftEdits = computed(() => {
  if (localDrafts.value.length !== originalCount.value) return true;
  return serializeComparableDrafts(localDrafts.value) !== originalComparableJson.value;
});

const submitCtaLabel = computed(() => {
  if (props.submitting) return '正在提交...';
  if (isMultiMode.value) {
    return hasDraftEdits.value
      ? `确认修改并提交 (${localDrafts.value.length} 张)`
      : `一键批量提交 (${localDrafts.value.length} 张)`;
  }
  return hasDraftEdits.value ? '确认修改并提交' : '确认提交';
});

const displayError = computed(() => validationError.value || props.errorMessage || '');

const receiptItems = computed(() => {
  const created = Array.isArray(props.draftData?.createdTickets)
    ? props.draftData.createdTickets
    : [];
  if (created.length > 0) return created;
  return localDrafts.value.map((d) => ({
    title: d.title,
    department_name: resolveDepartmentName(d),
    ticket_type_label: resolveTicketTypeLabel(d),
    status_label: d.requires_approval ? '待审核' : '已提交',
  }));
});

const receiptTitle = computed(() => {
  if (isCancelled.value) return '已取消工单草稿';
  const count = receiptItems.value.length;
  return count > 1 ? `已确认提交 ${count} 张工单` : '已确认提交工单';
});

const toggleSingleEdit = () => {
  validationError.value = '';
  isSingleEditing.value = !isSingleEditing.value;
};

const toggleMultiDraftEdit = (idx) => {
  validationError.value = '';
  editingStepIndex.value = editingStepIndex.value === idx ? -1 : idx;
};

const canTriggerPolish = (draft) => {
  if (!draft) return false;
  return Boolean(String(draft.title || '').trim() || String(draft.description || '').trim());
};

const isPolishUnchanged = (draft, preview) => {
  if (!draft || !preview) return true;
  const curTitle = String(draft.title || '').trim();
  const curDesc = String(draft.description || '').trim();
  const nextTitle = canEditField('title') && preview.title ? preview.title : curTitle;
  const nextDesc =
    canEditField('description') && preview.description ? preview.description : curDesc;
  return nextTitle === curTitle && nextDesc === curDesc;
};

const hasUndoSnapshot = (draft) => Boolean(getPolishState(draft).undoSnapshot);

const requestDraftPolish = async (draft) => {
  if (!draft || props.submitting || isFinalized.value) return;
  const draftId = String(draft.draft_id || '').trim();
  if (!draftId) return;
  if (!canTriggerPolish(draft)) {
    setPolishState(draftId, {
      error: '请先填写工单标题或详细描述后再进行润色整理。',
    });
    return;
  }

  polishSeq += 1;
  const reqSeq = polishSeq;
  const reqEpoch = polishEpoch;
  activePolishSeqByDraft.set(draftId, reqSeq);

  setPolishState(draftId, { loading: true, error: '' });

  const res = await polishTicketContent(
    {
      mode: 'ticket_draft',
      title: String(draft.title || ''),
      description: String(draft.description || ''),
      department: String(draft.department || ''),
      ticket_type: String(draft.ticket_type || ''),
      priority: String(draft.priority || ''),
    },
    {
      headers: authStore.getAuthHeaders(),
      onUnauthorized: () => authStore.handleUnauthorized(),
    }
  );

  if (
    reqEpoch !== polishEpoch ||
    activePolishSeqByDraft.get(draftId) !== reqSeq ||
    isFinalized.value ||
    !localDrafts.value.some((item) => item.draft_id === draftId)
  ) {
    return;
  }

  activePolishSeqByDraft.delete(draftId);

  if (!res.ok) {
    setPolishState(draftId, {
      loading: false,
      error: res.error || '文字润色整理失败，请稍后重试。',
    });
    return;
  }

  const nextTitle = String(res.data?.title ?? '').trim();
  const nextDesc = String(res.data?.description ?? '').trim();
  const polishSource = res.data?.polish_source === 'llm' ? 'llm' : 'local_fallback';

  setPolishState(draftId, {
    loading: false,
    error: '',
    preview: {
      title: nextTitle,
      description: nextDesc,
      polish_source: polishSource,
      changed: Boolean(res.data?.changed),
      locked_facts_preserved: res.data?.locked_facts_preserved !== false,
    },
  });
};

const applyDraftPolish = (draft) => {
  if (!draft || props.submitting || isFinalized.value) return;
  const draftId = String(draft.draft_id || '').trim();
  const state = getPolishState(draft);
  const preview = state.preview;
  if (!draftId || !preview) return;

  if (isPolishUnchanged(draft, preview)) {
    setPolishState(draftId, { preview: null, error: '' });
    return;
  }

  const snapshot = {
    title: String(draft.title || ''),
    description: String(draft.description || ''),
  };

  if (canEditField('title') && preview.title) {
    draft.title = preview.title;
  }
  if (canEditField('description') && preview.description) {
    draft.description = preview.description;
  }

  validationError.value = '';
  setPolishState(draftId, {
    preview: null,
    error: '',
    undoSnapshot: snapshot,
  });
};

const dismissDraftPolish = (draft) => {
  if (!draft) return;
  const draftId = String(draft.draft_id || '').trim();
  if (!draftId) return;
  setPolishState(draftId, { preview: null, error: '' });
};

const undoDraftPolish = (draft) => {
  if (!draft || props.submitting || isFinalized.value) return;
  const draftId = String(draft.draft_id || '').trim();
  const state = getPolishState(draft);
  const snapshot = state.undoSnapshot;
  if (!draftId || !snapshot) return;

  if (canEditField('title')) {
    draft.title = snapshot.title;
  }
  if (canEditField('description')) {
    draft.description = snapshot.description;
  }

  validationError.value = '';
  setPolishState(draftId, {
    undoSnapshot: null,
    error: '',
  });
};

const removeDraftAt = (idx) => {
  if (props.submitting || localDrafts.value.length <= 1) return;
  validationError.value = '';
  const [removed] = localDrafts.value.splice(idx, 1);
  if (removed?.draft_id) {
    clearPolishState(removed.draft_id);
  }
  if (activeStep.value > localDrafts.value.length) {
    activeStep.value = localDrafts.value.length;
  }
  if (editingStepIndex.value === idx) {
    editingStepIndex.value = -1;
  } else if (editingStepIndex.value > idx) {
    editingStepIndex.value -= 1;
  }
  if (modalDraftIndex.value >= localDrafts.value.length) {
    modalDraftIndex.value = Math.max(0, localDrafts.value.length - 1);
  }
};

const removeModalDraft = () => {
  if (localDrafts.value.length <= 1) return;
  removeDraftAt(modalDraftIndex.value);
};

const goPrevStep = () => {
  if (activeStep.value > 1) {
    activeStep.value -= 1;
  }
};

const goNextStep = () => {
  if (activeStep.value < localDrafts.value.length) {
    activeStep.value += 1;
  }
};

const openModalForIndex = (idx) => {
  const clampedIdx = Math.min(Math.max(0, idx), Math.max(0, localDrafts.value.length - 1));
  modalDraftIndex.value = clampedIdx;
  isModalOpen.value = true;
};

const closeModal = () => {
  isModalOpen.value = false;
};

const handleWindowKeydown = (event) => {
  if (event.key === 'Escape' && isModalOpen.value && !props.submitting) {
    closeModal();
  }
};

watch(isModalOpen, (open) => {
  if (typeof window === 'undefined') return;
  if (open) {
    window.addEventListener('keydown', handleWindowKeydown);
  } else {
    window.removeEventListener('keydown', handleWindowKeydown);
  }
});

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleWindowKeydown);
  }
});

const validateAllDrafts = () => {
  if (localDrafts.value.length === 0) {
    validationError.value = '至少需要保留一张有效工单草稿。';
    return false;
  }
  const multi = localDrafts.value.length > 1;
  for (let i = 0; i < localDrafts.value.length; i += 1) {
    const d = localDrafts.value[i];
    const title = String(d.title || '').trim();
    const desc = String(d.description || '').trim();
    const prefix = multi ? `第 ${i + 1} 张工单：` : '';

    let err = '';
    if (!title) {
      err = `${prefix}请输入工单标题。`;
    } else if (title.length > 200) {
      err = `${prefix}工单标题不能超过 200 个字符。`;
    } else if (!desc) {
      err = `${prefix}请输入工单详细描述。`;
    } else if (!String(d.department || '').trim()) {
      err = `${prefix}请选择受理部门。`;
    } else if (!String(d.ticket_type || '').trim()) {
      err = `${prefix}请选择工单类型。`;
    } else if (!String(d.priority || '').trim()) {
      err = `${prefix}请选择优先级。`;
    }

    if (err) {
      validationError.value = err;
      if (multi) {
        activeStep.value = i + 1;
        editingStepIndex.value = i;
        modalDraftIndex.value = i;
      } else {
        isSingleEditing.value = true;
      }
      return false;
    }
  }
  validationError.value = '';
  return true;
};

const buildOutboundDrafts = () =>
  localDrafts.value.map((d, idx) => ({
    draft_id: String(d.draft_id || `draft_${idx + 1}`).trim() || `draft_${idx + 1}`,
    title: String(d.title || '').trim(),
    description: String(d.description || '').trim(),
    department: String(d.department || '').trim().toUpperCase(),
    ticket_type: String(d.ticket_type || '').trim().toUpperCase(),
    priority: String(d.priority || '').trim().toUpperCase(),
    requires_approval: Boolean(d.requires_approval),
  }));

const handleConfirmSubmit = () => {
  if (props.submitting || isFinalized.value) return;
  if (!validateAllDrafts()) return;

  const isEdited = hasDraftEdits.value;
  emit('submit', {
    action: isEdited ? 'edit' : 'confirm',
    drafts: isEdited ? buildOutboundDrafts() : null,
    comment: commentText.value.trim(),
  });
};

const handleCancelSubmit = () => {
  if (props.submitting || isFinalized.value) return;
  validationError.value = '';
  clearAllPolishStates();
  emit('submit', {
    action: 'cancel',
    drafts: null,
    comment: commentText.value.trim(),
  });
};

const goToTickets = () => {
  if (router) {
    router.push('/tickets');
  }
};
</script>

