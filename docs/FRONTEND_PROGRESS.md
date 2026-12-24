# Enterprise AI Digital Assistant - 前端现代化与 ChatGPT/Gemini 范式重构全景背书白皮书

> **项目名称**：企业级 AI 数字员工平台 - 现代化终端体验重塑与 Copilot 架构升级  
> **当前运行模式**：**PRODUCTION HARDENING MODE (Sprint F-01~F-09、R-01~R-07、P-01~P-03、Issue-0079~0085、Sprint U-03 / Issue-0086~0090、Sprint U-04 / Issue-0091、Sprint U-05 / Issue-0092~0094、Sprint U-06 / Issue-0095 ~ Issue-0097、Sprint U-07 / Issue-0098 及 Sprint A-01~A-02 / Issue-0099 ~ Issue-0101 已全部闭环；其中 `Issue-0099~0101` 保持 `frontend/` 零改动)**  
> **设计范式标准**：**ChatGPT / Gemini 极简沉浸式 Web 范式 + UI/UX Pro Max 企业级生产力标准**  
> **基准规范**：[Summary.md](file:///g:/LLM_Learning/product/Summary.md) · [docs/PROJECT_PROGRESS.md](file:///g:/LLM_Learning/product/docs/PROJECT_PROGRESS.md) · [docs/SPEC.MD](file:///g:/LLM_Learning/product/docs/SPEC.MD) · [AGENTS.md](file:///g:/LLM_Learning/product/AGENTS.md) · `ui-ux-pro-max`  
> **系统最后更新**：2026-12-24  

---

## 1. 全局进度与阶段规划全景看板 (Master Frontend Progress Dashboard)

```text
====================================================================================================
[PHASE 1: 基础骨架与设计系统]   ████████████████████████████████ 100% (Sprint F-01 & F-02 全部闭环)
[PHASE 2: 流式对话与自然思考]   ████████████████████████████████ 100% (Sprint F-03 & F-04 全部闭环)
[PHASE 3: 业务协同与待办中心]   ████████████████████████████████ 100% (Sprint F-05 & F-06 全部闭环)
[PHASE 4: 多端响应与硬化验收]   ████████████████████████████████ 100% (Sprint F-07 & F-08 全部闭环)
[PHASE 5: 原生体验与组件升维]   ████████████████████████████████ 100% (Sprint F-09: Vuebits 旗舰集成全量闭环)
[PHASE 6: RBAC与管理员控制面]   ████████████████████████████████ 100% (Sprint R-05: Issue-0056~0059 全部闭环)
[PHASE 7: 认知路由与槽位净化]   ████████████████████████████████ 100% (Sprint R-06: Issue-0060~0063 全部闭环)
[PHASE 8: LLM-First与融合HyDE]  ████████████████████████████████ 100% (Sprint R-07: Issue-0064~0066 全部闭环)
[PHASE 9: 9账号与闭环工单中心]   ████████████████████████████████ 100% (Sprint R-07: Issue-0067 全部闭环)
[PHASE 10: 对话内工单HITL确认]   ████████████████████████████████ 100% (Sprint U-02: Issue-0084 全部闭环)
[PHASE 11: 工单SLA倒计时与通知]   ████████████████████████████████ 100% (Sprint U-02: Issue-0085 全部闭环)
[PHASE 12: 工单去黑话与主体纠偏]   ████████████████████████████████ 100% (Sprint U-03: Issue-0086 闭环)
[PHASE 13: WebGL流体登录与注册]   ████████████████████████████████ 100% (Sprint U-03: Issue-0087 闭环)
[PHASE 14: 工单转移流转闭环]     ████████████████████████████████ 100% (Sprint U-03: Issue-0088 闭环)
[PHASE 15: 流畅流式渲染与帧节流]   ████████████████████████████████ 100% (Sprint U-03: Issue-0089 闭环)
[PHASE 16: ThoughtLine纯JS与双主题] ████████████████████████████████ 100% (Sprint U-03: Issue-0090 闭环)
[PHASE 17: 全量制度工单与动态审批] ████████████████████████████████ 100% (Sprint U-04: Issue-0091 闭环)
[PHASE 18: 流式中止冻结与草稿隔离] ████████████████████████████████ 100% (Sprint U-05: Issue-0092 闭环)
[PHASE 19: 按需AI润色整理与预览撤销] ████████████████████████████████ 100% (Sprint U-05: Issue-0094 闭环)
[PHASE 20: Query编辑重发与流式重渲染] ████████████████████████████████ 100% (Sprint U-06: Issue-0095 闭环)
[PHASE 21: 账号静音隔离与界面去重收敛] ████████████████████████████████ 100% (Sprint U-06: Issue-0096 闭环)
[PHASE 22: Markdown排版与要点提示词] ████████████████████████████████ 100% (Sprint U-06: Issue-0097 闭环)
[PHASE 23: 管理员界面去冗与持久化看板] ████████████████████████████████ 100% (Sprint U-07: Issue-0098 闭环)
====================================================================================================
```

| 治理维度 | 当前基线状态 | 目标形态与合规标准 (ChatGPT/Gemini 范式) |
| :--- | :--- | :--- |
| **视觉与交互范式** | 单页调试态 (乱套、混杂开发黑话) | **极简沉浸式 Copilot 工作台 (类 ChatGPT / Gemini Web 架构)** |
| **开发术语脱敏** | 存在 `[WS状态]`、`TTFT`、`熔断器`、`节点代号` | **100% 抹除技术术语**，转化为自然人机语言与折叠知识胶囊 |
| **设计系统 (Design System)**| 硬编码深色样式，缺乏原子规范 | **基于 `ui-ux-pro-max` Slate-950 + 科技微光 + WCAG AA 调色板** |
| **图标与视觉元素** | 混用 Emoji (`💡`, `⚠️`, `⚙️`) | **100% 采用 Lucide 矢量 SVG 规范图标 (24x24 viewBox)** |
| **会话与状态管理** | 单一硬编码会话，不可切换 | **Pinia 集中化会话仓储，支持历史会话分组 (今天/昨天/前7天)** |
| **人机审批交互** | 原始 JSON 状态机拦截卡片 | **现代化企业审批协同凭据卡 (一键同意/驳回，直观审批流)** |
| **知识检索呈现** | 仅内部 Log 打印 | **Gemini 风格折叠小胶囊 (例: "⚡ 已核对 3 篇企业制度 · 展开来源")** |
| **端到端体验质量** | 输入卡顿、缺乏打字光标柔化 | **悬浮胶囊输入框、自适应高度、平滑打字光标、零布局抖动** |

---

## 2. 范式转换核准矩阵与“去开发化”规范 (Paradigm Shift & De-Jargon Rules)

依据用户明确要求，本重构计划严格确立 **“面向最终业务用户 (End-User Centric)”** 的铁律，所有界面元素执行如下映射转换：

```mermaid
graph TD
    subgraph Raw_Dev_Elements [原始开发与调试黑话 (彻底移除)]
        D1["[WS已连接] / [断开] 状态徽章"]
        D2["TTFT: 182ms / Tokens: 1,420"]
        D3["● ROUTER ● TOOL ● APPROVAL"]
        D4["LangGraph interrupt() 状态机挂起"]
        D5["熔断器: CLOSED / HALF_OPEN"]
        D6["ID: thread_ws_982312 会话流水号"]
    end

    subgraph User_Centric_Transform [ChatGPT / Gemini 范式转换引擎]
        T1["网络异常静默重试 / 仅断网时顶部极细通知条"]
        T2["后台静默追踪 / 用户界面零干扰"]
        T3["自然语言折叠胶囊: '已检索知识库与ERP库存'"]
        T4["企业审批协同卡: '需要主管审批确认'"]
        T5["自然降级话术: '系统繁忙，已为您转入离线工单'"]
        T6["智能自然标题: '2026 Q3 研发设备采购咨询'"]
    end

    subgraph Clean_UI_Experience [终端用户高品质体验]
        U1["干净无干扰的画布"]
        U2["高可读性 Markdown 流"]
        U3["直观高效的单据审批"]
    end

    D1 -.-> T1 --> U1
    D2 -.-> T2 --> U1
    D3 -.-> T3 --> U2
    D4 -.-> T4 --> U3
    D5 -.-> T5 --> U2
    D6 -.-> T6 --> U1
```

---

## 3. 架构蓝图与视口布局规范 (Layout Architecture & Wireframe)

界面严格遵循类似 **ChatGPT / Google Gemini** 的现代三段式弹性结构：

```text
┌─────────────────┬─────────────────────────────────────────────────────────────────────────────────────────┐
│  企业数字员工   │  [智能助手模式 ▼]  企业通用助手 (已接入企业内网知识库)                         [新建对话] [头像] │
├─────────────────┼─────────────────────────────────────────────────────────────────────────────────────────┤
│                 │                                                                                         │
│ [+ 新建对话]   │                                                                                         │
│                 │   👤 研发部 - 李工:                                                                     │
│ 【近期会话】    │   请帮我申请采购 1 台高配开发机 MacBook Pro 16，单价 22,999 元。                         │
│ 💬 设备采购申请  │                                                                                         │
│ 💬 IT网络故障排查│   -----------------------------------------------------------------------------------   │
│ 💬 员工入职指引  │                                                                                         │
│                 │   ✨ 数字员工助手:                                                                      │
│ 【我的协同】    │                                                                                         │
│ 📋 待我审批 (1) │   ┌ ⚡ 已参考《企业固定资产管理规章》并核对研发部硬件预算标准   [展开查看制度来源 ▼] ┐    │
│ 📚 规章制度检索 │   └───────────────────────────────────────────────────────────────────────────────┘     │
│                 │                                                                                         │
│                 │   已为您核对制度并生成设备采购申请单。依据公司财务制度，金额大于 ￥5,000 元需提交审批：   │
│                 │                                                                                         │
│                 │   ┌─────────────────────────────────────────────────────────────────────────┐           │
│                 │   │ 📋 大额采购审批确认单                                      单号: PR-20260922-01 │           │
│                 │   ├─────────────────────────────────────────────────────────────────────────┤           │
│                 │   │ • 申请物品: MacBook Pro 16 英寸 (M-Series)                              │           │
│                 │   │ • 采购总额: ￥22,999.00           • 申请部门: 研发部                      │           │
│                 │   │ • 申请事由: AI 数字人高算力本地调试与模型训练需求                       │           │
│                 │   ├─────────────────────────────────────────────────────────────────────────┤           │
│                 │   │ [输入审批批注意见 (可选)...                                           ] │           │
│                 │   │                                       [ 驳回申请 ]   [ 同意并提交采购 ] │           │
│                 │   └─────────────────────────────────────────────────────────────────────────┘           │
│                 │                                                                                         │
├─────────────────┼─────────────────────────────────────────────────────────────────────────────────────────┤
│ ⚙️ 系统偏好     │                 ┌───────────────────────────────────────────────────┐                   │
│ 👤 张经理 (研发)│                 │ 💭 发送消息给企业数字员工... (支持 Shift+Enter 换行)│ [⬆ 发送]          │
│ [◀ 收起侧边栏]  │                 └───────────────────────────────────────────────────┘                   │
│                 │                       内容由企业 AI 驱动生成，重要业务单据请以实际审批结论为准                  │
└─────────────────┴─────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. UI/UX Pro Max 设计系统规范 (Design System Tokens)

### 4.1 调色板与语义变量 (Color Palette)

基于 `ui-ux-pro-max` 推荐的沉浸式深色方案（Dark Mode / Slate 系列），确保对比度符合 **WCAG AA (≥ 4.5:1)**：

```css
:root {
  /* 基础底色层级 (Slate 系列) */
  --bg-sidebar:      #0b0f19; /* 侧边栏底色：极深邃蓝灰 */
  --bg-main:         #0f172a; /* 主画布底色：Slate-900 */
  --bg-card:         #1e293b; /* 对话卡片/气泡底色：Slate-800 */
  --bg-input:        #1e293b; /* 底部悬浮输入框背景 */

  /* 边框与微光 */
  --border-subtle:   rgba(255, 255, 255, 0.08); /* 极细分隔线 */
  --border-card:     rgba(255, 255, 255, 0.12); /* 卡片边缘 */
  --border-focus:    #3b82f6;                    /* 聚焦高亮蓝 */

  /* 文本对比阶梯 */
  --text-main:       #f8fafc; /* 主标题与正文：Slate-50 (对比度 > 10:1) */
  --text-secondary:  #94a3b8; /* 次要标签/说明：Slate-400 (对比度 > 5:1) */
  --text-muted:      #64748b; /* 提示符/微标注：Slate-500 */

  /* 业务语义品牌色 */
  --brand-primary:   #3b82f6; /* 主操作/发送按键：Blue-500 */
  --brand-gradient:  linear-gradient(135deg, #3b82f6 0%, #06b6d4 100%); /* AI 头像渐变 */
  --status-approval: #f59e0b; /* 审批警示：Amber-500 */
  --status-success:  #10b981; /* 审批通过/就绪：Emerald-500 */
  --status-danger:   #f43f5e; /* 驳回/中断：Rose-500 */
}
```

### 4.2 字体排印与图标规约 (Typography & Icons)

1. **字体选择**：
   - 文本界面：`'Inter', 'PingFang SC', 'Microsoft YaHei', sans-serif`
   - 代码与单号：`'Fira Code', 'JetBrains Mono', monospace`
2. **严禁系统 Emoji 乱入**：
   - 必须统一引入 `lucide-vue-next` 矢量 SVG 图标库。
   - 图标规格：统一 `24x24 viewBox`，尺寸规范为 `w-4 h-4` 或 `w-5 h-5`。
3. **微交互原则**：
   - 统一使用 `cursor-pointer`。
   - 所有 Hover 与焦点切换必须平滑（`transition-colors duration-150`），禁止任何改变尺寸（`scale`）导致的界面抖动。

---

## 5. 四大阶段退出门禁矩阵 (Phase Exit Gates 100% Verification)

```mermaid
graph LR
    subgraph Gate_Phase_1 [Gate 1: 基础骨架与设计系统]
        G1_1[Vue 3 目录规范重组<br/>Pinia 状态仓储建立]
        G1_2[ChatGPT 双栏骨架就绪<br/>可收起折叠 Sidebar]
        G1_3[消除全部 Emoji 图标<br/>全量集成 Lucide SVG]
    end

    subgraph Gate_Phase_2 [Gate 2: 沉浸式流式对话体验]
        G2_1[悬浮胶囊输入框<br/>Enter发送/Shift换行]
        G2_2[Gemini 风格折叠胶囊<br/>知识来源平滑展开]
        G2_3[断网隐式平滑重连<br/>移除原生 WS 状态]
    end

    subgraph Gate_Phase_3 [Gate 3: 企业业务协同中心]
        G3_1[自然语言审批卡片<br/>一键同意/驳回决策]
        G3_2[待办审批独立视图<br/>单据集中处理列表]
        G3_3[规章全文检索看板<br/>结构化阅读体验]
    end

    subgraph Gate_Phase_4 [Gate 4: 质量与体验终极验收]
        G4_1[Lighthouse 90+ 达标<br/>WCAG AA 4.5:1 对比度]
        G4_2[375px~1440px 响应式<br/>移动端抽屉抽拉自如]
        G4_3[全链路端到端体验通过<br/>签署前端投产白皮书]
    end

    subgraph Gate_Phase_5 [Gate 5: 原生体验与组件升维]
        G5_1[Vuebits 基础设施装配<br/>motion-v + Hugeicons]
        G5_2[ChatGPT/Claude 输入栏<br/>PromptBar 复合交互]
        G5_3[思维链与工具调用胶囊<br/>ThoughtLine + CallChip]
    end

    Gate_Phase_1 --> Gate_Phase_2 --> Gate_Phase_3 --> Gate_Phase_4 --> Gate_Phase_5
```

| 门禁代号 | 验证内容与核心指标 | 预期达标标准 | 验收方式 |
| :--- | :--- | :--- | :---: |
| **Gate 1** | 设计系统原子与双栏框架 | 侧边栏流畅折叠收拢，无样式冲突，全局无 Emoji 伪图标 | 交互走查 + 代码审查 |
| **Gate 2** | 自然打字流与思考胶囊 | 流式 Token 渲染平滑无抖动，来源折叠胶囊展开丝滑，开发术语 100% 消除 | 双工流式 E2E 验证 |
| **Gate 3** | 人机协同审批与待办箱 | 大额采购单据 100% 渲染业务化卡片，支持恢复 LangGraph 执行 | 审批决策实测闭环 |
| **Gate 4** | 响应式与可访问性验收 | 覆盖移动端/平板/桌面端，Lighthouse 性能 > 90，暗色对比度 > 4.5:1 | 自动化巡检与签发 |
| **Gate 5** | 原生体验与 Vuebits 动效升维 | ChatGPT/Claude 旗舰级交互组件（PromptBar, ThoughtLine, CallChip, VoicePill）集成，全链路动效 60 FPS 且零布局抖动 | 交互走查 + 构建验证 |

---

## 6. ChatGPT / Claude 原生 Web 界面逆向分析与 Vuebits 旗舰选型 (Reverse-Engineering & Vuebits Selection)

为了让企业级 AI 数字员工平台在完成基础现代化后，进一步跃升至与 **ChatGPT (GPT-4o / o1 / o3 / Advanced Voice)** 及 **Claude (Claude 3.5 / 3.7 Extended Thinking / Artifacts)** 原生旗舰级 Web 视口并驾齐驱的顶级交互体验，本架构通过 `shadcn mcp` 对官方 `@vue-bits` 注册表（197 项高保真动效组件）进行了深度逆向选型与架构映射。

### 6.1 顶级 AI 对话界面原生体验逆向剖析 (Architecture Decomposition)

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                Claude & ChatGPT 原生交互解构图谱                                  │
├──────────────────────────────────────────────────────────────────────────────────────────────────┤
│ 1. 侧边栏/项目抽屉 (LineSidebar + FolderFloat)                                                    │
│    ├── 光标邻近微动效应 (Cursor Proximity Hover)                                                  │
│    └── 知识库/项目悬浮文件夹 (Tilting Flap & Floating Card Cloud)                                    │
│                                                                                                  │
│ 2. 模式与模型选择 (GlideSelect + RubberSegment)                                                   │
│    ├── 浮动角落弹出、平滑滑行高光记忆 (Gliding Model Picker: Claude 3.7 / GPT-4o)                    │
│    └── 橡胶弹性物理分段切换 (Squash & Stretch: Standard / Extended Thinking / Deep Research)       │
│                                                                                                  │
│ 3. 思维链与推理流 (ThoughtLine + LatticeLoader)                                                   │
│    ├── 呼吸微光图标 + 实时毫秒/秒表计时 (Live Stopwatch & Breathing Sparkle)                     │
│    └── 推理步骤流式展开，完成时模糊交叉淡入收拢 ("Thought for 4.2s" Blur Crossfade)              │
│                                                                                                  │
│ 4. 行内工具调用与 Agent 状态 (CallChip + StatusMark)                                              │
│    ├── 擦除进度填充 + 毫秒计时 + 翠绿对勾 / 震颤红重试 (Wipe Progress & Live Counter)            │
│    └── 20px 状态形变图符 (Dashed Ring -> Spinning Arc -> Tick/Cross)                              │
│                                                                                                  │
│ 5. 复合型多模态输入栏 (PromptBar + VoicePill)                                                     │
│    ├── @ 数据源检索菜单 + / 内置指令菜单 + 附件 + 模型与思考预算选择                              │
│    ├── 输入即充能 (Ink Charge Send Button) ➔ 生成中自动形变为停止方块 (Stop Square)               │
│    └── 录音波形电平胶囊 (Audio Equalizer Bars + Live Elapsed Time + Slide to Cancel)              │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 6.2 核心交互层级与 Vuebits 组件挑选映射矩阵

| ChatGPT / Claude 原生交互特性 | 原生体验特征与痛点 | 🎯 推荐 `@vue-bits` 组件 | 核心特性与技术规格 |
| :--- | :--- | :--- | :--- |
| **1. 复合型多模态输入栏 (Composer)** | 浮动大圆角底栏、自动增高输入框、`@`唤起知识库/数据源、`/`内置指令、动态充能/停止发送按钮 | **`@vue-bits/PromptBar`** | **终极 AI 对话框**：原生内置 `@` sources 菜单、`/` commands 菜单、模型/思考强度选择、附件、语音录制。发送按钮在有输入时平滑充能（Ink Charge），生成中自动变形为停止方块（Stop Square）。 |
| **2. 思考链路与推理流 (CoT / Extended Thinking)** | ChatGPT o1/o3 的 `"Thought for 12s"` 与 Claude 3.7 的折叠思维流，呼吸微光、实时秒表计时、逐步展开收起 | **`@vue-bits/ThoughtLine`** | **原生思维链折叠头**：思索微光图标 + 实时毫秒/秒表跳动 + 逐步展开推理步骤。思考完成时以一个节拍的模糊交叉淡入（Blur Crossfade）收起为 `"Thought for 4.2s"`。 |
| **3. 工具调用胶囊 (Tool Calls / Search / Python)** | ChatGPT 网页搜索、代码执行器胶囊；Claude 工具执行态，带实时毫秒耗时与状态反馈 | **`@vue-bits/CallChip`** | **行内工具调用芯片**：胶囊背景随进度平滑擦除填充（Wipe），实时 ms 计数，执行成功泛出绿色微光与对勾，失败时微震抖动变红提示重试。 |
| **4. 语音输入与高级语音模式 (Voice Pill)** | ChatGPT 移动端与网页麦克风，录音时展开波形振幅、计时器与上滑取消交互 | **`@vue-bits/VoicePill`** | **语音胶囊**：按下或切换时展开为彩色微光胶囊，展示真实/模拟音频电平波形柱、耗时时钟，支持滑动取消与多档灵敏度。 |
| **5. 模型切换与思考强度 (Model Picker)** | 顶部/底栏切换模型（GPT-4o、o1、Claude 3.7），带平滑悬停与分级选项 | **`@vue-bits/GlideSelect`** | **角落弹出选择器**：单个悬停高光块在选项行间平滑滑行（Gliding Highlight），具备记忆锚点，重入时从上次位置划入而非突兀重绘。 |
| **6. 模式切换器 (Standard / Deep / Research)** | 切换“标准对话”、“深度思考 (Thinking)”、“深度搜索 (Deep Research)”、“Canvas” | **`@vue-bits/RubberSegment`** | **橡胶弹性分段器**：拖拽或轻触时滑块在插槽间拉伸、挤压（Squash & Stretch）与动量甩投，带来高级拟物物理反馈。 |
| **7. 侧边栏会话历史 (Conversation History)** | 极简侧边栏列表，光标滑过时的细腻微动与条目聚焦反馈 | **`@vue-bits/LineSidebar`** | **光标邻近效应侧边栏**：列表条目根据光标距离（Proximity）产生平滑微位移与流光高亮，操作沉浸感极强。 |
| **8. 项目/知识库抽屉 (Projects & Artifacts)** | Claude Projects 独立文档库，悬停打开多篇文档卡片流 | **`@vue-bits/FolderFloat`** | **浮动文件夹**：悬停或轻按时翻盖前倾，内部笔记与文档弹飞成浮动卡片云供用户选择，关闭时平滑沉降回文件夹。 |
| **9. Agent 任务步骤标记 (Task & Artifact Status)** | 复杂任务规划步骤状态指示符（待执行、运行中、已完成、失败） | **`@vue-bits/StatusMark`** | **20px 状态变形图符**：从虚线待命圆环平滑转为旋转进度圆弧，最终勾勒出对勾或叉号，自带文字删除线联动。 |
| **10. 共享延迟工具提示 (Warm Tooltip)** | 避免鼠标快速扫过工具栏时频繁闪烁造成视觉疲劳 | **`@vue-bits/WarmTooltip`** | **热启动工具提示群组**：首个提示防误触延迟弹出，组内其他按钮立即无缝响应，带移动速度倾角。 |
| **11. 尊贵版视觉标识 (Plus / Pro Badge)** | ChatGPT Plus / Claude Pro 徽章金属反光质感 | **`@vue-bits/ShinyText`** | **金属高光流光文本**：光泽线条在字面平滑扫过，用于模型级别标签与企业版尊享标识。 |
| **12. 操作撤销安全保护 (Undo on Burning Fuse)** | 误触“清空历史”或“回滚重新生成”时的倒计时撤销按钮 | **`@vue-bits/FuseButton`** | **燃烧引线撤销键**：触发后文本变为 Undo 并燃烧细发丝引线进度条，倒计时结束前按 Esc 或点击可一键回滚。 |

### 6.3 shadcn 一键安装命令 (CLI Installation)

通过项目已接入的 `@vue-bits` 注册表，在终端直接运行以下指令即可全量拉取：

```bash
npx shadcn@latest add @vue-bits/PromptBar @vue-bits/ThoughtLine @vue-bits/CallChip @vue-bits/StatusMark @vue-bits/VoicePill @vue-bits/GlideSelect @vue-bits/RubberSegment @vue-bits/LineSidebar @vue-bits/FolderFloat @vue-bits/WarmTooltip @vue-bits/ShinyText @vue-bits/FuseButton
```

> **底层依赖说明**：`@vue-bits` 组件基于 `motion-v` (v1.10+) 物理动效引擎与 `@hugeicons/vue` 矢量图标系统构建，执行 add 命令时将自动注入相关依赖。

---

### 6.4 双主题无缝背景拟合架构 (Day/Night Theme Architecture & Background Fitting)

现代 AI 交互界面的顶级体验不仅取决于孤立组件，更取决于组件与背景画布的**沉浸拟合度**。ChatGPT 与 Claude 的原生 Web 界面均摒弃了粗糙生硬的边框分块，转向基于自然光照与纸材质感的双轨主题体系：

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 日间与夜间双主题拟合色彩令牌体系                                  │
├────────────────────────────────┬────────────────────────────────┬────────────────────────────────┤
│ 语义层级 (Design Tokens)        │ 日间模式 (Claude/GPT 纸质温润白) │ 夜间模式 (ChatGPT 曜石沉浸黑)   │
├────────────────────────────────┼────────────────────────────────┼────────────────────────────────┤
│ 主画布背景 (--bg-main)          │ #FBF9F5 (象牙白) / #FFFFFF (纯白)│ #0F172A (深板岩) / #18181B (曜石)│
│ 侧边栏底色 (--bg-sidebar)       │ #F3F0E6 (温润米灰) / #F7F7F8    │ #0B0F19 (深蓝黑) / #111113 (暗影)│
│ 卡片/输入框底色 (--bg-card)     │ #FFFFFF (纯白高透悬浮)          │ #1E293B (深蓝灰) / #27272A (炭黑)│
│ 发丝级微弱边框 (--border-subtle)│ rgba(0, 0, 0, 0.08)            │ rgba(255, 255, 255, 0.08)      │
│ 主正文文字 (--text-main)        │ #111827 (极深墨色, 对比度 >12:1)│ #F8FAFC (柔和珍珠白, 对比度>10:1)│
│ 次要文字说明 (--text-secondary) │ #4B5563 (中灰, 对比度 >5:1)     │ #94A3B8 (淡板岩蓝灰)            │
│ 品牌主色/点缀 (--brand-primary) │ #CC5A27 (赤陶橙) / #0D0D0D (墨黑)│ #38BDF8 (天蓝) / #10A37F (翠绿) │
│ 阴影微光系统 (Ambient Shadow)   │ 0 4px 20px -2px rgba(0,0,0,0.05)│ 0 4px 24px -2px rgba(0,0,0,0.5)│
└────────────────────────────────┴────────────────────────────────┴────────────────────────────────┘
```

#### 背景拟合核心技术标准：
1. **毛玻璃自然融合 (Backdrop Blur)**：悬浮输入框 (`PromptBar`)、顶部沉浸栏与浮动选择器 (`GlideSelect`) 统一应用 `backdrop-blur-md bg-opacity-80`，与滚动穿过的会话内容形成自然通透的拟合层次，彻底告别突兀的硬切背景块。
2. **零硬边切割**：采用 `1px border-subtle` 发丝纹与环境弥散柔和阴影，取代高反差的分块边框。
3. **双主题平滑过渡**：全局应用 `transition-colors duration-200 ease-out`，在日间象牙白与夜间曜石灰切换时绝无白屏或色块闪烁。

---

### 6.5 严苛去 Emoji 与零技术注释纯净化交互标准 (Zero Emoji & Zero Technical Annotations)

为保障企业级生产力终端的严肃性与专业度，本工程执行 **“双零 (Zero-Tolerance) 纯净化铁律”**：

1. **100% 消除任何系统 Emoji 符号**：
   - 彻底清除所有在界面、状态指示、按钮或提示中出现的 Emoji（严禁出现 ⚡, 📋, 💬, 🤖, 💡, ⚠️, ⚙️, ✅, ❌ 等字符）。
   - 所有语义与操作指示统一由专业矢量 SVG 替代（如以 `Sparkles` 代替 ⚡，以 `FileCheck` 代替 📋，以 `MessageSquare` 代替 💬，以 `CheckCircle` 代替 ✅）。
2. **100% 抹杀开发注释与调试占位符**：
   - 严禁在任何前端组件模板、状态卡片、气泡或文案中直接暴露底层开发注释（如 `<!-- @TODO: ... -->`、`// debug mock`、`node_state`、`trace_id`、`mock_inventory_flag` 等）。
   - 所有文本必须呈现为地道、优雅、严谨的企业级人机交互语言（例：“已为您核对相关制度规范”、“需要主管确认”）。

---

### 6.6 GPT / Claude 风格专业 Icon 库选型与规范 (Hugeicons + Lucide Icons)

经过对 ChatGPT (OpenAI) 与 Claude (Anthropic) 原生界面矢量图标视觉语言的深度拆解与比对，本架构确立 **“双核矢量图标体系”**：

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 双核专业矢量图标库架构与选型分工                                  │
├───────────────────────────────────┬──────────────────────────────────────────────────────────────┤
│ 图标库名称                         │ 视觉风格与工程职责分工                                        │
├───────────────────────────────────┼──────────────────────────────────────────────────────────────┤
│ 1. @hugeicons/vue                 │ 【AI 动效与交互组件专属】：                                    │
│    (@hugeicons/core-free-icons)   │ • 与 @vue-bits 物理动效深度绑定的原生底层图标系统；             │
│                                   │ • 采用 1.5px/2.0px 圆角端点 (Round Cap/Join) 的几何微单线设计； │
│                                   │ • 负责 PromptBar 麦克风/附件/指令、ThoughtLine 思维火花、     │
│                                   │   CallChip 终端与搜索等高度契合 GPT/Claude 原生质感的动效图符。  │
├───────────────────────────────────┼──────────────────────────────────────────────────────────────┤
│ 2. lucide-vue-next                │ 【系统级全局业务导航与单据治理专属】：                        │
│    (Lucide Icons)                 │ • 遵循 shadcn-vue 官方原子规范，严格 24x24 viewBox 像素对齐；  │
│                                   │ • 负责侧边栏目录折叠、会话管理、多端汉堡抽屉、企业审批单据、  │
│                                   │   通用状态提示等系统骨架交互，具备全球顶级的极简一致性。        │
└───────────────────────────────────┴──────────────────────────────────────────────────────────────┘
```

#### 常见业务场景图标映射规范（彻底替代 Emoji）：
- 原 `⚡ 正在核对制度...` ➔ 替换为 Hugeicons `SparklesIcon` (带呼吸光晕)
- 原 `📋 采购审批单据` ➔ 替换为 Lucide `FileCheck2` (单线几何矢量)
- 原 `💬 会话历史列表` ➔ 替换为 Lucide `MessageSquare`
- 原 `🤖 智能数字员工` ➔ 替换为 Lucide `Bot`
- 原 `✅ 审批已通过` ➔ 替换为 Hugeicons `Tick02Icon` 或 Lucide `CheckCircle2` (Emerald 翠绿微光)
- 原 `❌ 审批已驳回` ➔ 替换为 Hugeicons `Cancel01Icon` 或 Lucide `XCircle` (Rose 赤红微光)

---

## 7. Sprint F-01 ~ F-09 前端里程碑规划与标准提示词模板库

本计划将重构工程细化为 9 个敏捷 Sprint，每个 Sprint 提供精准的执行目标与指派提示词，后续执行时可按需取用：

| 里程碑代号 | 核心交付内容 | 涉及主要文件与资产 | 状态 |
| :--- | :--- | :--- | :---: |
| **Sprint F-01** | 设计系统重塑、依赖装配与 Tailwind 色彩原子定义 | `package.json`, `src/index.css`, `tailwind.config.js`, `src/router/` | ✅ CLOSED (Score: 98) |
| **Sprint F-02** | ChatGPT 式折叠侧边栏、顶栏与会话状态 Pinia 仓储 | `src/components/layout/Sidebar.vue`, `src/components/layout/Header.vue` | ✅ CLOSED (Score: 99) |
| **Sprint F-03** | Gemini 风格思考折叠胶囊与无黑话消息渲染组件 | `src/components/chat/MessageItem.vue`, `src/components/chat/ThoughtBadge.vue` | ✅ CLOSED (Score: 99) |
| **Sprint F-04** | 底部居中悬浮输入框、多行自适应撑高与平滑中止 (Abort) | `src/components/chat/ChatInput.vue`, `src/composables/useChatStream.js` | ✅ CLOSED (Score: 99) |
| **Sprint F-05** | 原生企业协同审批卡片与 LangGraph 人机无感中断对接 | `src/components/chat/ApprovalCard.vue`, `src/stores/approvalStore.js` | ✅ CLOSED (Score: 99) |
| **Sprint F-06** | 独立“待我审批”与“规章检索”业务工作区视图 | `src/views/ApprovalListView.vue`, `src/views/KnowledgeView.vue` | ✅ CLOSED (Score: 99) |
| **Sprint F-07** | 移动端折叠抽屉与 375px~1440px 响应式断点适配 | `src/components/layout/MobileDrawer.vue`, `src/App.vue` | ✅ CLOSED (Score: 99) |
| **Sprint F-08** | 全链路走查、Lighthouse 调优与终极体验验收签发 | `tests/frontend/e2e/`, `docs/FRONTEND_SIGNOFF.md` | ✅ CLOSED (Score: 100) |
| **Sprint F-09** | ChatGPT / Claude 原生交互与 Vuebits 旗舰动效组件集成 | `components.json`, `@vue-bits/*`, `ChatView.vue`, `ThoughtLine`, `PromptBar` | ✅ CLOSED (Score: 98) |

---

### 7.1 Sprint F-01 提示词模板：`Prompt-Frontend-Sprint-01-DesignSystemAndShell`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-01：“设计系统重塑、依赖装配与 Tailwind 色彩原子定义”。

【工程目标】：
为前端项目引入现代组件库与矢量图标，确立沉浸式 Slate-950 设计系统底层变量，配置 Pinia 状态仓储与 Vue Router 骨架，确保暗色模式下对比度符合 WCAG AA (≥ 4.5:1)。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [依赖装配与锁存]：在 `frontend/package.json` 中引入 `lucide-vue-next` (v0.344+)、`pinia` (v2.1+)、`vue-router` (v4.3+)，执行安装并固化依赖。
- Step 2 [CSS 变量与原子样式]：重写 `frontend/src/index.css`，定义 `--bg-sidebar`, `--bg-main`, `--bg-card`, `--border-subtle`, `--text-main`, `--brand-primary` 等语义化设计变量，重置滚动条样式为细长半透明滑块，统一平滑字体抗锯齿。
- Step 3 [Tailwind 主题扩展]：更新 `frontend/tailwind.config.js`，将 CSS 变量注入 Tailwind 的 `colors` 映射，建立 `slate-950` 底色层级与渐变色阶，配置 `transition-colors duration-150` 微交互。
- Step 4 [主应用实例改造]：改造 `frontend/src/main.js`，注册 Pinia 根仓储，挂载路由实例，挂载全局指令与主题类。
- Step 5 [构建校验与证据归档]：在 `frontend/` 下运行 `npm run build`，确保 0 构建警告与 0 类型错误，输出结果并归档至 `.harness/runs/Sprint-F-01/`。

【落实组件与核心资产】：
1. `frontend/package.json`: 依赖声明 (`lucide-vue-next`, `pinia`, `vue-router`)。
2. `frontend/src/index.css`: 语义 CSS Tokens、WCAG AA 颜色阶梯、平滑光标与滚动条样式。
3. `frontend/tailwind.config.js`: 主题色阶映射与原子类扩展。
4. `frontend/src/main.js`: Pinia 与 Router 全局注入。
```

---

### 7.2 Sprint F-02 提示词模板：`Prompt-Frontend-Sprint-02-CollapsibleSidebarAndSessions`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-02：“ChatGPT 式折叠侧边栏、顶栏与会话状态 Pinia 仓储”。

【工程目标】：
构建类似 ChatGPT 的左侧全局导航与顶部轻量沉浸栏，实现多会话集中管理（分组切换、新建、删除）与侧边栏平滑折叠，彻底剥离技术流水号。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [会话状态仓储构建]：编写 `frontend/src/stores/chatStore.js`，管理 `sessions` 列表、当前 `activeSessionId`，按【今天/昨天/前7天】时间跨度计算会话分组，支持 `createSession()`, `switchSession()`, `deleteSession()` 及智能重命名。
- Step 2 [折叠侧边栏组件开发]：开发 `frontend/src/components/layout/Sidebar.vue`，实现 `w-64` 到紧凑栏/隐藏的平滑过渡 (`transition-all duration-200 ease-out`)，渲染 [+ 新建对话] 按钮、会话分组列表、“待我审批”与“规章检索”业务入口，底部展示当前用户信息。
- Step 3 [轻量沉浸顶栏开发]：开发 `frontend/src/components/layout/Header.vue`，集成侧栏展开/收起汉堡按钮、数字员工模式切换下拉菜单、清爽头像，彻底抹除任何 `thread_ws_...` 技术代号，仅在网络中断时展示微量通知。
- Step 4 [主视口骨架组装]：重组 `frontend/src/App.vue`，使用弹性 Flex 双栏布局联动侧栏与主聊天视口，保证在不同视口宽度下零布局抖动。
- Step 5 [构建走查与归档]：执行 `npm run build`，走查侧栏折叠 60 FPS 平滑度，将全量证据归档至 `.harness/runs/Sprint-F-02/`。

【落实组件与核心资产】：
1. `src/stores/chatStore.js`: 会话状态管理与时间维度分组。
2. `src/components/layout/Sidebar.vue`:
   - Props: `isCollapsed: Boolean`
   - Emits: `update:isCollapsed`, `newSession`, `selectSession(id)`
   - Lucide 图标: `MessageSquare`, `Plus`, `ChevronLeft`, `ChevronRight`, `ClipboardList`, `BookOpen`, `Settings`, `User`
3. `src/components/layout/Header.vue`:
   - Props: `activeSessionTitle: String`, `sidebarCollapsed: Boolean`
   - Emits: `toggleSidebar`
   - Lucide 图标: `Menu`, `Bot`, `ChevronDown`, `User`
4. `src/App.vue`: 双栏自适应容器与路由插槽。
```

---

### 7.3 Sprint F-03 提示词模板：`Prompt-Frontend-Sprint-03-GeminiThoughtAndMessageStream`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-03：“Gemini 风格思考折叠胶囊与无黑话消息渲染组件”。

【工程目标】：
将底层的 LangGraph 节点事件流 (`node_start`, `tool_log`) 重构为 Gemini 风格的自然语言思考胶囊，彻底清除 `● ROUTER`、`● TOOL`、`TTFT` 等技术黑话，提供打字机光标动画与优雅 Markdown 渲染。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [思考与知识来源胶囊]：开发 `frontend/src/components/chat/ThoughtBadge.vue`，在 AI 检索中展示微呼吸动画（`⚡ 正在核对企业规章制度与库存...`）；检索完成后自动收缩为优雅折叠胶囊（`⚡ 已参考 2 篇规章制度 · 展开查看来源`），点击时平滑展开制度片段与引用卡片。
- Step 2 [去黑话消息气泡重塑]：重构 `frontend/src/components/chat/MessageItem.vue`，抹杀所有技术调试代号；为 AI 角色输出配置平滑打字光标 (`typing-cursor`)；采用 Slate-800 气泡与主正文对比度 > 10:1；集成代码高亮与表格排版。
- Step 3 [流式视口容器升级]：改造 `frontend/src/components/chat/ChatContainer.vue`，实现新消息到达自动平滑滚底、用户向上滚动时暂停自动滚动、触底按钮浮现等人性化交互。
- Step 4 [端到端流式走查]：连接本地 WebSocket 流，验证流式 Token 吐字平滑度与折叠胶囊展开动画，确保无任何纵向跳跃。
- Step 5 [构建验证与证据归档]：运行 `npm run build`，捕获渲染截图与控制台日志，归档至 `.harness/runs/Sprint-F-03/`。

【落实组件与核心资产】：
1. `src/components/chat/ThoughtBadge.vue`:
   - Props: `status: 'thinking' | 'completed'`, `sources: Array<{ title: string, doc_id: string, snippet: string }>`
   - Lucide 图标: `Sparkles`, `ChevronDown`, `ChevronUp`, `FileText`, `ExternalLink`
   - 交互: 点击平滑抽屉展开，禁止 `scale` 变形。
2. `src/components/chat/MessageItem.vue`:
   - Props: `message: { role: 'user' | 'assistant', content: string, thoughts?: array, isStreaming?: boolean }`
   - 特性: 100% 抹杀开发黑话，打字机动画光标。
3. `src/components/chat/ChatContainer.vue`:
   - 消息流滚动视口与沉浸式空状态占位图。
```

---

### 7.4 Sprint F-04 提示词模板：`Prompt-Frontend-Sprint-04-FloatingCapsuleInputAndAbort`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-04：“底部居中悬浮输入框、多行自适应撑高与平滑中止 (Abort)”。

【工程目标】：
打造对标 ChatGPT 的居中悬浮输入胶囊，实现输入框多行自适应伸缩（44px~200px 零抖动）、Enter 发送 / Shift+Enter 换行，流式输出时平滑变形为“⏹ 停止生成”按钮并对接中止机制。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [双工与中止网络层抽象]：编写 `frontend/src/composables/useChatStream.js`，封装 WebSocket 连接生命周期、心跳保活、流式 Token 拼接，以及调用后端 `/api/v1/chat/abort` 实现生成中断。
- Step 2 [悬浮输入框组件开发]：开发 `frontend/src/components/chat/ChatInput.vue`，居中对齐 (`max-w-3xl`) 浮动于主视口底部，带有 `box-shadow: 0 10px 25px -5px rgba(0,0,0,0.4)` 柔和微光，内嵌自适应高度 `<textarea>`。
- Step 3 [多行自适应与按键防抖]：通过 `input` 事件动态计算 `scrollHeight`，在 44px 至 200px 间自动增高，超过 200px 优雅展现内置细滚动条；监听键盘事件区分 Enter 与 Shift+Enter。
- Step 4 [停止生成形变交互]：当 `isStreaming === true` 时，右侧发送图标平滑变形为中性红色停止图标（`Square`），点击立刻触发 Abort 并恢复输入态。
- Step 5 [构建验证与证据归档]：运行 `npm run build`，测试快速输入与长文本换行表现，归档至 `.harness/runs/Sprint-F-04/`。

【落实组件与核心资产】：
1. `src/components/chat/ChatInput.vue`:
   - Props: `isStreaming: Boolean`, `disabled: Boolean`
   - Emits: `send(content: string)`, `abort`
   - Lucide 图标: `ArrowUp`, `Square`, `Paperclip`
   - 底部提示: *“内容由企业 AI 驱动生成，关键业务决策请以审批单据为准”*
2. `src/composables/useChatStream.js`:
   - 组合式双工流与主动中断 Hook。
```

---

### 7.5 Sprint F-05 提示词模板：`Prompt-Frontend-Sprint-05-NaturalApprovalCardAndQueue`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-05：“原生企业协同审批卡片与 LangGraph 人机无感中断对接”。

【工程目标】：
将 LangGraph 底层的 `interrupt()` 状态机挂起事件彻底重塑为现代企业协同凭据卡片，提供品名、高亮金额、申请人、批注框与一键同意/驳回决策，无缝恢复后端图执行。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [审批数据仓储构建]：编写 `frontend/src/stores/approvalStore.js`，管理待审批列表、审批历史，并封装 `POST /api/v1/approval/action` 决策提交请求。
- Step 2 [业务凭据卡片开发]：重塑 `frontend/src/components/chat/ApprovalCard.vue`，消除“LangGraph 状态机已挂起”字样，顶部显示采购审批单号，中段标明采购物品、申请部门、申请事由与高亮金额（琥珀色/金橘色）。
- Step 3 [批注与一键决策交互]：提供可选批注意见输入框，右下角配置【同意并提交采购】（Emerald 绿主按键）与【驳回申请】（Rose 红辅助按键）。
- Step 4 [状态流转与无感恢复]：点击决策后，卡片立即进入只读结单态，显示“✅ 已批准 · 审批人：张经理”，并通过 WebSocket 发送 `resume` 事件，触发 AI 继续流式输出后续工单号与 ERP 结果。
- Step 5 [构建验证与证据归档]：执行 `npm run build`，走查大额采购完整触发与恢复流，归档至 `.harness/runs/Sprint-F-05/`。

【落实组件与核心资产】：
1. `src/components/chat/ApprovalCard.vue`:
   - Props: `approval: { id: string, title: string, item_name: string, amount: number, department: string, reason: string, status: 'PENDING' | 'APPROVED' | 'REJECTED' }`
   - Emits: `decision(id: string, action: 'approve' | 'reject', comment: string)`
   - Lucide 图标: `FileCheck`, `Check`, `X`, `AlertCircle`
2. `src/stores/approvalStore.js`:
   - 集中式待办审批池与动作分发器。
```

---

### 7.6 Sprint F-06 提示词模板：`Prompt-Frontend-Sprint-06-KnowledgeQueryWorkspace`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-06：“独立待办审批与企业规章检索工作区视图”。

【工程目标】：
为用户构建除对话流之外的集中待办单据工作台与企业规章制度全文检索看板，并在侧边栏提供实时未读红点徽标联动。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [路由体系扩展]：完善 `frontend/src/router/index.js`，配置 `/` (对话主台)、`/approvals` (待办中心)、`/knowledge` (规章看板) 3 大核心路由及切换过渡动效。
- Step 2 [待办审批集中工作台]：开发 `frontend/src/views/ApprovalListView.vue`，展示待处理与已处理单据表格/卡片流，支持按部门与状态筛选，提供单据一键快速批准。
- Step 3 [规章全文阅读与检索器]：开发 `frontend/src/views/KnowledgeView.vue`，左侧罗列 6 篇官方制度目录树（差旅/采购/入职/报销等），右侧为 Markdown 渲染视口并支持关键词全文高亮搜索。
- Step 4 [侧边栏徽标动态联动]：在 `Sidebar.vue` 中绑定 `approvalStore.pendingCount`，有待办事项时动态显示柔和红点徽标 (Badge)。
- Step 5 [构建验证与证据归档]：运行 `npm run build`，验证 3 大路由切换无跳动、数据状态保持，归档至 `.harness/runs/Sprint-F-06/`。

【落实组件与核心资产】：
1. `src/views/ApprovalListView.vue`: 待审批流统一处理与批量操作中心。
2. `src/views/KnowledgeView.vue`: 企业规章制度在线阅览与多路检索高亮视口。
3. `src/router/index.js`: Vue 3 路由守卫与懒加载映射。
4. `src/components/layout/Sidebar.vue`: 增加 Badge 响应式未读数显示。
```

---

### 7.7 Sprint F-07 提示词模板：`Prompt-Frontend-Sprint-07-ResponsiveMobileDrawerAndTheme`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-07：“移动端折叠抽屉与 375px~1440px 响应式断点适配”。

【工程目标】：
确保系统在 iPhone 手机端 (375px)、iPad 平板与桌面宽屏 (1440px) 下具备一流的多端自适应体验，实现触控抽屉与软键盘防遮挡。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [移动端遮罩抽屉组件]：开发 `frontend/src/components/layout/MobileDrawer.vue`，在 `< 768px` 视口下自动接管侧边栏，支持左侧滑动呼出与半透明暗色遮罩背景点击收拢。
- Step 2 [响应式断点全面适配]：调整主聊天视口、审批卡片与顶栏在 `sm`, `md`, `lg`, `xl` 各断点下的内边距与最大宽度，确保手机端聊天气泡最大宽度占比合理 (90%)。
- Step 3 [移动端虚拟键盘防遮挡]：利用 `visualViewport` API 监听移动端软键盘弹起，动态调节底部输入框视口吸附高度，防止输入框被遮挡。
- Step 4 [触控微交互合规走查]：走查移动端所有按键热区，确保每个可点击元素的触控面积均 ≥ 44x44px，并带有 `touch-action: manipulation` 防缩放延迟。
- Step 5 [构建验证与证据归档]：执行 `npm run build`，在 Chrome DevTools 模拟多款机型（iPhone 14/15, iPad Air, 1080P/2K Monitor）走查，归档至 `.harness/runs/Sprint-F-07/`。

【落实组件与核心资产】：
1. `src/components/layout/MobileDrawer.vue`:
   - Props: `modelValue: Boolean` (抽屉开合状态)
   - Emits: `update:modelValue`
   - Lucide 图标: `X`, `LogOut`, `ChevronRight`
2. `src/components/chat/ChatInput.vue`: 移动端键盘弹出高度动态吸附计算。
3. `src/index.css`: 移动端专用触控优化与暗色抽屉微阴影。
```

---

### 7.8 Sprint F-08 提示词模板：`Prompt-Frontend-Sprint-08-E2EUXHardeningAndDelivery`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-08：“全链路走查、Lighthouse 调优与终极体验验收签发”。

【工程目标】：
对照 UI/UX Pro Max 预交付清单进行全景体验走查、Lighthouse 性能跑分调优、端到端全链路自动化闭环验证，并正式撰写签发前端验收白皮书。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [全站黑话 0 容忍静态扫描]：编写脚本全面扫描 `frontend/src/` 中的全量文本与组件模板，彻底确认 0 处技术黑话残留（WS状态、TTFT、Token数、ROUTER代号、熔断器、thread流水号）。
- Step 2 [Lighthouse 性能与无障碍调优]：优化静态资源引入、开启路由懒加载与字体本地化，确保 Lighthouse 跑分：Performance ≥ 90, Accessibility ≥ 95, Best Practices ≥ 90。
- Step 3 [全链路端到端体验验证]：编写/运行 E2E 交互走查：【员工提问 ➔ 知识库折叠胶囊检索 ➔ 触发大额采购审批单 ➔ 主管一键同意 ➔ 自动恢复输出与工单生成】全闭环流畅运行。
- Step 4 [签发终极前端验收白皮书]：撰写并签发 `docs/FRONTEND_SIGNOFF.md`，由产品经理、UI/UX 设计师、前端架构师与 QA 负责人联合签署 APPROVED。
- Step 5 [证据封包与关单]：执行 `npm run build`，生成全套 8 大只读证据包并归档至 `.harness/runs/Sprint-F-08/`，更新全局进度大盘。

【落实组件与核心资产】：
1. `tests/frontend/e2e/test_chat_flow.spec.js`: 自动化端到端交互走查套件。
2. `docs/FRONTEND_SIGNOFF.md`: 前端现代化终极验收签发白皮书。
3. `frontend/dist/`: 经 Tree-Shaking 与资源优化的最终生产构建产物。
```

---

### 7.9 Sprint F-09 提示词模板：`Prompt-Frontend-Sprint-09-ChatGPTClaudeVuebitsIntegration`

```markdown
请按照 Harness Engineering 与 UI/UX Pro Max 规范指派 Sprint F-09：“ChatGPT / Claude 原生 Web 交互与 Vuebits 旗舰动效组件集成”。

【工程目标】：
将系统前端从通用沉浸式 UI 进一步跃升至与 ChatGPT (GPT-4o/o1/o3/Advanced Voice) 及 Claude (3.5/3.7 Extended Thinking) 原生 Web 界面并驾齐驱的顶级体验。不仅完成动效组件替换，更实现日间纸质温润白（#FBF9F5/#FFFFFF）与夜间曜石黑（#0F172A/#18181B）的深度背景拟合，引入专业双核矢量图标库（@hugeicons/vue + lucide-vue-next），全站 100% 抹杀任何 Emoji 符号与底层代码注释，保障 60 FPS 物理动效与 WCAG AA/AAA 视觉对比度。

【落实步骤 (Step-by-Step Flow)】：
- Step 1 [双核矢量图标库与动效引擎装配]：在 `frontend/package.json` 安装 `@hugeicons/vue`、`@hugeicons/core-free-icons` 与 `lucide-vue-next` (v0.344+)，安装物理动效引擎 `motion-v` (v1.10+)；在项目根与 `frontend/components.json` 固化 `@vue-bits` 注册表 URL (`https://vue-bits.dev/r/{name}.json`)。
- Step 2 [日夜双主题色彩令牌与背景无缝拟合]：重构 `frontend/src/index.css` 与 `tailwind.config.js`，建立日间模式（象牙白 `--bg-main: #fbf9f5`、侧栏 `--bg-sidebar: #f3f0e6`、墨色正文 `--text-main: #111827`）与夜间 Dark style（曜石灰 `--bg-main: #0f172a`、深板岩 `--bg-sidebar: #0b0f19`、珍珠白 `--text-main: #f8fafc`）双轨映射；在 PromptBar、顶栏与选择器统一引入 `backdrop-blur-md` 毛玻璃与环境微光阴影，实现与背景画布的平滑拟合，双主题切换带有 `transition-colors duration-200` 平滑过渡。
- Step 3 [全站 100% 消除 Emoji 与清除开发注释]：全面扫描清洗前端组件与视图模板，将所有 `⚡`、`📋`、`💬`、`🤖`、`💡`、`⚠️`、`⚙️`、`✅`、`❌` 等 Emoji 符号彻底替换为 Hugeicons 与 Lucide 单线矢量 SVG 图标；彻底清除任何 `<!-- @TODO -->`、`// debug`、`node_state`、`mock_inventory` 等技术调试占位符与开发注释，确保呈现严谨纯粹的企业级生产力交互文案。
- Step 4 [shadcn 原子化组件拉取与双主题适配]：运行 `npx shadcn@latest add @vue-bits/PromptBar @vue-bits/ThoughtLine @vue-bits/CallChip @vue-bits/StatusMark @vue-bits/VoicePill @vue-bits/GlideSelect @vue-bits/RubberSegment @vue-bits/LineSidebar @vue-bits/FolderFloat @vue-bits/WarmTooltip @vue-bits/ShinyText @vue-bits/FuseButton`，拉取至 `src/components/ui/` 并做日间白色与夜间深色样式的深度拟合适配。
- Step 5 [输入交互区升维重构]：将 `ChatInput.vue` 升级集成 `@vue-bits/PromptBar` 与 `@vue-bits/VoicePill`，打通 `@` 数据源菜单（企业知识库/MySQL）、`/` 内置指令菜单（/canvas, /audit）、模型切换（Claude 3.7 / GPT-4o / o3-mini）；绑定 `isStreaming` 状态使发送按钮在输入内容时充能 (`Ink Charge`)，在流式响应中自动形变为停止方块 (`Stop Square`)，无缝对接 `/api/v1/chat/abort`。
- Step 6 [深度思考与工具调用链重塑]：将 `ThoughtBadge.vue` 重构为 `@vue-bits/ThoughtLine`，呼吸思索微光图标 + 实时秒表跳动 + 逐步展开推理步骤，思考完毕后通过模糊交叉淡入（Blur Crossfade）优雅收拢为 "Thought for X.Xs"；将工具调用（Qdrant 向量检索、Python 代码执行）渲染为 `@vue-bits/CallChip`，支持擦除进度动画与毫秒计时。
- Step 7 [侧边栏邻近微动与项目抽屉]：改造 `Sidebar.vue`，集成 `@vue-bits/LineSidebar` 赋予历史会话光标邻近效应（Cursor Proximity Effect）；将知识库与制度中心重塑为 `@vue-bits/FolderFloat`，支持悬停翻盖倾斜与笔记浮动卡片云；顶部企业 Pro 标识引入 `@vue-bits/ShinyText` 金属流光。
- Step 8 [构建走查与证据归档]：执行 `npm run build`，在 Chrome DevTools 走查日夜间双主题拟合、60 FPS 动效流畅度、0 Emoji 0 注释合规性与 WCAG AA 对比度，生成全套 8 大只读证据包并归档至 `.harness/runs/Sprint-F-09/`。

【落实组件与核心资产】：
1. `src/components/ui/PromptBar.vue`: 终极多模态输入栏（@知识库、/指令、模型选择、语音、充能/停止发送）。
2. `src/components/ui/ThoughtLine.vue`: 原生 CoT 思维链路折叠头（微光呼吸、实时秒表、流式步骤展开）。
3. `src/components/ui/CallChip.vue`: 行内工具调用芯片（擦除填色、毫秒计数、成功绿光/失败红震颤）。
4. `src/components/ui/VoicePill.vue`: 高级录音音频波形胶囊（实时电平振幅、耗时时钟、滑动取消）。
5. `src/components/ui/GlideSelect.vue`: 浮动角落弹出式滑动高光模型切换器。
6. `src/components/ui/LineSidebar.vue`: 带光标邻近流动感的高级会话历史导航。
7. `src/components/ui/FolderFloat.vue`: 翻盖前倾悬浮卡片云知识库文件夹。
8. `src/components/chat/ChatContainer.vue` & `src/views/ChatView.vue`: 旗舰组件全量集成与流式状态机联动。
9. `src/index.css` & `tailwind.config.js`: 日间象牙白与夜间曜石灰双主题色彩令牌与背景拟合。
```

---

## 8. 终极交付核准与治理保障 (Sign-off Criteria)

在全量实施重构后，系统将依据以下 **5 大终极准则** 进行终极验收：

1. **终端用户视域纯净化 (Zero Developer Pollution)**：
   任何不具备技术背景的企业员工，在正常使用、审批单据、查阅制度的过程中，绝对看不到任何技术堆栈代号、状态机事件或网络通信参数。
2. **极简操作流畅度 (ChatGPT/Gemini Experience Standard)**：
   首屏加载 < 1.2s，侧边栏折叠响应 < 16ms (60 FPS)，输入框文本输入平滑无任何布局跳动，流式打字如同真人交流。
3. **架构坚韧性与无缝集成 (Harness Architectural Integrity)**：
   前端的视觉简化不以牺牲底层架构为代价。后端的 LangGraph 状态机恢复、Celery 任务调度、混合向量检索等先进机制依然稳定作为引擎内核平稳运转。
4. **原生旗舰级动态美学 (ChatGPT/Claude Flagship Fidelity)**：
   PromptBar 状态机切换、ThoughtLine 思维折叠与 CallChip 工具调用均以 60 FPS 物理弹簧阻尼平滑运转，彻底消灭生硬的页面跳变与静态文字呈现。
5. **双主题拟合与零 Emoji 零注释治理 (Theme Blending & Zero Emoji Compliance)**：
   日间白色主基调（#FBF9F5/#FFFFFF）与夜间 Dark style（#0F172A/#18181B）切换平滑无色块跳闪，全局界面 100% 杜绝任何 Emoji 伪图标与代码注释泄露，所有视觉引导由 Hugeicons 与 Lucide 单线矢量图标统一呈现。

---

## 9. 统一 Harness Engineering 最高运行规范与 Onboarding RULES

当开启新的对话或指派任务时，必须遵守以下严格的工程履约规范，禁止自由发挥或直接裸写代码：

```markdown
你现在加入的是一个采用 **Harness Engineering 最高运行规范** 的 Repository（企业级 AI 数字员工平台）。
请遵守以下严格的工程履约规范，禁止自由发挥或直接裸写代码：

================================================
第一阶段：Repository Onboarding & 状态诊断
================================================
请先读取并确认仓库以下核心规范与资产审计文档：
1. AGENTS.md （全局路由导航与 DoD 交付契约）
2. Summary.md （全局进程交接摘要、现存路由/改写诊断与 Sprint R-06 演进蓝图）
3. docs/PROJECT_PROGRESS.md （项目全量进展、RBAC 与管理员控制台规划及标准提示词库）
4. docs/FRONTEND_PROGRESS.md （前端现代化与 ChatGPT/Gemini/Claude 范式重构白皮书）
5. docs/PRODUCTION_SIGNOFF.md （终极投产验收签发白皮书与四方联签）
6. docs/MOCK_INVENTORY.md （真实化边界、本地模拟桩与配置规范 V2.4）
7. docs/harness/Runtime.md （唯一 Runtime 运行 Kernel 规范）
8. docs/harness/Lifecycle.md （生命周期 10 阶段流转规范）
9. docs/harness/Communication.md （Agent 间消息规范与 Interceptor Hook）

当前 Repository 物理状态（对接至 2026-11-24 最新实测基线）：
- 当前运行模式：PRAGMATIC REALIZATION & COGNITIVE ROUTING MODE (Sprint R-05 管理员控制面已全量闭环，当前聚焦 Sprint R-06 认知意图路由、多轮语境改写与语义槽位提取专项精进)
- 历史模式与迭代达成状态：
  - BOOTSTRAP MODE：100% 验收达标已闭环 (Sprint 1~12 / Issue-0001~0019)
  - DEVELOPMENT MODE：100% 验收达标已闭环 (Sprint 13~25 / Issue-0020~0032)
  - STAGING & HARDENING MODE：100% 验收达标已闭环 (Sprint 26~30 / Issue-0033~0037)
  - FRONTEND MODERNIZATION MODE：Sprint F-01~F-09 全部闭环 (100% COMPLETED)
  - PRAGMATIC REALIZATION (Sprint R-01 ~ R-04)：Issue-0038~0055 全部闭环 (100% COMPLETED，含会话数据库持久化、FastEmbed/Qdrant 真实向量库、NativeOllama 极速推理与 `LLM_THINKING` 切换、Vue Bits `<ThoughtLine />` 官方规范集成与 CoT 持久化、Query 改写拆分子查询与 Rerank 强阈值过滤、WebSocket 防重入隔离与 Abort 解闭锁、边栏会话展示对称修复)
  - RBAC & ADMIN CONTROL PLANE (Sprint R-05)：Issue-0056~0059 全部闭环 (100% COMPLETED，已交付 JWT 三角色隔离 `employee`/`manager`/`admin`、`/admin/settings` 模型与 RAG 热调配台、`/admin/tasks` 知识文档上传与异步解析任务中心、`/admin/monitoring` 系统遥测/工具审计/SLA 监控大屏，原 `AdminSlotPlaceholderView.vue` 已从路由彻底卸除)
  - DAY-2 SRE OPERATIONS：Ops-0001、Ops-0002 已落盘归档
- Python 专属虚拟环境：`backend/.venv/Scripts/python.exe`
- 自动化测试基线：全仓 `pytest backend/tests/ -q --tb=short` 最近基线实测 `279 passed, 2 failed`（`test_admin_monitoring_api.py` 4/4 全通，11 套件核心联测 `64 passed`；遗留 2 项待在 `Issue-0063` 清零的历史用例：`test_graph_unittest.py` 旧版 Mock 文案断言及 `test_thought_persistence.py` 受前置 `test_mock_systems.py` 未清 `dependency_overrides` 影响，单独复跑 `1 passed`）
- 静态代码分析：`backend/.venv/Scripts/python.exe -m ruff check backend/ benchmark/` -> 0 Errors / 0 Warnings (All checks passed!)；`backend/core/metrics.py` 既有语法冲突已清零，`Issue-0059` 9 个改动文件 `mypy` (`--follow-imports=skip`) 0 Errors
- 前端生产构建：`frontend/` `npm run build` (`vite build`) -> 7,920 modules transformed (0 Errors)
- 契约与向量状态：`docs/generated/openapi-spec.json` 已同步 38 条 API 路径 (`IN_SYNC=True`)；Qdrant `local_storage` 集合 `enterprise_knowledge` 已就绪 7,375 个向量点位 (dim=1024)
- 已交付核心全栈资产：
  - 会话持久化与 CoT 追溯：`ChatSession` / `ChatMessage`（含 `thought`、`duration_seconds`、`thought_steps`）、REST CRUD + WebSocket 双工流式写库与按认证用户归属隔离
  - 真实 RAG 与大模型驱动：`NativeOllamaChatModel` + `EnterpriseChatOpenAI` + `ResilientChatModel`、`HybridRetriever` (BM25 + Qdrant UUID5 幂等 + RRF + Reranker) + `QueryRewriter` + 6 个 `ToolRegistry` 函数工具 + 管理员上传台账 (`knowledge_ledger.py`)
  - 生产基础、RBAC 与管理面：12 项企业系统适配器与 Mock 桩 (`backend/adapters/`)、CNCF Helm 3 编排、双向安全护栏与流式 PII 脱敏 (`backend/core/guardrails/`)、三态熔断器、Prometheus `/metrics` 与监控聚合路由 (`backend/core/metrics.py`, `backend/api/v1/monitoring.py`)、RBAC 核心后端与 `/admin/settings` 热配置 (`backend/core/rbac.py`, `backend/core/runtime_config.py`)
  - 前端现代化旗舰底座与三角色控制面：Vue 3 + Vite + Tailwind CSS + Pinia (`authStore`, `chatStore`, `approvalStore`, `preferencesStore`) + Lucide/Hugeicons 双核矢量图标 + Vuebits 12 大组件 + 日间温润白/夜间曜石灰双主题系统，已全量上线 `/login`、`/`、`/approvals`、`/knowledge`、`/admin/settings`、`/admin/tasks`、`/admin/monitoring`

================================================
第二阶段：Issue / Ops 任务强制物理履约 SOP (Execution Contract)
================================================
接收到任何新 Issue 或 Ops 运维任务时，必须严格按顺序扮演以下 Agent/角色，并向 `.harness/runs/Issue-XXXX/`（或 `.harness/runs/Ops-XXXX/`）刷盘物理隔离的完整证据包（共 9 份核心文件：`issue.md`, `plan.md`, `developer.md`, `review.md`, `documentation.md`, `verification.md`, `summary.json`, `timeline.md`, `runtime.log`），严禁跳过任何步骤或自写自审：

1. [Orchestrator]: 在 `.harness/runs/Issue-XXXX/`（或 `Ops-XXXX/`）下创建 `issue.md` 锁存原始需求与验收目标（动工前先执行 `git status -s` 核对工作区稳态）。
2. [PlannerAgent]: 制定 Checkpoints 变动表，生成 `plan.md`，并同步更新 `docs/plans/sprint-active.md`。
3. [DeveloperAgent]: 使用 `backend/.venv/Scripts/python.exe` 执行代码编写与自动化测试（前端执行 `npm run build`），将真实控制台测试日志与产物 SHA-256 刷入 `developer.md`。
4. [ReviewerAgent]: 从架构、安全、性能、回滚机制、多轮上下文鲁棒性与 RBAC 隔离等 11 个维度审计代码，计算 ReviewScore（需 >= 90），刷入 `review.md`。
5. [DocumentationAgent]: 导出 OpenAPI/配置变更，更新 `docs/API.md` / `docs/MOCK_INVENTORY.md` / `docs/PROJECT_PROGRESS.md` / `docs/FRONTEND_PROGRESS.md`，核对 Qdrant 状态，生成 `documentation.md`。
6. [VerifierAgent]: 进行物理文件存在性、零 Emoji/硬编码与静态审计校验，生成 `verification.md`。
7. [HarnessRecorder]: 刷盘元数据文件 `summary.json`、`timeline.md` 与 `runtime.log`，闭环关单并更新进度大盘。

================================================
第三阶段：现阶段待指派任务索引与范围边界 (对接 Sprint R-06)
================================================
当前处于【Sprint R-06：认知意图路由、多轮语境改写与语义槽位提取专项升级阶段】（目标：消除当前单轮关键词路由误判、指代/省略改写脆弱与前端硬编码业务参数短板），待指派任务必须严格遵守如下依赖顺序与范围边界：

1. 核心排期任务索引（Issue-0060 ~ Issue-0063，按 P0 -> P3 依次推进）：
- [P0 路由重构] Issue-0060：多轮上下文感知的混合认知意图识别引擎（`backend/graph/nodes/router_node.py` + `workflow.py` + `PromptBar` `@数据源`/`/` 指令对齐）
  - 痛点治理：改变单轮 `messages[-1]` 静态关键词匹配与 `len(query) >= 4` 强制落入 `retrieve` 的缺陷；升级为「确定性护栏 + 轻量非思考 LLM 语境分类器（消费最近 6 轮对话历史，带超时与离线规则兜底）」双阶段路由，精准区分 `retrieve` / `tool` / `approval` / `chat` 及复合意图，对齐 `@MySQL 业务台账`、`@ERP 采购与供应链`、`/audit`、`/kb`、`/help`。
- [P1 改写与召回] Issue-0061：多轮指代消解、领域感知 Query 改写与跨领域检索引擎升级（`backend/rag/query_rewriter.py` + `retrieve_node.py` + `retriever.py`）
  - 痛点治理：改变 10 代词 + 4 实体模板硬编码与单域硬锁截断问题；引入「规则预处理 + 轻量 LLM 上下文独立改写与语义切面拆解（带本地确定性回退）」，支持无代词省略补全与管理员自定义入库文档通用改写；将单域硬过滤改为多领域软加权避免跨领域丢召回；将 `standalone_query` 传入 Graph RAG，并支持启动时加载 `backend/data/` 已上传文档至 BM25。
- [P2 语义抽槽] Issue-0062：工具与审批语义槽位提取器重构及前端硬编码剥离（`backend/graph/nodes/tool_node.py` + `approval_node.py` + `frontend/src/components/ChatContainer.vue`）
  - 痛点治理：彻底剥离 `ChatContainer.vue` 中检测到 `MacBook`/`采购` 即硬编码注入 `MacBook Pro 16 / 22999.0` 的 `purchase_args`；在后端实现人名、物品、数量、单价/总价、邮箱、部门、工单优先级 (P0~P4) 的结构化语义槽位提取与金额正则兜底，缺参时主动发起自然语言澄清追问，不再静默填入写死默认业务参数。
- [P3 评测与基线] Issue-0063：意图与改写黄金评测集、对抗回归测试与历史遗留基线清零（`test_intent_routing_matrix.py` + `test_contextual_query_rewriter.py` + `/admin/settings` & `/admin/monitoring` 路由/改写可观测联动）
  - 痛点治理：沉淀覆盖关键词碰撞、多轮省略追问、跨领域检索、真实金额审批与槽位抽取的黄金评测套件；支持在管理员配置与监控中观测路由策略与改写耗时（普通用户视图保持零黑话）；同步修复 `test_graph_unittest.py` 旧断言与 `test_thought_persistence.py` 测试隔离问题，达成全仓 `pytest` 100% 全绿。

2. 运维保留任务索引（Day-2 Operations Remaining）：
- Ops-0003：生产级监控指标大盘巡检与告警阈值动态调优
- Ops-0004：生产大模型影子流量对比与零中断切流
- Ops-0005：敏感数据脱敏合规审计与红蓝安全渗透巡检

3. 明确剔除与暂缓搁置清单（严禁私自扩 scope 开发）：
- [已剔除] 4 级安全密级（1=公开/2=内部/3=机密/4=绝密）前端切换演示与密级权限测试
- [已搁置] 外部工作流平台集成与 Webhook 编排前端视图 (`/workflows` - Dify/N8N 前端编排与企微模拟历史)
- [已搁置] 交互反馈标注与 DPO 数据集导出工作台 (`/eval` / `/feedback`)

================================================
红线禁令 (Strict Invariants)
================================================
[FORBIDDEN] 严禁直接修改业务代码而不建立 `.harness/runs/Issue-XXXX/`（或 `Ops-XXXX/`）沙盒证据包。
[FORBIDDEN] 严禁使用系统全局 Python，必须统一使用 `backend/.venv/Scripts/python.exe`。
[FORBIDDEN] 严禁未运行实际 pytest/ruff/vite build 命令即宣称“测试或构建通过”。
[FORBIDDEN] 严禁破坏现有 279+ 项通过的自动化测试与 0 Ruff 告警稳态（新开发与重构需保障全量测试持续收敛至 100% 全通）。
[FORBIDDEN] 严禁将证据文件写入仓库外的缓存区，必须落盘至项目根目录下的 `.harness/runs/` 路径；严禁修改 `AGENTS.md`、`BOOTSTRAP.md`、`docs/harness/Runtime.md` 与 `docs/guidelines/*` 等人类受保护文件。
[FORBIDDEN] 严禁在前端组件中硬编码伪造业务参数（如固定采购商品名、数量或金额），所有工具与审批槽位必须由后端基于真实输入与多轮上下文提取；关键参数缺失时应发起自然语言澄清。
[FORBIDDEN] 意图路由与 Query 改写引入大模型语义调用时，必须使用低延迟非思考路径并具备严格超时控制及离线规则兜底（保障 `local_fallback` 与无外网单测零中断），严禁向普通员工前端泄露路由标签、子查询或调试代号。
[FORBIDDEN] 严禁在普通员工视图中暴露任何管理员级大模型参数、节点配置、文档上传入库或系统遥测监控入口；严禁向前端接口明文回传 API Key / Secret Key。
[FORBIDDEN] 严禁在界面使用任何系统 Emoji（闪电/剪贴板/气泡/机器人/灯泡/警告/齿轮/勾选/叉号等）或暴露任何代码注释/技术调试占位符，必须统一使用 `lucide-vue-next` 与 `@hugeicons/vue` 矢量图标。
[FORBIDDEN] 严禁破坏日间白色主基调与夜间 Dark style 的背景拟合体系（暗色正文对比度 >= 4.5:1，日间正文对比度 >= 7:1，均须符合 WCAG AA/AAA）。

确认理解上述 Harness 规范后，请输出你的 Onboarding 诊断结果，并等待我的下一个任务指派。
```

---

### 三、当前运行验证与健康度状态 (2026-12-24 实测基线 · Sprint U-06 ~ U-07 闭环 & Sprint A-01 ~ A-02 / Issue-0099 ~ Issue-0101 零前端改动后端加固)

- **Issue-0101 小分类器蒸馏、规则瘦身与难例回流对齐说明（`0` 前端改动 · `fe_hits=0`）**:
  - 本次 `Issue-0101` 严格遵守 `frontend/` 零修改边界（无管理员新界面）；`backend/api/v1/chat_ws.py` `_INTERNAL_WS_METADATA_KEYS` 增补拦截 `semantic_scorer`、`head_version`、`semantic_head_label`（连同 `Issue-0100` 的 `semantic_top3`、`semantic_shadow`、`semantic_decision`、`clarify_route`、`clarify_candidates`），确保分类头与内部路由诊断字段绝不泄露至前端 WebSocket 帧。
  - 前端与全栈基线完整保留并复验通过：`vite build` `8,004` modules transformed / `0` errors（`dist/assets/index-u_peV56i.js 594.58 kB / gzip 190.84 kB`, `9.47s`）、`verify_frontend_dejargon.py` 扫描 `63` 个前端源文件 `0` violations / `0` emojis、`20/20` 前端 Node ESM 单测、全仓后端 `pytest` `929 passed, 0 failed`（`+16` over `913`）、OpenAPI `47` paths `IN_SYNC=True`、Alembic `20261224_0005 (head)`（`15` ORM 表）及 Qdrant `82` indexed points（`1024`-d `siliconflow:BAAI/bge-m3:1024`）。

- **Issue-0098 管理员监控看板数据库持久化对齐与全量管理员界面极简去冗重构交付清单 (`3` 个修改管理员前端视图 + `13` 个后端/测试文件)**:
  - `frontend/src/views/AdminMonitoringView.vue` (Pure JS Vue 3.4 `<script setup>`): 接入时间窗口 `RubberSegment` (`24h` / `7d` / `30d` / `全部`，默认 `all`) 联动 `?window=...`；对齐 `telemetry.persistence`（状态栏持久化存储徽标 `MySQL`/`SQLite`/`内存` 与回溯条数提示）、`tokens.cached_tokens`、`tokens.prefix_cache_hit_rate_percent`、`prompt_cache.cached_tokens`、`prompt_cache.prefix_cache_rate_percent`、`faithfulness.recent_alerts` 与 `business.sla.cancelled_tickets`（`已取消` 徽标）；显式区分 `实时` 进程指标（WebSocket/Celery）与 `累计` 持久化指标（Token/Cache/审批）、展示 `llm_engine.status="FALLBACK"`（`离线兜底`）、`tier_historical`（`历史回溯` `DB` 胶囊）与 `ticket.department_name || ticket.department`，强化浅色模式徽标对比度，全面清理冗长副标题、悬停说明脚标、多余仅管理员标签与长句空态提示。
  - `frontend/src/views/AdminSettingsView.vue` & `frontend/src/views/AdminTasksView.vue` (Pure JS Vue 3.4 `<script setup>`): 全面去除页头副标题、多余 `仅管理员可见` 徽标、滑块与拖拽区长段科普提示、分类说明长句与冗余 Toast 文案，将 `cognitiveStrategies` 描述精简为 `<= 10` 字短标签；完整保留凭据脱敏、二次确认 `FuseButton`/`HoldButton` 防护、拖拽上传、任务轮询、知识库全量重建与 RBAC 鉴权，严守纯 JS Vue 3.4、双主题 WCAG（浅色 >= 7:1 / 深色 >= 4.5:1）、零系统 Emoji 与零开发黑话。

- **Issue-0097 对话回复 Markdown 排版/字体引擎重构与排版去冲突交付清单 (`3` 个修改前端文件 + `1` 个新建 Node 单测 + `3` 个后端文件)**:
  - `frontend/src/utils/markdown.js` (Pure JS)：彻底替换脆弱的全局正则管线为确定性、零依赖的**块优先 + 行内其次** Markdown 解析器，保持 `export function renderMarkdown(content)` 兼容接口；修复行内斜体正则跨行劫持 `* **...**` 列表标记导致缺圆点及中文误斜体缺陷，完整支持 `h1`–`h4`、多级嵌套 `<ul>`/`<ol>`、`<ol start="N">`、松散与紧凑列表、结尾 `注：`/`备注：`/`说明：` 段落平滑分离、EOF 无尾换行 GFM 表格（单元格内加粗/行内代码/链接与列对齐）、`---` 分隔线、多行引用块、`~~删除线~~`、安全协议白名单（仅允许 `http:`/`https:`/`mailto:` 及相对路径，拦截 `javascript:`/`vbscript:`/`data:`/`//`）、全文本节点 HTML 转义防 XSS、`data-code` 属性安全复制按钮（消除单引号逃逸），以及 64ms 流式输出中未闭合围栏/强调的平滑容错。
  - `frontend/src/index.css` (`L312-648`)：在 `@media (prefers-reduced-motion: reduce)` 之前新增双主题统一的 `.markdown-body` 排版规范（基于现有语义令牌 `--text-main`、`--text-secondary`、`--border-subtle`、`--border-card`、`--bg-surface`、`--bg-card`）：段落/列表/引用统一 `0.875rem` (`14px`) 字号与 `1.72` CJK 行高、`h1`–`h4` 层级标尺（`h2` 细分隔线）、`list-outside` 悬挂缩进与嵌套 `circle`/`square`/`lower-alpha` 标记、首尾子元素外边距归零、非斜体干净引用块、`.md-table-wrap`（`tabular-nums` 等宽数字与悬停高亮）及 `.md-code-block`；同时兼容 `KnowledgeView.vue` 与 `MessageItem.vue`，保留 `.typing-cursor` 动画与暖白（`>= 7:1`）/ 曜黑（`>= 4.5:1`）WCAG 对比度。
  - `frontend/src/components/chat/MessageItem.vue` (`L137`)：移除 `.markdown-body` 容器上与子元素外边距冲突的 `space-y-2` 与冗余 `leading-relaxed`，使 `.markdown-body` 统一接管块间距与垂直节奏，同时完整保留 `RENDER_INTERVAL_MS = 64` 节流、流式光标、内联编辑重发、反馈与工单确认卡片交互。
  - `frontend/tests/markdown.test.mjs` (`[NEW]`, 262 行, Pure JS ESM)：使用 Node 内置 `node:test` + `node:assert/strict`（零新增 npm 依赖），共 10 组测试用例覆盖实测截图年假回归载荷（`* **...**`、嵌套 `  * `、`<5 年` 比较符号、零误斜体、段落不粘连）、有序/无序/混嵌/松散列表、EOF GFM 表格与行内格式、代码块单引号复制安全、XSS 与危险链接协议拦截、单换行块边界隔离及流式半截语法容错（`10 passed, 0 failed`）。

- **Issue-0096 工单中心静音偏好按账号隔离与对话页顶部重复身份切换收敛交付清单 (`5` 个修改前端文件 + `1` 个新建 Node 单测 + `1` 个物理删除死组件)**:
  - `frontend/src/stores/preferencesStore.js` (Pure JS, `+88/-7` 行)：新增显式 `.js` 导入 `./authStore.js`（零循环依赖，兼容 Vite 与 Node ESM）；重构 `ticketNotifyPublic` 为按 `authStore.currentUsername` 索引的 `ticketNotifyByUser` 映射表持久化（保留 `PREFS_STORAGE_KEY = 'enterprise_ai_user_prefs_v1'` 与独立 `'theme'` 键）；新增 `INVALID_USER_KEYS`（`undefined`/`null`/`__proto__`/`constructor`/`prototype`）、`normalizeUsername`、`sanitizeTicketNotifyMap` 及 `Object.prototype.hasOwnProperty.call` 读取防原型污染；实现一次性零泄漏旧版 `ticketNotifyPublic` 迁移（仅迁移至启动已登录账号，且在已登录/未登录启动分支均立即 `persist()` 剥离顶层旧键）；暴露 `activeUsername`、`ticketNotifyByUser`、向后兼容 `ticketNotifyPublic`/`setTicketNotifyPublic`/`toggleTicketNotifyPublic`（未登录为空操作）及 `handleIdentityChange(username)`（显式登出置空时阻断回读残留 `authStore`）。
  - `frontend/src/App.vue` (Pure JS Vue 3.4 `<script setup>`): 在 `watch(() => authStore.currentUsername, ..., { immediate: true })` 的 `await Promise.all(...)` 之前同步调用 `preferencesStore.handleIdentityChange(newUser)`，确保首屏挂载、9 演示账号切换、登录/注册及登出当帧切换静音状态且 `SwipeToast` 渲染零串扰。
  - `frontend/tests/preferencesStore.test.mjs` (`[NEW]`, 362 行, Pure JS ESM)：使用 Node 内置 `node:test` + `node:assert/strict`（零新增 npm 依赖）直接导入真实 `authStore.js` 与 `preferencesStore.js`，完整覆盖 9 演示账号隔离、自注册账号 `alice_dev` 双向隔离、默认 `true` 与切换、新 Pinia 实例持久化重载、有/无登录态旧版迁移、映射表优先级、非法/原型污染用户名拦截、损坏 JSON 恢复及显式登出守卫共 10 组场景（`10 passed, 0 failed`, `193.89ms`）。
  - `frontend/src/components/layout/Header.vue` & `frontend/src/components/layout/RoleSwitcherPopover.vue` (`[DELETE]`, `-238` 行)：从 `Header.vue` 彻底移除 `<RoleSwitcherPopover />`、`import` 及注释尾缀，保留折叠菜单、会话标题、主题切换（`Sun`/`Moon`）、「新对话」按钮及离线提示；物理删除零引用死组件 `RoleSwitcherPopover.vue`（全仓 `0` 残留引用）。
  - `frontend/src/components/layout/Sidebar.vue` & `frontend/src/components/layout/MobileDrawer.vue` (Pure JS Vue 3.4 `<script setup>`)：在 `Sidebar.vue` 左下角 `showQuickSwitch` 弹窗操作区及 `MobileDrawer.vue` 底部身份区补入「显示偏好」按钮（复用 `SlidersHorizontal` 矢量图标与 `openDisplayPreferences()`，先关闭弹窗/抽屉再打开 `UserPreferencesModal`），保留管理员齿轮直达 `/admin/settings` 分流、双主题 WCAG 对比度合规、零系统 Emoji 与零开发黑话。

- **Issue-0095 用户 Query 暂停/历史编辑重发、Checkpointer 回滚与流式重渲染刷新交付清单 (`5` 个前端核心文件 + `3` 个后端核心文件 + `4` 个后端测试文件)**:
  - `frontend/src/api/chat.js` (`[NEW]`, 151 行, Pure JS)：封装并导出 `rewindChatSession(sessionId, { messageId, threadId, newContent }, { headers, onUnauthorized })`，复用 `resolveAuthHeaders` 对接 `POST /api/v1/chat/sessions/{session_id}/rewind`，兼容提取 `StandardResponse.message` 与 FastAPI `detail`（字符串/数组），前置校验持久化消息 ID 正则 `/^(?:db_msg_)?[1-9]\d*$/`，统一返回 `{ ok, status, data, error }`（Node 契约冒烟 `7/7 PASS`）。
  - `frontend/src/stores/chatStore.js` (Pure JS)：`loadSessionMessages` 同步写入 `dbMessageId: \`db_msg_${m.id}\``；`findOriginUserIdx` 兼容匹配 `m.id`/`m.dbMessageId`；新增并导出 `setUserMessageDbId(sessionId, localMsgId, dbMessageId)` 原地回填数据库 ID 不触发组件重载闪烁；新增并导出 `rewindSessionLocal(sessionId, targetMessageId, { truncatedMessageIds, newTitle })`，同步截断本地消息列表、清理受影响或 `PENDING` `sessionTicketDrafts`（保留更早轮次已确认/已取消回执）、更新服务端返回的会话标题并持久化 `localStorage`。
  - `frontend/src/composables/useChatStream.js` (Pure JS)：新增 `isRewinding = ref(false)` 与 `editAndResendMessage({ messageId, newContent })`；引入 `generateLocalMsgId` (`msg_u_`/`msg_ai_<ts>_<rand>`) 保证每次重发生成全新组件 `key` 强制 `<MessageItem :key="msg.id">` 完整销毁并重建 `ThoughtBadge`/`ThoughtLine` 与 64ms Markdown 节流态；新增 `backfillStartUserMessageId(event)` 在 `isForeignSessionEvent` 之后、`abortedRequestIds` 守卫之前执行，确保“发完即暂停”竞态下仍精准回填 `userMsg.dbMessageId`；重发时先调用 `rewindChatSession`（失败则保留原消息与内联编辑器），成功后排空并取消 rAF 缓冲、登记旧 `requestId` 至 `abortedRequestIds`、截断本地消息与草稿并调用干净的 `sendMessage`（不携带 `edit_from_message_id`，杜绝双重回滚）。
  - `frontend/src/components/chat/MessageItem.vue` (Pure JS Vue 3.4 `<script setup>`)：新增 `isStreaming`、`isRewinding` props 与 `editResend` emit，引入 `lucide-vue-next` `Pencil` / `Loader2` / `X` 图标；为用户消息气泡新增悬停/聚焦轻量操作栏与自适应高度内联编辑器（`maxlength="4000"`、IME 安全 `Ctrl/Cmd+Enter` 提交、`Esc` 取消、`取消`/`保存并重新发送` 按钮、内联 `editError` 错误展示），并在流式输出、回滚中或消息未落库时自动禁用，严守暖白/曜黑双主题 WCAG 对比度、零系统 Emoji、零开发黑话。
  - `frontend/src/components/ChatContainer.vue` (Pure JS Vue 3.4 `<script setup>`)：解构 `isRewinding` 与 `editAndResendMessage` 并透传 `:is-streaming="isStreaming"`、`:is-rewinding="isRewinding"` 及 `@editResend="handleEditResend"` 至 `<MessageItem>`，提交成功后保持平滑滚动回到底部。

- **Issue-0094 按需「AI 润色整理」全链路与口语 NLU 升级前端交付清单 (`3` 个前端核心文件 + `13` 个后端生产文件 + `4` 个后端测试文件)**:
  - `frontend/src/api/tickets.js` (`+133 / -0`, Pure JS)：新增并导出 `polishTicketContent(payload, { headers, onUnauthorized })`（复用 `resolveAuthHeaders({ 'Content-Type': 'application/json', ...headers })` 对接 `POST /api/v1/tickets/polish`），前端前置校验 `mode`（`ticket_draft` / `new_ticket` / `transfer_reason`）与必填文本，统一返回 `{ ok, status, data, error }` 并对 `401`/`400`/`422`/`403`/网络异常进行自然中文提示（Node 冒烟 `7/7 PASS`）。
  - `frontend/src/components/chat/TicketDraftCard.vue` (`+585 / -1`, Pure JS Vue 3.4)：在**单草稿行内编辑**、**多草稿 `Stepper` 编辑**与**展开核对弹窗**三大交互面统一上线「AI 润色整理」工具条（常态 `Sparkles`、加载态 `Loader2`「整理中...」），支持按 `draft_id` 独立管理润色状态与请求代数防过期竞态覆盖；提供内联原稿 vs 建议对比预览区（区分「智能润色建议」`llm` 与「规范整理建议」`local_fallback` 徽标），支持一键「采用」（保存撤销快照）、「放弃」以及采用后的「撤销」（`Undo2`），并在 `hydrateFromDraftData`/提交/移除/取消时完整清理快照；全程暖白/曜黑双主题 WCAG 对比度达标，零系统 Emoji、零开发黑话。
  - `frontend/src/views/TicketCenterView.vue` (`+435 / -5`, Pure JS Vue 3.4)：在**新建工单弹窗**（`mode: 'new_ticket'`）与**转移工单弹窗·转移原因**（`mode: 'transfer_reason'`）两大交互面接入「AI 润色整理」按钮（`type="button"`、`Sparkles`/`Loader2`）、`useAuthStore` `401` 处理、epoch 防过期竞态保护、内联对比预览（「采用」/「放弃」）及「撤销」（`Undo2`）原稿还原，并在弹窗打开/关闭时自动清理临时预览与快照状态，零系统 Emoji、零开发黑话。

- **Issue-0092 暂停/中止全链路修复、`ThoughtLine` 计时冻结与悬空工单隔离交付清单 (`4` 个前端核心文件 + `6` 个后端/测试文件)**:
  - `frontend/src/composables/useChatStream.js` (Pure JS：`abortChat()` 优先执行 0ms 乐观止流、取消/排空 rAF 缓冲、调用 `freezeMessageThoughtState` 同步置 `isThinking=false` / `isStreaming=false` / `completed=true` / `aborted=true` 并锁定 `durationSeconds`，通过 `_stopNoticeAppended` 去重追加单次停止提示，随后再发 WS `{ type: 'abort', thread_id, session_id, request_id }` 原生帧与 HTTP `POST /api/v1/chat/abort` 兜底；维护 `activeRequestId` 与有界 `abortedRequestIds` 围栏丢弃过期/已中止回包；在 `interrupt`/`ticket_draft_confirm`/`complete`/`cancelled`/`error`/`ws.onclose`/`resetThread`/会话切换同步冻结思考计时；支持 `ticket_draft_expired` 事件并透传源轮次锚点 `_originAfterMessageId`/`_originUserPrompt`)
  - `frontend/src/components/chat/MessageItem.vue` (Pure JS Vue 3.4：新增 `isTerminalMessage` 计算属性覆盖 `aborted`/`completed`/`!isStreaming`/`interruptData`/`ticketDraftData`，强制将终态 `thoughtStatus` 切换为 `'completed'`，并以 `!aborted` 守卫 `isActivelyTyping`)
  - `frontend/src/components/ui/ThoughtLine.vue` (Pure JS Vue 3.4：以响应式 `timerText` ref 替代模板静态 `0.0s` 防止重绘归零；收敛 `isValidExternalElapsed` 正确保留 `0` 值并拦截空串/布尔值；新增 `{ flush: 'sync' }` 监听器在退出工作态时同步调用 `stopTimerLoop()`，在 `setInterval` 回调增加 `!mounted.value || !isWorking.value` 二次守卫，并在 `onUnmounted` 完整清理定时器)
  - `frontend/src/stores/chatStore.js` (Pure JS：`upsertSessionTicketDraft` 与 `syncSessionRuntimeMessages` 写入 `owner`、`threadId`、`requestId`、`afterMessageId` 与 `userPromptSnippet` 源轮次锚点；新增并导出 `expireSessionTicketDrafts` 移除匹配 `PENDING` 草稿同时保留 `CONFIRMED`/`CANCELLED` 回执；重构 `reconcileSessionDraftMessages` 基于 `findOriginUserIdx` 严格校验归属、过期状态与后续轮次覆盖，彻底杜绝旧轮次未确认 `PENDING` 草稿跨轮瞬移至后续中止回合)

- **Issue-0091 (`CP-5`) 全量制度工单类型与动态审批卡片对齐交付清单 (`5` 个前端核心文件)**:
  - `frontend/src/stores/ticketStore.js` (`DEFAULT_TICKET_TYPES` 扩展 `LEAVE_REQUEST` 请休假申请 `HR` `requires_approval: true` 与 `ATTENDANCE_CORRECTION` 考勤补卡 `HR` `requires_approval: true`，保持 `HR_SERVICE` `requires_approval: false`)
  - `frontend/src/components/chat/TicketDraftCard.vue` (Pure JS Vue 3.4：补充 10 类工单兜底显示标签，并以 `lucide-vue-next` `ShieldCheck` / `CheckCircle2` 渲染高对比双主题审批状态徽标「需主管审批」/「确认即受理」，零硬编码参数、零系统 Emoji)
  - `frontend/src/views/TicketCenterView.vue` (Pure JS Vue 3.4：在工单卡片、筛选器、新建及转单选择器 `getTicketTypeDisplayLabel` 同步补齐 `LEAVE_REQUEST` 与 `ATTENDANCE_CORRECTION` 中文显示标签)
  - `frontend/src/stores/approvalStore.js` (新增 `resolveApprovalCategory` 基于 `thread_id` 前缀区分 `perm_` 权限、`reimb_` 报销与采购审批，统一类别化默认标题、描述及 `ticket_id` 映射)
  - `frontend/src/components/chat/ApprovalCard.vue` (Pure JS Vue 3.4：按 `permission` / `reimbursement` / `purchase` 动态渲染「系统权限审批」「费用报销审批」「采购审批单」及对应业务明细与 `lucide-vue-next` 图标，彻底消除非采购审批卡片硬编码采购措辞，双主题 WCAG 对比度合规、零 Emoji、零黑话)

- **Issue-0090 `ThoughtLine` 思考流组件纯 JS/动效/双主题重构与极简文案交付清单 (`5` 个前端核心文件 + `1` 个脱敏门禁脚本 + `3` 个后端/测试文件)**:
  - `frontend/src/components/ui/ThoughtLine.vue` (Pure JS Vue 3.4, `660` 行：全文移除 `<script setup lang="ts">`、TS 语法、`motion-v`、`@hugeicons/vue`、`@hugeicons/core-free-icons` 及 Tailwind v4 不兼容语法 `starting:*`、尾置 `!`、`opacity-55`；显式定义 `--tl-done: 0.85` 与 `--tl-timer: 0.78`；接入暖白/曜黑双主题语义令牌 `bg-bg-surface`/`border-border-subtle`/`border-border-card`/`border-border-strong`/`text-text-main`/`text-text-secondary` 满足 Light >= 7:1 / Dark >= 4.5:1；以 `lucide-vue-next` `Sparkles`/`Check`/`ChevronDown` + CSS 呼吸点实现 `glyph` `'dot' | 'sparkle' | 'none'` 与 `#glyph` 插槽；采用 `<TransitionGroup name="thought-step">` + 标准 CSS `@keyframes` 实现脉冲呼吸点、流光文字（shimmer）、步骤逐条上浮淡入、完成态模糊收敛（blur-settle）与 `grid-template-rows` 手风琴展开/收起，统一 `var(--ease-out)`/`var(--ease-in-out)` 且零 `ease-in`；通过 `ResizeObserver` 同步宽度与 `tabular-nums` 计时器对齐，无耗时记录时隐藏计时，并完整适配 `prefers-reduced-motion`（CSS + `matchMedia` + `onUnmounted` 清理）)
  - `frontend/src/components/chat/ThoughtBadge.vue` (Pure JS Vue 3.4, `178` 行：新增可选 `phaseTitle` 与 `glyph` props，计算 `activeThoughtLabel` 与 `showThoughtLine`，透传 `:label`/`:done-label="'思考完成'"`/`:glyph` 至 `<ThoughtLine>`，保留引用依据手风琴与 `<CallChip>`)
  - `frontend/src/components/chat/MessageItem.vue` (Pure JS Vue 3.4, `436` 行：`showThoughtBadge` 增加 `props.message.nodeSteps && props.message.nodeSteps.length > 0`，确保普通对话流结束后保留收起态思考条消除卸载跳动；新增 `activeThoughtPhaseTitle` 替换硬编码 `'正在分析与检索...'`；100% 保留 Issue-0089 `RENDER_INTERVAL_MS = 64` 前后缘 Markdown 渲染节流)
  - `frontend/src/composables/useChatStream.js` (Pure JS, `990` 行：将 `nodeNaturalMapping` 精炼为 4 字自然短语并补全 `agent: '拆解任务'`，默认 `thoughtTitle` 改为 `'正在思考'`、兜底改为 `'处理中'`；100% 保留 Issue-0089 `requestAnimationFrame` 批处理队列与全部排空/取消路径)
  - `frontend/src/composables/useWebSocket.js` (Pure JS, `277` 行，Scope Amendment §6：清理历史未引用 composable 中的 5 处旧步骤文案，对齐为极简 4 字短语，零逻辑改动)
  - `scripts/verify_frontend_dejargon.py` (`FORBIDDEN_JARGON_PATTERNS` 增补 10 条正则拦截旧版冗长步骤术语与 `\(置信度\s*[:：]` 裸浮点置信度)

- **Issue-0089 全链路 TTFT 降耗与零卡顿流畅流式输出重构前端交付清单 (`2` 个前端核心文件 + `7` 个后端核心文件 + `8` 个后端测试文件)**:
  - `frontend/src/composables/useChatStream.js` (Pure JS：接入 `requestAnimationFrame` 帧节流（含 `setTimeout(16)` 不可用回退）批处理高频 `token` 与 `thought` 增量流，`pendingTokenBuffer`/`pendingThoughtBuffer`/`pendingTargetMsg`/`rafId` 队列合并渲染，首字到达即刻同步冻结 `durationSeconds`；在 `complete`、`cancelled`、`error`、`interrupt`、`ticket_draft_confirm`、`abortChat`、`resetThread`、`activeSessionId` 切换（`flush: 'sync'`）、`ws.onclose` 与 `disconnect`/`onUnmounted` 时立即调用 `flushPendingStreamBuffers()` 并 `cancelPendingStreamRaf()`，保证零字符丢失、跨会话隔离与 `isStreaming` 锁干净释放)
  - `frontend/src/components/chat/MessageItem.vue` (Pure JS Vue 3.4 `<script setup>`：引入 `throttledContent` 与 `RENDER_INTERVAL_MS = 64` 前后缘节流门控，`isActivelyTyping` 为真时实现首块 0ms 即时渲染与 64ms 周期 Markdown 解析防饥饿，流式结束 `!isActivelyTyping` 时立即同步渲染完整终态内容并在 `onUnmounted` 清理挂起定时器；严守双主题对比度、零系统 Emoji 与零技术黑话，未触碰 `Issue-0090` `ThoughtLine.vue`/`ThoughtBadge.vue`)

- **Issue-0088 工单转移流转闭环（跨类型/跨部门无缝转单）交付清单 (`3` 个前端核心文件 + `3` 个后端/测试文件)**:
  - `frontend/src/api/tickets.js` (新增 `resolveAuthHeaders`、`executeTicketAction(ticketId, payload, options)` 与 `transferTicket(ticketId, payload, options)`，清晰透传 `action: 'transfer'`、`target_ticket_type`、`target_department`、`target_priority` 与 `comment`，统一 `401`/`400`/`403`/`404` 语义解析)
  - `frontend/src/stores/ticketStore.js` (接入 `executeTicketAction`/`transferTicket` 并导出 `transferTicket` store action；新增 `extractTransferMeta`、`buildTransferDedupKey` 与 `applyTicketMutation` 引入 `mutationSeq` 竞态锁与操作者自触发去重；升级 `buildSnapshotEntry` 与 `pollTicketUpdates` 追踪 `department`、`ticket_type`、`transfer_count` 与 `latest_transfer_ts`，精准识别跨部门转入与 `OPEN -> OPEN` 等同状态转单以触发未读角标与 `SwipeToast`，全程零 `SLA`/黑话)
  - `frontend/src/views/TicketCenterView.vue` (Pure JS Vue 3.4 `<script setup>`：在 `ACTION_META`、`getActionIcon` (`ArrowRightLeft`) 与操作栏接入「转移工单」入口，仅当 `allowed_actions.includes('transfer')` 展示；新增 `<teleport to="body">` 转单弹窗，支持目标类型/部门智能联动与手动跨部门调整、可选优先级、必填原因、自然语言流转预览、无实质变更拦截，提交后实时刷新卡片/统计/`<Stepper>`/`<Counter>`/`<CometDial>`/时间线路由胶囊 `getTransferRouteMeta` 及跨部门离队提示；双主题语义 Token 对齐、零系统 Emoji)

- **Issue-0087 WebGL 流体登录/注册一体化页面与 RBAC 安全注册交付清单 (`7` 个前端核心文件 + `3` 个后端/测试文件)**:
  - `frontend/package.json` & `frontend/package-lock.json` & `frontend/index.html` (安装 `ogl@^1.0.11` 轻量化 WebGL 渲染库，并在 `<head>` 非阻塞加载 `Poppins:wght@300;400;500;600;700` 与本地系统字体回退)
  - `frontend/src/components/ui/DarkVeil.vue` (Pure JS Vue 3.4, 237 行：完整移植 4 层 CPPN 神经网络 GLSL 片段/顶点着色器与 `ogl` `Renderer`/`Program`/`Mesh`/`Triangle` 渲染管线、响应式 uniform 监听、WebGL 不可用 `try/catch` 回退 `#06060f`、`prefers-reduced-motion: reduce` 单帧静态渲染及 `onBeforeUnmount` `cancelAnimationFrame`/`resize`/`WEBGL_lose_context` 销毁释放)
  - `frontend/src/components/ui/DecryptedText.vue` (Pure JS Vue 3.4, 258 行：使用 `ref(null)` 替代 Vue 3.5 `useTemplateRef`，支持 `IntersectionObserver` (`animateOn="view"`)、`sequential` (`start`/`end`/`center`)、`useOriginalCharsOnly`、`repeat`/`repeatDelay`、`sr-only` + `aria-hidden="true"` 无障碍双层、`prefers-reduced-motion` 保护与 `onUnmounted` 定时器清理)
  - `frontend/src/stores/authStore.js` (新增 `extractErrorDetail()` 与 `register(username, password)` 对接 `POST /api/v1/auth/register`，严守注册态不调用 `applyTokenPayload()`、不写入 `token` 至 `localStorage`、不翻转 `isAuthenticated` 的状态隔离契约)
  - `frontend/src/views/LoginView.vue` (Pure JS Vue 3.4 + Tailwind v3.4.1, 607 行：`#06060f` 兜底全屏滚动安全容器 + `<DarkVeil>`、径向边缘羽化 `.login-card` (`max-w-5xl`, `min-h-[600px]`)、左栏企业 AI 定制矢量徽标与三语错峰 `<DecryptedText>` 标语、右栏玻璃拟态登录/注册切换 + `<transition name="fade-slide">` 确认密码零布局跳动 + `Loader2` 提交态 + 内联玻璃拟态提示条替代 `ElMessage` + 底部可折叠 9 账号无密码快捷体验弹窗与右上角工作台主题切换 + 安全 `redirect` 跳转，零 MovieRec 资产、零黑话、零系统 Emoji)

- **Issue-0086 工单中心全面去黑话、信息降噪与撤回主体纠偏交付清单 (`3` 个前端文件 + `1` 个脱敏门禁脚本 + `4` 个后端/测试文件)**:
  - `frontend/src/views/TicketCenterView.vue` (彻底清理用户可见 `SLA`、`归口`、`全链路审计时间线`、`ticket.action_taken` 与裸露英文角色名，新增 `ACTOR_ROLE_LABELS`/`formatLogActor()` 与 `formatLogComment()` 平滑兼容历史库 `归口：` 日志；移除重复 `审核意见`/`处理结果` 双栏、终态 `SLA 计时已收起` 横幅与 `from_status -> to_status` 状态机箭头；新增 `getLatestWorkflowLog()` 与 `resolveLogActorLabel()` 动态归属 `cancel`/`reject` 真实操作人 `已由{actor}取消`/`已由{actor}驳回`，无操作人时安全兜底 `已取消`/`已驳回`；保持纯 JS Vue 3.4 `<script setup>`、双主题 WCAG 令牌与零系统 Emoji)
  - `frontend/src/stores/ticketStore.js` & `frontend/src/components/chat/TicketDraftCard.vue` (将 `CS_SUPPORT` 默认描述 `售后SLA处置` 改写为 `售后跟进处置`；清理 `TicketDraftCard.vue` HTML 注释 `SLA` 字样并保持 HITL `confirm`/`edit`/`cancel` 与 `Stepper` 协议无损)
  - `scripts/verify_frontend_dejargon.py` (扩展全局工单黑话拦截规则与非管理员/非制度库用户态作用域规则 `USER_FACING_TICKET_JARGON_PATTERNS`，拦截独立 `SLA`、`归口`、`全链路审计时间线`、`发送 P1 紧急邮件`、`已由申请人撤回`、`ticket.action_taken` 等，同时精准豁免 `sla_stage`/`response_sla`/`resolution_sla`/`getTicketSlaView`)

- **Issue-0085 工单中心 SLA 倒计时、流转 Stepper 与侧栏通知动效交付清单 (`12` 个前端核心文件 + `4` 个后端/测试文件)**:
  - `frontend/src/components/ui/{Counter,CometDial,BellToggle,SwipeToast,SwipeRow}.vue` (5 个 `@vue-bits` 组件规范化为纯 JS Vue 3.4：去除 TS 语法与 Vue 3.5 `useTemplateRef`/`useId`、修正 Tailwind 3.4 前置 `!` 修饰符、实现 `CometDial` 严格 `readonly` 非交互展示态与 `role="progressbar"` 100% 对比度、绑定暖白/曜黑双主题语义令牌、支持 `prefers-reduced-motion` 降级与零系统 Emoji，`onUnmounted`/`onBeforeUnmount` 完整清理 `rAF`/定时器/Observer)
  - `frontend/src/views/TicketCenterView.vue` (接入共享 1s `nowMs` 定时器与 `sla_server_now` 时钟对齐，为进行中工单渲染 `<Counter>` 倒计时与只读 `<CometDial :readonly="true">` 进度环区分响应中/解决中/已超时，终态与已取消工单优雅收起倒计时；使用 `@vue-bits/Stepper` `indicator` 模式渲染完整流转步骤，兼容 `requires_approval: false` 免审批直达及 `REJECTED`/`REOPENED`/`CANCELLED`；支持 `/tickets?ticket_id=` 自动定位、展开、高亮与未读核销)
  - `frontend/src/components/layout/{Sidebar,MobileDrawer}.vue` (展开与折叠态「工单协同中心」侧栏条目并列挂载 `@vue-bits/BellToggle` 切换勿扰/公开通知，使用 `@click.stop` 防止误触发路由跳转或抽屉收起，并同步展示未读角标)
  - `frontend/src/stores/preferencesStore.js` & `frontend/src/stores/ticketStore.js` & `frontend/src/composables/useChatStream.js` & `frontend/src/App.vue` (`ticketNotifyPublic` 持久化至 `enterprise_ai_user_prefs_v1`；`ticketStore` 首轮静默建基线 + 增量快照比对 + 跨来源幂等去重 + `handleIdentityChange()` 全量重置；`useChatStream` 注入 WS `ticket_created` 与 REST confirm 工单；`App.vue` 挂载 20s 静默轮询与 `visibilitychange` 并在公开态渲染 `<SwipeToast>` + `<SwipeRow>` 通知栈，支持左滑标为已读与点击跳转 `/tickets?ticket_id=...`，勿扰态不弹出浮层)

- **Issue-0084 对话内工单 HITL 确认卡片交付清单 (`8` 个前端核心文件)**:
  - `frontend/src/components/ui/SpotlightCard.vue` (`@vue-bits/SpotlightCard` 纯 JS Vue 3.4 适配，替换 `useTemplateRef` 为 `ref(null)`，`theme="auto"` 联动 `usePreferencesStore().isDark`，单色微光与双主题对比度 tokens)
  - `frontend/src/components/ui/Stepper.vue` (`@vue-bits/Stepper` 纯 JS Vue 3.4 适配，保留具名导出 `Step`、`THEMES` 映射到 `index.css` 暖白/曜黑令牌，并新增 `total` 缩容时步骤索引安全夹紧)
  - `frontend/src/api/tickets.js` (新建 `confirmTicketDrafts` 对接 `POST /api/v1/tickets/confirm`，统一 `confirm`/`edit`/`cancel` 载荷封装与 `400`/`401`/`403`/`404` 及 `401` `onUnauthorized` 规范化处理)
  - `frontend/src/components/chat/TicketDraftCard.vue` (对话内生成式 UI 确认卡片：单草稿行内编辑 + `<teleport>` 响应式核对弹窗，复合拆单接入 `@vue-bits/Stepper` 逐张核对/编辑/单条移除/批量提交；修改任意字段或移除条目包括删至 1 条均精确走 `action: "edit"`；校验非空/200 字上限与内联报错；提交后收敛为只读回执并隐藏 `draft_id`/`thread_ws_*` 等内部标识与冗长 SLA 明细，提供“查看工单进度”按钮直达 `/tickets`；100% 载荷驱动、零系统 Emoji)
  - `frontend/src/composables/useChatStream.js` & `frontend/src/stores/chatStore.js` (`nodeNaturalMapping.ticket_confirm` 自然语言进度映射、`ticket_draft_confirm` 终态解锁 `isStreaming=false` 并绑定载荷、`ticket_created` 跨会话隔离与按 `ticket_id` 幂等合并去重 + 单次 `ticketStore.fetchStats('auto')` 角标刷新、`submitTicketConfirmAction` 以及 `sessionTicketDrafts` 会话切换/历史消息恢复)
  - `frontend/src/components/chat/MessageItem.vue` & `frontend/src/components/ChatContainer.vue` (渲染 `<TicketDraftCard>`、透传 `ticketConfirmAction` 与 loading/error 状态、待确认空正文引导语及会话切换前 `syncSessionRuntimeMessages` 快照同步)
- **单元测试与静态检查基线 (`Issue-0098` 实测；`Issue-0097` 基线完整保留)**:
  - 前端 Node ESM 自动化单测：`node --test frontend/tests/*.test.mjs` -> `20 passed, 0 failed`（`markdown.test.mjs` 10 + `preferencesStore.test.mjs` 10，`298.31ms`）
  - 全仓 `backend/.venv/Scripts/python.exe -m pytest backend/tests/ -q --tb=line --no-header` -> `867 passed, 0 failed` (`EXIT=0`，`318.42s`，零回归)
  - 代码静态质量：`backend/.venv/Scripts/python.exe -m ruff check backend/ benchmark/` -> `0` errors (`All checks passed!`)；`mypy` `Issue-0098` 修改/新增的 `13` 个 `.py` 文件 `0` errors（`Issue-0097` `3` 文件 `0` errors）；Reviewer 11 维审查 `95/100 APPROVED`（`0` Critical、`1` Warning）
- **前端生产构建与去术语门禁 (`Issue-0098` 实测)**:
  - `frontend/` `npm run build` (`vite build`) -> `8,004` modules transformed，`0` errors（`built in 9.15s`；主包 `dist/assets/index-u_peV56i.js 594.58 kB / gzip 190.84 kB`）
  - `scripts/verify_frontend_dejargon.py` -> 扫描 `63` 个前端源文件：`0` Developer Jargon violations、`0` Prohibited Emojis
  - `Issue-0080` 跨代码页启停体系与 `Issue-0079` `vite.config.js` 代理同步、`frontend/Dockerfile` / `frontend/nginx.conf` 保持全量通过，零回归
- **契约、数据库与向量库**：`docs/generated/openapi-spec.json` 保持 `47` 条 API 路径（`IN_SYNC=True`）；Alembic head `20261223_0004`（`14` ORM 表 + `alembic_version`）；实时 `/api/v1/health` 与 `/api/v1/admin/monitoring/overview` 实测 `qdrant: UP`（`82` indexed points，`1024`-d `siliconflow / BAAI/bge-m3`）
- **健康探针**：实时 `3x GET http://127.0.0.1:8000/api/v1/health` 与 `TestClient(app)` 3x `GET /api/v1/health` 探测均为 HTTP `[200, 200, 200]`
- **当前工程态**：`PRODUCTION HARDENING & UX DEEPENING MODE`（`Sprint R-06 ~ R-07`、`Sprint P-01 ~ P-03`、`Issue-0079 ~ Issue-0080`、`Sprint U-01 ~ U-07 / Issue-0081 ~ Issue-0098` 及 `Sprint A-01 ~ A-02 / Issue-0099 ~ Issue-0101` 已全部闭环；其中 `Issue-0099~0101` 保持 `frontend/` 零修改）

---
*全景背书白皮书已于 2026-12-24 升级对齐，完成 Sprint U-06 ~ U-07 实测基线与 Sprint A-01 ~ A-02 (`Issue-0099 ~ Issue-0101`) 零前端改动后端对齐归档（最新复验：`vite build` `8,004` modules / `0` errors、`verify_frontend_dejargon.py` `63` files / `0` violations、`929 passed, 0 failed`）。*


