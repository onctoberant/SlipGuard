"""ต่อฐานข้อมูล 

สร้างตารางในฐานข้อมูลของ docker:
    docker compose run --rm api python -m app.verify.db
"""

from sqlalchemy import Engine, create_engine

from app.core.config import settings
from app.verify.models import Base


def to_sqlalchemy_url(url: str) -> str:
    """.env ใช้ postgresql:// แต่ SQLAlchemy ต้องรู้ว่าใช้ driver psycopg 3"""
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


def get_engine(url: str | None = None) -> Engine:
    url = url or settings.database_url
    if not url:
        raise RuntimeError("ยังไม่ได้ตั้ง DATABASE_URL ในไฟล์ .env")
    return create_engine(to_sqlalchemy_url(url))


def create_tables(engine: Engine | None = None) -> None:
    Base.metadata.create_all(engine or get_engine())


if __name__ == "__main__":
    create_tables()
    print("สร้างตาราง slips แล้ว")