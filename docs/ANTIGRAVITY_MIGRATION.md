# Antigravity 本机切换账号 — Harness 工作流无缝接管指南

> **适用场景**：**不换机、同一 Windows 用户目录**下切换新的 Google Antigravity 账号继续开发本项目。  
> **目标**：确保新账号登录后，**Harness 6-Wave 工作流、9 个 `harness-*` Subagent、工作区 Hooks、全局 MCP/Skills** 零丢失并立即生效。

---

## 1. 本机切账号：什么不会丢，什么需要重新确认？

由于项目配置和本机环境都保存在本地磁盘，**本机切换账号几乎零成本**，只需区分“本地持久化”与“账号绑定态”：

| 类别 | 具体内容 / 路径 | 本机切账号后 | 需要做什么 |
| :--- | :--- | :---: | :--- |
| **工作区 Harness 核心** | `AGENTS.md`、`.agents/agents/harness-*.md`（9 个 Subagent）、`.agents/skills/harness/SKILL.md`、`.agents/hooks.json` | ✅ 自动保留 | 打开仓库根目录即自动发现 |
| **本地运行环境与密钥** | `backend/.venv/`、`frontend/node_modules/`、`.env`、`frontend/.env.*`、本地 Docker 服务 | ✅ 自动保留 | 无需重装、无需重配密钥 |
| **本机全局配置** | `~/.gemini/GEMINI.md`、`~/.gemini/config/mcp_config.json`、`~/.gemini/config/skills/`、`~/.gemini/config/plugins/` | ✅ 通常保留 | 切账号前建议随手备份一份防重置 |
| **IDE 账号偏好 & 模型** | 默认主模型、审批/沙盒策略、`user_settings.pb`、历史对话列表 | ❌ 随账号重置 | 新账号登录后在设置中重新选定 |
| **Plugin 外部授权** | Plugins Manager 中需要 OAuth 登录的插件账号 | ❌ 需重新登录 | 按需在 Plugins Manager 重新连接 |

---

## 2. 切换前：30 秒防丢备份（推荐）

在登出旧账号前，在 PowerShell 执行以下命令备份本机 `~/.gemini/config` 与全局 `GEMINI.md`（不涉及任何仓库改动，防止切换账号时客户端重置本地配置）：

```powershell
$backupDir = "$env:USERPROFILE\.gemini\account-switch-backup"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
Copy-Item "$env:USERPROFILE\.gemini\GEMINI.md" "$backupDir\GEMINI.md" -ErrorAction SilentlyContinue
Copy-Item "$env:USERPROFILE\.gemini\config\mcp_config.json" "$backupDir\mcp_config.json" -ErrorAction SilentlyContinue
Copy-Item "$env:USERPROFILE\.gemini\config\config.json" "$backupDir\config.json" -ErrorAction SilentlyContinue
Copy-Item "$env:USERPROFILE\.gemini\config\hooks.json" "$backupDir\hooks.json" -ErrorAction SilentlyContinue
Write-Output "Backup saved to: $backupDir"
```

*(如切换后发现 MCP 或插件列表异常，将 `$backupDir` 里的对应文件拷回 `~/.gemini/config/` 重启 Antigravity 即可。)*

---

## 3. 新账号登录后：3 步快速接管

### Step 1：打开正确的 Workspace 根目录
- 务必直接打开 **`g:\LLM_Learning\product`**（包含 `AGENTS.md` 和 `.agents/` 的仓库根目录），不要只打开 `backend/` 或 `frontend/` 子目录。

### Step 2：核对新账号 IDE 设置
1. **默认主模型**：选择高推理能力模型担任主会话 `HarnessOrchestrator`（9 个子代理已在 `.agents/agents/harness-*.md` 中自带 `pro` / `flash` 分层，无需手动再配）。
2. **命令执行策略**：保持允许 `sandbox` 沙盒执行（供 `harness-developer`、`harness-verifier`、`harness-recorder` 运行 `ruff`/`mypy`/`pytest`/`vite build`）。
3. **MCP / 插件**：按需检查 MCP（`context7`、`shadcn`、`tavily`、`magpie-memory`）状态，并在 Plugins Manager 重新登录需要 OAuth 的插件。

### Step 3：5 分钟冒烟验证（核对清单）
在新账号新建一个会话，确认以下 4 项全部正常：

- [ ] **工作区 Hook 正常触发**：新会话开场自动注入 `[Token Budget]` 系统提示（说明 `.agents/hooks.json` -> `backend/.venv/Scripts/python.exe` 链路通畅）。
- [ ] **`/harness` Skill 可识别**：输入框输入 `/harness` 能触发工作流。
- [ ] **9 个 Subagent 可发现**：发送第 4 节的接管 Prompt，确认主会话通过 `invoke_subagent` 调起 `harness-onboarding`（而不是主会话自己裸读大量文件）。
- [ ] **工作区规范生效**：主会话遵守 `AGENTS.md` 红线（不裸改代码、不碰受保护治理文件、命令输出 <= 50 行）。

---

## 4. 新账号首条接管 Prompt（直接复制发送）

新账号打开 `g:\LLM_Learning\product` 后，直接发送以下内容即可无缝接续当前开发进度：

```text
/harness onboard

我已在本机切换到新的 Antigravity 账号继续开发当前工作区。请作为 HarnessOrchestrator 严格遵循 AGENTS.md 与 .agents/skills/harness/SKILL.md 执行 Wave 1 Onboarding：
1. 调用 harness-onboarding 子代理完成只读仓库与最新进度基线诊断；
2. 并行检查当前 git 分支、工作区未提交改动与最近 5 条提交；
3. 向我简报当前所处 Sprint、待办任务，以及确认 Hooks、9 个 harness-* Subagent 和 backend/.venv 均处于就绪状态。
完成后等待我指派下一个 Issue-XXXX 或 Ops-XXXX，不要修改任何文件。
```

---

## 5. 附录：仓库内 9 个 Subagent 速查（无需重新配置）

全部位于 `.agents/agents/harness-*.md`，由 Antigravity 自动加载：

| Subagent | Model | Policy | 核心职责 |
| :--- | :---: | :---: | :--- |
| `harness-onboarding` | `flash` | `off` | Wave 1 只读仓库与基线诊断 |
| `harness-planner` | `pro` | `off` | Wave 2 架构规划（`plan.md`）与 `sprint-active.md` 登记 |
| `harness-developer` | `pro` | `sandbox` | Wave 3 全栈编码、定向测试、`developer.md`（支持互斥并行） |
| `harness-reviewer` | `flash` | `off` | Wave 4 单轮 11 维度审查（`review.md`, >=90 通过） |
| `harness-verifier` | `flash` | `sandbox` | Wave 4 静态检查、全量测试、构建、健康探针（`verification.md`） |
| `harness-documentation` | `flash` | `off` | Wave 5 OpenAPI/Qdrant/进度文档同步（`documentation.md`） |
| `harness-evaluator` | `flash` | `sandbox` | Wave 5 RAGAS/TTFT/安全回归评测（`benchmark.md`） |
| `harness-deployment` | `pro` | `sandbox` | Wave 6 迁移、灰度发布、3x 健康探针与回滚（`deployment.md`） |
| `harness-recorder` | `flash` | `sandbox` | Wave 6 6 项审计门禁与 `scripts/harness_seal.py` 封存 |
