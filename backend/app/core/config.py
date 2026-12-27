from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_db: str = "twiggy_genie"
    postgres_user: str = "twiggy_app"
    postgres_password: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432

    # Simulated minutes per real minute; 60 means one simulated minute per real second.
    sim_speed: float = Field(default=60.0, gt=0.0, le=3600.0)

    # LLM provider configuration. Keys are optional so the app can start
    # even when one or more providers are not configured.
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.1-flash-lite"

    groq_api_key: str | None = None
    groq_model: str = "qwen/qwen3.8-27b"

    cloudflare_api_token: str | None = None
    cloudflare_account_id: str | None = None
    cloudflare_model: str = "@cf/qwen/qwen3.8-27b"

    provider_timeout_seconds: float = Field(
        default=25.0,
        gt=0.0,
        le=120.0,
    )
    mcp_server_url: str = "http://127.0.0.1:8000/mcp"

    # Comma-separated list of allowed browser origins for cross-origin
    # deployments. Empty (the default) disables CORS entirely, which is correct
    # when the SPA is served same-origin or through a proxy.
    cors_origins: str = ""

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings()
