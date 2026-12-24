"""Application Configuration Center powered by Pydantic BaseSettings."""

from typing import Optional
from urllib.parse import quote_plus
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "Enterprise AI Digital Assistant"
    API_V1_STR: str = "/api/v1"
    VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"

    # Global Mock Switch (True in Dev/Test, set False in Production)
    USE_MOCK_SYSTEMS: bool = True

    # MySQL Database Config
    MYSQL_SERVER: str = "localhost"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "root"
    MYSQL_PASSWORD: str = "rootpassword"
    MYSQL_DB: str = "enterprise_ai"
    MYSQL_POOL_SIZE: int = 10
    MYSQL_MAX_OVERFLOW: int = 20
    MYSQL_POOL_TIMEOUT: int = 30
    HEALTH_PROBE_TIMEOUT: float = 2.0

    # Explicit Testing Isolation Config (set TESTING=1 in pytest; never silent fallback)
    TESTING: bool = False
    TEST_DATABASE_URL: Optional[str] = None

    # Redis Config
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0

    # Qdrant Vector Config
    QDRANT_HOST: str = "localhost"
    QDRANT_PORT: int = 6333
    QDRANT_COLLECTION: str = "enterprise_knowledge"
    QDRANT_STORAGE_PATH: str = "backend/data/qdrant_storage"

    # Embedding Vector Engine Config
    EMBEDDING_PROVIDER: str = "auto"  # 'auto', 'fastembed', 'openai', 'openai_compatible', 'siliconflow', 'local_semantic'
    EMBEDDING_MODEL: str = "BAAI/bge-small-zh-v1.5"
    EMBEDDING_DIMENSION: Optional[int] = None  # None = auto-detect native model dimension (e.g., 512 or 1024)
    EMBEDDING_API_BASE: Optional[str] = None
    EMBEDDING_API_KEY: Optional[str] = None
    EMBEDDING_TIMEOUT: float = 15.0

    # Cross-Encoder Reranker Config (Dual-Mode: SiliconFlow API + Local CUDA FP16/ONNX)
    RERANK_PROVIDER: str = "auto"  # 'auto', 'siliconflow', 'local', 'lexical_fallback'
    RERANK_MODEL: str = "BAAI/bge-reranker-v2-m3"
    RERANK_API_BASE: Optional[str] = None  # Defaults to https://api.siliconflow.cn/v1 when using siliconflow
    RERANK_API_KEY: Optional[str] = None
    RERANK_TOP_K: int = 5
    RERANK_MIN_SCORE: float = 0.16
    RERANK_MAX_CHUNKS_PER_DOC: int = 4
    RERANK_OVERLAP_TOKENS: int = 80
    RERANK_LOCAL_DEVICE: str = "auto"  # 'auto', 'cuda', 'cpu'
    RERANK_LOCAL_FP16: bool = True
    RERANK_TIMEOUT: float = 10.0

    # LLM & Chat Model Config (OpenAI-compatible: DeepSeek, Qwen, SiliconFlow, Ollama, vLLM)
    LLM_PROVIDER: str = "auto"  # 'auto', 'openai', 'deepseek', 'vllm', 'ollama', 'local_fallback'
    LLM_MODEL: str = "deepseek-chat"
    LLM_API_BASE: Optional[str] = None  # e.g., "https://api.deepseek.com/v1" or "http://localhost:11434/v1"
    LLM_API_KEY: Optional[str] = None
    LLM_TEMPERATURE: float = 0.2
    LLM_MAX_TOKENS: int = 4096
    LLM_STREAM: bool = True
    LLM_THINKING: bool = False  # Set True to enable Deep Reasoning (CoT) mode on thinking models (e.g. Qwen3.5/R1)

    # Cognitive Intent Router, Contextual Query Rewriter & Semantic Slot Extractor Config
    ROUTER_LLM_ENABLED: bool = True
    ROUTER_LLM_TIMEOUT: float = 5.0
    SEMANTIC_ROUTER_ENABLED: bool = False
    SEMANTIC_ROUTER_SHADOW: bool = True
    ROUTER_CLARIFY_ENABLED: bool = False
    ROUTER_CLARIFY_CONFIDENCE_THRESHOLD: float = 0.5
    ROUTER_HEAD_VERSION: str = ""
    ROUTER_RULES_DISABLED: str = ""
    ROUTER_SEMANTIC_SCORER: str = "knn"  # 'knn', 'head', 'blend'
    ROUTER_HARD_CASE_CAPTURE_ENABLED: bool = True
    QUERY_REWRITER_LLM_ENABLED: bool = True
    QUERY_REWRITER_LLM_TIMEOUT: float = 5.0
    SLOT_EXTRACTOR_LLM_ENABLED: bool = True
    SLOT_EXTRACTOR_LLM_TIMEOUT: float = 5.0
    HYDE_ENABLED: bool = True
    HYDE_LLM_TIMEOUT: float = 5.0
    UNIFIED_COGNITIVE_PASS_ENABLED: bool = True

    # Cyclic ReAct Agent & Execution Budget Guards
    AGENT_MAX_STEPS: int = 6
    AGENT_MAX_TOKEN_BUDGET: int = 12000
    AGENT_LLM_TIMEOUT: float = 15.0
    TOOL_MAX_RETRIES: int = 2
    RETRIEVAL_MAX_RETRIES: int = 1
    TOOL_RETRIEVAL_ENABLED: bool = False
    TOOL_RETRIEVAL_K: int = 6
    TOOL_RETRIEVAL_MIN_TOOLS: int = 12

    # Persistent LangGraph Checkpointer (MySQL 8.4 + Optional Redis L1 Cache)
    CHECKPOINTER_BACKEND: str = "auto"  # 'auto', 'sqlalchemy', 'memory'
    CHECKPOINT_REDIS_CACHE_ENABLED: bool = True
    CHECKPOINT_REDIS_TTL_SECONDS: int = 1800

    # Shared Async HTTP Connection Pool & Subsystem Concurrency Governance
    HTTP_POOL_MAX_CONNECTIONS: int = 100
    HTTP_POOL_MAX_KEEPALIVE_CONNECTIONS: int = 20
    HTTP_POOL_KEEPALIVE_EXPIRY: float = 30.0
    LLM_MAX_CONCURRENCY: int = 16
    EMBEDDING_MAX_CONCURRENCY: int = 16
    RERANK_MAX_CONCURRENCY: int = 8
    ADAPTER_MAX_CONCURRENCY: int = 16
    HTTP_RETRY_MAX_ATTEMPTS: int = 3
    HTTP_RETRY_BASE_DELAY: float = 0.2
    HTTP_RETRY_MAX_DELAY: float = 4.0

    # Optional Secondary LLM Failover Provider (when primary provider exhausts retries)
    LLM_SECONDARY_PROVIDER: Optional[str] = None
    LLM_SECONDARY_MODEL: Optional[str] = None
    LLM_SECONDARY_API_BASE: Optional[str] = None
    LLM_SECONDARY_API_KEY: Optional[str] = None

    # Safe Short-Query Rewrite Bypass (lowers TTFT on clear single-turn domain queries)
    QUERY_REWRITE_SHORT_BYPASS_ENABLED: bool = True
    QUERY_REWRITE_SHORT_MAX_CHARS: int = 18

    # Context Window Budgeting & Non-Blocking History Summarization
    CONTEXT_WINDOW_MAX_TOKENS: int = 6000
    CONTEXT_HISTORY_BUDGET_TOKENS: int = 2500
    CONTEXT_TOOL_OUTPUT_MAX_TOKENS: int = 1200
    CONTEXT_SUMMARY_MAX_TOKENS: int = 320
    CONTEXT_SUMMARY_TIMEOUT: float = 3.0

    # Redis Semantic Prompt Cache Config
    LLM_CACHE_ENABLED: bool = True
    LLM_CACHE_TTL_SECONDS: int = 3600
    LLM_CACHE_SEMANTIC_THRESHOLD: float = 0.88

    # Observability, Distributed Tracing (OTel + Langfuse) & Online Faithfulness Governance
    OTEL_ENABLED: bool = True
    OTEL_SERVICE_NAME: str = "enterprise-ai-assistant"
    OTEL_EXPORTER_OTLP_ENDPOINT: Optional[str] = None
    OTEL_EXPORTER_OTLP_HEADERS: Optional[str] = None

    LANGFUSE_ENABLED: bool = True
    LANGFUSE_PUBLIC_KEY: Optional[str] = None
    LANGFUSE_SECRET_KEY: Optional[str] = None
    LANGFUSE_HOST: str = "http://localhost:3000"

    FAITHFULNESS_SAMPLING_ENABLED: bool = True
    FAITHFULNESS_SAMPLING_RATE: float = 0.25
    FAITHFULNESS_ALERT_THRESHOLD: float = 0.7
    FAITHFULNESS_JUDGE_TIMEOUT: float = 5.0

    # JWT Security Config
    SECRET_KEY: str = "super_secret_jwt_key_enterprise_ai_2026_harness"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24

    # Production Enterprise Systems OpenAPI Endpoints (Used when USE_MOCK_SYSTEMS=False)
    HR_BASE_URL: Optional[str] = None
    HR_API_TOKEN: Optional[str] = None

    ERP_BASE_URL: Optional[str] = None
    ERP_API_TOKEN: Optional[str] = None

    OA_BASE_URL: Optional[str] = None
    OA_API_TOKEN: Optional[str] = None

    # Enterprise WeChat (WeCom) Production Bot Webhook URL
    WECOM_WEBHOOK_URL: Optional[str] = None

    # External Workflow Automation Integrations (n8n / Dify)
    DIFY_API_BASE: Optional[str] = None
    DIFY_API_KEY: Optional[str] = None
    N8N_WEBHOOK_URL: Optional[str] = None

    # Database URL override (e.g. for explicit custom SQLAlchemy URL)
    DATABASE_URL: Optional[str] = None

    @property
    def SQLALCHEMY_DATABASE_URI(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL
        encoded_user = quote_plus(self.MYSQL_USER)
        encoded_password = quote_plus(self.MYSQL_PASSWORD)
        return (
            f"mysql+pymysql://{encoded_user}:{encoded_password}"
            f"@{self.MYSQL_SERVER}:{self.MYSQL_PORT}/{self.MYSQL_DB}?charset=utf8mb4"
        )

    @property
    def REDIS_URL(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()
