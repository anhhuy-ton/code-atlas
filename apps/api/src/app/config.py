from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "local"
    cors_origins: list[str] = ["http://localhost:3000"]

    # Postgres (pgvector). Driver: psycopg 3, used by SQLAlchemy in async mode.
    database_url: str = "postgresql+psycopg://atlas:atlas@localhost:5432/code_atlas"

    # Ollama, via its OpenAI-compatible endpoint.
    ollama_base_url: str = "http://localhost:11434/v1"
    chat_model: str = "qwen2.5-coder-16k"
    embedding_model: str = "bge-m3"


@lru_cache
def get_settings() -> Settings:
    return Settings()
