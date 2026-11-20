# หน้าเว็บสรุปยอด (แอ๊น)

หน้าเว็บสำหรับแม่ค้าดูยอดรับเงินจากสลิปที่ระบบตรวจแล้ว เปิดที่ http://localhost:3000

- แท็บ **วันนี้ / เดือนนี้ / ปีนี้** + ปุ่ม ‹ › เลื่อนดูช่วงก่อนหน้า
- การ์ดยอดรับ (นับเฉพาะสลิป ✅) + จำนวน ✅ ผ่าน / ⚠️ รอตรวจ / ❌ ไม่ผ่าน
- กราฟแท่ง รายชั่วโมง (วัน) / รายวัน (เดือน) / รายเดือน (ปี)
- ตาราง **สลิปล่าสุด** 8 ใบ พร้อมเหตุผลที่ไม่ผ่าน
- ปุ่มกรองตารางสลิปล่าสุด ทั้งหมด / ✅ / ⚠️ / ❌ และปฏิทินยอดรายวันในแท็บเดือนนี้
- รีเฟรชเองทุก 15 วินาที → ตอน demo ส่งสลิปใน LINE แล้วรอดูบนจอได้เลย

ข้อมูลมาจาก API ของ backend (`backend/app/api/`):

| API | ใช้ทำอะไร |
|---|---|
| `GET /api/v1/reports/summary?mode=daily\|monthly\|yearly&date=YYYY-MM-DD` | ยอดรวม + กราฟ |
| `GET /api/v1/reports/recent?limit=8` | ตารางสลิปล่าสุด |

ลองเรียก API ตรงๆ ได้ที่ http://localhost:8000/docs

## รัน

```bash
docker compose up --build -d     # รันทุก service เบื้องหลัง
docker compose ps                # api ต้องขึ้น (healthy), frontend ต้อง Up
```

### ข้อมูลบนหน้าเว็บมาจากไหน

หน้าเว็บอ่าน**ตาราง `slips` ของวีเท่านั้น** ไม่มีโหมดข้อมูลปลอมใน API
สลิปเข้าตารางนี้ตามเส้นทางของทีม: ลูกค้าส่งสลิปใน LINE → webhook (แพรว) → `run_pipeline()` (บีม/ชิชา)
→ `verify_slip()` (วี) บันทึกลง `slips` → API ของแอ๊นอ่าน → หน้าเว็บ (รีเฟรชเองทุก 15 วินาที)

ก่อนระบบของเพื่อนต่อครบ ตาราง `slips` ยังว่าง → หน้าเว็บเป็น 0 (ถูกต้อง)
ถ้าอยากเห็นหน้าเว็บมีตัวเลขบนเครื่องตัวเอง ใส่แถวทดสอบ (ติดป้าย `DEMO-`) แล้ว**ลบก่อน demo จริงเสมอ**:

```bash
docker compose run --rm api python -m app.api.seed_demo           # ใส่แถวทดสอบ
docker compose run --rm api python -m app.api.seed_demo --clear   # ลบแถวทดสอบ เหลือแต่สลิปจริงจาก LINE
```

ไม่มี docker: ดับเบิลคลิก `run-local.bat` ที่โฟลเดอร์หลัก (ใช้ `.venv` + SQLite บนเครื่อง)

## Docker ติด: อาการ → วิธีแก้

| เห็นอะไร | สาเหตุ | แก้ |
|---|---|---|
| หน้าเว็บขึ้น **"อ่านฐานข้อมูลไม่ได้ (สร้างตารางแล้วหรือยัง?…"** | ยังไม่มีตาราง `slips` ในฐานข้อมูลของ docker | `docker compose run --rm api python -m app.api.seed_demo` (หรือ `python -m app.verify.db` ถ้าอยากได้ตารางเปล่า) |
| ยังขึ้น "อ่านฐานข้อมูลไม่ได้" ทั้งที่สร้างตารางแล้ว | ไฟล์ `.env` มี `DATABASE_URL=...@localhost...` (ค่าตอนรันบนเครื่องเอง) ใน container คำว่า localhost = ตัว container เอง ไม่ใช่ postgres | แก้เป็น `DATABASE_URL=postgresql://slipguard:slipguard@postgres:5432/slipguard` หรือลบบรรทัดนี้ทิ้ง แล้ว `docker compose up -d` |
| หน้าเว็บขึ้น **"ยังเชื่อมต่อ API ไม่ได้ (http://api:8000)"** | container api ไม่ขึ้น/พัง | `docker compose ps -a` ดูสถานะ แล้ว `docker compose logs api --tail 50` ดู error (มักเป็น import error จากโค้ดที่เพิ่ง merge) |
| `frontend` ไม่ยอมขึ้น ค้าง `Waiting` | frontend รอให้ api healthy ก่อน (`depends_on`) | แก้ api ให้ขึ้นก่อน (แถวบน) |
| frontend log: `Module not found` / `next: not found` | `node_modules` ใน container เป็นของเก่า (volume ค้าง) หลังแก้ `package.json` หรือ pull งานใหม่ | `docker compose up --build -V -d` (`-V` = สร้าง volume ของ node_modules ใหม่) |
| `port is already allocated` ที่ 3000/8000/5432 | มีโปรแกรมอื่นใช้ port อยู่ | ใส่ `FRONTEND_PORT=3001` / `API_PORT=8001` / `POSTGRES_PORT=5433` ใน `.env` |
| Windows: `context canceled` หลัง build ครั้งแรก | อาการของ Docker Desktop บน Windows | `docker compose up -d` อีกรอบ แล้ว `docker compose ps -a` |
| แก้ `page.tsx` แล้วหน้าเว็บไม่เปลี่ยน | ไฟล์จาก Windows ไม่ส่งสัญญาณเข้า container | ตั้ง `WATCHPACK_POLLING` ไว้แล้ว ถ้ายังไม่เปลี่ยน `docker compose restart frontend` |
| log วิ่งไม่หยุด `GET /healthz 200 OK` | healthcheck ปกติ ไม่ใช่ error | ใช้ `-d` แล้วดูสถานะด้วย `docker compose ps` |

ยังไม่หาย: ส่งผลของ `docker compose ps -a` + `docker compose logs api frontend --tail 50` ในกลุ่ม

## รันเทสต์

```bash
docker compose run --rm api pytest -q tests/test_reports.py tests/test_reports_db.py tests/test_metrics.py
docker compose run --rm frontend npm run build     # เช็กว่า build ผ่านแบบเดียวกับ CI
```

## วัดเวลาแต่ละชั้น (A6)

ทุกคนครอบโค้ดชั้นของตัวเองด้วย `timed()` (รายละเอียดใน `backend/app/metrics/timing.py`) แล้วหลังส่งสลิปทดสอบหลายใบ:

```bash
docker compose logs api --no-log-prefix | docker compose run --rm -T api python -m app.metrics.report
```

ได้ตาราง p50/p95 ต่อชั้น copy ไปใส่ slide A6 ได้เลย
