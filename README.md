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

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000/docs
- หลังบ้าน: http://localhost:3000

## รันเทสต์ backend

```bash
cd backend
pip install -r requirements.txt
pytest
```

วิธีแบ่งงานและ push ดูที่ `CONTRIBUTING.md`
