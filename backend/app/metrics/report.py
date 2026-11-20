"""สรุปเวลาแต่ละชั้นจาก log เป็นตาราง p50/p95 สำหรับ slide A6 (แอ๊น)

ขั้นตอน (หลังส่งสลิปทดสอบผ่านระบบหลายๆ ใบแล้ว):

    # PowerShell / bash เหมือนกัน: ดึง log ของ api แล้วส่งเข้าสคริปต์ผ่าน pipe (|)
    docker compose logs api --no-log-prefix | docker compose run --rm -T api python -m app.metrics.report

    # หรือบันทึก log เป็นไฟล์ไว้ในโฟลเดอร์ backend ก่อน (ห้าม commit ไฟล์ log)
    docker compose logs api --no-log-prefix > backend/timing.log
    docker compose run --rm api python -m app.metrics.report timing.log

ผลลัพธ์เป็นตาราง markdown copy ไปใส่ slide / docs ได้เลย:

    | ชั้น | n | p50 (ms) | p95 (ms) | max (ms) |
    |---|---|---|---|---|
    | L2_qr | 40 | 12.3 | 30.1 | 41.0 |

p50 = ค่ากลาง (ครึ่งหนึ่งเร็วกว่านี้) · p95 = 95% ของสลิปเร็วกว่านี้ (ดูกรณีช้าที่เจอบ่อยพอสมควร)
ใช้ p95 แทนค่าเฉลี่ยเพราะค่าเฉลี่ยโดนสลิปที่ช้าผิดปกติไม่กี่ใบดึงจนไม่สะท้อนของจริง
"""

import math
import re
import sys
from collections import defaultdict
from collections.abc import Iterable

# หาบรรทัดแบบ "TIMING layer=L2_qr ms=12.4" (มีข้อความอื่นนำหน้าได้ เช่น prefix ของ docker)
LINE_RE = re.compile(r"TIMING layer=(\S+) ms=([0-9.]+)")
# บรรทัดเวลารวมจาก webhook ของแพรว: "slip_timing message_id=... verdict=passed total_ms=1234"
# = ตั้งแต่เริ่มทำงานกับรูปจนตอบลูกค้า → นับเป็นชั้นชื่อ "total" (ตัวเลขที่เทียบกับเป้า A1 ≤ 5 วินาที p95)
TOTAL_RE = re.compile(r"slip_timing .*total_ms=([0-9.]+)")


def parse(lines: Iterable[str]) -> dict[str, list[float]]:
    """อ่าน log ทีละบรรทัด → {ชื่อชั้น: [เวลา ms, ...]} (บรรทัด TIMING + slip_timing ของแพรว, บรรทัดอื่นข้าม)"""
    result: dict[str, list[float]] = defaultdict(list)  # ชั้นที่ยังไม่มีจะได้ list ว่างอัตโนมัติ
    for line in lines:
        m = LINE_RE.search(line)
        if m:
            result[m.group(1)].append(float(m.group(2)))
            continue
        t = TOTAL_RE.search(line)  # ไม่ใช่ TIMING ลองดูว่าเป็นเวลารวมของ webhook ไหม
        if t:
            result["total"].append(float(t.group(1)))
    return dict(result)


def percentile(values: list[float], p: float) -> float:
    """เปอร์เซ็นไทล์แบบ nearest-rank (วิธีที่อธิบายง่ายที่สุด)

    เรียงค่าจากน้อยไปมาก แล้วหยิบตัวที่ ceil(p/100 × n) เช่น n=20, p95 → ตัวที่ 19
    """
    if not values:
        raise ValueError("ไม่มีข้อมูล")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))  # อย่างน้อยตัวที่ 1
    return ordered[rank - 1]  # list เริ่มนับที่ 0


def markdown_table(timings: dict[str, list[float]]) -> str:
    """สร้างตาราง markdown เรียงตามชื่อชั้น (L1 → L7 แล้วค่อยตัวอื่น)"""
    rows = ["| ชั้น | n | p50 (ms) | p95 (ms) | max (ms) |", "|---|---|---|---|---|"]
    for layer in sorted(timings):
        values = timings[layer]
        rows.append(
            f"| {layer} | {len(values)} | {percentile(values, 50):.1f} | "
            f"{percentile(values, 95):.1f} | {max(values):.1f} |"
        )
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> None:
    """อ่านจากไฟล์ (ถ้าส่งชื่อไฟล์มา) หรือจาก stdin (ถ้าส่งผ่าน pipe)"""
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        with open(argv[0], encoding="utf-8", errors="replace") as f:
            timings = parse(f)
    else:
        timings = parse(sys.stdin)

    if not timings:
        print("ไม่เจอบรรทัด TIMING ใน log (ส่งสลิปผ่านระบบแล้วหรือยัง? ทุกชั้นครอบ timed() แล้วหรือยัง?)")
        return
    print(markdown_table(timings))


if __name__ == "__main__":
    main()
