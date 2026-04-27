import os

from dotenv import load_dotenv

load_dotenv()


def _get_env(name: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Environment variable {name} is required.")
    return value or ""


BOT_TOKEN = _get_env("BOT_TOKEN", required=True)
GEONAMES_USERNAME = _get_env("GEONAMES_USERNAME")
DATABASE_FILE = _get_env("DATABASE_FILE", "city_bot.db")
