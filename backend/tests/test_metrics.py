"""เทสต์ตัวจับเวลา (timing.py) และตัวสรุป p50/p95 (report.py) สำหรับ A6 (แอ๊น)"""

import logging

import pytest

from app.metrics.report import main, markdown_table, parse, percentile
from app.metrics.timing import logger, timed


def test_timed_records_and_logs():
    sink = {}
    # ต่อ handler ชั่วคราวเข้า logger เพื่อดักข้อความที่ log ออกมา
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logger.addHandler(handler)
    try:
        with timed("L2_qr", sink):
            sum(range(1000))  # งานสั้นๆ ให้มีเวลาให้จับ
    finally:
        logger.removeHandler(handler)

    assert sink["L2_qr"] >= 0
    assert any("TIMING layer=L2_qr ms=" in r.getMessage() for r in records)


def test_timed_still_records_when_code_raises():
    # โค้ดใน with พัง → error ยังโยนออกไปเหมือนเดิม แต่เวลาต้องถูกบันทึก
    sink = {}
    with pytest.raises(ZeroDivisionError):
        with timed("L3_ocr", sink):
            1 / 0
    assert "L3_ocr" in sink


def test_parse_ignores_other_lines_and_docker_prefix():
    lines = [
        "INFO:     172.18.0.1 - GET /healthz 200 OK",  # บรรทัดอื่นต้องข้าม
        "TIMING layer=L2_qr ms=12.5",
        "api-1  | TIMING layer=L2_qr ms=7.5",          # มี prefix ของ docker ก็ยังอ่านได้
        "TIMING layer=L3_ocr ms=820.0",
    ]
    assert parse(lines) == {"L2_qr": [12.5, 7.5], "L3_ocr": [820.0]}


def test_parse_reads_total_time_from_line_webhook():
    # รูปแบบ log เวลารวมใน webhook ของแพรว (logger.info("slip_timing message_id=%s verdict=%s total_ms=%.0f"))
    lines = [
        "INFO:     slip_timing message_id=468789577898262530 verdict=passed total_ms=1840",
        "api-1  | INFO:     slip_timing message_id=1 verdict=failed total_ms=2310",
        "TIMING layer=L2_qr ms=9.0",
    ]
    assert parse(lines) == {"total": [1840.0, 2310.0], "L2_qr": [9.0]}


def test_percentile_nearest_rank():
    values = list(range(1, 21))  # 1..20
    assert percentile(values, 50) == 10  # ตัวที่ ceil(0.5×20) = 10
    assert percentile(values, 95) == 19  # ตัวที่ ceil(0.95×20) = 19
    assert percentile([5.0], 95) == 5.0  # มีค่าเดียว
    with pytest.raises(ValueError):
        percentile([], 50)


def test_markdown_table_and_main(tmp_path, capsys):
    table = markdown_table({"L2_qr": [10.0, 20.0], "L1_precheck": [1.0]})
    lines = table.splitlines()
    assert lines[0].startswith("| ชั้น |")
    assert lines[2].startswith("| L1_precheck | 1 |")  # เรียงตามชื่อชั้น
    assert lines[3] == "| L2_qr | 2 | 10.0 | 20.0 | 20.0 |"

    # main() อ่านจากไฟล์ได้
    log = tmp_path / "timing.log"
    log.write_text("TIMING layer=total ms=900.0\n", encoding="utf-8")
    main([str(log)])
    assert "| total | 1 | 900.0 |" in capsys.readouterr().out
