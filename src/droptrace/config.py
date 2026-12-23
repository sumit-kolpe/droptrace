"""All settings in one place. Every value can be overridden with a DROPTRACE_ env variable."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DROPTRACE_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")

    # Any OpenAI-compatible endpoint works: llama.cpp, Ollama, Groq, Gemini.
    llm_base_url: str = "http://127.0.0.1:8080/v1"
    llm_api_key: str = "not-needed"
    llm_model: str = "qwen3.5-2b"
    # Optional separate model for reading change notes. Defaults to the main one.
    tag_base_url: str | None = None
    tag_model: str | None = None
    # Optional second model, used only when the first one fails verification.
    escalation_base_url: str | None = None
    escalation_api_key: str = "not-needed"
    escalation_model: str | None = None
    llm_timeout_s: float = 600.0
    # Hosted models only. "low" keeps reasoning models quick; leave empty for local models.
    llm_reasoning_effort: str | None = None
    # Stay under a free tier's limit, for example 9. 0 means no limit.
    llm_requests_per_minute: int = 0
    # Inside Docker, 127.0.0.1 is the container itself, so compose points this at the host.
    local_host: str = "127.0.0.1"

    max_steps: int = 8
    max_revisions: int = 1
    max_tokens_per_run: int = 60_000

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def warehouse(self) -> Path:
        return self.data_dir / "warehouse.duckdb"

    @property
    def incident_dir(self) -> Path:
        return self.data_dir / "incidents"


settings = Settings()
