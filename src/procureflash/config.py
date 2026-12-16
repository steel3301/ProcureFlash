"""Configuration management for ProcureFlash."""
from __future__ import annotations

import os
from pathlib import Path
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class MossConfig(BaseSettings):
    """Moss Inference configuration."""
    model_config = SettingsConfigDict(
        env_prefix="MOSS_",
        extra="ignore",
    )

    endpoint: str = "http://localhost:8080"
    local_only: bool = True
    cache_dir: str = "./data/models"
    timeout: int = 30
    max_concurrent: int = 4

    # Models
    extractor: str = "moss/slm-extractor"
    reasoner: str = "moss/fastlane-1"
    summarizer: str = "moss/slm-summarizer"
    embedding: str = "moss/embedding-v1"

    # Retrieval
    collections: list[str] = Field(default_factory=lambda: ["policies", "vendor_history", "contracts"])
    hybrid_search: bool = True
    sparse_weight: float = 0.3
    dense_weight: float = 0.7
    sparse_top_k: int = 50
    dense_top_k: int = 5
    score_threshold: float = 0.65

    # Inference
    extraction_max_tokens: int = 1024
    reasoning_max_tokens: int = 2048
    strategy_max_tokens: int = 4096
    temperature: float = 0.1
    stream_verdicts: bool = True
    ttft_target_ms: int = 90

    # Performance
    embedding_batch_size: int = 32
    cache_ttl: int = 3600
    max_cache_entries: int = 10000
    checkpoint_interval: int = 1


class DatabaseConfig(BaseSettings):
    """Database configuration."""
    model_config = SettingsConfigDict(env_prefix="DB_", extra="ignore")

    url: str = "sqlite+aiosqlite:///./data/procureflash.db"
    pool_size: int = 5
    max_overflow: int = 10
    wal_mode: bool = True


class RedisConfig(BaseSettings):
    """Redis configuration."""
    model_config = SettingsConfigDict(env_prefix="REDIS_", extra="ignore")

    url: str = "redis://localhost:6379/0"
    max_connections: int = 20
    default_ttl: int = 3600


class QdrantConfig(BaseSettings):
    """Qdrant configuration."""
    model_config = SettingsConfigDict(env_prefix="QDRANT_", extra="ignore")

    path: str = "./data/qdrant"
    embedded: bool = True
    http_port: int = 6333
    grpc_port: int = 6334


class StorageConfig(BaseSettings):
    """Storage paths."""
    model_config = SettingsConfigDict(env_prefix="STORAGE_", extra="ignore")

    data_dir: str = "./data"
    export_dir: str = "./exports"
    temp_dir: str = "./tmp"


class ActionConfig(BaseSettings):
    """Action layer configuration."""
    model_config = SettingsConfigDict(env_prefix="ACTION_", extra="ignore")

    browser_headless: bool = True
    browser_timeout: int = 30000
    browser_channel: str = "chromium"

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "vouchflow@procureflash.local"

    slack_bot_token: str = ""
    slack_signing_secret: str = ""
    slack_app_token: str = ""


class MonitoringConfig(BaseSettings):
    """Monitoring configuration."""
    model_config = SettingsConfigDict(env_prefix="MON_", extra="ignore")

    track_latency: bool = True
    log_level: str = "INFO"
    metrics_path: str = "/metrics"


class DemoConfig(BaseSettings):
    """Demo configuration."""
    model_config = SettingsConfigDict(env_prefix="DEMO_", extra="ignore")

    demo_vendor: str = "Acme Industrial Supplies"
    mock_portal_url: str = "http://localhost:3000/mock-ariba"
    demo_data_path: str = "./demo_data"


class Settings(BaseSettings):
    """Main application settings."""
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ProcureFlash"
    version: str = "0.1.0"
    environment: str = "development"
    debug: bool = True
    host: str = "0.0.0.0"
    port: int = 8000
    ws_path: str = "/ws/verdicts"

    moss: MossConfig = Field(default_factory=MossConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    qdrant: QdrantConfig = Field(default_factory=QdrantConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    action: ActionConfig = Field(default_factory=ActionConfig)
    monitoring: MonitoringConfig = Field(default_factory=MonitoringConfig)
    demo: DemoConfig = Field(default_factory=DemoConfig)


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


def ensure_directories(settings: Settings | None = None) -> None:
    """Ensure all required directories exist."""
    if settings is None:
        settings = get_settings()

    dirs = [
        settings.storage.data_dir,
        settings.storage.export_dir,
        settings.storage.temp_dir,
        settings.qdrant.path,
        settings.moss.cache_dir,
        os.path.dirname(settings.database.url.replace("sqlite+aiosqlite:///", "")),
    ]

    for d in dirs:
        if d:
            Path(d).mkdir(parents=True, exist_ok=True)