from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FINSCOPE_MARKET_DATA_",
        env_file=".env",
        extra="ignore",
    )

    data_dir: Path = Path("data")
    paper_decision_url: str = "http://127.0.0.1:8080/api/quant/paper/versions/allocation-decision"
    max_retries: int = Field(default=1, ge=0, le=5)
    retry_delay_seconds: float = Field(default=0.2, ge=0, le=5)
    request_budget_seconds: float = Field(default=40, ge=1, le=120)
    provider_timeout_seconds: float = Field(default=12, ge=1, le=45)
    daily_bar_retry_cooldown_seconds: int = Field(default=900, ge=60, le=86400)
    failure_threshold: int = Field(default=3, ge=1, le=20)
    circuit_open_seconds: int = Field(default=60, ge=1, le=3600)
    fuyao_api_key: str = ""
    fuyao_base_url: str = "https://fuyao.aicubes.cn"
    fuyao_timeout_seconds: float = Field(default=15, ge=1, le=60)
    fuyao_minimum_interval_seconds: float = Field(default=0.1, ge=0.05, le=10)
