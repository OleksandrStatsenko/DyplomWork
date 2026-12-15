from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    database_url: str = ""
    telegram_bot_token: str = ""
    openrouter_api_key: str = ""
    openrouter_model: str = "mistralai/mistral-7b-instruct"
    groq_api_key: str = ""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
