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
