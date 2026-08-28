from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/trend_intel"
    redis_url: str = "redis://localhost:6379/0"
    anthropic_api_key: str = ""
    clerk_secret_key: str = ""
    environment: str = "local"


settings = Settings()
