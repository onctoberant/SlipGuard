# SlipGuard

ระบบตรวจสลิปโอนเงินปลอมใน LINE OA + หลังบ้านสรุปรายรับ

## โครงสร้าง

```
backend/            FastAPI (Python)
  app/core/         ค่าตั้งค่า + type ที่ใช้ร่วมกัน   → คน A
  app/line/         LINE webhook, ตอบข้อความ          → คน B
  app/vision/       ตรวจภาพสลิป L1–L5                 → คน C
  app/verify/       ตรวจธุรกรรม L6–L7 + Fraud Score    → คน D
  app/api/          API สรุปยอดสำหรับหลังบ้าน          → คน D
frontend/           Next.js หลังบ้าน + LIFF             → คน E
```

## รัน

ต้องมี Docker Desktop (Compose 2.24 ขึ้นไป) และเปิดค้างไว้

```bash
docker compose up --build
```

- API: http://localhost:8000/docs
- หลังบ้าน: http://localhost:3000
- หยุด: `Ctrl+C` แล้ว `docker compose down` (ข้อมูลใน DB ยังอยู่ ถ้าอยากล้าง DB ใช้ `docker compose down -v`)

ไม่ต้องมีไฟล์ `.env` ก็รันได้ ถ้าจะใส่ LINE token / Slip API key หรือเปลี่ยน port ให้สร้าง `.env` ก่อน (ห้าม commit):

```bash
cp .env.example .env        # Windows (cmd): copy .env.example .env
```

แก้โค้ดใน `backend/` หรือ `frontend/` แล้ว reload เองอัตโนมัติ ไม่ต้อง build ใหม่
ต้อง build ใหม่ (`docker compose up --build`) เมื่อแก้ `requirements.txt` หรือ `package.json`
ถ้าแก้ `package.json` แล้วยังหา package ไม่เจอ ใช้ `docker compose up --build -V`

### รันไม่ขึ้น

| อาการ | แก้ |
|---|---|
| `port is already allocated` / `5432` ชน | เครื่องมี Postgres อยู่แล้ว ใส่ `POSTGRES_PORT=5433` ใน `.env` (ทำนองเดียวกัน `API_PORT`, `FRONTEND_PORT`) |
| `env_file ... must be a string` / `required` ไม่รู้จัก | Docker Compose เก่าเกิน อัปเดต Docker Desktop |
| `Cannot connect to the Docker daemon` | ยังไม่ได้เปิด Docker Desktop |
| แก้โค้ดแล้วไม่ reload | ดู log ว่ามี error ไหม ถ้าไม่มี ลอง `docker compose restart api` |
| หน้าเว็บขึ้น "ยังเชื่อมต่อ API ไม่ได้" | เปิด http://localhost:8000/healthz ดูว่า API ขึ้นไหม แล้วดู `docker compose logs api` |

## รันเทสต์ backend

ใน docker (ไม่ต้องลง Python เอง):

```bash
docker compose run --rm api pytest -q
```

หรือบนเครื่อง:

```bash
cd backend
pip install -r requirements.txt
pytest
```

วิธีแบ่งงานและ push ดูที่ `CONTRIBUTING.md`
