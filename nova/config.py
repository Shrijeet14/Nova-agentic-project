from pathlib import Path
from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    openai_api_key: SecretStr | None = None

    vision_model: str = "gpt-4.1"
    reasoning_model: str = "gpt-4.1-mini"

    agent_timeout: int = 45        # seconds per LLM call
    max_retries: int = 2           # transient network retries
    raw_sql_max_attempts: int = 5  # bounded raw-SQL repair loop

    sqlite_path: Path = Path("data/nova.db")
    rules_dir: Path = Path("data/rules")

    tesseract_lang: str = "eng"
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
