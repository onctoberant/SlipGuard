"""จับเวลาแต่ละชั้นของการตรวจสลิป เพื่อทำตารางต้นทุน A6 (แอ๊น)

ทุกคนเรียกใช้แบบนี้ครอบโค้ดชั้นของตัวเอง (ไม่ต้องแก้อะไรอื่น):

    from app.metrics.timing import timed

    with timed("L2_qr"):
        layer, data = check_qr(image)

ทุกครั้งที่ออกจาก with จะพิมพ์ 1 บรรทัดลง log ของ api:

    TIMING layer=L2_qr ms=12.4

แล้วแอ๊นเก็บ log มาสรุป p50/p95 ด้วย app/metrics/report.py

ชื่อ layer ที่ตกลงกัน (ใช้ชื่อเดียวกับ LayerResult.layer จะได้เทียบกันง่าย):
    L1_precheck, L2_qr, L3_ocr, L5_tamper  (บีม/ชิชา ใน run_pipeline)
    L6_bank, L7_checks                      (วี ใน verify_slip)
    download_image, total                   (แพรว ใน webhook: เวลาดึงรูปจาก LINE / ทั้งหมดตั้งแต่รับ webhook จนตอบ)
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

# logger แยกของเราเอง ชื่อ slipguard.timing
logger = logging.getLogger("slipguard.timing")

# uvicorn ไม่ได้ตั้ง handler ให้ logger ที่เราสร้างเอง → ข้อความระดับ INFO จะหายไป
# จึงใส่ handler ที่พิมพ์ออกหน้าจอ (stderr → docker compose logs เห็น) ให้เองครั้งเดียว
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))  # พิมพ์แค่ข้อความ ให้ report.py อ่านง่าย
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False  # ไม่ส่งต่อให้ root logger กันพิมพ์ซ้ำ 2 รอบ


@contextmanager
def timed(layer: str, sink: dict[str, float] | None = None) -> Iterator[None]:
    """จับเวลาโค้ดใน with แล้ว log เป็นมิลลิวินาที

    layer: ชื่อชั้น เช่น "L2_qr"
    sink:  (ไม่บังคับ) dict ที่จะเก็บเวลาไว้ด้วย เช่นอยากใส่เวลาลง LayerResult หรือใช้ในเทสต์

    ใช้ try/finally → ถึงโค้ดข้างในจะ error ก็ยัง log เวลา (ชั้นที่พังช้าแค่ไหนก็เป็นข้อมูลที่ต้องรู้)
    """
    # perf_counter = นาฬิกาสำหรับวัดช่วงเวลา แม่นกว่า time.time() และไม่เพี้ยนเมื่อเครื่องปรับนาฬิกา
    start = time.perf_counter()
    try:
        yield  # ← โค้ดใน with ของคนเรียกทำงานตรงนี้
    finally:
        ms = (time.perf_counter() - start) * 1000  # วินาที → มิลลิวินาที
        if sink is not None:
            sink[layer] = ms
        logger.info("TIMING layer=%s ms=%.1f", layer, ms)
