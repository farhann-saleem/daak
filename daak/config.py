import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "gemma2:2b")
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./daak.db")
    CHROMA_PATH: str = os.getenv("CHROMA_PATH", "./chroma_data")
    HUMAN_BUDGET_PER_HOUR: int = int(os.getenv("HUMAN_BUDGET_PER_HOUR", "20"))
    DECAY_WINDOW_MINUTES: int = int(os.getenv("DECAY_WINDOW_MINUTES", "60"))
    DECAY_START_THRESHOLD: float = float(os.getenv("DECAY_START_THRESHOLD", "0.40"))
    DECAY_FLOOR: float = float(os.getenv("DECAY_FLOOR", "0.30"))
    AUTO_ALLOW_THRESHOLD: float = float(os.getenv("AUTO_ALLOW_THRESHOLD", "0.20"))
    AUTO_BLOCK_THRESHOLD: float = float(os.getenv("AUTO_BLOCK_THRESHOLD", "0.80"))
    DEGRADATION_CPU_THRESHOLD: int = int(os.getenv("DEGRADATION_CPU_THRESHOLD", "90"))
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")


settings = Settings()
