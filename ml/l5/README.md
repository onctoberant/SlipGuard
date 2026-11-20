# 9. วิธีเทรน model L5 (ตรวจร่องรอยการตัดต่อ)

> ส่วนนี้ร่างไว้สำหรับ README หลักข้อ 9 — คัดลอกไปรวมตอนทำ README ฉบับส่ง

L5 มี 2 ระดับ: **ELA baseline** (กฎ ไม่ต้องเทรน ใช้ได้เลย) และ **MobileNetV3-Small** (เทรนจากสลิปของทีม)
โค้ดเทรนอยู่ใน `ml/l5/` ส่วนที่รันจริงอยู่ใน `backend/app/vision/tamper.py` (ใช้ไฟล์ `.onnx` ไม่ต้องลง PyTorch)

## 9.1 เตรียมข้อมูล (ข้อมูลอยู่ใน Google Drive ทีมเท่านั้น)

1. รวม labels และแบ่ง split (ทำครั้งเดียว ผลเก็บใน Drive):
   ```bash
   cd backend
   python scripts/split_dataset.py --locked <Drive>/labels_sprint1.csv --new <Drive>/labels_new_real.csv --out <Drive>/Real
   ```
   - ชุด 20+20 แรก (Sprint 1) อยู่ `train` ทั้งหมด · สลิปจริงล็อตใหม่แบ่ง 70/15/15 ตามสลิปต้นฉบับ (seed 463)
   - ส่ง `real_split_for_praew.csv` ให้แพรว: สลิปปลอมต้องอยู่ split เดียวกับต้นฉบับ
   - เพิ่มข้อมูลภายหลังใช้ `--locked-keep <Drive>/Real/labels_all.csv --new <ล็อตใหม่>` (split เดิมไม่เปลี่ยน)
2. แก้ `ml/l5/config.yaml` ให้ `data.labels` / `data.images` ชี้ไปที่โฟลเดอร์ Drive ที่ sync ลงเครื่อง
   **ห้าม copy รูปหรือ CSV เข้า repo** (`ml/.gitignore` กันไว้อีกชั้น แต่ห้ามพึ่งมันอย่างเดียว)

## 9.2 ติดตั้ง

```bash
cd ml/l5
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

เทรนบน CPU ได้ (ชุดหลักร้อยรูป ~ไม่กี่นาทีต่อรอบ) ไม่จำเป็นต้องมี GPU

## 9.3 ขั้นตอน (ตามลำดับ)

| ขั้น | คำสั่ง | ใช้ split | ได้อะไร |
|---|---|---|---|
| 1. baseline | `python ela_baseline.py` | train เลือก threshold, val รายงาน | ค่า `ELA_THRESHOLD` ที่แนะนำ |
| 2. ablation | `python ablation.py` | train เทรน, val เลือก | ตาราง RGB vs ELA × 3 seeds (`runs/ablation.md`) + รอบที่ดีที่สุด |
| 3. export | `python export_onnx.py --run runs/<รอบที่ดีที่สุด> --out runs/l5_tamper.onnx` | – | ไฟล์ `.onnx` + ตรวจผลตรงกับ PyTorch |
| 4. test (ครั้งเดียว) | `python evaluate_test.py --model runs/l5_tamper.onnx --final` | **test** | `runs/test_report.md`, `runs/test_errors.csv` |

เทรนรอบเดียวแบบเจาะจง: `python train.py --input ela --seed 0`

## 9.4 กติกากัน leakage (สำคัญ)

- เทรนบน `train` เท่านั้น · เลือก epoch / threshold / input mode / รอบที่จะ export จาก `val` เท่านั้น
- `test` ใช้ครั้งเดียวตอนจบผ่าน `evaluate_test.py --final` สคริปต์จะสร้าง `runs/TEST_DONE.json` แล้วไม่ยอมรันซ้ำ
  (ถ้าจำเป็นต้องรันซ้ำ ต้องใส่ `--rerun-reason` และเหตุผลจะติดอยู่ในรายงาน)
- ห้ามดูผล test แล้วกลับไปแก้ threshold / config แล้วรันใหม่
- threshold เลือกให้ **สลิปจริงโดนเตือนผิด ≤ 3% บน val** (`max_fpr: 0.03`)

## 9.5 นำไปใช้ใน backend

1. copy `runs/l5_tamper.onnx` ไปไว้ที่ `backend/app/vision/models/l5_tamper.onnx` แล้ว **commit** (ทีมตกลง 19 พ.ย.: model ≤ 20 MB commit ได้ จะได้รันจากเครื่องเปล่าได้เลย · ไฟล์นี้ 6.1 MB)
   - `ml/.gitignore` กัน `*.onnx` เฉพาะใน `ml/` (ไฟล์ใน `runs/`) ไม่กระทบ `backend/`
2. ตั้ง `TAMPER_MODEL_PATH=/app/app/vision/models/l5_tamper.onnx` ใน `.env` (มีใน `.env.example` แล้ว) · `onnxruntime` อยู่ใน `backend/requirements.txt` แล้ว
   - เทสต์ไม่ใช้ model จริง: `backend/tests/conftest.py` ล้าง env นี้ก่อนทุกเทสต์
3. ไม่ตั้ง / โหลดไม่ได้ → `check_tamper()` ใช้ ELA baseline อัตโนมัติ (ระบบไม่พัง)
4. **กฎทีม:** ถ้าผลบน val ยังไม่ผ่านเป้า "ผิดรวม ≤ 3%" risk ของ L5 สูงสุด 40 (⚠️) — คุมด้วย `MAX_RISK` ใน `tamper.py`

## 9.6 ไฟล์ใน ml/l5

| ไฟล์ | ทำอะไร |
|---|---|
| `config.yaml` | ค่าตั้งทั้งหมด (path ข้อมูล, ขนาดรูป, epoch, seeds, max_fpr) |
| `common.py` | อ่าน labels, เตรียมรูป (ใช้ `ela_image` ของ backend), ตัววัด, เลือก threshold |
| `train.py` | เทรน 1 รอบ (1 input × 1 seed) |
| `ablation.py` | เทรนทุก input × ทุก seed แล้วสรุปตาราง |
| `ela_baseline.py` | จูน threshold ของ ELA baseline |
| `export_onnx.py` | `.pt` → `.onnx` + metadata + ตรวจผลตรงกัน |
| `evaluate_test.py` | วัดบน test ครั้งเดียว ผ่าน `check_tamper()` ตัวจริง |
