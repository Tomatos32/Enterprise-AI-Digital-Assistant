"""Application Configuration Center powered by Pydantic BaseSettings."""

from typing import Optional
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
    EMBEDDING_PROVIDER: str = "auto"  # 'auto', 'fastembed', 'openai', 'local_semantic'
    EMBEDDING_MODEL: str = "BAAI/bge-small-zh-v1.5"
    EMBEDDING_DIMENSION: int = 1024
    EMBEDDING_API_BASE: Optional[str] = None
    EMBEDDING_API_KEY: Optional[str] = None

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
    QUERY_REWRITER_LLM_ENABLED: bool = True
    QUERY_REWRITER_LLM_TIMEOUT: float = 5.0
    SLOT_EXTRACTOR_LLM_ENABLED: bool = True
    SLOT_EXTRACTOR_LLM_TIMEOUT: float = 5.0
    HYDE_ENABLED: bool = True
    HYDE_LLM_TIMEOUT: float = 5.0
    UNIFIED_COGNITIVE_PASS_ENABLED: bool = True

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

    # Database URL override (e.g. for SQLite demo / testing)
    DATABASE_URL: Optional[str] = None

    @property
    def SQLALCHEMY_DATABASE_URI(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL
        return f"mysql+pymysql://{self.MYSQL_USER}:{self.MYSQL_PASSWORD}@{self.MYSQL_SERVER}:{self.MYSQL_PORT}/{self.MYSQL_DB}"

    @property
    def REDIS_URL(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()
