# Enterprise AI Digital Assistant - Deployment & Operations Guide
> 企业级 AI 数字员工平台部署与运维指南 (V1.0)

---

## 1. 部署架构说明

企业数字员工平台支持**混合云部署**及**全私有化本地部署**。
在全私有化部署环境下，核心大模型计算依托于本地私有 GPU 服务器，通过 **vLLM** 驱动推理；业务层通过 **Docker Compose** 或 **Kubernetes (K8s)** 进行微服务容器化编排，以保障数据的绝对隐私安全及低延迟内网交互。

---

## 2. 基于 Docker Compose 的单机一键容器交付

适用于开发、测试环境或中小型企业私有化一键部署场景。`Issue-0078` 已落地前后端生产级 `Dockerfile`、容器初始化入口脚本、Nginx 反向代理及 8 服务全量 `docker-compose.yml` 编排（含 `backend`、`frontend`、`celery-worker`、`mysql:8.4`、`redis`、`qdrant`、`langfuse-postgres`、`langfuse`）。

### 2.1 容器镜像与入口设计

1. **后端镜像 (`Dockerfile` + `.dockerignore` + `backend/scripts/docker_entrypoint.sh`)**：
   - 基于 `python:3.11-slim` 构建，自动读取 `backend/pyproject.toml` `[project].dependencies` 安装运行依赖（含 `celery`、`langchain-openai`、`prometheus-client`、`rank-bm25`、`openpyxl`、`PyJWT`、`bcrypt`、`python-multipart`、`websockets` 等），复制 `alembic.ini`、`backend/` 与 `docs/sample_kb/`，并在构建期对 `backend/scripts/docker_entrypoint.sh` 执行 LF 换行符标准化。
   - **入口脚本 (`backend/scripts/docker_entrypoint.sh`)**：容器启动时默认执行幂等建库迁移与演示用户初始化 `python -m backend.scripts.init_db`（`celery-worker` 通过 `SKIP_DB_INIT=true` 跳过重复初始化）；当 `AUTO_INGEST_ON_START=true` 时自动执行 `python -m backend.scripts.ingest_knowledge`，随后 `exec "$@"` 拉起 `uvicorn backend.main:app --host 0.0.0.0 --port 8000` 或 Celery Worker。
   - **健康探针**：`HEALTHCHECK` 每 `15s` 请求 `http://127.0.0.1:8000/api/v1/health`。
   - **构建隔离 (`.dockerignore`)**：排除 `.git/`、`backend/.venv/`、`frontend/node_modules/`、`frontend/dist/`、`.harness/`、`logs/`、本地 `*.db` 与 `qdrant_storage/`。
2. **前端镜像与 Nginx 反向代理 (`frontend/Dockerfile` + `frontend/nginx.conf`)**：
   - 采用多阶段构建：Stage 1 (`node:20-alpine`) 执行 `npm ci --no-audit --no-fund` 与 `npm run build`（注入 `VITE_API_BASE=/api/v1`、`VITE_UI_MODE=custom`）；Stage 2 (`nginx:1.27-alpine`) 托管 `dist/` 静态产物并挂载 `frontend/nginx.conf`。
   - **`frontend/nginx.conf` 路由与代理契约**：
     - `/healthz`：轻量 `200 ok` 存活探针；
     - `/api/v1/ws/`：反向代理至 `http://backend:8000`，显式透传 `proxy_http_version 1.1`、`Upgrade $http_upgrade`、`Connection "upgrade"` 与 `3600s` 读写超时保障 WebSocket 长连接；
     - `/api/`：反向代理至 `http://backend:8000`（`120s` 读取超时，支持 `50m` 文件上传）；
     - `/`：`try_files $uri $uri/ /index.html` 支持 Vue Router History SPA 路由。

### 2.2 项目 `docker-compose.yml` 8 服务编排配置

```yaml
services:
  # 1. Python FastAPI 后端服务
  backend:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: ea-backend
    ports:
      - "8000:8000"
    volumes:
      - backend_data:/app/backend/data
    environment:
      - ENVIRONMENT=${ENVIRONMENT:-production}
      - USE_MOCK_SYSTEMS=${USE_MOCK_SYSTEMS:-true}
      - SECRET_KEY=${SECRET_KEY:-super_secret_jwt_key_enterprise_ai_2026_harness}
      - MYSQL_SERVER=mysql
      - MYSQL_PORT=3306
      - MYSQL_USER=${MYSQL_USER:-root}
      - MYSQL_PASSWORD=${MYSQL_PASSWORD:-rootpassword}
      - MYSQL_DB=${MYSQL_DB:-enterprise_ai}
      - MYSQL_POOL_SIZE=${MYSQL_POOL_SIZE:-20}
      - MYSQL_MAX_OVERFLOW=${MYSQL_MAX_OVERFLOW:-30}
      - MYSQL_POOL_TIMEOUT=${MYSQL_POOL_TIMEOUT:-30}
      - REDIS_HOST=redis
      - REDIS_PORT=6379
      - REDIS_DB=${REDIS_DB:-0}
      - CELERY_BROKER_URL=redis://redis:6379/0
      - CELERY_RESULT_BACKEND=redis://redis:6379/0
      - QDRANT_HOST=qdrant
      - QDRANT_PORT=6333
      - QDRANT_COLLECTION=${QDRANT_COLLECTION:-enterprise_knowledge}
      - LLM_PROVIDER=${LLM_PROVIDER:-auto}
      - LLM_MODEL=${LLM_MODEL:-deepseek-chat}
      - LANGFUSE_ENABLED=${LANGFUSE_ENABLED:-true}
      - LANGFUSE_HOST=${LANGFUSE_HOST:-http://langfuse:3000}
      - OTEL_ENABLED=${OTEL_ENABLED:-true}
      - AUTO_INGEST_ON_START=${AUTO_INGEST_ON_START:-false}
    depends_on:
      mysql:
        condition: service_healthy
      redis:
        condition: service_healthy
      qdrant:
        condition: service_healthy
      langfuse:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8000/api/v1/health"]
      interval: 15s
      timeout: 5s
      retries: 5
      start_period: 30s
    restart: always

  # 2. Vue 3 + Nginx 前端静态托管与反向代理服务
  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile
      args:
        VITE_API_BASE: /api/v1
        VITE_UI_MODE: custom
    container_name: ea-frontend
    ports:
      - "3001:80"
    depends_on:
      backend:
        condition: service_healthy
    healthcheck:
      test: ["CMD-SHELL", "wget -q -O /dev/null http://127.0.0.1:80/healthz || exit 1"]
      interval: 15s
      timeout: 5s
      retries: 3
      start_period: 10s
    restart: always

  # 3. Celery 异步知识入库与评测执行器
  celery-worker:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: ea-celery-worker
    command: ["celery", "-A", "backend.tasks.celery_app", "worker", "--loglevel=info"]
    volumes:
      - backend_data:/app/backend/data
    environment:
      - SKIP_DB_INIT=true
      - MYSQL_SERVER=mysql
      - REDIS_HOST=redis
      - QDRANT_HOST=qdrant
    depends_on:
      backend:
        condition: service_healthy
      mysql:
        condition: service_healthy
      redis:
        condition: service_healthy
      qdrant:
        condition: service_healthy
    healthcheck:
      test: ["CMD-SHELL", "celery -A backend.tasks.celery_app inspect ping -d celery@$$HOSTNAME --timeout=3 | grep -q pong || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 25s
    restart: always

  # 4. MySQL 8.4 业务与状态机持久化数据库
  mysql:
    image: mysql:8.4
    container_name: ea-mysql
    command: ["--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci"]
    ports:
      - "3306:3306"
    volumes:
      - mysql_data:/var/lib/mysql
    healthcheck:
      test: ["CMD-SHELL", "mysqladmin ping -h 127.0.0.1 -uroot -p$$MYSQL_ROOT_PASSWORD || exit 1"]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 20s
    restart: always

  # 5. Redis 7.0 缓存与消息队列
  redis:
    image: redis:7.0-alpine
    container_name: ea-redis
    ports:
      - "6379:6379"
    volumes:
      - redis_data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 5
    restart: always

  # 6. Qdrant 向量数据库 (v1.8.0)
  qdrant:
    image: qdrant/qdrant:v1.8.0
    container_name: ea-qdrant
    ports:
      - "6333:6333"
      - "6334:6334"
    volumes:
      - qdrant_data:/qdrant/storage
    healthcheck:
      test: ["CMD-SHELL", "bash -c 'exec 3<>/dev/tcp/127.0.0.1/6333 && printf \"GET /healthz HTTP/1.1\\r\\nHost: localhost\\r\\nConnection: close\\r\\n\\r\\n\" >&3 && grep -q \"200\" <&3'"]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 10s
    restart: always

  # 7. Langfuse 专用 PostgreSQL 15 数据库
  langfuse-postgres:
    image: postgres:15-alpine
    container_name: ea-langfuse-postgres
    volumes:
      - langfuse_postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U langfuse -d langfuse"]
      interval: 10s
      timeout: 5s
      retries: 5
    restart: always

  # 8. 自托管 Langfuse 白盒可观测服务
  langfuse:
    image: langfuse/langfuse:2
    container_name: ea-langfuse
    ports:
      - "3000:3000"
    depends_on:
      langfuse-postgres:
        condition: service_healthy
    healthcheck:
      test: ["CMD-SHELL", "wget -q -O /dev/null http://127.0.0.1:3000/api/public/health || exit 1"]
      interval: 15s
      timeout: 5s
      retries: 5
      start_period: 20s
    restart: always

volumes:
  mysql_data:
  redis_data:
  qdrant_data:
  langfuse_postgres_data:
  backend_data:
```

> **一键启动与校验命令**：
> - 校验编排拓扑：`docker compose config -q`（返回退出码 `0`）
> - 一键构建并拉起全部 8 个服务：`docker compose up -d --build`
> - 访问入口：前端工作台 `http://127.0.0.1:3001`，后端 Swagger `http://127.0.0.1:8000/docs`，Langfuse `http://127.0.0.1:3000`。

---

## 3. 基于 Kubernetes (K8s) 的分布式企业部署

在大型高并发场景下，需通过 Kubernetes 将系统进行横向伸缩与高可用部署。

### 3.1 Gateway 部署描述文件 (`ea-gateway-deployment.yaml`)

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: ea-gateway
  namespace: enterprise-ai
  labels:
    app: ea-gateway
spec:
  replicas: 3
  selector:
    matchLabels:
      app: ea-gateway
  template:
    metadata:
      labels:
        app: ea-gateway
    spec:
      containers:
      - name: gateway
        image: harbor.internal.corp/enterprise-ai/gateway:v1.0.0
        imagePullPolicy: IfNotPresent
        ports:
        - containerPort: 8000
        resources:
          limits:
            cpu: "2"
            memory: 4Gi
          requests:
            cpu: "1"
            memory: 2Gi
        envFrom:
        - configMapRef:
            name: ea-config
        - secretRef:
            name: ea-secrets
        readinessProbe:
          httpGet:
            path: /api/v1/health
            port: 8000
          initialDelaySeconds: 15
          periodSeconds: 10
        livenessProbe:
          httpGet:
            path: /api/v1/health
            port: 8000
          initialDelaySeconds: 20
          periodSeconds: 15
---
apiVersion: v1
kind: Service
metadata:
  name: ea-gateway-svc
  namespace: enterprise-ai
spec:
  selector:
    app: ea-gateway
  ports:
  - protocol: TCP
    port: 80
    targetPort: 8000
  type: ClusterIP
```

### 3.2 Ingress 网关配置（开启 WebSocket 支持）

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: ea-ingress
  namespace: enterprise-ai
  annotations:
    kubernetes.io/ingress.class: "nginx"
    nginx.ingress.kubernetes.io/proxy-read-timeout: "3600"
    nginx.ingress.kubernetes.io/proxy-send-timeout: "3600"
    nginx.ingress.kubernetes.io/websocket-services: "ea-gateway-svc"
spec:
  rules:
  - host: ai-agent.internal.corp
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: ea-gateway-svc
            port:
              number: 80
```

---

## 4. 本地 LLM 推理引擎 (vLLM) 部署与调优

对于私有化智能体系统，大模型推理速度是核心瓶颈。我们采用 **vLLM** 部署 `Qwen2.5-72B-Instruct` 级企业主力大模型。

### 4.1 硬件算力评估要求
`Qwen2.5-72B-Instruct` 在 FP16 精度下，模型权重大小约为 144GB。
- **推荐硬件**：2 张 NVIDIA H20 (96GB HBM) 或 2 张 A800 (80GB SXM)，通过 NVLink 互联。
- **量化部署方案**：若使用 INT4 / INT8 GPTQ 量化版模型，可运行在单张 80GB（如 A100/A800 80G）显卡上。

### 4.2 vLLM 启动指令与参数调优

在私有 GPU 服务器上，通过以下 Shell 指令启动推理服务：

```bash
python3 -m vllm.entrypoints.openai.api_server \
    --model /model_weights/Qwen2.5-72B-Instruct-AWQ \
    --port 8000 \
    --host 0.0.0.0 \
    --tensor-parallel-size 2 \
    --trust-remote-code \
    --enable-prefix-caching \
    --max-model-len 32768 \
    --gpu-memory-utilization 0.90 \
    --max-num-seqs 256 \
    --api-key vllm_local_token_secure_2026
```

#### 核心调优参数深度解析：
1. **`--tensor-parallel-size 2` (张量并行度)**：
   设置 TP=2。将模型的计算算子横向切分到两张 GPU 上并行计算，大幅度压缩单次 Token 推理时间，解决单卡显存不足的问题。
2. **`--enable-prefix-caching` (前缀缓存机制 - Prompt Cache)**：
   **核心开关**。开启后，vLLM 会对系统 Prompt 和 RAG 匹配出的背景上下文生成对应的 KV Cache Block 并驻留显存。后续若其他请求携带相同的上下文前缀，Prefill 计算耗时接近 **0**，首 Token 耗时（TTFT）降低 80% 以上，并能成倍提升多并发下的吞吐率。
3. **`--gpu-memory-utilization 0.90` (显存占用上限)**：
   允许 vLLM 引擎预分配 90% 的显卡物理显存，预留 10% 显存用于处理并发请求带来的动态 KV Cache 膨胀，防止发生 Cuda Out-Of-Memory (OOM)。
4. **`--max-model-len 32768` (最大上下文窗口)**：
   将最大上下文长度截断为 32k，防止用户灌入极端长文本导致显存爆裂。

---

## 5. 系统性能监控与日志排查

### 5.1 Prometheus 指标收集
FastAPI 通过集成的 `prometheus_client` 吐出模型吞吐及网络指标：
- `http_requests_total`: API 请求总量。
- `llm_token_generation_speed`: 每秒生成的 Token 数量指标。
- `qdrant_search_latency_seconds`: 向量库检索延迟。

### 5.2 日志排查最佳实践
当发生大模型回答故障时，应遵循以下链路进行定位排查：

```text
                                 User reports bug
                                        │
                                        ▼
                                 Check Ingress Logs
                            (Network / WebSockets break?)
                                        │
                                        ▼
                                Check Gateway Logs
                           (FastAPI routing, JWT fail?)
                                        │
                                        ▼
                               Check LangGraph State
                             (thread_id, Checkpoint)
                                        │
                                        ▼
                             ┌──────────┴──────────┐
                             ▼                     ▼
                       Check RAG Logs        Check vLLM Logs
                     (Qdrant, Embedding)    (GPU OOM, Timeout)
```

1. **第一防线 (Ingress & WebSockets)**：
   查看 Nginx 容器日志，确认 WebSocket 是否因为未配置 Proxy Timeout 而发生中途超时自动断连（通常为 60 秒闲置）。
2. **第二防线 (Gateway & FastAPI)**：
   使用命令 `docker logs -f ea-gateway --tail 100` 查看 API 主日志，检查有无 Python 语法报错或 DB 连接失效错误。
3. **第三防线 (LangGraph 状态追踪)**：
   提取报错会话的 `thread_id`，在 MySQL `chat_messages` 和 `approvals` 中检索执行链路，判断状态机是否正确触发了挂起与恢复。
4. **第四防线 (vLLM 推理端)**：
   检查 GPU 服务器的推理日志，确认是否发生了显存碎片化导致的 GPU OOM。使用命令 `nvidia-smi` 查看两张显卡的负载是否均衡。
