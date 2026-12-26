import os
from dotenv import load_dotenv

load_dotenv()


def _db_url() -> str:
    url = (os.getenv("DATABASE_URL") or "sqlite:///./twiggy.db")
    # Neon gives postgres:// or postgresql://; SQLAlchemy needs the psycopg3 driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _db_url()
JWT_SECRET = (os.getenv("JWT_SECRET") or "dev-only-secret-change-me-before-deploying")
PORT = int((os.getenv("PORT") or "8000"))
CONFIRMATION_TTL_SECONDS = int((os.getenv("CONFIRMATION_TTL_SECONDS") or "600"))
HIGH_VALUE_LIMIT = 2000
AVG_SPEED_KMPH = 25
ORDER_STAGE_SECONDS = int((os.getenv("ORDER_STAGE_SECONDS") or "30"))
ENFORCE_OPEN_HOURS = (os.getenv("ENFORCE_OPEN_HOURS") or "false").lower() == "true"

if DATABASE_URL.startswith("postgresql") and JWT_SECRET.startswith("dev-only"):
    raise RuntimeError("Set JWT_SECRET to a long random string before deploying")
LLM_BASE_URL = (os.getenv("LLM_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai")
LLM_API_KEY = (os.getenv("LLM_API_KEY") or "")
LLM_MODEL = (os.getenv("LLM_MODEL") or "gemini-3.5-flash-lite")
PRICE_IN_PER_M = float((os.getenv("PRICE_IN_PER_M") or "0"))
PRICE_OUT_PER_M = float((os.getenv("PRICE_OUT_PER_M") or "0"))
