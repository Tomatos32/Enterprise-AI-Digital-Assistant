<template>
  <div class="h-full flex-1 flex flex-col bg-bg-main overflow-y-auto p-4 sm:p-6 lg:p-8 transition-colors duration-180">
    <div class="max-w-6xl w-full mx-auto space-y-6 pb-10">
      <!-- Top Header & Actions -->
      <header class="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-5 border-b border-border-subtle">
        <div class="flex items-start sm:items-center gap-3">
          <div class="w-10 h-10 rounded-xl bg-bg-surface border border-border-card flex items-center justify-center text-text-main shrink-0">
            <ListTodo class="w-5 h-5" />
          </div>
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <h1 class="text-base sm:text-lg font-semibold text-text-main tracking-tight">知识库运维</h1>
              <span class="px-2 py-0.5 rounded-md text-[10px] font-medium bg-bg-surface text-text-secondary border border-border-subtle inline-flex items-center gap-1">
                <ShieldCheck class="w-3 h-3" />
                <span>管理员</span>
              </span>
              <StatusMark
                :status="qdrantHealthStatus"
                :label="qdrantHealthLabel"
              />
            </div>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <FuseButton
            variant="secondary"
            size="md"
            :loading="isRefreshing"
            :disabled="isUploading || isSyncing"
            @click="refreshAllData"
          >
            <span class="inline-flex items-center gap-1.5">
              <RefreshCw class="w-3.5 h-3.5 text-text-secondary" :class="{ 'animate-spin': isRefreshing }" />
              <span>{{ isRefreshing ? '刷新中' : '刷新' }}</span>
            </span>
          </FuseButton>

          <router-link
            to="/knowledge"
            class="btn-secondary px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <BookOpen class="w-3.5 h-3.5 text-text-secondary" />
            <span>制度库</span>
          </router-link>

          <router-link
            to="/"
            class="btn-secondary px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <MessageSquare class="w-3.5 h-3.5 text-text-secondary" />
            <span>返回对话</span>
          </router-link>
        </div>
      </header>

      <!-- Feedback Banner -->
      <transition name="banner-slide">
        <div
          v-if="feedback.message"
          role="status"
          class="px-4 py-3 rounded-xl border flex items-start justify-between gap-3 text-xs bg-bg-surface"
          :class="feedbackBannerClass"
        >
          <div class="flex items-start gap-2.5">
            <CheckCircle2 v-if="feedback.type === 'success'" class="w-4 h-4 text-status-success shrink-0 mt-0.5" />
            <span
              v-else
              class="w-2 h-2 rounded-full shrink-0 mt-1.5"
              :class="feedback.type === 'warning' ? 'bg-status-approval' : 'bg-status-danger'"
            ></span>
            <span class="leading-relaxed font-medium">{{ feedback.message }}</span>
          </div>
          <button
            type="button"
            @click="feedback.message = ''"
            class="p-1 rounded-md text-text-secondary hover:text-text-main hover:bg-bg-hover cursor-pointer shrink-0 transition-colors duration-150"
            title="关闭提示"
          >
            <X class="w-3.5 h-3.5" />
          </button>
        </div>
      </transition>

      <!-- Section 1: Knowledge Base Vector Telemetry Overview -->
      <section class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <!-- Card A: Qdrant Mode -->
        <div class="rounded-xl bg-bg-card border border-border-card p-4 sm:p-5 space-y-2">
          <div class="flex items-center justify-between">
            <span class="text-[11px] font-medium text-text-muted">向量底座</span>
            <Database class="w-4 h-4 text-text-muted" />
          </div>
          <div class="text-sm font-semibold text-text-main truncate">{{ qdrantModeText }}</div>
          <div class="text-[11px] text-text-secondary truncate font-mono" :title="kbStatus.storage_location">
            {{ kbStatus.collection_name || 'enterprise_knowledge' }} · {{ kbStatus.storage_location || '本地' }}
          </div>
        </div>

        <!-- Card B: Vector Points -->
        <div class="rounded-xl bg-bg-card border border-border-card p-4 sm:p-5 space-y-2">
          <div class="flex items-center justify-between">
            <span class="text-[11px] font-medium text-text-muted">切片数</span>
            <Layers class="w-4 h-4 text-text-muted" />
          </div>
          <div class="flex items-baseline gap-2">
            <span class="text-xl font-semibold text-text-main font-mono tabular-nums">
              {{ Number(kbStatus.points_count || 0).toLocaleString() }}
            </span>
            <span class="text-[11px] text-status-success font-medium">
              {{ kbStatus.collection_exists ? '已就绪' : '待构建' }}
            </span>
          </div>
          <div class="text-[11px] text-text-muted">
            Dense + BM25
          </div>
        </div>

        <!-- Card C: Embedding Engine & Dimension -->
        <div class="rounded-xl bg-bg-card border border-border-card p-4 sm:p-5 space-y-2">
          <div class="flex items-center justify-between">
            <span class="text-[11px] font-medium text-text-muted">维度 / 引擎</span>
            <Cpu class="w-4 h-4 text-text-muted" />
          </div>
          <div class="text-sm font-semibold text-text-main font-mono tabular-nums">
            {{ kbStatus.vector_size || 1024 }}D · {{ embeddingEngineName }}
          </div>
          <div class="text-[11px] text-text-secondary truncate font-mono" :title="embeddingModelName">
            {{ embeddingModelName }}
          </div>
        </div>

        <!-- Card D: Documents Count -->
        <div class="rounded-xl bg-bg-card border border-border-card p-4 sm:p-5 space-y-2">
          <div class="flex items-center justify-between">
            <span class="text-[11px] font-medium text-text-muted">文档数</span>
            <FolderOpen class="w-4 h-4 text-text-muted" />
          </div>
          <div class="flex items-baseline gap-2">
            <span class="text-xl font-semibold text-text-main font-mono tabular-nums">
              {{ kbStatus.total_documents_count || docsInventory.total_count || 0 }}
            </span>
          </div>
          <div class="text-[11px] text-text-muted tabular-nums">
            内置 {{ kbStatus.sample_kb_file_count || 0 }} · 上传 {{ kbStatus.uploaded_file_count || 0 }}
          </div>
        </div>
      </section>

      <!-- Section 2 & 3: Upload Zone + Sync Operations -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <!-- Left 7 Cols: Drag & Drop Multi-Format Upload & Mode Toggle -->
        <section class="lg:col-span-7 rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-5">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
                <Upload class="w-4 h-4" />
              </div>
              <div>
                <h2 class="text-sm font-semibold text-text-main">文档上传</h2>
                <p class="text-[11px] text-text-muted">.md .pdf .docx .xlsx .txt · ≤20MB</p>
              </div>
            </div>

            <div class="flex items-center gap-1.5">
              <RubberSegment
                v-model="uploadMode"
                :options="uploadModeOptions"
              />
              <WarmTooltip
                :content="uploadMode === 'async' ? '优先 Celery，离线降级后台执行' : '即时解析并刷新索引'"
                position="top"
              >
                <span class="w-6 h-6 rounded-md inline-flex items-center justify-center text-text-muted hover:text-text-main cursor-help">
                  <Info class="w-3.5 h-3.5" />
                </span>
              </WarmTooltip>
            </div>
          </div>

          <!-- Dropzone Area -->
          <div
            @dragover.prevent="isDragOver = true"
            @dragleave.prevent="isDragOver = false"
            @drop.prevent="handleFileDrop"
            @click="triggerFilePicker"
            class="relative rounded-xl border border-dashed p-6 sm:p-7 text-center transition-colors duration-150 cursor-pointer"
            :class="
              isDragOver
                ? 'border-border-focus bg-bg-hover'
                : 'border-border-card bg-bg-surface hover:border-border-strong'
            "
          >
            <input
              ref="fileInputRef"
              type="file"
              multiple
              accept=".md,.pdf,.docx,.xlsx,.xls,.txt"
              class="hidden"
              @change="handleFileSelected"
            />
            <div class="flex flex-col items-center gap-2.5">
              <div
                class="w-10 h-10 rounded-xl flex items-center justify-center border transition-colors duration-150"
                :class="
                  isDragOver
                    ? 'bg-action-primary text-action-primary-fg border-action-primary'
                    : 'bg-bg-card text-text-main border-border-card'
                "
              >
                <Upload class="w-4 h-4" />
              </div>
              <div class="space-y-1">
                <p class="text-xs sm:text-sm font-medium text-text-main">
                  拖拽或点击上传文件
                </p>
              </div>
            </div>
          </div>

          <!-- Category Selector -->
          <div class="space-y-2">
            <div class="flex items-center justify-between">
              <label class="text-xs font-semibold text-text-main">分类</label>
            </div>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="cat in categoryOptions"
                :key="cat.value"
                type="button"
                @click="selectedCategory = cat.value"
                class="btn-pressable px-2.5 py-1 rounded-md text-[11px] font-medium border cursor-pointer"
                :class="
                  selectedCategory === cat.value
                    ? 'bg-action-primary text-action-primary-fg border-action-primary'
                    : 'bg-bg-surface text-text-secondary border-border-subtle hover:text-text-main hover:border-border-card'
                "
              >
                {{ cat.label }}
              </button>
            </div>
          </div>

          <!-- Queued Files Preview -->
          <div v-if="queuedFiles.length > 0" class="space-y-2">
            <div class="flex items-center justify-between text-xs">
              <span class="font-semibold text-text-main">待上传 ({{ queuedFiles.length }})</span>
              <button
                type="button"
                @click="queuedFiles = []"
                class="text-[11px] text-text-muted hover:text-status-danger cursor-pointer transition-colors duration-150"
              >
                清空
              </button>
            </div>
            <div class="space-y-1.5 max-h-40 overflow-y-auto pr-1">
              <div
                v-for="(item, idx) in queuedFiles"
                :key="item.key"
                class="px-3 py-2 rounded-lg bg-bg-surface border border-border-subtle flex items-center justify-between gap-2 text-xs"
              >
                <div class="flex items-center gap-2.5 min-w-0">
                  <component :is="resolveFormatIcon(item.ext)" class="w-4 h-4 text-text-secondary shrink-0" />
                  <span class="font-medium text-text-main truncate">{{ item.file.name }}</span>
                  <span class="text-[10px] font-mono tabular-nums text-text-muted shrink-0">{{ formatBytes(item.file.size) }}</span>
                </div>
                <button
                  type="button"
                  @click="removeQueuedFile(idx)"
                  class="p-1 rounded-md text-text-muted hover:text-status-danger cursor-pointer shrink-0 transition-colors duration-150"
                  title="移出队列"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>

          <!-- Submit Action Footer -->
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-2 border-t border-border-subtle">
            <div class="text-[11px] text-text-muted flex items-center gap-1.5">
              <Zap v-if="uploadMode === 'sync'" class="w-3.5 h-3.5 text-text-secondary shrink-0" />
              <Clock v-else class="w-3.5 h-3.5 text-text-secondary shrink-0" />
              <span>
                {{ uploadMode === 'sync' ? '同步入库' : '后台异步队列' }}
              </span>
            </div>

            <FuseButton
              variant="primary"
              size="lg"
              :loading="isUploading"
              :disabled="queuedFiles.length === 0 || isSyncing"
              @click="submitUploadQueue"
            >
              <span class="inline-flex items-center gap-1.5">
                <Upload class="w-3.5 h-3.5" />
                <span>
                  {{
                    isUploading
                      ? '提交中'
                      : uploadMode === 'async'
                        ? '提交异步'
                        : '上传入库'
                  }}
                </span>
              </span>
            </FuseButton>
          </div>
        </section>

        <!-- Right 5 Cols: Full / Incremental Sync Control Card -->
        <section class="lg:col-span-5 rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 flex flex-col justify-between space-y-5">
          <div class="space-y-4">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
                <RefreshCw class="w-4 h-4" />
              </div>
              <div>
                <h2 class="text-sm font-semibold text-text-main">索引同步</h2>
              </div>
            </div>

            <!-- Incremental Sync Block -->
            <div class="p-4 rounded-lg bg-bg-surface border border-border-subtle space-y-3">
              <div>
                <h3 class="text-xs font-semibold text-text-main">增量同步</h3>
                <p class="text-[11px] text-text-muted mt-0.5">
                  幂等写入新增切片
                </p>
              </div>

              <div v-if="confirmSyncMode !== 'incremental'">
                <FuseButton
                  variant="secondary"
                  size="md"
                  :loading="isSyncing && activeSyncRecreate === false"
                  :disabled="isSyncing || isUploading"
                  customClass="w-full"
                  @click="confirmSyncMode = 'incremental'"
                >
                  <span class="inline-flex items-center gap-1.5">
                    <RefreshCw class="w-3.5 h-3.5 text-text-secondary" />
                    <span>执行同步</span>
                  </span>
                </FuseButton>
              </div>

              <div
                v-else
                class="p-2.5 rounded-lg bg-bg-card border border-border-strong flex items-center justify-between gap-2"
              >
                <span class="text-[11px] font-medium text-text-main">
                  确认执行增量同步？
                </span>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    :disabled="isSyncing"
                    @click="executeKnowledgeSync(false)"
                    class="btn-primary px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer disabled:opacity-50"
                  >
                    确认
                  </button>
                  <button
                    type="button"
                    @click="confirmSyncMode = ''"
                    class="px-2 py-1 rounded-md text-[11px] text-text-secondary hover:text-text-main cursor-pointer"
                  >
                    取消
                  </button>
                </div>
              </div>
            </div>

            <!-- Recreate Rebuild Block (Hold-to-Confirm Protection) -->
            <div class="p-4 rounded-lg bg-bg-surface border border-status-danger/30 space-y-3">
              <div>
                <h3 class="text-xs font-semibold text-status-danger flex items-center gap-1.5">
                  <RotateCcw class="w-3.5 h-3.5" />
                  <span>全量重建</span>
                </h3>
                <p class="text-[11px] text-text-muted mt-0.5">
                  清空集合并全量重建
                </p>
              </div>

              <HoldButton
                label="长按重建"
                holding-label="继续按住..."
                hint="长按 0.85s 全量重建"
                variant="danger"
                size="md"
                :loading="isSyncing && activeSyncRecreate === true"
                :disabled="isSyncing || isUploading"
                class="w-full"
                @confirm="executeKnowledgeSync(true)"
              >
                <template #icon>
                  <RotateCcw class="w-3.5 h-3.5" />
                </template>
              </HoldButton>
            </div>
          </div>

          <!-- Latest Sync Summary -->
          <div
            v-if="lastSyncReport"
            class="p-3.5 rounded-lg bg-bg-surface border border-border-card space-y-1.5 text-[11px]"
          >
            <div class="flex items-center justify-between font-semibold text-status-success">
              <span>最近同步</span>
              <span class="font-mono tabular-nums">{{ lastSyncReport.elapsed_seconds ?? 0 }}s</span>
            </div>
            <div class="text-text-secondary tabular-nums">
              切片 <span class="font-mono font-semibold text-text-main">{{ lastSyncReport.chunks_indexed ?? 0 }}</span> ·
              重建 <span class="font-mono font-semibold text-text-main">{{ lastSyncReport.uploaded_reindexed_files ?? 0 }}</span> ·
              点位 <span class="font-mono font-semibold text-text-main">{{ lastSyncReport.qdrant_info?.points_count ?? 0 }}</span>
            </div>
          </div>
        </section>
      </div>

      <!-- Section 4: Real-Time Task Progress Tracking List -->
      <section class="rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-4">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="flex items-center gap-2.5">
            <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
              <Clock class="w-4 h-4" />
            </div>
            <div class="flex items-center gap-2">
              <h2 class="text-sm font-semibold text-text-main">入库任务</h2>
              <StatusMark
                v-if="activeTaskCount > 0"
                status="running"
                :label="`轮询中 (${activeTaskCount})`"
              />
              <StatusMark
                v-else
                status="idle"
                label="空闲"
              />
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
            <button
              v-for="tab in taskFilterTabs"
              :key="tab.value"
              type="button"
              @click="taskFilter = tab.value"
              class="btn-pressable px-2.5 py-1 rounded-md border font-medium cursor-pointer tabular-nums"
              :class="
                taskFilter === tab.value
                  ? 'bg-action-primary text-action-primary-fg border-action-primary'
                  : 'bg-bg-surface text-text-secondary border-border-subtle hover:text-text-main hover:border-border-card'
              "
            >
              {{ tab.label }} ({{ tab.count }})
            </button>
          </div>
        </div>

        <div v-if="filteredTasks.length === 0" class="py-10 text-center text-xs text-text-muted border border-dashed border-border-subtle rounded-xl">
          暂无任务
        </div>

        <div v-else class="space-y-3">
          <div
            v-for="task in filteredTasks"
            :key="task.task_id"
            class="p-4 rounded-xl bg-bg-surface border border-border-subtle space-y-3"
          >
            <!-- Task Top Row -->
            <div class="flex flex-col md:flex-row md:items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2 min-w-0">
                <StatusMark :status="mapTaskStatusToMark(task.status)" />
                <span class="text-xs sm:text-sm font-semibold text-text-main truncate">
                  {{ task.filename || task.task_id }}
                </span>
                <span class="px-2 py-0.5 rounded-md text-[10px] font-mono bg-bg-card border border-border-subtle text-text-secondary">
                  {{ task.task_id }}
                </span>
                <span
                  v-if="task.category"
                  class="px-2 py-0.5 rounded-md text-[10px] font-medium bg-bg-card text-text-main border border-border-card"
                >
                  {{ task.category }}
                </span>
                <span class="px-2 py-0.5 rounded-md text-[10px] font-medium bg-bg-card border border-border-subtle text-text-muted">
                  {{ formatExecutionMode(task.execution_mode) }}
                </span>
              </div>

              <div class="flex items-center gap-3 text-[11px] text-text-muted shrink-0">
                <strong class="text-text-secondary font-medium">{{ task.uploader || 'admin' }}</strong>
                <span class="font-mono tabular-nums">{{ formatTime(task.updated_at || task.created_at) }}</span>
              </div>
            </div>

            <!-- Progress Bar & Message -->
            <div class="space-y-1.5">
              <div class="flex items-center justify-between text-[11px]">
                <span class="text-text-secondary font-medium">{{ task.message || task.stage_label || '处理中' }}</span>
                <span class="font-mono tabular-nums font-semibold text-text-main">{{ task.progress?.current ?? 0 }}%</span>
              </div>
              <div class="w-full h-1.5 rounded-full bg-bg-card border border-border-subtle overflow-hidden">
                <div
                  class="h-full rounded-full transition-[width] duration-300"
                  :class="progressBarColor(task.status)"
                  :style="{ width: `${Math.min(100, Math.max(0, task.progress?.current ?? 0))}%` }"
                ></div>
              </div>
              <p
                v-if="task.fallback_reason"
                class="text-[11px] text-status-approval flex items-center gap-1"
              >
                <Info class="w-3 h-3 shrink-0" />
                <span>{{ task.fallback_reason }}</span>
              </p>
              <p
                v-if="task.error"
                class="text-[11px] text-status-danger font-medium"
              >
                异常: {{ task.error }}
              </p>
            </div>

            <!-- 5-Stage Pipeline Steps with StatusMark -->
            <div class="grid grid-cols-2 sm:grid-cols-5 gap-2 pt-1">
              <div
                v-for="step in resolveTaskSteps(task)"
                :key="step.key"
                class="px-2.5 py-1.5 rounded-lg bg-bg-card border border-border-subtle flex items-center justify-between gap-1.5"
              >
                <StatusMark :status="step.status" :label="step.label" size="sm" />
                <Check v-if="step.status === 'success'" class="w-3 h-3 text-status-success shrink-0" />
              </div>
            </div>

            <!-- Result Telemetry Chips -->
            <div
              v-if="task.result && task.status === 'SUCCESS'"
              class="flex flex-wrap items-center gap-2 pt-1 text-[11px] text-text-secondary"
            >
              <span
                v-if="task.result.chunks_indexed !== undefined"
                class="px-2 py-0.5 rounded-md bg-bg-card text-status-success border border-border-subtle font-mono tabular-nums"
              >
                切片 {{ task.result.chunks_indexed }}
              </span>
              <span
                v-if="task.size_bytes || task.result.size_bytes"
                class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle font-mono tabular-nums"
              >
                {{ formatBytes(task.size_bytes || task.result.size_bytes) }}
              </span>
            </div>
          </div>
        </div>
      </section>

      <!-- Section 5: Indexed Documents Inventory Table -->
      <section class="rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-4">
        <div class="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div class="flex items-center gap-2.5">
            <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
              <FileText class="w-4 h-4" />
            </div>
            <div>
              <h2 class="text-sm font-semibold text-text-main">文档台账</h2>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <div class="relative">
              <Search class="w-3.5 h-3.5 text-text-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model.trim="docSearchQuery"
                type="text"
                placeholder="搜索文件名或分类..."
                class="pl-8 pr-3 py-1.5 rounded-lg bg-bg-input border border-border-card text-xs text-text-main placeholder:text-text-muted focus:outline-none focus:border-border-focus w-48 sm:w-56 transition-colors duration-150"
              />
            </div>

            <div class="flex items-center gap-1">
              <button
                v-for="src in docSourceTabs"
                :key="src.value"
                type="button"
                @click="docSourceFilter = src.value"
                class="btn-pressable px-2.5 py-1 rounded-md text-[11px] font-medium border cursor-pointer"
                :class="
                  docSourceFilter === src.value
                    ? 'bg-action-primary text-action-primary-fg border-action-primary'
                    : 'bg-bg-surface text-text-secondary border-border-subtle hover:text-text-main hover:border-border-card'
                "
              >
                {{ src.label }}
              </button>
            </div>
          </div>
        </div>

        <div class="overflow-x-auto rounded-lg border border-border-subtle">
          <table class="w-full text-left border-collapse text-xs">
            <thead>
              <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                <th class="py-2.5 px-3.5 font-semibold">文档</th>
                <th class="py-2.5 px-3 font-semibold">来源</th>
                <th class="py-2.5 px-3 font-semibold">分类</th>
                <th class="py-2.5 px-3 font-semibold">格式 / 体积</th>
                <th class="py-2.5 px-3 font-semibold">切片 / 方式</th>
                <th class="py-2.5 px-3 font-semibold">状态</th>
                <th class="py-2.5 px-3 font-semibold">更新</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-border-subtle">
              <tr v-if="filteredDocuments.length === 0">
                <td colspan="7" class="py-8 text-center text-text-muted">
                  暂无文档
                </td>
              </tr>
              <tr
                v-for="doc in filteredDocuments"
                :key="`${doc.source_type}-${doc.relative_path}`"
                class="hover:bg-bg-hover/60 transition-colors duration-150"
              >
                <td class="py-2.5 px-3.5">
                  <div class="flex items-center gap-2 min-w-[180px]">
                    <component :is="resolveFormatIcon(doc.format)" class="w-4 h-4 text-text-secondary shrink-0" />
                    <div class="min-w-0">
                      <div class="font-semibold text-text-main truncate max-w-[260px]" :title="doc.filename">
                        {{ doc.filename }}
                      </div>
                      <div class="text-[10px] text-text-muted font-mono truncate max-w-[260px]">
                        {{ doc.relative_path }}
                      </div>
                    </div>
                  </div>
                </td>
                <td class="py-2.5 px-3 whitespace-nowrap">
                  <span class="px-2 py-0.5 rounded-md text-[10px] font-medium bg-bg-surface border border-border-subtle text-text-secondary">
                    {{ doc.source_type === 'uploaded' ? '上传' : '内置' }}
                  </span>
                </td>
                <td class="py-2.5 px-3 whitespace-nowrap">
                  <span class="px-2 py-0.5 rounded-md text-[10px] font-mono bg-bg-surface border border-border-subtle text-text-main">
                    {{ doc.category || 'GENERAL' }}
                  </span>
                </td>
                <td class="py-2.5 px-3 whitespace-nowrap font-mono tabular-nums text-[11px] text-text-secondary">
                  .{{ doc.format }} · {{ formatBytes(doc.size_bytes) }}
                </td>
                <td class="py-2.5 px-3 whitespace-nowrap text-[11px] text-text-secondary tabular-nums">
                  <span v-if="doc.chunks_indexed !== null && doc.chunks_indexed !== undefined" class="font-mono font-semibold text-text-main">
                    {{ doc.chunks_indexed }} 片
                  </span>
                  <span v-else class="text-text-muted">基线</span>
                  <span class="text-text-muted"> · {{ formatExecutionMode(doc.execution_mode) }}</span>
                </td>
                <td class="py-2.5 px-3 whitespace-nowrap">
                  <StatusMark :status="doc.status === 'FAILED' ? 'danger' : 'success'" :label="doc.status || 'INDEXED'" size="sm" />
                </td>
                <td class="py-2.5 px-3 whitespace-nowrap font-mono tabular-nums text-[11px] text-text-muted">
                  {{ formatTime(doc.updated_at) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue';
import { useRouter } from 'vue-router';
import {
  ListTodo,
  ShieldCheck,
  RefreshCw,
  BookOpen,
  MessageSquare,
  CheckCircle2,
  X,
  Database,
  Layers,
  Cpu,
  FolderOpen,
  Upload,
  FileText,
  FileSpreadsheet,
  File,
  Trash2,
  Zap,
  Clock,
  Check,
  Search,
  RotateCcw,
  Info,
} from 'lucide-vue-next';
import { useAuthStore } from '../stores/authStore';
import FuseButton from '../components/ui/FuseButton.vue';
import HoldButton from '../components/ui/HoldButton.vue';
import RubberSegment from '../components/ui/RubberSegment.vue';
import StatusMark from '../components/ui/StatusMark.vue';
import WarmTooltip from '../components/ui/WarmTooltip.vue';

const ALLOWED_EXTENSIONS = ['.md', '.pdf', '.docx', '.xlsx', '.xls', '.txt'];
const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
const ACTIVE_STATUSES = new Set(['PENDING', 'PROGRESS', 'STARTED', 'RETRY']);

const router = useRouter();
const authStore = useAuthStore();

const fileInputRef = ref(null);
const isDragOver = ref(false);
const isRefreshing = ref(false);
const isUploading = ref(false);
const isSyncing = ref(false);
const activeSyncRecreate = ref(false);
const confirmSyncMode = ref('');

const uploadMode = ref('async');
const selectedCategory = ref('AUTO');
const queuedFiles = ref([]);
const taskFilter = ref('ALL');
const docSourceFilter = ref('ALL');
const docSearchQuery = ref('');

const kbStatus = reactive({
  status: 'healthy',
  client_mode: 'local_storage',
  storage_location: '',
  collection_name: 'enterprise_knowledge',
  collection_exists: true,
  points_count: 0,
  vector_size: 1024,
  embedding_engine: null,
  sample_kb_file_count: 0,
  uploaded_file_count: 0,
  total_documents_count: 0,
});

const docsInventory = reactive({
  documents: [],
  total_count: 0,
  builtin_count: 0,
  uploaded_count: 0,
  category_breakdown: {},
});

const taskList = ref([]);
const lastSyncReport = ref(null);

const feedback = reactive({
  type: 'success',
  message: '',
});

let pollTimer = null;

const uploadModeOptions = [
  { value: 'sync', label: '同步', icon: Zap },
  { value: 'async', label: '异步', icon: Clock },
];

const categoryOptions = [
  { value: 'AUTO', label: '自动' },
  { value: 'HR', label: 'HR' },
  { value: 'PROCUREMENT', label: '采购' },
  { value: 'FINANCE', label: '财务' },
  { value: 'IT', label: 'IT' },
  { value: 'SECURITY', label: '安全' },
  { value: 'CS', label: '客服' },
  { value: 'GENERAL', label: '通用' },
];

const docSourceTabs = [
  { value: 'ALL', label: '全部' },
  { value: 'uploaded', label: '上传' },
  { value: 'builtin', label: '内置' },
];

const qdrantHealthStatus = computed(() => {
  if (isRefreshing.value) return 'running';
  if (kbStatus.status === 'healthy') return 'success';
  return 'warning';
});

const qdrantHealthLabel = computed(() => {
  const modeLabel = qdrantModeText.value;
  return `${modeLabel} · ${Number(kbStatus.points_count || 0)} 切片`;
});

const qdrantModeText = computed(() => {
  const mode = kbStatus.client_mode;
  if (mode === 'remote_server') return '远程 Qdrant';
  if (mode === 'local_storage') return '本地 Qdrant';
  if (mode === 'in_memory') return '内存模式';
  return mode || '本地底座';
});

const embeddingEngineName = computed(() => {
  const eng = kbStatus.embedding_engine || {};
  return eng.provider || 'local_semantic';
});

const embeddingModelName = computed(() => {
  const eng = kbStatus.embedding_engine || {};
  return eng.model || 'local-semantic-ngram-v1';
});

const feedbackBannerClass = computed(() => {
  if (feedback.type === 'success') {
    return 'border-border-strong text-text-main';
  }
  if (feedback.type === 'warning') {
    return 'border-status-approval/40 text-status-approval';
  }
  return 'border-status-danger/40 text-status-danger';
});

const activeTasks = computed(() => {
  return taskList.value.filter((t) => ACTIVE_STATUSES.has(String(t.status || '').toUpperCase()));
});

const activeTaskCount = computed(() => activeTasks.value.length);

const taskFilterTabs = computed(() => {
  const all = taskList.value;
  const running = all.filter((t) => ACTIVE_STATUSES.has(String(t.status || '').toUpperCase())).length;
  const completed = all.filter((t) => t.status === 'SUCCESS').length;
  const failed = all.filter((t) => t.status === 'FAILURE').length;
  return [
    { value: 'ALL', label: '全部', count: all.length },
    { value: 'RUNNING', label: '运行中', count: running },
    { value: 'SUCCESS', label: '已完成', count: completed },
    { value: 'FAILURE', label: '失败', count: failed },
  ];
});

const filteredTasks = computed(() => {
  if (taskFilter.value === 'ALL') return taskList.value;
  if (taskFilter.value === 'RUNNING') {
    return taskList.value.filter((t) => ACTIVE_STATUSES.has(String(t.status || '').toUpperCase()));
  }
  return taskList.value.filter((t) => t.status === taskFilter.value);
});

const filteredDocuments = computed(() => {
  const q = docSearchQuery.value.toLowerCase();
  return (docsInventory.documents || []).filter((doc) => {
    if (docSourceFilter.value !== 'ALL' && doc.source_type !== docSourceFilter.value) {
      return false;
    }
    if (!q) return true;
    const nameMatch = String(doc.filename || '').toLowerCase().includes(q);
    const catMatch = String(doc.category || '').toLowerCase().includes(q);
    const pathMatch = String(doc.relative_path || '').toLowerCase().includes(q);
    return nameMatch || catMatch || pathMatch;
  });
});

const showFeedback = (type, message) => {
  feedback.type = type;
  feedback.message = message;
};

const handleAuthFailure = (status, message) => {
  if (status === 401) {
    authStore.handleUnauthorized();
    router.replace({ path: '/login', query: { redirect: '/admin/tasks' } });
    return true;
  }
  if (status === 403) {
    authStore.setPermissionNotice(message || '仅限系统管理员访问');
    router.replace('/');
    return true;
  }
  return false;
};

const fetchKnowledgeStatus = async () => {
  const resp = await fetch('/api/v1/knowledge/status', {
    headers: authStore.getAuthHeaders(),
  });
  const json = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (handleAuthFailure(resp.status, json.message)) return;
    throw new Error(json.message || '读取状态失败');
  }
  if (json.data) {
    Object.assign(kbStatus, json.data);
  }
};

const fetchDocumentsInventory = async () => {
  const resp = await fetch('/api/v1/knowledge/documents', {
    headers: authStore.getAuthHeaders(),
  });
  const json = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (handleAuthFailure(resp.status, json.message)) return;
    throw new Error(json.message || '读取文档清单失败');
  }
  if (json.data) {
    docsInventory.documents = json.data.documents || [];
    docsInventory.total_count = json.data.total_count || 0;
    docsInventory.builtin_count = json.data.builtin_count || 0;
    docsInventory.uploaded_count = json.data.uploaded_count || 0;
    docsInventory.category_breakdown = json.data.category_breakdown || {};
  }
};

const fetchTaskList = async () => {
  const resp = await fetch('/api/v1/tasks?limit=30', {
    headers: authStore.getAuthHeaders(),
  });
  const json = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (handleAuthFailure(resp.status, json.message)) return;
    throw new Error(json.message || '读取任务列表失败');
  }
  if (json.data && Array.isArray(json.data.tasks)) {
    taskList.value = json.data.tasks;
    ensurePollingLoop();
  }
};

const refreshAllData = async () => {
  isRefreshing.value = true;
  try {
    await Promise.all([fetchKnowledgeStatus(), fetchDocumentsInventory(), fetchTaskList()]);
  } catch (err) {
    showFeedback('error', err.message || '加载失败');
  } finally {
    isRefreshing.value = false;
  }
};

const validateAndQueueFiles = (fileList) => {
  if (!fileList || fileList.length === 0) return;
  const rejected = [];
  const existingKeys = new Set(queuedFiles.value.map((q) => q.key));

  for (const file of fileList) {
    const dotIdx = file.name.lastIndexOf('.');
    const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : '';
    if (!ALLOWED_EXTENSIONS.includes(ext)) {
      rejected.push(`${file.name}（不支持 ${ext || '未知'}）`);
      continue;
    }
    if (file.size <= 0) {
      rejected.push(`${file.name}（空文件）`);
      continue;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      rejected.push(`${file.name}（>20MB）`);
      continue;
    }
    const key = `${file.name}-${file.size}-${file.lastModified}`;
    if (!existingKeys.has(key)) {
      queuedFiles.value.push({
        key,
        file,
        ext: ext.replace(/^\./, ''),
      });
      existingKeys.add(key);
    }
  }

  if (rejected.length > 0) {
    showFeedback('error', `已拦截: ${rejected.join('；')}`);
  }
};

const triggerFilePicker = () => {
  fileInputRef.value?.click();
};

const handleFileSelected = (event) => {
  const files = Array.from(event.target?.files || []);
  validateAndQueueFiles(files);
  if (event.target) {
    event.target.value = '';
  }
};

const handleFileDrop = (event) => {
  isDragOver.value = false;
  const files = Array.from(event.dataTransfer?.files || []);
  validateAndQueueFiles(files);
};

const removeQueuedFile = (index) => {
  queuedFiles.value.splice(index, 1);
};

const upsertTaskInList = (taskPayload) => {
  if (!taskPayload || !taskPayload.task_id) return;
  const idx = taskList.value.findIndex((item) => item.task_id === taskPayload.task_id);
  if (idx >= 0) {
    taskList.value[idx] = { ...taskList.value[idx], ...taskPayload };
  } else {
    taskList.value.unshift(taskPayload);
  }
};

const pollSingleTaskStatus = async (taskId) => {
  try {
    const resp = await fetch(`/api/v1/tasks/${encodeURIComponent(taskId)}/status`, {
      headers: authStore.getAuthHeaders(),
    });
    const json = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      handleAuthFailure(resp.status, json.message);
      return null;
    }
    if (json.data) {
      upsertTaskInList(json.data);
      return json.data;
    }
  } catch {
    // 静默忽略单次轮询网络波动
  }
  return null;
};

const stopPollingLoop = () => {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
};

const ensurePollingLoop = () => {
  if (activeTasks.value.length === 0) {
    stopPollingLoop();
    return;
  }
  if (pollTimer !== null) return;

  pollTimer = setInterval(async () => {
    const pendingList = activeTasks.value.map((t) => t.task_id);
    if (pendingList.length === 0) {
      stopPollingLoop();
      return;
    }
    let anyCompleted = false;
    const results = await Promise.all(pendingList.map((id) => pollSingleTaskStatus(id)));
    for (const item of results) {
      if (item && (item.status === 'SUCCESS' || item.status === 'FAILURE')) {
        anyCompleted = true;
      }
    }
    if (anyCompleted) {
      await Promise.all([fetchKnowledgeStatus(), fetchDocumentsInventory()]);
    }
    if (activeTasks.value.length === 0) {
      stopPollingLoop();
    }
  }, 1500);
};

const submitUploadQueue = async () => {
  if (queuedFiles.value.length === 0 || isUploading.value) return;
  isUploading.value = true;
  feedback.message = '';

  const pendingItems = [...queuedFiles.value];
  const isAsync = uploadMode.value === 'async';
  let successCount = 0;
  let fallbackUsed = false;
  const failures = [];

  try {
    for (const item of pendingItems) {
      const formData = new FormData();
      formData.append('file', item.file);
      if (selectedCategory.value && selectedCategory.value !== 'AUTO') {
        formData.append('category', selectedCategory.value);
      }
      formData.append('is_async', isAsync ? 'true' : 'false');

      const resp = await fetch('/api/v1/knowledge/upload', {
        method: 'POST',
        headers: authStore.getAuthHeaders(),
        body: formData,
      });
      const json = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        if (handleAuthFailure(resp.status, json.message)) return;
        failures.push(`${item.file.name}: ${json.message || '上传失败'}`);
        continue;
      }

      successCount += 1;
      const data = json.data || {};
      if (data.execution_mode === 'async_fallback') {
        fallbackUsed = true;
      }
      if (data.task_id) {
        await pollSingleTaskStatus(data.task_id);
      }
    }

    queuedFiles.value = [];
    await Promise.all([fetchKnowledgeStatus(), fetchDocumentsInventory(), fetchTaskList()]);
    ensurePollingLoop();

    if (failures.length > 0 && successCount === 0) {
      showFeedback('error', `上传失败: ${failures.join('；')}`);
    } else if (failures.length > 0) {
      showFeedback('warning', `成功 ${successCount} 篇，失败: ${failures.join('；')}`);
    } else if (isAsync) {
      showFeedback(
        fallbackUsed ? 'warning' : 'success',
        fallbackUsed
          ? `已提交 ${successCount} 篇（本地后台执行）`
          : `已提交 ${successCount} 篇至 Celery 队列`
      );
    } else {
      showFeedback('success', `已完成 ${successCount} 篇同步入库`);
    }
  } catch (err) {
    showFeedback('error', err.message || '上传失败');
  } finally {
    isUploading.value = false;
  }
};

const executeKnowledgeSync = async (recreate) => {
  confirmSyncMode.value = '';
  isSyncing.value = true;
  activeSyncRecreate.value = recreate;
  feedback.message = '';

  try {
    const resp = await fetch(`/api/v1/knowledge/sync?recreate=${recreate ? 'true' : 'false'}`, {
      method: 'POST',
      headers: authStore.getAuthHeaders(),
    });
    const json = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      if (handleAuthFailure(resp.status, json.message)) return;
      showFeedback('error', json.message || '同步失败');
      return;
    }

    lastSyncReport.value = json.data || null;
    await Promise.all([fetchKnowledgeStatus(), fetchDocumentsInventory(), fetchTaskList()]);
    const pts = json.data?.qdrant_info?.points_count ?? kbStatus.points_count;
    showFeedback(
      'success',
      recreate
        ? `重建完成，共 ${pts} 条切片`
        : `同步完成，共 ${pts} 条切片`
    );
  } catch (err) {
    showFeedback('error', err.message || '同步失败');
  } finally {
    isSyncing.value = false;
  }
};

const resolveFormatIcon = (ext) => {
  const norm = String(ext || '').toLowerCase();
  if (norm === 'xlsx' || norm === 'xls') return FileSpreadsheet;
  if (norm === 'md' || norm === 'txt' || norm === 'pdf' || norm === 'docx') return FileText;
  return File;
};

const formatBytes = (bytes) => {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
};

const formatTime = (isoStr) => {
  if (!isoStr) return '--';
  try {
    return new Date(isoStr).toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  } catch {
    return String(isoStr);
  }
};

const formatExecutionMode = (mode) => {
  switch (mode) {
    case 'sync':
      return '同步';
    case 'sync_rebuild':
      return '全量重建';
    case 'celery_worker':
      return 'Celery';
    case 'celery_eager':
      return 'Eager';
    case 'async_fallback':
      return '后台队列';
    case 'builtin_kb':
      return '内置';
    default:
      return mode || '标准';
  }
};

const mapTaskStatusToMark = (status) => {
  const s = String(status || 'PENDING').toUpperCase();
  if (s === 'SUCCESS' || s === 'COMPLETED') return 'success';
  if (s === 'FAILURE' || s === 'FAILED') return 'danger';
  if (s === 'PROGRESS' || s === 'STARTED' || s === 'PENDING' || s === 'RETRY') return 'running';
  return 'idle';
};

const progressBarColor = (status) => {
  const s = String(status || '').toUpperCase();
  if (s === 'SUCCESS') return 'bg-status-success';
  if (s === 'FAILURE') return 'bg-status-danger';
  return 'bg-action-primary';
};

const resolveTaskSteps = (task) => {
  if (Array.isArray(task.steps) && task.steps.length > 0) {
    return task.steps;
  }
  const done = task.status === 'SUCCESS';
  return [
    { key: 'QUEUED', label: '任务排队', status: done ? 'success' : 'running' },
    { key: 'PARSING', label: '文档解析', status: done ? 'success' : 'idle' },
    { key: 'CHUNKING', label: '语义切片', status: done ? 'success' : 'idle' },
    { key: 'INDEXING', label: '向量入库', status: done ? 'success' : 'idle' },
    { key: 'COMPLETED', label: '完成入库', status: done ? 'success' : 'idle' },
  ];
};

onMounted(() => {
  refreshAllData();
});

onBeforeUnmount(() => {
  stopPollingLoop();
});
</script>
