from decimal import Decimal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PayLink"
    app_version: str = "0.1.0"
    debug: bool = True

    # Database connection string used by Docker Compose and runtime services
    database_url: str = "postgresql+psycopg://paylink:paylink@localhost:5432/paylink"
    auto_init_db: bool = False

    # Business-rule defaults kept in configuration per Section 2.6 (P1/P2/P3)
    basic_daily_limit: Decimal = Decimal("5000.00")
    verified_daily_limit: Decimal = Decimal("30000.00")
    min_single_payment: Decimal = Decimal("5.00")
    max_single_payment: Decimal = Decimal("10000.00")
    velocity_max_attempts: int = 5
    velocity_window_seconds: int = 60
    velocity_block_minutes: int = 10
    agent_commission_rate: Decimal = Decimal("0.40")
    max_unknown_retries: int = 3

    # Biller integration settings (live biller timeout is fixed at 10.0s per spec) (P4)
    biller_timeout_seconds: float = 10.0
    electroco_base_url: str = "http://localhost:8001/electroco"
    electroco_api_version: str = "v2"
    electroco_signing_secret: str = "dev-electroco-secret"
    aquaco_base_url: str = "http://localhost:8001/aquaco"
    topupnet_base_url: str = "http://localhost:8001/topupnet"
    topupnet_callback_url: str = "http://localhost:8000/callbacks/topupnet"
    topupnet_callback_secret: str = "dev-topupnet-callback-secret"

    # Notification delivery and retry settings (3 retries after initial send) (P4)
    notification_max_retries: int = 3
    notification_retry_delay_seconds: float = 0.0
    sms_provider_url: str = ""
    push_provider_url: str = ""
    email_provider_url: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
