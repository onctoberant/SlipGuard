"""ต่อฐานข้อมูล

ต้องการปรับวิธีเชื่อมต่อฐานข้อมูลให้รองรับการทำงานร่วมกันระหว่างวีและแพรว โดยเพิ่มฟังก์ชันใหม่ 2 ตัว แต่ยังคงฟังก์ชันเดิมเอาไว้ด้วย
    เพิ่ม get_default_engine() คืน engine ตัวเดียวกันทุกครั้ง (สร้างตอนเรียกครั้งแรก)
    เพิ่ม open_session() ใช้กับ with แล้วปิดให้เองเมื่อจบ with (แม้จะเกิด error) ไม่ commit ให้ — คนที่บันทึกข้อมูล (verify_slip) เป็นคน commit เอง

สร้างตารางในฐานข้อมูลของ docker:
    docker compose run --rm api python -m app.verify.db

webhook ของแพรวเปิด session แบบนี้:
    from app.verify.db import open_session
    with open_session() as session:
        ...  # หาร้าน → is_already_processed → verify_slip (verify_slip เป็นคน commit)
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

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


# engine เก็บ "สายต่อฐานข้อมูล" ไว้หลายเส้น (connection pool) ให้ใช้ซ้ำได้
# ถ้าสร้างใหม่ทุกครั้งที่มีสลิปเข้า จะเปิดสายใหม่ทุกครั้ง ช้าและเปลือง → สร้างครั้งเดียวแล้วเก็บไว้ตรงนี้
_default_engine: Engine | None = None


def get_default_engine() -> Engine:
    """คืน engine ตัวเดียวกันทุกครั้ง (สร้างตอนเรียกครั้งแรก)"""
    global _default_engine
    if _default_engine is None:
        _default_engine = get_engine()
    return _default_engine


@contextmanager
def open_session(engine: Engine | None = None) -> Iterator[Session]:
    """เปิด session ใช้กับ with แล้วปิดให้เองเมื่อจบ with (แม้จะเกิด error)

    ไม่ commit ให้ — คนที่บันทึกข้อมูล (verify_slip) เป็นคน commit เอง
    ถ้าจบ with โดยยังไม่ commit ข้อมูลที่ค้างอยู่จะถูกยกเลิก (rollback) อัตโนมัติ
    """
    with Session(engine or get_default_engine()) as session:
        yield session


if __name__ == "__main__":
    create_tables()
    print("สร้างตาราง slips แล้ว")