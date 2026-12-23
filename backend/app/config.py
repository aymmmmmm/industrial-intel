from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTEL_", env_file=PROJECT_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://intel:change-me@127.0.0.1:55439/intel"
    redis_url: str = "redis://127.0.0.1:56379/0"
    data_dir: Path = PROJECT_ROOT / "data"
    cookie_secure: bool = False
    allowed_origins: str = (
        "http://127.0.0.1:5179,http://localhost:5179,http://127.0.0.1:8769,http://localhost:8769"
    )
    session_hours: int = 8
    import_max_bytes: int = 12_000_000
    import_max_pages: int = 100
    dns_mode: Literal["system", "cloudflare"] = "system"
    editorial_review_enabled: bool = False
    editorial_review_start_at: datetime | None = None
    generation_enabled: bool = False
    generation_provider: Literal["codex", "deepseek", "internal"] = "codex"
    deepseek_api_key_file: Path = PROJECT_ROOT / "data/credentials/deepseek-api.key"
    deepseek_model: str = "deepseek-flash"
    deepseek_reasoning_effort: Literal["low", "high", "max"] = "low"
    deepseek_timeout_seconds: int = Field(default=600, ge=30, le=1800)
    deepseek_max_tokens: int = Field(default=16384, ge=1024, le=65536)
    # 内网部署的 OpenAI 兼容接口，例如 http://模型地址/v1/chat/completions。
    internal_model_url: str = ""
    internal_model: str = ""
    internal_reasoning_effort: Literal["low", "high"] = "low"
    internal_model_timeout_seconds: int = Field(default=900, ge=30, le=1800)
    codex_binary: str = "/home/ym/.npm-global/bin/codex"
    codex_model: str = "gpt-6.1-sol"
    codex_reasoning_effort: Literal["low", "medium"] = "medium"
    codex_timeout_seconds: int = Field(default=600, ge=30, le=1800)
    paper_output_tokens: int = Field(default=32768, ge=16384, le=65536)
    generation_retry_max_tokens: int = Field(default=65536, ge=16384, le=65536)
    paper_section_chars: int = Field(default=60000, ge=10000, le=80000)
    paper_max_sections: int = Field(default=10, ge=2, le=12)
    generation_max_source_chars: int = Field(default=240000, ge=1000, le=300000)
    collection_enabled: bool = False
    morning_supply_enabled: bool = False
    collection_daily_generation_limit: int = Field(default=6, ge=1, le=100)
    digest_max_source_chars: int = Field(default=240000, ge=10000, le=600000)
    digest_max_articles: int = Field(default=60, ge=1, le=200)
    digest_daily_automatic_limit: int = Field(default=2, ge=1, le=10)
    wechat_appid: str = "wxd0654a28376cf863"
    wechat_secret_file: Path = PROJECT_ROOT / "data/credentials/wechat-app-secret"
    wechat_templates_file: Path = PROJECT_ROOT / "data/credentials/wechat-templates.json"
    wechat_sending_enabled: bool = False
    wechat_release_state: Literal["developer", "trial", "formal"] = "developer"
    admin_dist: Path = PROJECT_ROOT / "admin/dist"

    @property
    def generation_model(self) -> str:
        return {
            "deepseek": self.deepseek_model,
            "internal": self.internal_model,
            "codex": self.codex_model,
        }[self.generation_provider]

    @property
    def generation_effort(self) -> str:
        return {
            "deepseek": self.deepseek_reasoning_effort,
            "internal": self.internal_reasoning_effort,
            "codex": self.codex_reasoning_effort,
        }[self.generation_provider]

    def provider_timeout(self, provider) -> int:
        return {
            "deepseek": self.deepseek_timeout_seconds,
            "internal": self.internal_model_timeout_seconds,
        }.get(provider, self.codex_timeout_seconds)


settings = Settings()
