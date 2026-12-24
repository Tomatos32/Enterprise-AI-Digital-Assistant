<template>
  <div
    class="viz-root h-full flex-1 flex flex-col bg-bg-main overflow-y-auto p-4 sm:p-6 lg:p-8 transition-colors duration-200"
    :class="{ 'viz-dark': preferencesStore.isDark }"
  >
    <div class="max-w-7xl w-full mx-auto space-y-6 pb-12">
      <!-- Top Header & Unified Control Bar -->
      <header class="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-5 border-b border-border-subtle">
        <div class="flex items-start sm:items-center gap-3">
          <div class="w-10 h-10 rounded-xl bg-bg-surface border border-border-card flex items-center justify-center text-text-main shrink-0">
            <Activity class="w-5 h-5" />
          </div>
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <h1 class="text-base sm:text-lg font-semibold text-text-main tracking-tight">系统监控与 SLA 看板</h1>
              <span class="px-2 py-0.5 rounded-md text-[10px] font-medium bg-bg-surface text-text-secondary border border-border-subtle inline-flex items-center gap-1">
                <ShieldCheck class="w-3 h-3" />
                <span>管理员</span>
              </span>
              <StatusMark
                :status="overallHealthMarkStatus"
                :label="overallHealthLabel"
              />
            </div>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2.5">
          <div class="flex items-center gap-1.5">
            <span class="text-[11px] font-medium text-text-muted">窗口</span>
            <RubberSegment
              v-model="selectedWindow"
              :options="windowOptions"
            />
          </div>

          <div class="flex items-center gap-1.5">
            <span class="text-[11px] font-medium text-text-muted">轮询</span>
            <RubberSegment
              v-model="pollingIntervalMs"
              :options="pollingOptions"
            />
          </div>

          <FuseButton
            variant="secondary"
            size="md"
            :loading="isManualRefreshing"
            @click="loadOverview(false)"
          >
            <span class="inline-flex items-center gap-1.5">
              <RefreshCw
                v-if="!isManualRefreshing"
                class="w-3.5 h-3.5 text-text-secondary"
                :class="{ 'animate-spin': isSilentRefreshing }"
              />
              <span>{{ isManualRefreshing ? '刷新中' : '刷新' }}</span>
            </span>
          </FuseButton>

          <router-link
            to="/"
            class="btn-secondary px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <MessageSquare class="w-3.5 h-3.5 text-text-secondary" />
            <span>返回对话</span>
          </router-link>
        </div>
      </header>

      <!-- Sync Status & Error Banner -->
      <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-text-muted">
        <div class="flex items-center gap-2">
          <Clock class="w-3.5 h-3.5" />
          <span>更新于</span>
          <span class="tabular-nums font-medium text-text-secondary">{{ formattedGeneratedAt }}</span>
          <span
            class="px-1.5 py-0.5 rounded bg-bg-surface border border-border-subtle text-[10px] font-medium text-text-secondary inline-flex items-center gap-1"
            :title="persistenceBadgeTitle"
          >
            <Database class="w-3 h-3" />
            <span>{{ persistenceBadgeLabel }}</span>
          </span>
          <span v-if="isSilentRefreshing" class="text-text-main font-medium">同步中</span>
        </div>
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>模型 <strong class="text-text-secondary">{{ llmEngineMeta.model || '-' }}</strong></span>
          <span>向量 <strong class="tabular-nums text-text-secondary">{{ formatInteger(qdrantMeta.points_count) }}</strong></span>
          <span>入库 <strong class="tabular-nums text-text-secondary">{{ formatInteger(systemHealth.active_ingestion_tasks) }}</strong></span>
        </div>
      </div>

      <transition name="banner-slide">
        <div
          v-if="errorMessage"
          role="alert"
          class="px-4 py-3 rounded-xl border bg-bg-surface border-status-danger/40 text-status-danger flex items-center justify-between gap-3 text-xs"
        >
          <div class="flex items-center gap-2">
            <span class="w-2 h-2 rounded-full bg-status-danger shrink-0"></span>
            <span>{{ errorMessage }}</span>
          </div>
          <button
            type="button"
            @click="errorMessage = ''"
            class="p-1 rounded-md text-text-secondary hover:text-text-main hover:bg-bg-hover cursor-pointer transition-colors duration-150"
            aria-label="关闭提示"
          >
            <X class="w-3.5 h-3.5" />
          </button>
        </div>
      </transition>

      <!-- Main Content Container (retains previous render at reduced opacity during silent refresh) -->
      <div
        class="space-y-6 transition-opacity duration-200"
        :class="{ 'opacity-70': isSilentRefreshing && hasLoadedOnce }"
      >
        <!-- Section 1: Component Health Strip -->
        <section class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
          <div
            v-for="comp in componentHealthList"
            :key="comp.key"
            class="rounded-xl bg-bg-card border border-border-card p-4 flex items-start justify-between gap-3"
          >
            <div class="min-w-0 space-y-1">
              <div class="flex items-center gap-2">
                <component :is="resolveComponentIcon(comp.key)" class="w-4 h-4 text-text-secondary shrink-0" />
                <span class="text-xs font-semibold text-text-main truncate">{{ comp.name }}</span>
              </div>
              <div class="text-[11px] text-text-secondary truncate" :title="comp.detail">{{ comp.detail }}</div>
              <div class="text-[10px] text-text-muted">{{ comp.mode }}</div>
            </div>
            <span
              class="px-2 py-0.5 rounded-md text-[10px] font-medium border inline-flex items-center gap-1 shrink-0"
              :class="healthBadgeClass(comp.status)"
            >
              <span
                class="w-1.5 h-1.5 rounded-full shrink-0"
                :class="isHealthyStatus(comp.status) ? 'bg-status-success' : 'bg-status-approval'"
              ></span>
              <span>{{ healthText(comp.status) }}</span>
            </span>
          </div>
        </section>

        <!-- Section 2: Core KPI Stat Tiles (Proportional display numbers) -->
        <section class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
          <!-- KPI 1: WebSocket & Chat Throughput -->
          <div class="rounded-xl bg-bg-card border border-border-card p-5 space-y-2.5">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-medium text-text-secondary truncate">WebSocket 连接</span>
                <span class="px-1.5 py-0.5 rounded text-[9px] font-medium bg-bg-surface border border-border-subtle text-text-muted shrink-0">实时</span>
              </div>
              <Radio class="w-4 h-4 text-text-muted shrink-0" />
            </div>
            <div class="flex items-baseline gap-2">
              <span class="kpi-value text-3xl font-semibold text-text-main tracking-tight">
                {{ formatInteger(telemetry.active_websocket_connections) }}
              </span>
              <span class="text-xs text-text-muted tabular-nums">
                队列 {{ formatInteger(telemetry.celery_queue_depth) }}
              </span>
            </div>
            <div class="text-[11px] text-text-muted flex flex-wrap gap-x-2.5 gap-y-0.5 tabular-nums">
              <span>会话 {{ formatInteger(business.chat.active_sessions) }}/{{ formatInteger(business.chat.total_sessions) }}</span>
              <span>消息 {{ formatInteger(business.chat.user_messages) }}+{{ formatInteger(business.chat.assistant_messages) }}</span>
              <span>均耗 {{ business.chat.avg_thinking_seconds }}s</span>
            </div>
          </div>

          <!-- KPI 2: Cumulative Token Consumption (Input vs Output) -->
          <div class="rounded-xl bg-bg-card border border-border-card p-5 space-y-2.5">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-medium text-text-secondary truncate">Token 消耗</span>
                <span class="px-1.5 py-0.5 rounded text-[9px] font-medium bg-bg-surface border border-border-subtle text-text-muted shrink-0">累计</span>
              </div>
              <Coins class="w-4 h-4 text-text-muted shrink-0" />
            </div>
            <div class="flex items-baseline gap-2" :title="`总计 ${formatInteger(telemetry.tokens.total_tokens)} tokens`">
              <span class="kpi-value text-3xl font-semibold text-text-main tracking-tight">
                {{ formatCompactNumber(telemetry.tokens.total_tokens) }}
              </span>
              <span class="text-xs text-text-muted tabular-nums">
                缓存 {{ formatCompactNumber(telemetry.tokens.cached_tokens) }}
              </span>
            </div>
            <div class="space-y-1.5">
              <div class="flex items-center justify-between text-[11px] text-text-muted tabular-nums">
                <span>输入 {{ formatCompactNumber(telemetry.tokens.input_tokens) }} · 输出 {{ formatCompactNumber(telemetry.tokens.output_tokens) }}</span>
                <span>前缀 {{ tokenPrefixHitRate }}%</span>
              </div>
              <!-- Thin proportional segmented bar with 2px surface gap -->
              <div class="h-2 w-full rounded-full overflow-hidden flex bg-bg-surface">
                <div
                  v-if="tokenSplit.inputPct > 0"
                  class="h-full transition-[width] duration-300"
                  :class="tokenSplit.outputPct > 0 ? 'rounded-l-full' : 'rounded-full'"
                  :style="{ width: `${tokenSplit.inputPct}%`, backgroundColor: 'var(--viz-series-1)' }"
                ></div>
                <div
                  v-if="tokenSplit.inputPct > 0 && tokenSplit.outputPct > 0"
                  class="w-[2px] h-full shrink-0"
                  :style="{ backgroundColor: 'var(--viz-surface)' }"
                ></div>
                <div
                  v-if="tokenSplit.outputPct > 0"
                  class="h-full transition-[width] duration-300"
                  :class="tokenSplit.inputPct > 0 ? 'rounded-r-full' : 'rounded-full'"
                  :style="{ width: `${tokenSplit.outputPct}%`, backgroundColor: 'var(--viz-series-2)' }"
                ></div>
              </div>
            </div>
          </div>

          <!-- KPI 3: Prompt Cache Hit Rate -->
          <div class="rounded-xl bg-bg-card border border-border-card p-5 space-y-2.5">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-medium text-text-secondary truncate">缓存命中</span>
                <span class="px-1.5 py-0.5 rounded text-[9px] font-medium bg-bg-surface border border-border-subtle text-text-muted shrink-0">累计</span>
              </div>
              <Zap class="w-4 h-4 text-text-muted shrink-0" />
            </div>
            <div class="flex items-baseline gap-2">
              <span class="kpi-value text-3xl font-semibold text-text-main tracking-tight">
                {{ telemetry.prompt_cache.total_lookups > 0 ? `${telemetry.prompt_cache.hit_rate_percent}%` : '0%' }}
              </span>
              <span class="text-xs text-text-muted tabular-nums">
                前缀 {{ promptPrefixCacheRate }}%
              </span>
            </div>
            <div class="text-[11px] text-text-muted tabular-nums flex flex-wrap gap-x-2.5 gap-y-0.5">
              <span>命中 {{ formatInteger(telemetry.prompt_cache.hits) }}</span>
              <span>未命中 {{ formatInteger(telemetry.prompt_cache.misses) }}</span>
              <span v-if="Number(telemetry.prompt_cache.cached_tokens || 0) > 0">
                Token {{ formatCompactNumber(telemetry.prompt_cache.cached_tokens) }}
              </span>
            </div>
          </div>

          <!-- KPI 4: Approval Closure -->
          <div class="rounded-xl bg-bg-card border border-border-card p-5 space-y-2.5">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-medium text-text-secondary truncate">审批闭环</span>
                <span class="px-1.5 py-0.5 rounded text-[9px] font-medium bg-bg-surface border border-border-subtle text-text-muted shrink-0">累计</span>
              </div>
              <ClipboardCheck class="w-4 h-4 text-text-muted shrink-0" />
            </div>
            <div class="flex items-baseline gap-2">
              <span class="kpi-value text-3xl font-semibold text-text-main tracking-tight">
                {{ business.approvals.total_count > 0 ? `${business.approvals.closure_rate_percent}%` : '0%' }}
              </span>
              <span class="text-xs text-text-muted tabular-nums">
                待办 {{ formatInteger(business.approvals.pending_count) }}
              </span>
            </div>
            <div class="text-[11px] text-text-muted tabular-nums">
              批准 {{ formatInteger(business.approvals.approved_count) }} · 驳回 {{ formatInteger(business.approvals.rejected_count) }}
            </div>
          </div>
        </section>

        <!-- Section 3: Interactive Charts Row (TTFT Distribution & Tool Invocations) -->
        <section class="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <!-- Chart A: TTFT Ordinal 5-Bucket Distribution (6 cols) -->
          <div class="lg:col-span-6 rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-4 flex flex-col">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 class="text-sm font-semibold text-text-main">首字延迟分布</h2>
                <p class="text-[11px] text-text-muted mt-0.5 tabular-nums">
                  样本 {{ formatInteger(telemetry.ttft.total_observations) }} · 均值 {{ telemetry.ttft.avg_ms }} ms
                </p>
              </div>
              <div class="inline-flex p-0.5 rounded-lg bg-bg-surface border border-border-subtle">
                <button
                  type="button"
                  @click="ttftViewMode = 'chart'"
                  class="btn-pressable px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer inline-flex items-center gap-1 border"
                  :class="ttftViewMode === 'chart' ? 'bg-bg-card text-text-main border-border-card font-semibold' : 'border-transparent text-text-secondary hover:text-text-main'"
                >
                  <BarChart3 class="w-3 h-3" />
                  <span>图表</span>
                </button>
                <button
                  type="button"
                  @click="ttftViewMode = 'table'"
                  class="btn-pressable px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer inline-flex items-center gap-1 border"
                  :class="ttftViewMode === 'table' ? 'bg-bg-card text-text-main border-border-card font-semibold' : 'border-transparent text-text-secondary hover:text-text-main'"
                >
                  <Table2 class="w-3 h-3" />
                  <span>数据表</span>
                </button>
              </div>
            </div>

            <!-- SVG Ordinal Column Chart -->
            <div v-if="ttftViewMode === 'chart'" class="relative flex-1 flex flex-col justify-between">
              <div class="relative w-full">
                <svg
                  viewBox="0 0 520 230"
                  class="w-full h-auto overflow-visible select-none"
                  role="img"
                  aria-label="首字响应延迟五档序数分布柱状图"
                >
                  <!-- Solid 1px hairline horizontal gridlines -->
                  <g v-for="tick in ttftYAxisTicks" :key="`ttft-grid-${tick.value}`">
                    <line
                      :x1="44"
                      :y1="tick.y"
                      :x2="504"
                      :y2="tick.y"
                      stroke="var(--viz-gridline)"
                      stroke-width="1"
                    />
                    <text
                      x="38"
                      :y="tick.y + 3.5"
                      text-anchor="end"
                      fill="var(--viz-ink-muted)"
                      class="text-[10px] tabular-svg-text"
                    >
                      {{ tick.label }}
                    </text>
                  </g>

                  <!-- Solid baseline -->
                  <line
                    x1="44"
                    y1="186"
                    x2="504"
                    y2="186"
                    stroke="var(--viz-axis)"
                    stroke-width="1"
                  />

                  <!-- 5 Ordinal Columns (<=24px wide, 4px rounded top, square baseline) -->
                  <g
                    v-for="(item, idx) in ttftChartBars"
                    :key="item.bucket"
                  >
                    <path
                      v-if="item.barHeight > 0"
                      :d="topRoundedBarPath(item.barX, item.barY, item.barWidth, item.barHeight, 4)"
                      :fill="item.color"
                      class="transition-opacity duration-150"
                      :class="{ 'opacity-45': hoveredTtftIdx !== null && hoveredTtftIdx !== idx }"
                    />
                    <!-- Selective direct label on cap when count > 0 -->
                    <text
                      v-if="item.count > 0"
                      :x="item.centerX"
                      :y="Math.max(14, item.barY - 6)"
                      text-anchor="middle"
                      fill="var(--viz-ink-primary)"
                      class="text-[11px] font-semibold tabular-svg-text"
                    >
                      {{ item.count }}
                    </text>
                    <!-- X-axis bucket label -->
                    <text
                      :x="item.centerX"
                      y="206"
                      text-anchor="middle"
                      fill="var(--viz-ink-secondary)"
                      class="text-[10.5px] tabular-svg-text"
                    >
                      {{ item.bucket }}
                    </text>
                    <!-- Focus / Hover indicator ring -->
                    <rect
                      v-if="hoveredTtftIdx === idx"
                      :x="item.barX - 4"
                      y="14"
                      :width="item.barWidth + 8"
                      height="176"
                      rx="6"
                      fill="none"
                      stroke="var(--viz-series-1)"
                      stroke-width="1.25"
                      stroke-opacity="0.45"
                    />
                    <!-- Generous keyboard & pointer hit target (>= 44px wide) -->
                    <rect
                      :x="item.hitX"
                      y="16"
                      :width="item.hitWidth"
                      height="176"
                      fill="transparent"
                      tabindex="0"
                      class="cursor-pointer focus:outline-none"
                      :aria-label="`${item.bucket}: ${item.count} 次 (${item.share_percent}%)`"
                      @mouseenter="hoveredTtftIdx = idx"
                      @mouseleave="hoveredTtftIdx = null"
                      @focus="hoveredTtftIdx = idx"
                      @blur="hoveredTtftIdx = null"
                    />
                  </g>
                </svg>

                <!-- Hover / Focus Tooltip -->
                <div
                  v-if="activeTtftItem"
                  class="mt-2 px-3 py-2 rounded-xl border border-border-card bg-bg-card/95 shadow-md flex items-center justify-between text-xs"
                >
                  <div class="flex items-center space-x-2">
                    <span
                      class="inline-block w-3 h-1 rounded-full"
                      :style="{ backgroundColor: activeTtftItem.color }"
                    ></span>
                    <span class="text-text-secondary">{{ activeTtftItem.bucket }}</span>
                  </div>
                  <div class="font-semibold text-text-main tabular-nums">
                    {{ activeTtftItem.count }} 次 ({{ activeTtftItem.share_percent }}%)
                  </div>
                </div>
                <div
                  v-else-if="telemetry.ttft.total_observations === 0"
                  class="mt-2 px-3 py-2 rounded-xl border border-dashed border-border-subtle text-[11px] text-text-muted text-center"
                >
                  暂无样本
                </div>
              </div>
            </div>

            <!-- Table Twin View for TTFT -->
            <div v-else class="overflow-x-auto rounded-2xl border border-border-subtle">
              <table class="w-full text-left border-collapse text-xs">
                <thead>
                  <tr class="bg-slate-100/90 dark:bg-slate-900/90 text-[11px] text-text-secondary border-b border-border-subtle">
                    <th class="py-2.5 px-3 font-semibold">延迟区间</th>
                    <th class="py-2.5 px-3 font-semibold text-right">观测次数</th>
                    <th class="py-2.5 px-3 font-semibold text-right">占比</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-border-subtle/70">
                  <tr v-for="item in ttftChartBars" :key="`ttft-row-${item.bucket}`">
                    <td class="py-2.5 px-3 flex items-center space-x-2">
                      <span class="w-2.5 h-2.5 rounded-sm shrink-0" :style="{ backgroundColor: item.color }"></span>
                      <span class="font-medium text-text-main tabular-nums">{{ item.bucket }}</span>
                    </td>
                    <td class="py-2.5 px-3 text-right font-semibold text-text-main tabular-nums">{{ item.count }}</td>
                    <td class="py-2.5 px-3 text-right text-text-secondary tabular-nums">{{ item.share_percent }}%</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- Chart B: Tool Execution Statistics (6 cols) -->
          <div class="lg:col-span-6 rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-4 flex flex-col">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 class="text-sm font-semibold text-text-main">工具调用分布</h2>
                <p class="text-[11px] text-text-muted mt-0.5 tabular-nums">
                  工具 {{ telemetry.tools.registered_count }} · 调用 {{ formatInteger(telemetry.tools.total_calls) }} · 成功率
                  {{ telemetry.tools.total_calls > 0 ? `${telemetry.tools.success_rate_percent}%` : '—' }}
                </p>
              </div>
              <div class="inline-flex p-0.5 rounded-lg bg-bg-surface border border-border-subtle">
                <button
                  type="button"
                  @click="toolsViewMode = 'chart'"
                  class="btn-pressable px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer inline-flex items-center gap-1 border"
                  :class="toolsViewMode === 'chart' ? 'bg-bg-card text-text-main border-border-card font-semibold' : 'border-transparent text-text-secondary hover:text-text-main'"
                >
                  <BarChart3 class="w-3 h-3" />
                  <span>图表</span>
                </button>
                <button
                  type="button"
                  @click="toolsViewMode = 'table'"
                  class="btn-pressable px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer inline-flex items-center gap-1 border"
                  :class="toolsViewMode === 'table' ? 'bg-bg-card text-text-main border-border-card font-semibold' : 'border-transparent text-text-secondary hover:text-text-main'"
                >
                  <Table2 class="w-3 h-3" />
                  <span>数据表</span>
                </button>
              </div>
            </div>

            <!-- Required Legend for 2-series Categorical Bar Chart -->
            <div class="flex items-center space-x-5 text-[11px] text-text-secondary">
              <div class="inline-flex items-center space-x-1.5">
                <span class="w-3 h-2.5 rounded-sm inline-block" style="background-color: var(--viz-series-1);"></span>
                <span>成功</span>
              </div>
              <div class="inline-flex items-center space-x-1.5">
                <span class="w-3 h-2.5 rounded-sm inline-block" style="background-color: var(--viz-series-2);"></span>
                <span>异常</span>
              </div>
            </div>

            <!-- Horizontal Stacked Bar SVG Chart -->
            <div v-if="toolsViewMode === 'chart'" class="flex-1 flex flex-col justify-between">
              <div
                v-if="toolChartRows.length === 0"
                class="flex-1 min-h-[180px] rounded-2xl border border-dashed border-border-subtle flex items-center justify-center text-xs text-text-muted px-4 text-center"
              >
                暂无调用
              </div>
              <svg
                v-else
                :viewBox="`0 0 540 ${toolChartHeight}`"
                class="w-full h-auto overflow-visible select-none"
                role="img"
                aria-label="注册工具成功与异常调用水平柱状图"
              >
                <!-- Solid 1px hairline vertical gridlines -->
                <g v-for="tick in toolXAxisTicks" :key="`tool-grid-${tick.value}`">
                  <line
                    :x1="tick.x"
                    y1="8"
                    :x2="tick.x"
                    :y2="toolChartPlotBottom"
                    stroke="var(--viz-gridline)"
                    stroke-width="1"
                  />
                  <text
                    :x="tick.x"
                    :y="toolChartPlotBottom + 16"
                    text-anchor="middle"
                    fill="var(--viz-ink-muted)"
                    class="text-[10px] tabular-svg-text"
                  >
                    {{ tick.label }}
                  </text>
                </g>

                <!-- Left Y-axis baseline -->
                <line
                  x1="168"
                  y1="8"
                  x2="168"
                  :y2="toolChartPlotBottom"
                  stroke="var(--viz-axis)"
                  stroke-width="1"
                />

                <!-- Tool Horizontal Stacked Bars (<=24px height, 2px surface gap, 4px rounded right end) -->
                <g v-for="(row, idx) in toolChartRows" :key="row.tool_name">
                  <text
                    x="160"
                    :y="row.y + 13"
                    text-anchor="end"
                    fill="var(--viz-ink-secondary)"
                    class="text-[11px] font-medium"
                  >
                    {{ truncateLabel(row.tool_name, 24) }}
                  </text>

                  <!-- Subtle baseline track when 0 calls -->
                  <rect
                    v-if="row.total_count === 0"
                    x="168"
                    :y="row.y + 7"
                    width="8"
                    height="4"
                    rx="2"
                    fill="var(--viz-gridline)"
                  />

                  <!-- Success Segment -->
                  <path
                    v-if="row.successWidth > 0"
                    :d="rightRoundedOrFlatBarPath(168, row.y, row.successWidth, 18, row.errorWidth > 0 ? 0 : 4)"
                    fill="var(--viz-series-1)"
                    class="transition-opacity duration-150"
                    :class="{ 'opacity-45': hoveredToolIdx !== null && hoveredToolIdx !== idx }"
                  />

                  <!-- Error Segment (separated by 2px surface gap if both exist) -->
                  <path
                    v-if="row.errorWidth > 0"
                    :d="rightRoundedOrFlatBarPath(row.errorX, row.y, row.errorWidth, 18, 4)"
                    fill="var(--viz-series-2)"
                    class="transition-opacity duration-150"
                    :class="{ 'opacity-45': hoveredToolIdx !== null && hoveredToolIdx !== idx }"
                  />

                  <!-- Direct label at bar tip when total > 0 -->
                  <text
                    v-if="row.total_count > 0"
                    :x="row.labelX"
                    :y="row.y + 13"
                    text-anchor="start"
                    fill="var(--viz-ink-primary)"
                    class="text-[11px] font-semibold tabular-svg-text"
                  >
                    {{ row.total_count }}
                  </text>

                  <!-- Focus / Hover row highlight -->
                  <rect
                    v-if="hoveredToolIdx === idx"
                    x="4"
                    :y="row.y - 4"
                    width="532"
                    height="26"
                    rx="6"
                    fill="none"
                    stroke="var(--viz-series-1)"
                    stroke-width="1"
                    stroke-opacity="0.35"
                  />

                  <!-- Full-row keyboard & pointer hit target -->
                  <rect
                    x="0"
                    :y="row.y - 5"
                    width="540"
                    height="28"
                    fill="transparent"
                    tabindex="0"
                    class="cursor-pointer focus:outline-none"
                    :aria-label="`${row.tool_name}: 成功 ${row.success_count} 次, 异常 ${row.error_count} 次`"
                    @mouseenter="hoveredToolIdx = idx"
                    @mouseleave="hoveredToolIdx = null"
                    @focus="hoveredToolIdx = idx"
                    @blur="hoveredToolIdx = null"
                  />
                </g>
              </svg>

              <!-- Interactive Hover / Focus Readout -->
              <div
                v-if="activeToolRow"
                class="mt-2 px-3 py-2 rounded-xl border border-border-card bg-bg-card/95 shadow-md flex flex-wrap items-center justify-between gap-2 text-xs"
              >
                <div class="min-w-0">
                  <span class="font-semibold text-text-main">{{ activeToolRow.tool_name }}</span>
                  <span class="text-text-muted ml-2 text-[11px]">{{ activeToolRow.description }}</span>
                </div>
                <div class="flex items-center space-x-3 tabular-nums font-medium">
                  <span class="text-text-main">成功 {{ activeToolRow.success_count }}</span>
                  <span class="text-text-secondary">异常 {{ activeToolRow.error_count }}</span>
                  <span class="text-text-muted">均耗 {{ activeToolRow.avg_latency_ms }} ms</span>
                </div>
              </div>
            </div>

            <!-- Table Twin View for Tools -->
            <div v-else class="overflow-x-auto rounded-2xl border border-border-subtle">
              <table class="w-full text-left border-collapse text-xs">
                <thead>
                  <tr class="bg-slate-100/90 dark:bg-slate-900/90 text-[11px] text-text-secondary border-b border-border-subtle">
                    <th class="py-2.5 px-3 font-semibold">工具</th>
                    <th class="py-2.5 px-3 font-semibold text-right">成功</th>
                    <th class="py-2.5 px-3 font-semibold text-right">异常</th>
                    <th class="py-2.5 px-3 font-semibold text-right">成功率</th>
                    <th class="py-2.5 px-3 font-semibold text-right">均耗</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-border-subtle/70">
                  <tr v-if="!telemetry.tools.by_tool || telemetry.tools.by_tool.length === 0">
                    <td colspan="5" class="py-8 text-center text-text-muted">
                      暂无调用
                    </td>
                  </tr>
                  <tr v-for="row in telemetry.tools.by_tool" :key="`tool-tbl-${row.tool_name}`">
                    <td class="py-2.5 px-3">
                      <div class="font-semibold text-text-main">{{ row.tool_name }}</div>
                      <div class="text-[10px] text-text-muted truncate max-w-[220px]" :title="row.description">{{ row.description }}</div>
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-main">{{ row.success_count }}</td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-secondary">{{ row.error_count }}</td>
                    <td class="py-2.5 px-3 text-right tabular-nums font-medium text-text-main">
                      {{ row.total_count > 0 ? `${row.success_rate_percent}%` : '—' }}
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-secondary">
                      {{ row.total_count > 0 ? `${row.avg_latency_ms} ms` : '—' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- Section 3.5: Cognitive Routing, Query Rewriting, Slot & HyDE Diagnostics -->
        <section class="rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-5">
          <div class="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
                <GitBranch class="w-4 h-4" />
              </div>
              <div>
                <h2 class="text-sm font-semibold text-text-main">认知路由与增强</h2>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 text-xs">
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                路由 <strong class="text-text-main">{{ formatInteger(cognitiveRouting.total_routed) }}</strong>
              </span>
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                复合 <strong class="text-text-main">{{ formatInteger(cognitiveRouting.compound_count) }}</strong>
              </span>
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                降级 <strong class="text-text-main">{{ formatInteger(cognitiveRouting.llm_fallback_count) }}</strong>
              </span>
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                HyDE <strong class="text-text-main">{{ formatInteger(cognitiveHyde.total_generations) }}</strong>
              </span>
            </div>
          </div>

          <!-- Dynamic KB Catalog Summary -->
          <div class="rounded-lg bg-bg-surface border border-border-subtle px-4 py-3 flex flex-col lg:flex-row lg:items-center justify-between gap-2.5">
            <div class="flex items-center gap-2 min-w-0">
              <BookOpen class="w-4 h-4 text-text-secondary shrink-0" />
              <span class="text-xs font-semibold text-text-main">知识库目录</span>
              <span class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-[10px] font-mono tabular-nums text-text-secondary">
                v{{ formatInteger(cognitiveCatalog.version) }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-text-secondary tabular-nums">
              <span>
                文档 <strong class="text-text-main">{{ formatInteger(cognitiveCatalog.doc_count) }}</strong>
              </span>
              <span>
                内置/上传 <strong class="text-text-main">{{ formatInteger(cognitiveCatalog.builtin_count) }} / {{ formatInteger(cognitiveCatalog.uploaded_count) }}</strong>
              </span>
              <span>
                Token <strong class="text-text-main">{{ formatInteger(cognitiveCatalog.estimated_tokens) }}</strong>
              </span>
              <span class="text-text-muted">
                更新 {{ formatIsoTime(cognitiveCatalog.updated_at) }}
              </span>
            </div>
          </div>

          <!-- KPI Summary Row -->
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
            <!-- Rewriting Summary -->
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-2">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">查询改写</span>
                <span class="tabular-nums text-text-muted">
                  {{ Number(cognitiveRewriting.avg_latency_ms || 0).toFixed(1) }} ms
                </span>
              </div>
              <div class="flex items-baseline justify-between gap-2">
                <span class="text-xl font-semibold tabular-nums text-text-main">
                  {{ formatInteger(cognitiveRewriting.total_rewrites) }}
                </span>
                <span class="text-[11px] text-text-secondary tabular-nums">
                  融合 {{ formatInteger(cognitiveRewriting.unified_pass_count) }} ({{ rewriteUnifiedPassRate }}%)
                </span>
              </div>
              <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-text-secondary tabular-nums">
                <span>LLM {{ rewriteLlmHitRate }}%</span>
                <span class="text-text-muted">/</span>
                <span>回退 {{ rewriteFallbackRate }}%</span>
              </div>
              <div class="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-text-muted tabular-nums pt-1 border-t border-border-subtle/60">
                <span>LLM {{ formatInteger(cognitiveRewriting.llm_rewrite_count) }}</span>
                <span>规则 {{ formatInteger(cognitiveRewriting.deterministic_count) }}</span>
                <span>指代 {{ formatInteger(cognitiveRewriting.coreference_resolved_count) }}</span>
                <span>回退 {{ formatInteger(cognitiveRewriting.fallback_count) }}</span>
              </div>
            </div>

            <!-- Slot Extraction Summary -->
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-2">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">槽位提取</span>
                <span class="tabular-nums text-text-muted">
                  完整率 {{ cognitiveSlots.total_extractions > 0 ? `${slotCompletionRate}%` : '—' }}
                </span>
              </div>
              <div class="flex items-baseline gap-2">
                <span class="text-xl font-semibold tabular-nums text-text-main">
                  {{ formatInteger(cognitiveSlots.total_extractions) }}
                </span>
                <span class="text-[11px] text-text-muted">
                  完整 {{ formatInteger(cognitiveSlots.complete_count) }} · 澄清 {{ formatInteger(cognitiveSlots.clarification_count) }}
                </span>
              </div>
              <div class="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-text-secondary tabular-nums">
                <span>混合 LLM {{ formatInteger(cognitiveSlots.hybrid_llm_count) }}</span>
                <span>多轮合并 {{ formatInteger(cognitiveSlots.multi_turn_merge_count) }}</span>
              </div>
            </div>

            <!-- Domain Coverage Summary -->
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-2">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">领域分布</span>
                <span class="tabular-nums text-text-muted">
                  {{ (cognitiveRewriting.by_domain || []).length }} 领域
                </span>
              </div>
              <div
                v-if="cognitiveRewriting.by_domain && cognitiveRewriting.by_domain.length > 0"
                class="flex flex-wrap gap-1.5 pt-0.5"
              >
                <span
                  v-for="dom in cognitiveRewriting.by_domain"
                  :key="`dom-${dom.domain}`"
                  class="px-2 py-0.5 rounded-md bg-bg-card border border-border-subtle text-[11px] text-text-main tabular-nums"
                >
                  {{ dom.domain }} · {{ formatInteger(dom.count) }}
                </span>
              </div>
              <div v-else class="text-xs text-text-muted pt-1">
                暂无记录
              </div>
            </div>

            <!-- HyDE Enhancement Summary -->
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-2">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">HyDE 增强</span>
                <span class="tabular-nums text-text-muted">
                  {{ Number(cognitiveHyde.avg_latency_ms || 0).toFixed(1) }} ms
                </span>
              </div>
              <div class="flex items-baseline justify-between gap-2">
                <span class="text-xl font-semibold tabular-nums text-text-main">
                  {{ formatInteger(cognitiveHyde.total_generations) }}
                </span>
                <span class="text-[11px] text-text-secondary tabular-nums">
                  融合 {{ formatInteger(cognitiveHyde.unified_pass_count) }} ({{ hydeUnifiedPassRate }}%)
                </span>
              </div>
              <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-text-secondary tabular-nums">
                <span>LLM {{ hydeLlmHitRate }}%</span>
                <span class="text-text-muted">/</span>
                <span>回退 {{ hydeFallbackRate }}%</span>
                <span class="text-text-muted">·</span>
                <span>缓存 {{ hydeCacheHitRate }}%</span>
              </div>
              <div class="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-text-muted tabular-nums pt-1 border-t border-border-subtle/60">
                <span>LLM {{ formatInteger(cognitiveHyde.llm_count) }}</span>
                <span>规则 {{ formatInteger(cognitiveHyde.deterministic_count) }}</span>
                <span>缓存 {{ formatInteger(cognitiveHyde.cache_hit_count) }}</span>
                <span>回退 {{ formatInteger(cognitiveHyde.fallback_count) }}</span>
                <span v-if="Number(cognitiveHyde.disabled_count || 0) > 0">
                  停用 {{ formatInteger(cognitiveHyde.disabled_count) }}
                </span>
              </div>
            </div>
          </div>

          <!-- Intent & Tier Distribution Bars -->
          <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <!-- By Intent -->
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-3">
              <div class="flex items-center justify-between">
                <h3 class="text-xs font-semibold text-text-main">路由意图</h3>
                <span class="text-[11px] text-text-muted tabular-nums">
                  {{ formatInteger(cognitiveRouting.total_routed) }} 次
                </span>
              </div>
              <div
                v-if="cognitiveRouting.by_intent && cognitiveRouting.by_intent.length > 0"
                class="space-y-2.5"
              >
                <div
                  v-for="item in cognitiveRouting.by_intent"
                  :key="`intent-${item.intent}`"
                  class="space-y-1"
                >
                  <div class="flex items-center justify-between text-[11px]">
                    <span class="font-medium text-text-main">{{ item.label || item.intent }}</span>
                    <span class="tabular-nums text-text-secondary">
                      {{ formatInteger(item.count) }} ({{ Number(item.share_percent || 0).toFixed(1) }}%)
                    </span>
                  </div>
                  <div class="h-1.5 rounded-full bg-bg-hover overflow-hidden">
                    <div
                      class="h-full rounded-full bg-text-main transition-[width] duration-300"
                      :style="{ width: `${Math.min(100, Math.max(0, Number(item.share_percent || 0)))}%` }"
                    ></div>
                  </div>
                </div>
              </div>
              <div v-else class="py-5 text-center text-xs text-text-muted">
                暂无记录
              </div>
            </div>

            <!-- By Tier -->
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-3">
              <div class="flex items-center justify-between">
                <h3 class="text-xs font-semibold text-text-main">路由层级</h3>
                <span class="text-[11px] text-text-muted tabular-nums">
                  {{ (cognitiveRouting.by_tier || []).length }} 层
                </span>
              </div>
              <div
                v-if="cognitiveRouting.by_tier && cognitiveRouting.by_tier.length > 0"
                class="space-y-2.5"
              >
                <div
                  v-for="item in cognitiveRouting.by_tier"
                  :key="`tier-${item.tier}`"
                  class="space-y-1"
                >
                  <div class="flex items-center justify-between text-[11px]">
                    <span class="font-medium text-text-main inline-flex items-center gap-1.5">
                      <span>{{ routingTierLabel(item) }}</span>
                      <span
                        v-if="item.tier === 'tier_historical'"
                        class="px-1 py-0 rounded text-[9px] bg-bg-card border border-border-subtle text-text-muted"
                      >
                        DB
                      </span>
                    </span>
                    <span class="tabular-nums text-text-secondary">
                      {{ formatInteger(item.count) }} ({{ Number(item.share_percent || 0).toFixed(1) }}%)
                    </span>
                  </div>
                  <div class="h-1.5 rounded-full bg-bg-hover overflow-hidden">
                    <div
                      class="h-full rounded-full transition-[width] duration-300"
                      :class="item.tier === 'tier_historical' ? 'bg-text-muted' : 'bg-text-secondary'"
                      :style="{ width: `${Math.min(100, Math.max(0, Number(item.share_percent || 0)))}%` }"
                    ></div>
                  </div>
                </div>
              </div>
              <div v-else class="py-5 text-center text-xs text-text-muted">
                暂无记录
              </div>
            </div>
          </div>

          <!-- Recent Redacted Before/After Rewrite Samples -->
          <div class="space-y-2.5">
            <div class="flex items-center justify-between">
              <h3 class="text-xs font-semibold text-text-main">近期改写</h3>
              <span class="text-[11px] text-text-muted tabular-nums">
                {{ (cognitiveRewriting.recent_samples || []).length }} 条
              </span>
            </div>

            <div class="overflow-x-auto rounded-lg border border-border-subtle">
              <table class="w-full text-left border-collapse text-xs">
                <thead>
                  <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                    <th class="py-2.5 px-3.5 font-semibold">编号</th>
                    <th class="py-2.5 px-3 font-semibold">原问句</th>
                    <th class="py-2.5 px-3 font-semibold">改写问句</th>
                    <th class="py-2.5 px-3 font-semibold">方式</th>
                    <th class="py-2.5 px-3 font-semibold text-right">耗时 (ms)</th>
                    <th class="py-2.5 px-3 font-semibold text-right">时间</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-border-subtle">
                  <tr v-if="!cognitiveRewriting.recent_samples || cognitiveRewriting.recent_samples.length === 0">
                    <td colspan="6" class="py-8 text-center text-text-muted">
                      暂无记录
                    </td>
                  </tr>
                  <tr
                    v-for="sample in cognitiveRewriting.recent_samples"
                    :key="sample.rewrite_id"
                    class="hover:bg-bg-hover/60 transition-colors duration-150"
                  >
                    <td class="py-2.5 px-3.5 font-mono text-[11px] text-text-secondary tabular-nums whitespace-nowrap">
                      {{ sample.rewrite_id }}
                    </td>
                    <td class="py-2.5 px-3 text-text-secondary max-w-[200px] truncate" :title="sample.original_query">
                      {{ sample.original_query }}
                    </td>
                    <td class="py-2.5 px-3 font-medium text-text-main max-w-[260px] truncate" :title="sample.standalone_query">
                      {{ sample.standalone_query }}
                    </td>
                    <td class="py-2.5 px-3 whitespace-nowrap">
                      <div class="inline-flex items-center gap-1.5">
                        <span class="px-2 py-0.5 rounded-md text-[10px] font-medium border bg-bg-surface border-border-subtle text-text-main">
                          {{ rewriteMethodLabel(sample.rewrite_method) }}
                        </span>
                        <span
                          v-if="sample.unified_pass"
                          class="px-1.5 py-0.5 rounded-md text-[10px] font-medium border bg-bg-card border-border-strong text-text-main"
                        >
                          单次融合
                        </span>
                        <span
                          v-if="sample.coreference_resolved"
                          class="px-1.5 py-0.5 rounded-md text-[10px] border bg-bg-surface border-border-subtle text-text-secondary"
                        >
                          指代消解
                        </span>
                        <span
                          v-if="sample.fallback_triggered"
                          class="px-1.5 py-0.5 rounded-md text-[10px] border bg-bg-surface border-status-approval/40 text-status-approval"
                        >
                          超时降级
                        </span>
                      </div>
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-main whitespace-nowrap">
                      {{ Number(sample.latency_ms || 0).toFixed(1) }}
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-muted whitespace-nowrap">
                      {{ formatIsoTime(sample.timestamp) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- HyDE Domain Coverage & Recent Redacted Samples -->
          <div class="space-y-2.5">
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <h3 class="text-xs font-semibold text-text-main">近期 HyDE</h3>
              <div class="flex flex-wrap items-center gap-1.5">
                <span
                  v-for="dom in hydeActiveDomains"
                  :key="`hyde-dom-${dom.domain}`"
                  class="px-2 py-0.5 rounded-md bg-bg-surface border border-border-subtle text-[11px] text-text-secondary tabular-nums"
                >
                  {{ dom.domain }} · {{ formatInteger(dom.count) }}
                </span>
                <span class="text-[11px] text-text-muted tabular-nums">
                  {{ (cognitiveHyde.recent_samples || []).length }} 条
                </span>
              </div>
            </div>

            <div class="overflow-x-auto rounded-lg border border-border-subtle">
              <table class="w-full text-left border-collapse text-xs">
                <thead>
                  <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                    <th class="py-2.5 px-3.5 font-semibold">编号</th>
                    <th class="py-2.5 px-3 font-semibold">原问句</th>
                    <th class="py-2.5 px-3 font-semibold">假设摘要</th>
                    <th class="py-2.5 px-3 font-semibold">领域</th>
                    <th class="py-2.5 px-3 font-semibold">方式</th>
                    <th class="py-2.5 px-3 font-semibold text-right">耗时 (ms)</th>
                    <th class="py-2.5 px-3 font-semibold text-right">时间</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-border-subtle">
                  <tr v-if="!cognitiveHyde.recent_samples || cognitiveHyde.recent_samples.length === 0">
                    <td colspan="7" class="py-6 text-center text-text-muted">
                      暂无记录
                    </td>
                  </tr>
                  <tr
                    v-for="sample in cognitiveHyde.recent_samples"
                    :key="sample.hyde_id"
                    class="hover:bg-bg-hover/60 transition-colors duration-150"
                  >
                    <td class="py-2.5 px-3.5 font-mono text-[11px] text-text-secondary tabular-nums whitespace-nowrap">
                      {{ sample.hyde_id }}
                    </td>
                    <td class="py-2.5 px-3 text-text-secondary max-w-[200px] truncate" :title="sample.query">
                      {{ sample.query }}
                    </td>
                    <td class="py-2.5 px-3 font-medium text-text-main max-w-[260px] truncate" :title="sample.hyde_excerpt">
                      {{ sample.hyde_excerpt || '—' }}
                    </td>
                    <td class="py-2.5 px-3 whitespace-nowrap">
                      <span class="px-2 py-0.5 rounded-md text-[10px] font-medium border bg-bg-surface border-border-subtle text-text-secondary">
                        {{ sample.domain || 'GENERAL' }}
                      </span>
                    </td>
                    <td class="py-2.5 px-3 whitespace-nowrap">
                      <div class="inline-flex items-center gap-1.5">
                        <span class="px-2 py-0.5 rounded-md text-[10px] font-medium border bg-bg-surface border-border-subtle text-text-main">
                          {{ hydeMethodLabel(sample.method) }}
                        </span>
                        <span
                          v-if="sample.unified_pass"
                          class="px-1.5 py-0.5 rounded-md text-[10px] font-medium border bg-bg-card border-border-strong text-text-main"
                        >
                          单次融合
                        </span>
                        <span
                          v-if="sample.cache_hit"
                          class="px-1.5 py-0.5 rounded-md text-[10px] border bg-bg-surface border-border-subtle text-text-secondary"
                        >
                          缓存命中
                        </span>
                        <span
                          v-if="sample.fallback_triggered"
                          class="px-1.5 py-0.5 rounded-md text-[10px] border bg-bg-surface border-status-approval/40 text-status-approval"
                        >
                          超时降级
                        </span>
                      </div>
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-main whitespace-nowrap">
                      {{ Number(sample.latency_ms || 0).toFixed(1) }}
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-muted whitespace-nowrap">
                      {{ formatIsoTime(sample.timestamp) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <!-- Section 3.6: End-to-End White-Box Tracing & Online Faithfulness Inspection -->
        <section
          class="rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-5"
          style="background-color: var(--viz-surface); border-color: var(--viz-gridline);"
        >
          <div class="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
                <Workflow class="w-4 h-4" />
              </div>
              <div>
                <h2 class="text-sm font-semibold text-text-main">链路追踪与质检</h2>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 text-xs">
              <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                <Radio class="w-3.5 h-3.5 text-text-main" />
                <span>OTel</span>
                <strong class="text-text-main">{{ otelStatusLabel }}</strong>
              </span>
              <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                <Layers class="w-3.5 h-3.5 text-text-main" />
                <span>Langfuse</span>
                <strong class="text-text-main">{{ langfuseStatusLabel }}</strong>
              </span>
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                抽样 <strong class="text-text-main">{{ Math.round(Number(telemetryFaithfulness.sampling_rate || 0) * 100) }}%</strong>
                · 阈值 <strong class="text-text-main">&lt; {{ Number(telemetryFaithfulness.alert_threshold ?? 0.7).toFixed(2) }}</strong>
              </span>
            </div>
          </div>

          <!-- Monochrome Tracing & Faithfulness KPI Tiles -->
          <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-1.5">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">链路总量</span>
                <span class="tabular-nums text-text-muted">近 {{ (telemetryTracing.recent_traces || []).length }} 条</span>
              </div>
              <div class="text-xl font-semibold tabular-nums text-text-main">
                {{ formatInteger(telemetryTracing.total_traces) }}
              </div>
              <div v-if="telemetryTracing.langfuse_host" class="text-[11px] text-text-muted truncate" :title="telemetryTracing.langfuse_host">
                {{ truncateLabel(telemetryTracing.langfuse_host, 30) }}
              </div>
            </div>

            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-1.5">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">忠实度抽样</span>
                <span class="tabular-nums text-text-muted">
                  {{ telemetryFaithfulness.sampling_enabled ? '异步' : '停用' }}
                </span>
              </div>
              <div class="text-xl font-semibold tabular-nums text-text-main">
                {{ formatInteger(telemetryFaithfulness.total_sampled) }}
              </div>
              <div class="text-[11px] text-text-muted tabular-nums">
                采样率 {{ Math.round(Number(telemetryFaithfulness.sampling_rate || 0) * 100) }}%
              </div>
            </div>

            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-1.5">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">平均忠实度</span>
                <span class="tabular-nums text-text-muted">
                  &ge; {{ Number(telemetryFaithfulness.alert_threshold ?? 0.7).toFixed(2) }}
                </span>
              </div>
              <div class="text-xl font-semibold tabular-nums text-text-main">
                {{ formattedAvgFaithfulness }}
              </div>
              <div class="h-1.5 rounded-full bg-bg-hover overflow-hidden">
                <div
                  class="h-full rounded-full transition-[width] duration-300"
                  :style="{
                    width: `${avgFaithfulnessPercent}%`,
                    backgroundColor: 'var(--viz-ink-primary)',
                  }"
                ></div>
              </div>
            </div>

            <div class="rounded-lg bg-bg-surface border border-border-subtle p-4 space-y-1.5">
              <div class="flex items-center justify-between text-[11px] text-text-secondary">
                <span class="font-medium">低分告警</span>
                <ShieldAlert
                  class="w-3.5 h-3.5"
                  :class="Number(telemetryFaithfulness.low_score_alerts || 0) > 0 ? 'text-status-danger' : 'text-text-muted'"
                />
              </div>
              <div
                class="text-xl font-semibold tabular-nums"
                :class="Number(telemetryFaithfulness.low_score_alerts || 0) > 0 ? 'text-status-danger' : 'text-text-main'"
              >
                {{ formatInteger(telemetryFaithfulness.low_score_alerts) }}
              </div>
              <div class="text-[11px] text-text-muted tabular-nums">
                占比 {{ Number(telemetryFaithfulness.alert_rate_percent || 0).toFixed(1) }}%
              </div>
            </div>
          </div>

          <!-- Desensitized Trace Summaries & Faithfulness Alert Table -->
          <div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <!-- Recent Desensitized Traces -->
            <div class="space-y-2.5">
              <div class="flex items-center justify-between">
                <h3 class="text-xs font-semibold text-text-main">近期链路</h3>
                <span class="text-[11px] text-text-muted tabular-nums">
                  {{ (telemetryTracing.recent_traces || []).length }} 条
                </span>
              </div>

              <div class="overflow-x-auto rounded-lg border border-border-subtle">
                <table class="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                      <th class="py-2.5 px-3 font-semibold">Trace / 节点</th>
                      <th class="py-2.5 px-3 font-semibold">意图</th>
                      <th class="py-2.5 px-3 font-semibold">重排 / 缓存</th>
                      <th class="py-2.5 px-3 font-semibold">忠实度</th>
                      <th class="py-2.5 px-3 font-semibold text-right">耗时 (ms)</th>
                    </tr>
                  </thead>
                  <tbody class="divide-y divide-border-subtle">
                    <tr v-if="!telemetryTracing.recent_traces || telemetryTracing.recent_traces.length === 0">
                      <td colspan="5" class="py-8 text-center text-text-muted">
                        暂无记录
                      </td>
                    </tr>
                    <tr
                      v-for="tr in (telemetryTracing.recent_traces || []).slice(0, 8)"
                      :key="tr.trace_id || `${tr.session_id}-${tr.timestamp}`"
                      class="hover:bg-bg-hover/60 transition-colors duration-150"
                    >
                      <td class="py-2.5 px-3 whitespace-nowrap">
                        <div class="font-mono text-[11px] text-text-main tabular-nums" :title="tr.trace_id">
                          {{ truncateLabel(tr.trace_id || '—', 14) }}
                        </div>
                        <div class="text-[10px] text-text-muted tabular-nums">
                          {{ formatInteger(tr.node_count) }} 节点 · {{ truncateLabel(tr.session_id || '—', 12) }}
                        </div>
                      </td>
                      <td class="py-2.5 px-3 whitespace-nowrap">
                        <span class="px-2 py-0.5 rounded-md text-[10px] font-medium border bg-bg-surface border-border-subtle text-text-main">
                          {{ tr.intent || 'GENERAL' }}
                        </span>
                      </td>
                      <td class="py-2.5 px-3 whitespace-nowrap text-[11px] tabular-nums text-text-secondary">
                        <span>
                          {{ tr.top_rerank_score !== null && tr.top_rerank_score !== undefined ? Number(tr.top_rerank_score).toFixed(2) : '—' }}
                        </span>
                        <span
                          v-if="tr.cache_hit"
                          class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] border bg-bg-card border-border-subtle text-text-main"
                          :title="`命中缓存 Tokens ${formatInteger(tr.cached_tokens)}`"
                        >
                          缓存命中
                        </span>
                      </td>
                      <td class="py-2.5 px-3 whitespace-nowrap">
                        <span
                          v-if="tr.faithfulness_score !== null && tr.faithfulness_score !== undefined"
                          class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-medium border tabular-nums"
                          :class="
                            tr.faithfulness_alert
                              ? 'bg-bg-surface border-status-danger/40 text-status-danger'
                              : 'bg-bg-surface border-border-subtle text-text-main'
                          "
                        >
                          {{ Number(tr.faithfulness_score).toFixed(2) }}
                        </span>
                        <span v-else class="text-[11px] text-text-muted">未抽样</span>
                      </td>
                      <td class="py-2.5 px-3 text-right tabular-nums text-text-main whitespace-nowrap">
                        {{ Number(tr.total_latency_ms || 0).toFixed(1) }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <!-- Online Faithfulness Sampling & Low-Score Alert Feed -->
            <div class="space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <h3 class="text-xs font-semibold text-text-main">忠实度抽样</h3>
                <div class="flex items-center gap-1 text-[11px]">
                  <button
                    v-for="tab in faithfulnessFilters"
                    :key="tab.value"
                    type="button"
                    @click="faithfulnessFilter = tab.value"
                    class="btn-pressable px-2 py-0.5 rounded-md border font-medium cursor-pointer tabular-nums"
                    :class="
                      faithfulnessFilter === tab.value
                        ? 'bg-action-primary text-action-primary-fg border-action-primary'
                        : 'bg-bg-surface text-text-secondary border-border-subtle hover:text-text-main hover:border-border-card'
                    "
                  >
                    {{ tab.value === 'ALERT' && faithfulnessAlertCount > 0 ? `${tab.label} ${faithfulnessAlertCount}` : tab.label }}
                  </button>
                </div>
              </div>

              <div class="overflow-x-auto rounded-lg border border-border-subtle">
                <table class="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                      <th class="py-2.5 px-3 font-semibold">提问摘要</th>
                      <th class="py-2.5 px-3 font-semibold text-right">得分</th>
                      <th class="py-2.5 px-3 font-semibold">结论</th>
                      <th class="py-2.5 px-3 font-semibold text-right">来源 / 时间</th>
                    </tr>
                  </thead>
                  <tbody class="divide-y divide-border-subtle">
                    <tr v-if="filteredFaithfulnessSamples.length === 0">
                      <td colspan="4" class="py-8 text-center text-text-muted">
                        暂无记录
                      </td>
                    </tr>
                    <tr
                      v-for="sample in filteredFaithfulnessSamples.slice(0, 8)"
                      :key="sample.sample_id || `${sample.trace_id}-${sample.timestamp}`"
                      class="hover:bg-bg-hover/60 transition-colors duration-150"
                    >
                      <td class="py-2.5 px-3 max-w-[210px] truncate text-text-main" :title="sample.question">
                        {{ sample.question || '—' }}
                      </td>
                      <td
                        class="py-2.5 px-3 text-right tabular-nums whitespace-nowrap font-semibold"
                        :class="sample.alert_triggered ? 'text-status-danger' : 'text-text-main'"
                      >
                        {{ Number(sample.score ?? 0).toFixed(3) }}
                      </td>
                      <td class="py-2.5 px-3 whitespace-nowrap">
                        <span
                          class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-medium border bg-bg-surface"
                          :class="
                            sample.alert_triggered
                              ? 'text-status-danger border-status-danger/40'
                              : 'text-status-success border-border-subtle'
                          "
                        >
                          <ShieldAlert v-if="sample.alert_triggered" class="w-3 h-3 shrink-0" />
                          <CheckCircle2 v-else class="w-3 h-3 shrink-0" />
                          <span>{{ sample.alert_triggered ? (sample.alert_tag || '低分告警') : '质检通过' }}</span>
                        </span>
                      </td>
                      <td class="py-2.5 px-3 text-right whitespace-nowrap">
                        <div class="text-[11px] text-text-secondary">
                          {{ faithfulnessProvenanceLabel(sample.judge_provenance) }}
                        </div>
                        <div class="text-[10px] text-text-muted tabular-nums">
                          {{ formatIsoTime(sample.timestamp) }}
                        </div>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </section>

        <!-- Section 4: Recent Tool Execution Audit Stream -->
        <section class="rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-4">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
                <Wrench class="w-4 h-4" />
              </div>
              <div>
                <h2 class="text-sm font-semibold text-text-main">工具审计</h2>
              </div>
            </div>

            <div class="flex items-center gap-1.5 text-[11px]">
              <button
                v-for="tab in auditStatusFilters"
                :key="tab.value"
                type="button"
                @click="auditFilter = tab.value"
                class="btn-pressable px-2.5 py-1 rounded-md border font-medium cursor-pointer"
                :class="
                  auditFilter === tab.value
                    ? 'bg-action-primary text-action-primary-fg border-action-primary'
                    : 'bg-bg-surface text-text-secondary border-border-subtle hover:text-text-main hover:border-border-card'
                "
              >
                {{ tab.label }}
              </button>
            </div>
          </div>

          <div class="overflow-x-auto rounded-lg border border-border-subtle">
            <table class="w-full text-left border-collapse text-xs">
              <thead>
                <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                  <th class="py-2.5 px-3.5 font-semibold">流水号</th>
                  <th class="py-2.5 px-3 font-semibold">工具</th>
                  <th class="py-2.5 px-3 font-semibold">状态</th>
                  <th class="py-2.5 px-3 font-semibold text-right">耗时 (ms)</th>
                  <th class="py-2.5 px-3 font-semibold">摘要</th>
                  <th class="py-2.5 px-3 font-semibold text-right">时间</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-border-subtle">
                <tr v-if="filteredToolAudits.length === 0">
                  <td colspan="6" class="py-8 text-center text-text-muted">
                    暂无记录
                  </td>
                </tr>
                <tr
                  v-for="audit in filteredToolAudits"
                  :key="audit.audit_id"
                  class="hover:bg-bg-hover/60 transition-colors duration-150"
                >
                  <td class="py-2.5 px-3.5 font-medium text-text-secondary tabular-nums whitespace-nowrap">{{ audit.audit_id }}</td>
                  <td class="py-2.5 px-3 font-semibold text-text-main whitespace-nowrap">{{ audit.tool_name }}</td>
                  <td class="py-2.5 px-3 whitespace-nowrap">
                    <span
                      class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10px] font-medium border bg-bg-surface"
                      :class="
                        audit.status === 'success'
                          ? 'text-status-success border-border-subtle'
                          : 'text-status-danger border-status-danger/40'
                      "
                    >
                      <span
                        class="w-1.5 h-1.5 rounded-full shrink-0"
                        :class="audit.status === 'success' ? 'bg-status-success' : 'bg-status-danger'"
                      ></span>
                      <span>{{ audit.status === 'success' ? '成功' : '异常' }}</span>
                    </span>
                  </td>
                  <td class="py-2.5 px-3 text-right tabular-nums text-text-main whitespace-nowrap">{{ audit.duration_ms }}</td>
                  <td class="py-2.5 px-3 text-text-secondary max-w-[340px] truncate" :title="audit.summary">
                    {{ audit.summary || '—' }}
                  </td>
                  <td class="py-2.5 px-3 text-right tabular-nums text-text-muted whitespace-nowrap">
                    {{ formatIsoTime(audit.timestamp) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- Section 5: Enterprise P0-P4 SLA Compliance & Recent Tickets -->
        <section class="rounded-xl bg-bg-card border border-border-card p-5 sm:p-6 space-y-5">
          <div class="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-bg-surface border border-border-subtle text-text-main flex items-center justify-center shrink-0">
                <ShieldCheck class="w-4 h-4" />
              </div>
              <div>
                <h2 class="text-sm font-semibold text-text-main">工单 SLA</h2>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 text-xs">
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                总工单 <strong class="text-text-main">{{ business.sla.total_tickets }}</strong>
              </span>
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                处理中 <strong class="text-text-main">{{ business.sla.open_tickets }}</strong>
              </span>
              <span class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-secondary tabular-nums">
                已闭环 <strong class="text-text-main">{{ business.sla.closed_tickets }}</strong>
              </span>
              <span
                v-if="Number(business.sla.cancelled_tickets || 0) > 0"
                class="px-2.5 py-1 rounded-md bg-bg-surface border border-border-subtle text-text-muted tabular-nums"
              >
                已取消 <strong class="text-text-secondary">{{ business.sla.cancelled_tickets }}</strong>
              </span>
              <span
                class="px-2.5 py-1 rounded-md border inline-flex items-center gap-1.5 font-medium tabular-nums bg-bg-surface"
                :class="
                  business.sla.breached_tickets > 0
                    ? 'text-status-danger border-status-danger/40'
                    : 'text-status-success border-border-subtle'
                "
              >
                <span
                  class="w-1.5 h-1.5 rounded-full shrink-0"
                  :class="business.sla.breached_tickets > 0 ? 'bg-status-danger' : 'bg-status-success'"
                ></span>
                <span>履约率 {{ business.sla.overall_compliance_percent }}%</span>
              </span>
            </div>
          </div>

          <!-- P0-P4 SLA Tiers Table -->
          <div class="overflow-x-auto rounded-lg border border-border-subtle">
            <table class="w-full text-left border-collapse text-xs">
              <thead>
                <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                  <th class="py-2.5 px-3.5 font-semibold">级别</th>
                  <th class="py-2.5 px-3 font-semibold">响应</th>
                  <th class="py-2.5 px-3 font-semibold">解决</th>
                  <th class="py-2.5 px-3 font-semibold text-right">总量</th>
                  <th class="py-2.5 px-3 font-semibold text-right">待办 / 闭环 / 超期</th>
                  <th class="py-2.5 px-3 font-semibold">履约率</th>
                  <th class="py-2.5 px-3 font-semibold">处置策略</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-border-subtle">
                <tr
                  v-for="tier in business.sla.tiers"
                  :key="tier.priority"
                  class="hover:bg-bg-hover/60 transition-colors duration-150"
                >
                  <td class="py-2.5 px-3.5 whitespace-nowrap">
                    <span
                      class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-medium border"
                      :class="priorityBadgeClass(tier.priority)"
                    >
                      <Flame v-if="tier.priority === 'P0'" class="w-3 h-3" />
                      <ShieldCheck v-else class="w-3 h-3" />
                      <span>{{ tier.priority }} · {{ tier.level_label }}</span>
                    </span>
                  </td>
                  <td class="py-2.5 px-3 whitespace-nowrap tabular-nums text-text-main">{{ tier.response_sla }}</td>
                  <td class="py-2.5 px-3 whitespace-nowrap tabular-nums text-text-main">{{ tier.resolution_sla }}</td>
                  <td class="py-2.5 px-3 text-right font-semibold tabular-nums text-text-main">{{ tier.total_count }}</td>
                  <td class="py-2.5 px-3 text-right tabular-nums text-text-secondary whitespace-nowrap">
                    {{ tier.open_count }} / {{ tier.closed_count }} /
                    <span :class="tier.breached_count > 0 ? 'text-status-danger font-semibold' : ''">
                      {{ tier.breached_count }}
                    </span>
                  </td>
                  <td class="py-2.5 px-3 min-w-[150px]">
                    <div v-if="tier.has_tickets" class="flex items-center gap-2">
                      <div
                        class="flex-1 h-2 rounded-full overflow-hidden"
                        :style="{ backgroundColor: slaMeterTrackColor(tier.compliance_rate_percent) }"
                      >
                        <div
                          class="h-full rounded-full transition-[width] duration-300"
                          :style="{
                            width: `${tier.compliance_rate_percent}%`,
                            backgroundColor: slaMeterFillColor(tier.compliance_rate_percent),
                          }"
                        ></div>
                      </div>
                      <span class="tabular-nums font-semibold text-text-main w-11 text-right">
                        {{ tier.compliance_rate_percent }}%
                      </span>
                    </div>
                    <span v-else class="text-[11px] text-text-muted">暂无工单</span>
                  </td>
                  <td class="py-2.5 px-3 text-text-secondary">{{ tier.action_policy }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- Recent Tickets Ledger -->
          <div class="space-y-2.5">
            <div class="flex items-center justify-between">
              <h3 class="text-xs font-semibold text-text-main">近期工单</h3>
              <span class="text-[11px] text-text-muted tabular-nums">{{ business.sla.recent_tickets.length }} 条</span>
            </div>

            <div class="overflow-x-auto rounded-lg border border-border-subtle">
              <table class="w-full text-left border-collapse text-xs">
                <thead>
                  <tr class="bg-bg-surface text-[11px] text-text-secondary border-b border-border-subtle">
                    <th class="py-2.5 px-3.5 font-semibold">编号</th>
                    <th class="py-2.5 px-3 font-semibold">级别</th>
                    <th class="py-2.5 px-3 font-semibold">标题</th>
                    <th class="py-2.5 px-3 font-semibold">受理部门</th>
                    <th class="py-2.5 px-3 font-semibold">SLA 状态</th>
                    <th class="py-2.5 px-3 font-semibold">时效</th>
                    <th class="py-2.5 px-3 font-semibold text-right">创建时间</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-border-subtle">
                  <tr v-if="business.sla.recent_tickets.length === 0">
                    <td colspan="7" class="py-8 text-center text-text-muted">
                      暂无记录
                    </td>
                  </tr>
                  <tr
                    v-for="ticket in business.sla.recent_tickets"
                    :key="ticket.ticket_id"
                    class="hover:bg-bg-hover/60 transition-colors duration-150"
                  >
                    <td class="py-2.5 px-3.5 font-medium text-text-secondary tabular-nums whitespace-nowrap">{{ ticket.ticket_id }}</td>
                    <td class="py-2.5 px-3 whitespace-nowrap">
                      <span
                        class="px-2 py-0.5 rounded-md text-[10px] font-semibold border"
                        :class="priorityBadgeClass(ticket.priority)"
                      >
                        {{ ticket.priority }}
                      </span>
                    </td>
                    <td class="py-2.5 px-3 font-medium text-text-main max-w-[260px] truncate" :title="ticket.title">
                      {{ ticket.title }}
                    </td>
                    <td class="py-2.5 px-3 text-text-secondary whitespace-nowrap">{{ ticket.department_name || ticket.department }}</td>
                    <td class="py-2.5 px-3 whitespace-nowrap">
                      <span
                        class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10px] font-medium border"
                        :class="ticketSlaBadgeClass(ticket.sla_state)"
                      >
                        <CheckCircle2 v-if="ticket.sla_state === '已闭环'" class="w-3 h-3" />
                        <Clock v-else-if="ticket.sla_state === '履约中'" class="w-3 h-3" />
                        <span
                          v-else-if="ticket.sla_state === '已取消'"
                          class="w-1.5 h-1.5 rounded-full bg-text-muted shrink-0"
                        ></span>
                        <span v-else class="w-1.5 h-1.5 rounded-full bg-status-danger shrink-0"></span>
                        <span>{{ ticket.sla_state }}</span>
                      </span>
                    </td>
                    <td class="py-2.5 px-3 text-text-secondary tabular-nums whitespace-nowrap">
                      {{ ticket.response_sla }} / {{ ticket.resolution_sla }}
                    </td>
                    <td class="py-2.5 px-3 text-right tabular-nums text-text-muted whitespace-nowrap">
                      {{ formatIsoTime(ticket.created_at) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount } from 'vue';
import { useRouter } from 'vue-router';
import {
  Activity,
  ShieldCheck,
  RefreshCw,
  MessageSquare,
  Clock,
  X,
  Database,
  Server,
  Layers,
  Cpu,
  CheckCircle2,
  Radio,
  Coins,
  Zap,
  ClipboardCheck,
  BarChart3,
  Table2,
  Wrench,
  Flame,
  GitBranch,
  BookOpen,
  Workflow,
  ShieldAlert,
} from 'lucide-vue-next';
import { useAuthStore } from '../stores/authStore';
import { usePreferencesStore } from '../stores/preferencesStore';
import FuseButton from '../components/ui/FuseButton.vue';
import RubberSegment from '../components/ui/RubberSegment.vue';
import StatusMark from '../components/ui/StatusMark.vue';

const router = useRouter();
const authStore = useAuthStore();
const preferencesStore = usePreferencesStore();

// Validated Dataviz Ordinal Blue Ramps (light #ffffff & dark #0f172a)
const TTFT_ORDINAL_LIGHT = ['#86b6ef', '#5598e7', '#2a78d6', '#1c5cab', '#0d366b'];
const TTFT_ORDINAL_DARK = ['#184f95', '#256abf', '#3987e5', '#6da7ec', '#9ec5f4'];

const windowOptions = [
  { value: '24h', label: '24h' },
  { value: '7d', label: '7d' },
  { value: '30d', label: '30d' },
  { value: 'all', label: '全部' },
];

const pollingOptions = [
  { value: 0, label: '关闭' },
  { value: 15000, label: '15s' },
  { value: 30000, label: '30s' },
];

const auditStatusFilters = [
  { value: 'ALL', label: '全部' },
  { value: 'success', label: '成功' },
  { value: 'error', label: '异常' },
];

const faithfulnessFilters = [
  { value: 'ALL', label: '全部' },
  { value: 'ALERT', label: '告警' },
];

const selectedWindow = ref('all');
const pollingIntervalMs = ref(0);
const isManualRefreshing = ref(false);
const isSilentRefreshing = ref(false);
const hasLoadedOnce = ref(false);
const errorMessage = ref('');

const ttftViewMode = ref('chart');
const toolsViewMode = ref('chart');
const auditFilter = ref('ALL');
const faithfulnessFilter = ref('ALL');
const hoveredTtftIdx = ref(null);
const hoveredToolIdx = ref(null);

let pollTimer = null;
let activeAbortController = null;
let isUnmounted = false;

const overview = reactive({
  generated_at: '',
  system_health: {
    overall_status: 'HEALTHY',
    components: [],
    llm_engine: {
      provider: '',
      model: '',
      active_engine: '',
      thinking: false,
      has_api_key: false,
      api_key_masked: '',
    },
    qdrant: {
      status: 'healthy',
      client_mode: 'local_storage',
      points_count: 0,
      vector_size: 1024,
    },
    active_ingestion_tasks: 0,
  },
  telemetry: {
    persistence: {
      backend: 'memory',
      window: 'all',
      window_start: null,
      event_count: 0,
      trace_count: 0,
      backfilled_event_count: 0,
      last_event_at: null,
    },
    active_websocket_connections: 0,
    celery_queue_depth: 0,
    tokens: {
      input_tokens: 0,
      output_tokens: 0,
      cached_tokens: 0,
      total_tokens: 0,
      prefix_cache_hit_rate_percent: 0,
      by_model: [],
    },
    prompt_cache: {
      hits: 0,
      misses: 0,
      total_lookups: 0,
      hit_rate_percent: 0,
      cached_tokens: 0,
      prefix_cache_rate_percent: 0,
    },
    ttft: {
      total_observations: 0,
      avg_ms: 0,
      buckets: [
        { bucket: '<= 100ms', le_key: '0.1', count: 0, share_percent: 0 },
        { bucket: '100ms - 250ms', le_key: '0.25', count: 0, share_percent: 0 },
        { bucket: '250ms - 500ms', le_key: '0.5', count: 0, share_percent: 0 },
        { bucket: '500ms - 1.5s', le_key: '1.5', count: 0, share_percent: 0 },
        { bucket: '> 1.5s', le_key: '+Inf', count: 0, share_percent: 0 },
      ],
    },
    tools: {
      registered_count: 0,
      total_calls: 0,
      success_calls: 0,
      error_calls: 0,
      success_rate_percent: 0,
      by_tool: [],
      recent_audits: [],
    },
    cognitive: {
      routing: {
        total_routed: 0,
        compound_count: 0,
        llm_fallback_count: 0,
        by_intent: [],
        by_tier: [],
        recent_decisions: [],
      },
      rewriting: {
        total_rewrites: 0,
        llm_rewrite_count: 0,
        deterministic_count: 0,
        coreference_resolved_count: 0,
        fallback_count: 0,
        unified_pass_count: 0,
        unified_pass_rate_percent: 0,
        llm_hit_rate_percent: 0,
        fallback_rate_percent: 0,
        avg_latency_ms: 0,
        by_domain: [],
        recent_samples: [],
      },
      slots: {
        total_extractions: 0,
        complete_count: 0,
        clarification_count: 0,
        hybrid_llm_count: 0,
        multi_turn_merge_count: 0,
      },
      hyde: {
        total_generations: 0,
        llm_count: 0,
        deterministic_count: 0,
        disabled_count: 0,
        cache_hit_count: 0,
        cache_hit_rate_percent: 0,
        fallback_count: 0,
        unified_pass_count: 0,
        unified_pass_rate_percent: 0,
        llm_hit_rate_percent: 0,
        fallback_rate_percent: 0,
        avg_latency_ms: 0,
        by_domain: [],
        recent_samples: [],
      },
      catalog: {
        version: 0,
        doc_count: 0,
        builtin_count: 0,
        uploaded_count: 0,
        estimated_tokens: 0,
        updated_at: '',
      },
    },
    tracing: {
      otel_enabled: false,
      otel_configured: false,
      langfuse_enabled: false,
      langfuse_configured: false,
      langfuse_host: '',
      total_traces: 0,
      recent_traces: [],
    },
    faithfulness: {
      sampling_enabled: false,
      sampling_rate: 0.25,
      alert_threshold: 0.7,
      total_sampled: 0,
      low_score_alerts: 0,
      alert_rate_percent: 0,
      avg_score: null,
      recent_samples: [],
      recent_alerts: [],
    },
  },
  business: {
    chat: {
      active_sessions: 0,
      total_sessions: 0,
      total_messages: 0,
      user_messages: 0,
      assistant_messages: 0,
      avg_thinking_seconds: 0,
    },
    approvals: {
      pending_count: 0,
      approved_count: 0,
      rejected_count: 0,
      closed_count: 0,
      total_count: 0,
      closure_rate_percent: 0,
    },
    sla: {
      total_tickets: 0,
      open_tickets: 0,
      closed_tickets: 0,
      cancelled_tickets: 0,
      breached_tickets: 0,
      overall_compliance_percent: 100,
      tiers: [],
      recent_tickets: [],
    },
  },
});

const systemHealth = computed(() => overview.system_health);
const telemetry = computed(() => overview.telemetry);
const business = computed(() => overview.business);
const telemetryPersistence = computed(() => telemetry.value.persistence || {
  backend: 'memory',
  window: selectedWindow.value,
  window_start: null,
  event_count: 0,
  trace_count: 0,
  backfilled_event_count: 0,
  last_event_at: null,
});
const persistenceBadgeLabel = computed(() => {
  const backend = String(telemetryPersistence.value.backend || 'memory').toLowerCase();
  if (backend === 'mysql') return 'MySQL';
  if (backend === 'sqlite') return 'SQLite';
  return '内存';
});
const persistenceBadgeTitle = computed(() => {
  const p = telemetryPersistence.value;
  const parts = [
    `数据源: ${persistenceBadgeLabel.value}`,
    `事件 ${formatInteger(p.event_count)}`,
    `链路 ${formatInteger(p.trace_count)}`,
  ];
  const backfilled = Number(p.backfilled_event_count || 0);
  if (backfilled > 0) {
    parts.push(`含历史回溯 ${formatInteger(backfilled)} 条`);
  }
  return parts.join(' · ');
});
const tokenPrefixHitRate = computed(() => {
  const explicit = telemetry.value.tokens?.prefix_cache_hit_rate_percent;
  if (explicit !== undefined && explicit !== null) {
    return Number(explicit).toFixed(1);
  }
  const inp = Number(telemetry.value.tokens?.input_tokens || 0);
  const cached = Number(telemetry.value.tokens?.cached_tokens || 0);
  return inp > 0 ? ((cached / inp) * 100).toFixed(1) : '0.0';
});
const promptPrefixCacheRate = computed(() => {
  const explicit = telemetry.value.prompt_cache?.prefix_cache_rate_percent;
  if (explicit !== undefined && explicit !== null) {
    return Number(explicit).toFixed(1);
  }
  return tokenPrefixHitRate.value;
});
const cognitiveRouting = computed(() => telemetry.value.cognitive?.routing || {
  total_routed: 0,
  compound_count: 0,
  llm_fallback_count: 0,
  by_intent: [],
  by_tier: [],
  recent_decisions: [],
});
const cognitiveRewriting = computed(() => telemetry.value.cognitive?.rewriting || {
  total_rewrites: 0,
  llm_rewrite_count: 0,
  deterministic_count: 0,
  coreference_resolved_count: 0,
  fallback_count: 0,
  unified_pass_count: 0,
  unified_pass_rate_percent: 0,
  llm_hit_rate_percent: 0,
  fallback_rate_percent: 0,
  avg_latency_ms: 0,
  by_domain: [],
  recent_samples: [],
});
const cognitiveSlots = computed(() => telemetry.value.cognitive?.slots || {
  total_extractions: 0,
  complete_count: 0,
  clarification_count: 0,
  hybrid_llm_count: 0,
  multi_turn_merge_count: 0,
});
const cognitiveHyde = computed(() => telemetry.value.cognitive?.hyde || {
  total_generations: 0,
  llm_count: 0,
  deterministic_count: 0,
  disabled_count: 0,
  cache_hit_count: 0,
  cache_hit_rate_percent: 0,
  fallback_count: 0,
  unified_pass_count: 0,
  unified_pass_rate_percent: 0,
  llm_hit_rate_percent: 0,
  fallback_rate_percent: 0,
  avg_latency_ms: 0,
  by_domain: [],
  recent_samples: [],
});
const cognitiveCatalog = computed(() => telemetry.value.cognitive?.catalog || {
  version: 0,
  doc_count: 0,
  builtin_count: 0,
  uploaded_count: 0,
  estimated_tokens: 0,
  updated_at: '',
});
const telemetryTracing = computed(() => telemetry.value.tracing || {
  otel_enabled: false,
  otel_configured: false,
  langfuse_enabled: false,
  langfuse_configured: false,
  langfuse_host: '',
  total_traces: 0,
  recent_traces: [],
});
const telemetryFaithfulness = computed(() => telemetry.value.faithfulness || {
  sampling_enabled: false,
  sampling_rate: 0.25,
  alert_threshold: 0.7,
  total_sampled: 0,
  low_score_alerts: 0,
  alert_rate_percent: 0,
  avg_score: null,
  recent_samples: [],
  recent_alerts: [],
});
const otelStatusLabel = computed(() => {
  if (!telemetryTracing.value.otel_enabled) return '未启用';
  return telemetryTracing.value.otel_configured ? '已配置' : '本地缓冲';
});
const langfuseStatusLabel = computed(() => {
  if (!telemetryTracing.value.langfuse_enabled) return '未启用';
  return telemetryTracing.value.langfuse_configured ? '已连接' : '离线降级';
});
const formattedAvgFaithfulness = computed(() => {
  const avg = telemetryFaithfulness.value.avg_score;
  if (avg === null || avg === undefined || Number.isNaN(Number(avg))) return '—';
  return Number(avg).toFixed(3);
});
const avgFaithfulnessPercent = computed(() => {
  const avg = telemetryFaithfulness.value.avg_score;
  if (avg === null || avg === undefined || Number.isNaN(Number(avg))) return 0;
  return Math.min(100, Math.max(0, Number(avg) * 100));
});
const mergedFaithfulnessAlerts = computed(() => {
  const samples = telemetryFaithfulness.value.recent_samples || [];
  const alerts = telemetryFaithfulness.value.recent_alerts || [];
  const seen = new Set();
  const combined = [];
  for (const item of [...alerts, ...samples.filter((s) => Boolean(s?.alert_triggered))]) {
    const key = item?.sample_id || `${item?.trace_id || ''}-${item?.timestamp || ''}-${item?.question || ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    combined.push(item);
  }
  return combined;
});
const faithfulnessAlertCount = computed(() => {
  return Math.max(
    Number(telemetryFaithfulness.value.low_score_alerts || 0),
    mergedFaithfulnessAlerts.value.length,
  );
});
const filteredFaithfulnessSamples = computed(() => {
  if (faithfulnessFilter.value === 'ALERT') {
    return mergedFaithfulnessAlerts.value;
  }
  return telemetryFaithfulness.value.recent_samples || [];
});
const routingTierLabel = (item) => {
  if (item?.label) return item.label;
  if (item?.tier === 'tier_historical') return '历史回溯';
  return item?.tier || '未知';
};
const faithfulnessProvenanceLabel = (provenance) => {
  if (provenance === 'llm') return 'LLM 裁判';
  if (provenance === 'local_fallback') return '词法兜底';
  return provenance || '异步评估';
};
const resolveRatePercent = (explicitRate, hitCount, totalCount) => {
  const total = Number(totalCount || 0);
  if (total <= 0) return '0.0';
  if (explicitRate !== undefined && explicitRate !== null) {
    return Number(explicitRate).toFixed(1);
  }
  const hits = Number(hitCount || 0);
  return ((hits / total) * 100).toFixed(1);
};
const hydeCacheHitRate = computed(() => resolveRatePercent(
  cognitiveHyde.value.cache_hit_rate_percent,
  cognitiveHyde.value.cache_hit_count,
  cognitiveHyde.value.total_generations,
));
const hydeUnifiedPassRate = computed(() => resolveRatePercent(
  cognitiveHyde.value.unified_pass_rate_percent,
  cognitiveHyde.value.unified_pass_count,
  cognitiveHyde.value.total_generations,
));
const hydeLlmHitRate = computed(() => resolveRatePercent(
  cognitiveHyde.value.llm_hit_rate_percent,
  cognitiveHyde.value.llm_count,
  cognitiveHyde.value.total_generations,
));
const hydeFallbackRate = computed(() => resolveRatePercent(
  cognitiveHyde.value.fallback_rate_percent,
  cognitiveHyde.value.fallback_count,
  cognitiveHyde.value.total_generations,
));
const hydeActiveDomains = computed(() => {
  return (cognitiveHyde.value.by_domain || []).filter((d) => Number(d?.count || 0) > 0);
});
const rewriteUnifiedPassRate = computed(() => resolveRatePercent(
  cognitiveRewriting.value.unified_pass_rate_percent,
  cognitiveRewriting.value.unified_pass_count,
  cognitiveRewriting.value.total_rewrites,
));
const rewriteLlmHitRate = computed(() => resolveRatePercent(
  cognitiveRewriting.value.llm_hit_rate_percent,
  cognitiveRewriting.value.llm_rewrite_count,
  cognitiveRewriting.value.total_rewrites,
));
const rewriteFallbackRate = computed(() => resolveRatePercent(
  cognitiveRewriting.value.fallback_rate_percent,
  cognitiveRewriting.value.fallback_count,
  cognitiveRewriting.value.total_rewrites,
));
const slotCompletionRate = computed(() => {
  const total = Number(cognitiveSlots.value.total_extractions || 0);
  const comp = Number(cognitiveSlots.value.complete_count || 0);
  if (total <= 0) return '0.0';
  return ((comp / total) * 100).toFixed(1);
});
const rewriteMethodLabel = (method) => {
  if (method === 'llm' || method === 'llm_rewrite') return 'LLM 改写';
  if (method === 'deterministic') return '规则改写';
  if (method === 'passthrough') return '直通';
  return method || '规则改写';
};
const hydeMethodLabel = (method) => {
  if (method === 'llm') return 'LLM 生成';
  if (method === 'deterministic') return '规则模板';
  if (method === 'disabled') return '已停用';
  return method || '规则模板';
};
const componentHealthList = computed(() => systemHealth.value.components || []);
const llmEngineMeta = computed(() => systemHealth.value.llm_engine || {});
const qdrantMeta = computed(() => systemHealth.value.qdrant || {});

const overallHealthMarkStatus = computed(() => {
  if (isManualRefreshing.value || isSilentRefreshing.value) return 'running';
  return systemHealth.value.overall_status === 'HEALTHY' ? 'success' : 'warning';
});

const overallHealthLabel = computed(() => {
  return systemHealth.value.overall_status === 'HEALTHY' ? '正常' : '降级';
});

const formattedGeneratedAt = computed(() => {
  if (!overview.generated_at) return '—';
  return formatIsoTime(overview.generated_at);
});

const tokenSplit = computed(() => {
  const inp = Number(telemetry.value.tokens.input_tokens || 0);
  const out = Number(telemetry.value.tokens.output_tokens || 0);
  const total = inp + out;
  if (total <= 0) {
    return { inputPct: 0, outputPct: 0 };
  }
  if (inp > 0 && out === 0) {
    return { inputPct: 100, outputPct: 0 };
  }
  if (out > 0 && inp === 0) {
    return { inputPct: 0, outputPct: 100 };
  }
  const inputPct = Math.min(99, Math.max(1, Math.round((inp / total) * 100)));
  return { inputPct, outputPct: 100 - inputPct };
});

// TTFT SVG Chart Geometry (columns <= 24px wide, 4px rounded top)
const ttftMaxCount = computed(() => {
  const counts = (telemetry.value.ttft.buckets || []).map((b) => Number(b.count || 0));
  const rawMax = Math.max(4, ...counts);
  return Math.ceil(rawMax / 4) * 4;
});

const ttftYAxisTicks = computed(() => {
  const maxVal = ttftMaxCount.value;
  const plotTop = 20;
  const plotBottom = 186;
  const steps = 4;
  const ticks = [];
  for (let i = 0; i <= steps; i += 1) {
    const value = Math.round((maxVal / steps) * i);
    const y = plotBottom - ((plotBottom - plotTop) * i) / steps;
    ticks.push({ value, label: formatCompactNumber(value), y });
  }
  return ticks;
});

const ttftChartBars = computed(() => {
  const buckets = telemetry.value.ttft.buckets || [];
  const palette = preferencesStore.isDark ? TTFT_ORDINAL_DARK : TTFT_ORDINAL_LIGHT;
  const plotLeft = 48;
  const plotWidth = 452;
  const plotTop = 20;
  const plotBottom = 186;
  const plotHeight = plotBottom - plotTop;
  const maxVal = ttftMaxCount.value;
  const count = Math.max(1, buckets.length);
  const slotWidth = plotWidth / count;
  const barWidth = 24;

  return buckets.map((b, idx) => {
    const val = Number(b.count || 0);
    const ratio = maxVal > 0 ? val / maxVal : 0;
    const barHeight = val > 0 ? Math.max(4, Math.round(ratio * plotHeight)) : 0;
    const centerX = plotLeft + slotWidth * idx + slotWidth / 2;
    return {
      ...b,
      count: val,
      color: palette[idx % palette.length],
      barWidth,
      barX: centerX - barWidth / 2,
      barY: plotBottom - barHeight,
      barHeight,
      centerX,
      hitX: plotLeft + slotWidth * idx,
      hitWidth: slotWidth,
    };
  });
});

const activeTtftItem = computed(() => {
  if (hoveredTtftIdx.value === null) return null;
  return ttftChartBars.value[hoveredTtftIdx.value] || null;
});

// Tool Invocation Horizontal Stacked Bar Chart Geometry
const toolMaxCount = computed(() => {
  const totals = (telemetry.value.tools.by_tool || []).map((t) => Number(t.total_count || 0));
  const rawMax = Math.max(4, ...totals);
  return Math.ceil(rawMax / 4) * 4;
});

const toolChartRows = computed(() => {
  const tools = telemetry.value.tools.by_tool || [];
  const maxVal = toolMaxCount.value;
  const plotLeft = 168;
  const maxBarSpace = 328;
  const rowGap = 32;
  const topOffset = 14;

  return tools.map((t, idx) => {
    const succ = Number(t.success_count || 0);
    const err = Number(t.error_count || 0);
    const total = succ + err;
    const y = topOffset + idx * rowGap;
    const hasBoth = succ > 0 && err > 0;
    const gapPx = hasBoth ? 2 : 0;

    const totalPx = maxVal > 0 && total > 0 ? Math.max(6, Math.round((total / maxVal) * maxBarSpace)) : 0;
    let successWidth = total > 0 ? Math.round((succ / total) * (totalPx - gapPx)) : 0;
    let errorWidth = total > 0 ? Math.max(0, totalPx - gapPx - successWidth) : 0;
    if (succ > 0 && successWidth < 4) successWidth = 4;
    if (err > 0 && errorWidth < 4) errorWidth = 4;

    const errorX = plotLeft + successWidth + gapPx;
    const endX = plotLeft + successWidth + (err > 0 ? gapPx + errorWidth : 0);

    return {
      ...t,
      success_count: succ,
      error_count: err,
      total_count: total,
      y,
      successWidth,
      errorWidth,
      errorX,
      labelX: endX + 8,
    };
  });
});

const toolChartPlotBottom = computed(() => {
  const rows = Math.max(1, toolChartRows.value.length);
  return 14 + rows * 32 + 4;
});

const toolChartHeight = computed(() => toolChartPlotBottom.value + 28);

const toolXAxisTicks = computed(() => {
  const maxVal = toolMaxCount.value;
  const plotLeft = 168;
  const maxBarSpace = 328;
  const steps = 4;
  const ticks = [];
  for (let i = 0; i <= steps; i += 1) {
    const val = Math.round((maxVal / steps) * i);
    const x = plotLeft + (maxBarSpace * i) / steps;
    ticks.push({ value: val, label: formatCompactNumber(val), x });
  }
  return ticks;
});

const activeToolRow = computed(() => {
  if (hoveredToolIdx.value === null) return null;
  return toolChartRows.value[hoveredToolIdx.value] || null;
});

const filteredToolAudits = computed(() => {
  const audits = telemetry.value.tools.recent_audits || [];
  if (auditFilter.value === 'ALL') return audits;
  return audits.filter((a) => a.status === auditFilter.value);
});

const formatInteger = (val) => {
  return Number(val || 0).toLocaleString();
};

const formatCompactNumber = (val) => {
  const n = Number(val || 0);
  if (n >= 1000000) return `${(n / 1000000).toFixed(1)}M`;
  if (n >= 10000) return `${(n / 1000).toFixed(1)}K`;
  return n.toLocaleString();
};

const formatIsoTime = (iso) => {
  if (!iso) return '—';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString('zh-CN', {
      hour12: false,
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  } catch {
    return iso;
  }
};

const truncateLabel = (text, maxLen) => {
  const str = String(text || '');
  if (str.length <= maxLen) return str;
  return `${str.slice(0, maxLen - 1)}…`;
};

const topRoundedBarPath = (x, y, w, h, r) => {
  if (h <= 0 || w <= 0) return '';
  const radius = Math.min(r, w / 2, h);
  const bottom = y + h;
  return [
    `M ${x} ${bottom}`,
    `L ${x} ${y + radius}`,
    `Q ${x} ${y} ${x + radius} ${y}`,
    `L ${x + w - radius} ${y}`,
    `Q ${x + w} ${y} ${x + w} ${y + radius}`,
    `L ${x + w} ${bottom}`,
    'Z',
  ].join(' ');
};

const rightRoundedOrFlatBarPath = (x, y, w, h, r) => {
  if (w <= 0 || h <= 0) return '';
  const radius = Math.min(r, w / 2, h / 2);
  if (radius <= 0) {
    return `M ${x} ${y} H ${x + w} V ${y + h} H ${x} Z`;
  }
  return [
    `M ${x} ${y}`,
    `L ${x + w - radius} ${y}`,
    `Q ${x + w} ${y} ${x + w} ${y + radius}`,
    `L ${x + w} ${y + h - radius}`,
    `Q ${x + w} ${y + h} ${x + w - radius} ${y + h}`,
    `L ${x} ${y + h}`,
    'Z',
  ].join(' ');
};

const resolveComponentIcon = (key) => {
  if (key === 'database') return Database;
  if (key === 'redis') return Server;
  if (key === 'qdrant') return Layers;
  return Cpu;
};

const isHealthyStatus = (status) => {
  return status === 'UP' || status === 'READY' || status === 'HEALTHY';
};

const healthBadgeClass = (status) => {
  if (isHealthyStatus(status)) {
    return 'bg-emerald-500/10 text-emerald-800 dark:text-emerald-300 border-emerald-500/30';
  }
  return 'bg-amber-500/10 text-amber-800 dark:text-amber-300 border-amber-500/30';
};

const healthText = (status) => {
  if (status === 'UP') return '在线';
  if (status === 'READY' || status === 'HEALTHY') return '就绪';
  if (status === 'FALLBACK') return '离线兜底';
  return '降级';
};

const priorityBadgeClass = (priority) => {
  if (priority === 'P0') return 'bg-rose-500/15 text-rose-800 dark:text-rose-300 border-rose-500/30';
  if (priority === 'P1') return 'bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/30';
  if (priority === 'P2') return 'bg-blue-500/15 text-blue-800 dark:text-blue-300 border-blue-500/30';
  return 'bg-slate-200/70 dark:bg-slate-800 text-text-secondary border-border-subtle';
};

const slaMeterFillColor = (rate) => {
  if (rate >= 95) return '#0ca30c';
  if (rate >= 80) return '#fab219';
  return '#d03b3b';
};

const slaMeterTrackColor = (rate) => {
  if (rate >= 95) return 'rgba(12, 163, 12, 0.16)';
  if (rate >= 80) return 'rgba(250, 178, 25, 0.20)';
  return 'rgba(208, 59, 59, 0.18)';
};

const ticketSlaBadgeClass = (slaState) => {
  if (slaState === '已闭环') return 'bg-emerald-500/10 text-emerald-800 dark:text-emerald-300 border-emerald-500/30';
  if (slaState === '履约中') return 'bg-blue-500/10 text-blue-800 dark:text-blue-300 border-blue-500/30';
  if (slaState === '已取消') return 'bg-bg-surface text-text-muted border-border-subtle';
  return 'bg-rose-500/10 text-rose-800 dark:text-rose-300 border-rose-500/30';
};

const handleAuthFailure = (status, message) => {
  if (status === 401) {
    authStore.handleUnauthorized();
    router.replace({ path: '/login', query: { redirect: '/admin/monitoring' } });
    return true;
  }
  if (status === 403) {
    authStore.setPermissionNotice(message || '仅限系统管理员访问');
    router.replace('/');
    return true;
  }
  return false;
};

const loadOverview = async (silent = false) => {
  if (isUnmounted) return;
  if (silent) {
    if (isSilentRefreshing.value || isManualRefreshing.value) return;
    isSilentRefreshing.value = true;
  } else {
    isManualRefreshing.value = true;
    errorMessage.value = '';
  }

  if (activeAbortController) {
    activeAbortController.abort();
    activeAbortController = null;
  }
  const controller = new AbortController();
  activeAbortController = controller;

  try {
    const query = new URLSearchParams({ window: selectedWindow.value });
    const resp = await fetch(`/api/v1/admin/monitoring/overview?${query.toString()}`, {
      headers: authStore.getAuthHeaders(),
      signal: controller.signal,
    });
    const json = await resp.json().catch(() => ({}));
    if (isUnmounted || controller.signal.aborted) return;
    if (!resp.ok) {
      if (handleAuthFailure(resp.status, json.message)) return;
      throw new Error(json.message || '加载失败');
    }
    if (json.data) {
      overview.generated_at = json.data.generated_at || '';
      if (json.data.system_health) {
        Object.assign(overview.system_health, json.data.system_health);
      }
      if (json.data.telemetry) {
        const {
          persistence: incomingPersistence,
          tokens: incomingTokens,
          prompt_cache: incomingPromptCache,
          cognitive: incomingCognitive,
          tracing: incomingTracing,
          faithfulness: incomingFaithfulness,
          ...restTelemetry
        } = json.data.telemetry;
        Object.assign(overview.telemetry, restTelemetry);
        if (incomingPersistence && typeof incomingPersistence === 'object') {
          Object.assign(overview.telemetry.persistence, {
            backend: 'memory',
            window: selectedWindow.value,
            window_start: null,
            event_count: 0,
            trace_count: 0,
            backfilled_event_count: 0,
            last_event_at: null,
            ...incomingPersistence,
          });
        }
        if (incomingTokens && typeof incomingTokens === 'object') {
          Object.assign(overview.telemetry.tokens, {
            input_tokens: 0,
            output_tokens: 0,
            cached_tokens: 0,
            total_tokens: 0,
            prefix_cache_hit_rate_percent: 0,
            by_model: [],
            ...incomingTokens,
          });
        }
        if (incomingPromptCache && typeof incomingPromptCache === 'object') {
          Object.assign(overview.telemetry.prompt_cache, {
            hits: 0,
            misses: 0,
            total_lookups: 0,
            hit_rate_percent: 0,
            cached_tokens: 0,
            prefix_cache_rate_percent: 0,
            ...incomingPromptCache,
          });
        }
        if (incomingTracing && typeof incomingTracing === 'object') {
          Object.assign(overview.telemetry.tracing, {
            otel_enabled: false,
            otel_configured: false,
            langfuse_enabled: false,
            langfuse_configured: false,
            langfuse_host: '',
            total_traces: 0,
            recent_traces: [],
            ...incomingTracing,
          });
        }
        if (incomingFaithfulness && typeof incomingFaithfulness === 'object') {
          Object.assign(overview.telemetry.faithfulness, {
            sampling_enabled: false,
            sampling_rate: 0.25,
            alert_threshold: 0.7,
            total_sampled: 0,
            low_score_alerts: 0,
            alert_rate_percent: 0,
            avg_score: null,
            recent_samples: [],
            recent_alerts: [],
            ...incomingFaithfulness,
          });
        }
        if (incomingCognitive && typeof incomingCognitive === 'object') {
          if (incomingCognitive.routing) {
            Object.assign(overview.telemetry.cognitive.routing, incomingCognitive.routing);
          }
          if (incomingCognitive.rewriting) {
            Object.assign(overview.telemetry.cognitive.rewriting, {
              unified_pass_count: 0,
              unified_pass_rate_percent: null,
              llm_hit_rate_percent: null,
              fallback_rate_percent: null,
              ...incomingCognitive.rewriting,
            });
          }
          if (incomingCognitive.slots) {
            Object.assign(overview.telemetry.cognitive.slots, incomingCognitive.slots);
          }
          if (incomingCognitive.hyde) {
            Object.assign(overview.telemetry.cognitive.hyde, {
              cache_hit_rate_percent: null,
              unified_pass_count: 0,
              unified_pass_rate_percent: null,
              llm_hit_rate_percent: null,
              fallback_rate_percent: null,
              ...incomingCognitive.hyde,
            });
          }
          if (incomingCognitive.catalog) {
            Object.assign(overview.telemetry.cognitive.catalog, {
              version: 0,
              doc_count: 0,
              builtin_count: 0,
              uploaded_count: 0,
              estimated_tokens: 0,
              updated_at: '',
              ...incomingCognitive.catalog,
            });
          }
        }
      }
      if (json.data.business) {
        const { sla: incomingSla, ...restBusiness } = json.data.business;
        Object.assign(overview.business, restBusiness);
        if (incomingSla && typeof incomingSla === 'object') {
          Object.assign(overview.business.sla, {
            total_tickets: 0,
            open_tickets: 0,
            closed_tickets: 0,
            cancelled_tickets: 0,
            breached_tickets: 0,
            overall_compliance_percent: 100,
            tiers: [],
            recent_tickets: [],
            ...incomingSla,
          });
        }
      }
      hasLoadedOnce.value = true;
    }
  } catch (err) {
    if (err?.name === 'AbortError' || isUnmounted) return;
    if (!silent) {
      errorMessage.value = err.message || '网络异常，请检查后端服务';
    }
  } finally {
    if (activeAbortController === controller) {
      activeAbortController = null;
      if (!isUnmounted) {
        isManualRefreshing.value = false;
        isSilentRefreshing.value = false;
      }
    }
  }
};

const stopPolling = () => {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
};

const restartPolling = (intervalMs) => {
  stopPolling();
  if (!isUnmounted && intervalMs > 0) {
    pollTimer = setInterval(() => {
      loadOverview(true);
    }, intervalMs);
  }
};

watch(selectedWindow, () => {
  loadOverview(false);
});

watch(pollingIntervalMs, (nextVal) => {
  restartPolling(Number(nextVal || 0));
});

onMounted(() => {
  isUnmounted = false;
  loadOverview(false);
});

onBeforeUnmount(() => {
  isUnmounted = true;
  stopPolling();
  if (activeAbortController) {
    activeAbortController.abort();
    activeAbortController = null;
  }
});
</script>

<style scoped>
.viz-root {
  --viz-surface: #ffffff;
  --viz-ink-primary: #09090b;
  --viz-ink-secondary: #52525b;
  --viz-ink-muted: #71717a;
  --viz-gridline: #e4e4e7;
  --viz-axis: #a1a1aa;
  --viz-series-1: #2a78d6;
  --viz-series-2: #eb6834;
}

.viz-root.viz-dark {
  --viz-surface: #141416;
  --viz-ink-primary: #fafafa;
  --viz-ink-secondary: #a1a1aa;
  --viz-ink-muted: #8a8a93;
  --viz-gridline: #27272a;
  --viz-axis: #52525b;
  --viz-series-1: #3987e5;
  --viz-series-2: #d95926;
}

.kpi-value {
  font-family: system-ui, -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
  font-variant-numeric: proportional-nums;
}

.tabular-svg-text {
  font-variant-numeric: tabular-nums;
}
</style>
