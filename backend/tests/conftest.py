"""ตั้งค่าร่วมของเทสต์ทั้งหมด

model L5 (`app/vision/models/l5_tamper.onnx`) ถูก commit ไว้ และ `.env` ตั้ง TAMPER_MODEL_PATH ชี้ไปที่ไฟล์นั้น
`docker compose run --rm api pytest` อ่าน `.env` ด้วย → ถ้าไม่กันไว้ เทสต์ที่เรียก check_tamper() / run_pipeline()
โดยไม่ส่ง model จะไปโหลด model จริงแทน ELA ผลเทสต์จะขึ้นกับว่าเครื่องนั้นมีไฟล์ model ไหม
→ ทุกเทสต์เริ่มแบบ "ไม่มี model" เสมอ (เทสต์ที่อยากใช้ model ให้ส่ง model=... เข้า check_tamper เอง)
"""

import pytest


@pytest.fixture(autouse=True)
def _no_real_tamper_model(monkeypatch):
    monkeypatch.delenv("TAMPER_MODEL_PATH", raising=False)
    try:
        from app.vision.tamper import default_model
    except ImportError:  # เครื่องที่ยังไม่ได้ลง requirements ของ L5 — ไม่มี model ให้กันอยู่แล้ว
        yield
        return
    default_model.cache_clear()  # ล้างค่าที่อาจโหลดไว้ก่อนหน้า
    yield
    default_model.cache_clear()
