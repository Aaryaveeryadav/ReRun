"""Application Settings and Configuration."""
from pathlib import Path
from typing import List, Optional
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.schemas.enums import NetworkPolicy


class Settings(BaseSettings):
    """Global Application and Sandbox Settings."""
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # Application Basics
    APP_NAME: str = "ReRun Autonomous Coding Platform"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    PORT: int = 8000
    HOST: str = "0.0.0.0"
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:3000", "*"]

    # Storage Paths
    BASE_DIR: Path = Path(__file__).resolve().parents[3]
    WORKSPACE_DIR: Path = BASE_DIR / "workspaces"
    ARTIFACTS_DIR: Path = BASE_DIR / "artifacts_store"

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./rerun.db"

    # Sandbox Resource Policies (Configurable)
    MAX_EXECUTION_TIME: int = Field(default=30, description="Max runtime in seconds per execution")
    MAX_TOTAL_TASK_TIME: int = Field(default=180, description="Max total wall-clock seconds per task")
    MAX_MEMORY_MB: int = Field(default=512, description="Max memory in MB per container")
    MAX_CPU_CORES: float = Field(default=1.0, description="Max CPU quota")
    MAX_OUTPUT_SIZE_BYTES: int = Field(default=524288, description="Max output stream bytes (512 KB)")
    MAX_FILE_SIZE_BYTES: int = Field(default=52428800, description="Max file size for artifacts (50 MB)")
    UPLOAD_DIR: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parents[3] / "uploads",
        description="Where user-uploaded data files are stored",
    )
    MAX_UPLOAD_SIZE_BYTES: int = Field(
        default=10 * 1024 * 1024,
        description="Largest accepted user upload (bytes)",
    )
    ALLOWED_UPLOAD_EXTENSIONS: str = Field(
        default=".csv,.json,.txt,.md,.markdown,.xlsx",
        description="Comma-separated list of accepted upload extensions",
    )
    MAX_RETRIES: int = Field(default=3, description="Max repair attempts before stopping")
    REPEATED_FAILURE_THRESHOLD: int = Field(default=2, description="Consecutive identical failures before replan/stop")
    NETWORK_POLICY: NetworkPolicy = NetworkPolicy.DISABLED
    NETWORK_ALLOWLIST: List[str] = []

    # Sandbox Engine Configuration
    DOCKER_IMAGE: str = "rerun-sandbox:latest"
    DOCKER_HOST: Optional[str] = None
    SANDBOX_HOST_WORKSPACE_DIR: Optional[str] = Field(
        default=None,
        description="Absolute path of WORKSPACE_DIR as seen by the Docker daemon's "
                    "host. Required when the backend itself runs in a container "
                    "(bind mounts are resolved on the host, not in this container).",
    )
    ALLOW_LOCAL_FALLBACK_FOR_TESTING: Optional[bool] = Field(
        default=None,
        description=(
            "Run generated code in an in-process subprocess when the Docker sandbox "
            "is unavailable. Never used for untrusted workloads: it has no network "
            "namespace isolation. Defaults to True only outside production; unset it "
            "in production to get a hard 'no confined runner' refusal instead."
        ),
    )

    @model_validator(mode="after")
    def _resolve_local_fallback_default(self):
        """Dev/CI may fall back to the local runner; production must opt in.

        Running model-generated code without the container is the one privilege
        drop this platform cannot make silently, so the default is derived from
        the environment instead of a hard-coded ``True``.
        """
        if self.ALLOW_LOCAL_FALLBACK_FOR_TESTING is None:
            self.ALLOW_LOCAL_FALLBACK_FOR_TESTING = (
                self.ENVIRONMENT.strip().lower() in {"development", "dev", "test", "testing", "ci"}
            )
        return self

    # Persistent Task Memory
    PROJECT_KEY: str = Field(
        default="rerun-default",
        description="Project identity used for task-memory compatibility checks. "
                    "Deployers must set this per project.",
    )
    MEMORY_ENABLED: bool = Field(
        default=True, description="Enable reuse of previously validated solutions."
    )
    MEMORY_MAX_CANDIDATES: int = Field(
        default=25, description="Max memory rows inspected per lookup (indexed, bounded)."
    )
    MEMORY_MIN_SIMILARITY: float = Field(
        default=0.92, description="Minimum similarity for near-duplicate reuse."
    )
    MEMORY_SEMANTIC_REUSE_ENABLED: bool = Field(
        default=False,
        description="Only meaningful when a local deterministic similarity function is "
                    "injected; the repository ships no embedding model.",
    )

    # LLM Settings
    # Offline-safe default: the deterministic mock needs no credentials, so a
    # fresh checkout runs end-to-end. Set "openai"/"gemini" explicitly to use a
    # hosted model (and provide the matching API key).
    LLM_PROVIDER: str = Field(default="mock", description="mock, openai, gemini, or ollama")
    LLM_MODEL: str = "gemini-3.6-flash"
    LLM_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    GEMINI_API_KEY: Optional[str] = None
    LLM_TEMPERATURE: float = 0.2
    LLM_MAX_TOKENS: int = 4096
    LLM_TIMEOUT: int = 60
    OLLAMA_BASE_URL: str = Field(
        default="http://localhost:11434",
        description="Base URL of a local Ollama server (LLM_PROVIDER=ollama).",
    )
    OPENAI_BASE_URL: str = Field(
        default="https://api.openai.com/v1",
        description="OpenAI-compatible base URL (override for Azure/proxies/local servers).",
    )
    GEMINI_BASE_URL: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta",
        description="Gemini REST base URL.",
    )
    RERUN_ADMIN_TOKEN: Optional[str] = Field(
        default=None,
        description="Enables the in-app provider settings panel (PUT/DELETE /api/settings/provider). "
        "Without it, credentials can only come from the environment.",
    )
    MAX_LLM_CALLS_PER_TASK: int = 15

    # Concurrency
    MAX_CONCURRENT_TASKS: int = 4


settings = Settings()

# Ensure directories exist
settings.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
settings.ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
