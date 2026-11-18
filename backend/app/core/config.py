"""ค่าตั้งค่าทั้งหมดอ่านจาก environment (ห้ามเขียน token/key ลงในโค้ด)"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "")
    redis_url: str = os.getenv("REDIS_URL", "")
    line_channel_secret: str = os.getenv("LINE_CHANNEL_SECRET", "")
    line_channel_access_token: str = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
    slip_api_url: str = os.getenv("SLIP_API_URL", "")
    slip_api_key: str = os.getenv("SLIP_API_KEY", "")


settings = Settings()
