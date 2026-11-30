import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Config:
    bot_token: str
    admin_ids: tuple[int, ...]
    drivers_channel_id: int
    orders_channel_id: int
    admin_username: str | None
    db_path: Path


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"{name} muhit o‘zgaruvchisini kiriting.")
    return value


def _channel_id(name: str) -> int:
    value = _required(name)
    if not re.fullmatch(r"-100[0-9]{1,15}", value):
        raise ValueError(f"{name} uchun -100 bilan boshlanadigan kanal ID sini kiriting.")
    return int(value)


def load_config() -> Config:
    load_dotenv(Path(__file__).resolve().with_name(".env"))
    token = _required("BOT_TOKEN")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("BOT_TOKEN formati noto‘g‘ri.")

    raw_ids = re.split(r"[,;\s]+", _required("ADMIN_ID"))
    if any(not re.fullmatch(r"[1-9][0-9]{0,15}", value) for value in raw_ids):
        raise ValueError("ADMIN_ID uchun vergul bilan ajratilgan Telegram ID larni kiriting.")

    drivers_channel = _channel_id("DRIVERS_CHANNEL_ID")
    orders_channel = _channel_id("ORDERS_CHANNEL_ID")
    if drivers_channel == orders_channel:
        raise ValueError("Haydovchilar va zakazlar uchun alohida yopiq kanal kiriting.")

    db_path = os.getenv("DB_PATH", "").strip()
    volume = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
    default_path = Path(volume or "data") / "taxi.sqlite3"
    admin_username = os.getenv("ADMIN_USERNAME", "").strip().lstrip("@")
    if admin_username and not re.fullmatch(r"[A-Za-z0-9_]{5,32}", admin_username):
        raise ValueError("ADMIN_USERNAME uchun Telegram username kiriting, masalan admin_name.")
    return Config(
        bot_token=token,
        admin_ids=tuple(dict.fromkeys(map(int, raw_ids))),
        drivers_channel_id=drivers_channel,
        orders_channel_id=orders_channel,
        admin_username=admin_username or None,
        db_path=Path(db_path) if db_path else default_path,
    )
