from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # absolute: works from any cwd. .env.local (optional, git-ignored) overrides .env,
        # e.g. to switch Langfuse from Cloud to the self-hosted instance (step 10).
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.local"),
        env_prefix="APP_",  # APP_CHAT_MODEL -> chat_model
        env_ignore_empty=True,  # `APP_CHAT_MODEL=` in .env keeps the default
        extra="ignore",  # LANGFUSE_* etc. in .env don't raise
        frozen=True,  # immutable after load
    )

    llm_provider: Literal["ollama", "openai"] = "ollama"
    chat_model: str = "qwen2.5:14b-instruct"  # tool-capable and already pulled
    embedding_model: str = "nomic-embed-text"
    temperature: float = 0.0
    request_timeout_s: float = 60.0
    max_retries: int = 2  # OpenAI only, see llm.py
    ollama_base_url: str = "http://localhost:11434"
    # Without the alias, env_prefix would make this read APP_OPENAI_API_KEY only,
    # and the OPENAI_API_KEY in .env.example would be silently ignored.
    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("APP_OPENAI_API_KEY", "OPENAI_API_KEY")
    )

    knowledge_base_dir: Path = PROJECT_ROOT / "knowledge_base"
    mock_data_dir: Path = PROJECT_ROOT / "mock_data"
    chroma_dir: Path = PROJECT_ROOT / ".chroma"
    # Agent conversation memory (LangGraph checkpoints). Holds customer messages and tool
    # results (PII): git-ignored, never commit it. One file = one API process (not shared).
    checkpoint_db: Path = PROJECT_ROOT / ".data" / "checkpoints.sqlite"
    collection_name: str = "support_policies"
    retrieval_k: int = 4

    # MCP server, Streamable HTTP transport only (stdio ignores these)
    mcp_host: str = "127.0.0.1"  # loopback: never expose the tool server publicly by default
    mcp_port: int = 8765

    # prompts & caching (see "Prompt engineering track")
    prompt_source: Literal["local", "langfuse"] = "local"
    prompt_version: str = "v1"
    prompt_label: str = "production"
    prompt_cache_ttl_s: int = 60
    ollama_keep_alive: str = "30m"
    openai_prompt_cache_key: str | None = "ai-customer-support"
    prompt_vars: dict[str, str] = {}  # APP_PROMPT_VARS='{"tone":"formal"}'
    # API (step 7). Stand-in for real auth (OIDC later): bearer token per customer,
    # APP_API_TOKENS='{"CUST-...": "a-long-random-token"}'. Secrets: SecretStr, .env only.
    api_tokens: dict[str, SecretStr] = {}
    chat_timeout_s: float = 120.0  # whole turn (several model + tool calls)
    # 12b: per authenticated customer, `limits` syntax ("20/minute", "5/second;100/hour").
    chat_rate_limit: str = "20/minute"
    feedback_rate_limit: str = "30/minute"
    # 12e: where orders/customers live. json = mock_data/ in memory (resets on restart);
    # sql = SQLAlchemy database, seeded from mock_data/ when empty (changes persist).
    repository: Literal["json", "sql"] = "json"
    database_url: str = f"sqlite:///{PROJECT_ROOT / '.data' / 'support.sqlite'}"

    # Step 14: AWS (LocalStack locally). Names come from `terraform output app_env`.
    # Endpoint set = LocalStack: app/aws.py then uses LocalStack's test credentials.
    aws_region: str = Field(
        default="eu-central-1", validation_alias=AliasChoices("APP_AWS_REGION", "AWS_REGION")
    )
    aws_endpoint_url: str | None = Field(
        default=None, validation_alias=AliasChoices("APP_AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL")
    )
    kb_bucket: str | None = None  # source of truth for the knowledge base (14a)
    index_bucket: str | None = None  # Chroma snapshots: index/<version>/chroma.tar.gz
    kb_ingest_queue_url: str | None = None  # S3 events -> SQS -> worker
    # SSM parameter naming the current snapshot. Terraform creates it; the worker owns the value.
    index_parameter: str | None = None
    # local = use .chroma as it is (default); s3 = the API downloads the snapshot named by
    # index_parameter at startup (a container has no index of its own).
    index_source: Literal["local", "s3"] = "local"
    # 14b: where audit events go. none (default) | log | eventbridge (bus below).
    audit_sink: Literal["none", "log", "eventbridge"] = "none"
    audit_bus_name: str = "support"

    # CloudWatch Logs + EMF metrics (step 18). `json` in containers; `text` locally.
    log_format: Literal["text", "json"] = "text"
    metrics_namespace: str = "AICustomerSupport"

    # Observability (step 10). Off by default: unit tests, CI and a fresh clone never export.
    tracing_enabled: bool = False
    tracing_environment: str = Field(default="development", pattern=r"^[a-z0-9_-]{1,40}$")
    tracing_tags: list[str] = []  # e.g. ["eval"]; APP_TRACING_TAGS='["eval"]'
    # The SDK's own variable names. pydantic-settings reads .env into Settings but does NOT
    # export it to os.environ, so the Langfuse client is built from these fields explicitly.
    langfuse_public_key: str | None = Field(default=None, validation_alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: SecretStr | None = Field(
        default=None, validation_alias="LANGFUSE_SECRET_KEY"
    )
    # Cloud (EU) by default; self-hosted: http://localhost:3000 (scripts/start_langfuse.sh)
    langfuse_base_url: str = Field(
        default="https://cloud.langfuse.com", validation_alias="LANGFUSE_BASE_URL"
    )

    @field_validator("chat_rate_limit", "feedback_rate_limit")
    @classmethod
    def _valid_rate_limit(cls, value: str) -> str:
        from limits import parse  # fail at startup, not on the first request

        for part in value.split(";"):
            parse(part)
        return value

    @model_validator(mode="after")
    def _openai_needs_key(self) -> Self:
        if self.llm_provider == "openai" and self.openai_api_key is None:
            raise ValueError("APP_LLM_PROVIDER=openai requires OPENAI_API_KEY")
        return self

    @model_validator(mode="after")
    def _s3_index_needs_names(self) -> Self:
        if self.index_source == "s3" and not (self.index_bucket and self.index_parameter):
            raise ValueError(
                "APP_INDEX_SOURCE=s3 requires APP_INDEX_BUCKET and APP_INDEX_PARAMETER"
            )
        return self

    @model_validator(mode="after")
    def _langfuse_needs_keys(self) -> Self:
        # Fail fast: a silently disabled tracer (or a prompt source that can never load)
        # is worse than an error at startup.
        uses_langfuse = self.tracing_enabled or self.prompt_source == "langfuse"
        if uses_langfuse and not (self.langfuse_public_key and self.langfuse_secret_key):
            raise ValueError(
                "APP_TRACING_ENABLED=true / APP_PROMPT_SOURCE=langfuse require "
                "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
