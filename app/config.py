"""Application configuration, constants, and settings loaded from environment variables."""

from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

MEDICAL_DISCLAIMER = (
    "General guidance only — not medical advice. For personal respiratory "
    "symptoms, asthma action plans, or health conditions, consult a qualified "
    "healthcare professional."
)

# US EPA AQI breakpoints: (upper_bound, category_label, category_code, health_message)
AQI_CATEGORY_BANDS: tuple[tuple[int, str, str, str], ...] = (
    (
        50,
        "Good",
        "good",
        "Air quality is satisfactory and poses little or no health risk.",
    ),
    (
        100,
        "Moderate",
        "moderate",
        "Air quality is acceptable; unusually sensitive individuals should consider limiting prolonged outdoor exertion.",
    ),
    (
        150,
        "Unhealthy for Sensitive Groups",
        "usg",
        "Children, older adults, and people with asthma or heart/lung conditions may experience health effects.",
    ),
    (
        200,
        "Unhealthy",
        "unhealthy",
        "Everyone may begin to experience health effects; sensitive groups may experience more serious effects.",
    ),
    (
        300,
        "Very Unhealthy",
        "very_unhealthy",
        "Health alert: risk of health effects is increased for everyone. Minimize outdoor exertion.",
    ),
    (
        500,
        "Hazardous",
        "hazardous",
        "Health warning of emergency conditions: everyone is likely to be affected. Stay indoors with clean air.",
    ),
)

MAX_US_AQI = 500
MIN_LATITUDE = -90.0
MAX_LATITUDE = 90.0
MIN_LONGITUDE = -180.0
MAX_LONGITUDE = 180.0
DEFAULT_GEOCODE_LIMIT = 5
MAX_GEOCODE_LIMIT = 10
FORECAST_HOURS = 24
COORDINATE_CACHE_PRECISION = 2
RATE_LIMIT_MAX_BUCKETS = 10000


class Settings(BaseSettings):
    """Runtime settings populated from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Urban Air Quality Assistant"
    app_version: str = "1.0.0"
    environment: Literal["development", "production", "test"] = "production"
    log_level: str = "INFO"

    # LLM provider selection
    llm_provider: Literal["groq", "gemini"] = "groq"

    # Gemini configuration (secret only from env var)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str | None = None
    gemini_timeout_seconds: float = Field(default=12.0, gt=0.5, le=60.0)
    gemini_temperature: float = Field(default=0.3, ge=0.0, le=1.0)
    gemini_max_output_tokens: int = Field(default=2048, ge=256, le=8192)

    # Groq configuration (secret only from env var)
    groq_api_key: SecretStr | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    groq_timeout_seconds: float = Field(default=12.0, gt=0.5, le=60.0)

    # Open-Meteo endpoints
    open_meteo_aqi_url: str = "https://air-quality-api.open-meteo.com/v1/air-quality"
    open_meteo_geocode_url: str = "https://geocoding-api.open-meteo.com/v1/search"

    # Outbound HTTP client settings
    http_connect_timeout_seconds: float = Field(default=5.0, gt=0.5, le=30.0)
    http_read_timeout_seconds: float = Field(default=10.0, gt=0.5, le=60.0)
    http_max_retries: int = Field(default=2, ge=0, le=5)
    http_retry_backoff_seconds: float = Field(default=0.35, ge=0.05, le=5.0)

    # Caching TTLs
    aqi_cache_ttl_seconds: int = Field(default=600, ge=0, le=86400)
    geocode_cache_ttl_seconds: int = Field(default=3600, ge=0, le=86400)
    advice_cache_ttl_seconds: int = Field(default=1800, ge=0, le=86400)
    cache_max_entries: int = Field(default=512, ge=16, le=10000)

    # Security and rate limiting
    rate_limit_requests: int = Field(default=60, ge=1, le=5000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    trust_proxy_headers: bool = True
    allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    port: int = Field(default=8080, ge=1, le=65535)

    @field_validator("gemini_fallback_model", "groq_api_key", mode="before")
    @classmethod
    def _normalize_optional_str(cls, value: Any) -> str | None:
        """Normalize empty optional string env vars to None."""
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _parse_allowed_origins(cls, value: Any) -> list[str]:
        """Parse ALLOWED_ORIGINS from comma-separated string or list."""
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(origin).strip() for origin in value if str(origin).strip()]
        raise ValueError("ALLOWED_ORIGINS must be a comma-separated string or list")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
