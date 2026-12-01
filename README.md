## รายชื่อสมาชิก
1. นางสาว วริศรา ดิลกกาญจนมาลย์ 67102010173
2. นางสาว นิวีฟ้าค แวดือเระ 67102010518
3. นางสาว แพรวปภัสสร ว่องธนากิจ 67102010524
4. นางสาว ภัทรธิดา จารุจิตจำเริญ 67102010525
5. นางสาว ศรุชา วิริยะจิตต์ 67102010531

# SlipGuard

ระบบตรวจสลิปโอนเงินปลอมใน LINE OA + หลังบ้านสรุปรายรับ

## Dashboard Preview

หน้าสรุปยอดรายรับรายวัน รายเดือน และรายปี พร้อมแสดงสถานะการตรวจสอบสลิปและรายการธุรกรรมล่าสุด

![SlipGuard Dashboard](docs/images/dashboard.png)


## โครงสร้าง

```
backend/            FastAPI (Python)
  app/core/         ค่าตั้งค่า + type ที่ใช้ร่วมกัน (contracts.py)  → วีดูแล contracts
  app/line/         LINE webhook, ตอบข้อความ                    → แพรว (muppygogo)
  app/vision/       อ่านสลิป L1 precheck · L2 qr · L3 ocr         → บีม (Saruchawiri)
                    pipeline.py = run_pipeline() รวม L1–L5
                    L5 tamper (ร่องรอยตัดต่อ)                    → ชิชา
  app/verify/       ตัดสิน L6 ธนาคาร · L7 ซ้ำ/บัญชี/สลิปเก่า · DB  → วี (realwee)
  app/api/          API สรุปยอด                                → แอ๊น (onctoberant)
  scripts/          วัดผล L1–L3 (eval_vision.py) + ชุดสลิปจำลอง  → บีม
ml/l5/              โค้ดเทรน model L5                          → ชิชา
datasets/           README + ตัวอย่าง labels (ข้อมูลจริงอยู่ drive ทีม) → ชิชา
docs/               design.md (ภาพรวม) + design/<ส่วน>.md ของแต่ละคน
frontend/           Next.js หน้าสรุปยอด                         → แอ๊น
```

---

# เริ่มจากเครื่องเปล่า

ทำตามลำดับ 1 → 9 ได้ทั้งบน Windows และ macOS ไม่ต้องลง Python / Node เอง ทุกอย่างรันใน Docker

## 1. ติดตั้งโปรแกรม

| โปรแกรม | ใช้ทำอะไร | หมายเหตุ |
|---|---|---|
| [GitHub Desktop](https://desktop.github.com) (หรือ git) | ดึงโค้ด | |
| [Docker Desktop](https://www.docker.com/products/docker-desktop) | รันระบบทั้งหมด | Windows: ตอนติดตั้งติ๊ก **Use WSL 2** แล้ว restart เครื่อง · macOS: เลือกตามชิป (Apple / Intel) |

เปิด Docker Desktop แล้วรอจนมุมซ้ายล่างขึ้น **Engine running** (สีเขียว)
ถ้าขึ้นว่า WSL ไม่พร้อม: คลิกขวาปุ่ม Start → Terminal (Admin) → `wsl --install` → restart

## 2. ดึงโค้ด

> repo เป็น **private**: ต้องได้รับคำเชิญเข้า repo (กด Accept ในอีเมล/หน้า GitHub ก่อน) และล็อกอินบัญชี GitHub ใน GitHub Desktop (**File → Options → Accounts**) ไม่งั้น clone จะขึ้น `Repository not found`

GitHub Desktop: **File → Clone repository → URL** ใส่ `https://github.com/realwee/ProjectCP463` → Clone
หรือ terminal:

```bash
git clone https://github.com/realwee/ProjectCP463.git
cd ProjectCP463
```

เปิด terminal ที่โฟลเดอร์ repo: GitHub Desktop → **Repository → Open in Command Prompt** (macOS: Open in Terminal)

## 3. รันระบบ

```bash
docker compose up --build
```

- ครั้งแรกใช้เวลา 5–15 นาที (โหลด Postgres, Redis, Python, Node, Tesseract)
- พร้อมเมื่อเห็น `api-1 | ... Application startup complete.` และ `frontend-1 | ... Ready`
- ไม่ต้องมีไฟล์ `.env` ก็รันได้ (ใช้ค่า default สำหรับเครื่อง dev)
- **log วิ่งไม่หยุดเป็นเรื่องปกติ** (healthcheck พิมพ์ `GET /healthz 200 OK` ทุกไม่กี่วินาที) ไม่ต้องรอให้หยุด ไปข้อ 4 ได้เลย · หรือรันแบบเบื้องหลัง `docker compose up --build -d` แล้วดูสถานะด้วย `docker compose ps` (ขึ้น `healthy` = พร้อม)

## 4. เช็กว่าใช้ได้

| เปิด | ต้องเห็น |
|---|---|
| http://localhost:8000/healthz | `{"status":"ok"}` |
| http://localhost:3000 | หัวข้อ SlipGuard + "ยอดวันนี้ ... บาท" |
| http://localhost:8000/docs | หน้ารายการ API |

## 5. รันเทสต์

เปิด terminal อีกหน้าต่าง**ที่โฟลเดอร์ repo** (GitHub Desktop → **Repository → Open in Command Prompt** แบบเดียวกับข้อ 2) ระบบยังรันอยู่ก็ได้:

```bash
docker compose run --rm api pytest -q
```

ต้องผ่านทั้งหมด (`... passed`) ถ้ารัน pytest นอก docker เทสต์ที่ต้องใช้ Tesseract จะขึ้น `skipped` เป็นเรื่องปกติ

## 6. ตั้งค่า `.env` (LINE / Slip API)

ข้อ 1–5 ไม่ต้องใช้ ข้อ 7 ขึ้นไปต้องใช้

```bash
cp .env.example .env        # Windows (cmd): copy .env.example .env
```

แล้วเปิด `.env` ใส่ค่า (ขอค่าจริงจากเพื่อนในทีมทางแชตส่วนตัว **ห้าม commit `.env`**):

| ตัวแปร | ได้จากไหน |
|---|---|
| `LINE_CHANNEL_SECRET`, `LINE_CHANNEL_ACCESS_TOKEN` | [LINE Developers Console](https://developers.line.biz/console/) → Provider ของทีม → channel **Messaging API** ทดสอบ · แท็บ **Basic settings** → `Channel secret` · แท็บ **Messaging API** → `Channel access token (long-lived)` กด Issue · **ไม่ใส่ secret = webhook ตอบ 400 ทุกครั้ง** (fail closed) · ขั้นตอนเต็มดูข้อ 7 |
| `SLIP_API_URL`, `SLIP_API_KEY` | API ตรวจสลิป (L6): `SLIP_API_URL=https://api.easyslip.com/v2/verify/bank`, `SLIP_API_KEY=<key>` · **ไม่ใส่ = ระบบไม่ให้ ✅ เลย (สูงสุด ⚠️)** |
| `SHOP_ID`, `SHOP_NAME` | ร้านทดสอบ (`SHOP_ID=shop-1`) |
| `SHOP_LINE_DESTINATION` | bot user ID ของ OA (ขึ้นต้น `U` ยาว 33 ตัว) ใช้หาร้านจาก webhook |
| `SHOP_RECEIVER_ACCOUNT`, `SHOP_PROMPTPAY_ID` | บัญชี/พร้อมเพย์รับเงินตอน demo (ใช้เช็กว่าโอนเข้าบัญชีร้านจริง) · ไม่ใส่ทั้งคู่ = ⚠️ "ร้านยังไม่ได้ตั้งบัญชีรับเงิน" |
| `SHOP_RECEIVER_NAME` | ชื่อบัญชีรับเงินของร้าน (ไม่บังคับ · เก็บลงฐานข้อมูล การเช็กบัญชีผู้รับใช้เลขบัญชี/พร้อมเพย์ด้านบน) |
| `SHOP_MERCHANT_USER_ID` | LINE userId ของแม่ค้า (รับแจ้งเตือนสลิป ⚠️/❌) |
| `TAMPER_MODEL_PATH` | model L5 ของชิชา: `/app/app/vision/models/l5_tamper.onnx` (ใส่ไว้ใน `.env.example` แล้ว copy มาก็ได้เลย) · **ไม่ใส่ = L5 ใช้ ELA baseline แทน model โดยไม่มี error** |
| `POSTGRES_PORT`, `API_PORT`, `FRONTEND_PORT` | ไม่ต้องใส่ ยกเว้น port ชน (ดู "รันไม่ขึ้น") |

**model L5 (`.onnx`) อยู่ใน git แล้ว** ที่ `backend/app/vision/models/l5_tamper.onnx` (ทีมตกลง 19 พ.ย.: model ≤ 20 MB commit ได้ จะได้รันจากเครื่องเปล่าได้เลย)
โฟลเดอร์ `backend/` ถูก mount เข้า container เป็น `/app` → ใน container ไฟล์อยู่ที่ `/app/app/vision/models/l5_tamper.onnx` ไม่ต้องแก้ `docker-compose.yml`
`default_model()` ไม่หาไฟล์เอง ต้องตั้ง `TAMPER_MODEL_PATH` เสมอ · เช็กว่าโหลด model ได้จริง (ต้องขึ้น `model OK`):

```bash
docker compose run --rm api python -c "from app.vision.tamper import default_model; print('model OK' if default_model() else 'ไม่มี model → ใช้ ELA')"
```

แก้ `.env` แล้วต้องสร้าง container ใหม่ให้อ่านค่าใหม่:

```bash
docker compose up -d --force-recreate api
```

ใส่ร้านลงฐานข้อมูล (หลังตั้งค่า `SHOP_*` · รันซ้ำได้ ไม่สร้างแถวซ้ำ):

```bash
docker compose run --rm api python -m app.verify.seed_shop
```

## 7. เชื่อม LINE OA ทดสอบ

LINE ต้องส่ง webhook มาที่เครื่องเราได้ → ใช้ **cloudflared quick tunnel** (ฟรี ไม่ต้องสมัคร · เหตุผลอยู่ `docs/design/line.md` ข้อ 2) · ทำครบข้อ 6 ก่อน และ `docker compose up -d` ให้ api ทำงานอยู่

1. **ใส่ key LINE ใน `.env`** (`LINE_CHANNEL_SECRET`, `LINE_CHANNEL_ACCESS_TOKEN` ตามตารางข้อ 6) แล้ว `docker compose up -d --force-recreate api`
2. **หา bot user ID ของ OA** (ใส่ `SHOP_LINE_DESTINATION`) — ใช้ token จากข้อ 1:
   ```bash
   curl -H "Authorization: Bearer <LINE_CHANNEL_ACCESS_TOKEN>" https://api.line.me/v2/bot/info
   ```
   เอาค่า `"userId"` (ขึ้นต้น `U`) ใส่ `.env` · ส่วน `SHOP_MERCHANT_USER_ID` = userId ของบัญชี LINE แม่ค้า (ถ้าแม่ค้าคือคนสร้าง channel ดูได้ที่ Basic settings → `Your user ID`)
3. ใส่ร้านลงฐานข้อมูลใหม่หลังแก้ `.env`: `docker compose up -d --force-recreate api` แล้ว `docker compose run --rm api python -m app.verify.seed_shop`
4. **เปิด tunnel** (หน้าต่างใหม่ · [ติดตั้ง cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) ก่อน · Windows: `winget install --id Cloudflare.cloudflared`):
   ```bash
   cloudflared tunnel --url http://localhost:8000
   ```
   จด URL ที่ขึ้น `https://<สุ่ม>.trycloudflare.com` · **ห้ามปิดหน้าต่างนี้** (ปิด = LINE ส่งไม่ถึง)
5. **ตั้ง Webhook** ที่แท็บ Messaging API → Webhook URL = `https://<สุ่ม>.trycloudflare.com/webhooks/line` (**ต้องต่อท้าย `/webhooks/line`**) → Update → **Verify** ต้องขึ้น Success → เปิด **Use webhook**
6. LINE OA Manager → ตั้งค่าการตอบกลับ → **ปิดข้อความตอบกลับอัตโนมัติ** (ไม่งั้น OA ตอบข้อความสำเร็จรูปซ้อนกับของระบบ)
7. (แม่ค้า) ตั้งเมนู "ยอดวันนี้ / เดือนนี้ / ปีนี้" ให้แม่ค้าเห็นคนเดียว: `docker compose run --rm api python scripts/setup_merchant_menu.py`
8. **ทดสอบ:** สแกน QR เพิ่มเพื่อน OA (แท็บ Messaging API) → ส่งรูปสลิป → ต้องได้ข้อความ ✅ / ⚠️ / ❌ พร้อมเหตุผลภายในไม่กี่วินาที · ถ้า ⚠️/❌ แม่ค้าได้แจ้งเตือน · แม่ค้ากดเมนู "ยอดวันนี้" ต้องได้ยอด · ดู log: `docker compose logs -f api`

| อาการ | สาเหตุ / แก้ |
|---|---|
| Verify ได้ **404** | ลืมต่อท้าย `/webhooks/line` |
| Verify ได้ **400** | `LINE_CHANNEL_SECRET` ผิดหรือไม่ได้ใส่ → แก้ `.env` แล้ว `--force-recreate api` |
| ส่งรูปแล้วเงียบ log ขึ้น `unknown shop: destination=U...` | `SHOP_LINE_DESTINATION` ไม่ตรง → ใส่ค่าที่ log บอก แล้วทำข้อ 3 ใหม่ |
| ส่งรูปแล้วเงียบ log ไม่ขึ้นอะไรเลย | tunnel ปิด/URL เปลี่ยน (เปิด cloudflared ใหม่ได้ URL ใหม่ทุกครั้ง → ตั้ง Webhook ข้อ 5 ใหม่) |
| สลิปจริงได้ ⚠️ "ยังยืนยันกับธนาคารไม่ได้" ทุกใบ | ไม่ได้ใส่ `SLIP_API_KEY` → ถูกต้องตามกฎ "ไม่มีธนาคารยืนยัน ห้าม ✅" |
| ใบแรกช้า ~5–6 วินาที | cold start (โหลด model/tesseract ครั้งแรก) · ส่งสลิปอุ่นเครื่อง 1 ใบก่อน demo |

## 8. วัดผล L1 เช็กรูป / L2 QR / L3 OCR

**ลองก่อนด้วยชุดสลิปจำลอง** (ไม่ต้องมีสลิปจริง ใช้เวลาประมาณ 1 นาที):

```bash
docker compose run --rm api python scripts/make_sample_dataset.py
docker compose run --rm api python scripts/eval_vision.py --labels eval_out/sample_dataset/labels.csv --images eval_out/sample_dataset/images
```

ได้ตารางผลใน `backend/eval_out/summary.md` · ⚠️ **ตัวเลขจากชุดจำลองห้ามใส่รายงาน** สลิปจำลองสะอาดกว่าของจริงมาก ใช้แค่เช็กว่าระบบทำงานครบวง

**วัดจริง** ต้องมีชุดสลิปของทีม (อยู่ใน drive ทีม **ไม่อยู่ใน git** เพราะเป็นสลิปของคนจริง):

```
<โฟลเดอร์ชุดข้อมูล>/
  labels.csv
  images/
    kbank_001.jpg
    ...
```

รูปแบบ `labels.csv` ดูหัวไฟล์ `backend/scripts/eval_vision.py`

```bash
# ระหว่างพัฒนา: ดูผลบน val (ค่าเริ่มต้น)
docker compose run --rm -v "<โฟลเดอร์ชุดข้อมูล>:/data" api python scripts/eval_vision.py --labels /data/labels.csv --images /data/images

# ครั้งสุดท้ายสำหรับรายงาน: test (ต้องใส่ --final)
docker compose run --rm -v "<โฟลเดอร์ชุดข้อมูล>:/data" api python scripts/eval_vision.py --labels /data/labels.csv --images /data/images --split test --final
```

- Windows ตัวอย่าง path: `-v "G:\My Drive\SlipGuard\dataset:/data"`
- รูปอยู่ในโฟลเดอร์ย่อยได้ (เช่นชุดใน drive ทีม: `labels_all.csv` + `Real/` + `Fake/`) สคริปต์หาจากชื่อไฟล์ให้เอง → ชี้ `--images` ไปที่โฟลเดอร์บนสุด: `--labels /data/labels_all.csv --images /data`
- ผลอยู่ที่ `backend/eval_out/summary.md` (ตารางแยกธนาคาร + เวลาต่อรูป) และ `per_image.csv` (รายรูป)
- `eval_out/` อยู่ใน `.gitignore` แล้ว **ห้าม commit** เพราะมีเลขอ้างอิงและยอดเงินของคนจริง
- กัน leakage: ปรับกฎ OCR โดยดูแค่ train / val ใช้ `--split test --final` ครั้งเดียวตอนทำรายงาน


## 9. เทรน model L5 (ตรวจร่องรอยตัดต่อ) ซ้ำเอง

> ไม่ต้องทำเพื่อรันระบบ — model ที่เทรนแล้วอยู่ที่ `backend/app/vision/models/l5_tamper.onnx` แล้ว · ขั้นนี้สำหรับคนที่อยากเทรนใหม่ให้ได้ผลเดิม
> รันบนเครื่องตัวเอง (ไม่ใช่ใน docker) · ใช้ CPU ได้ ไม่ต้องมี GPU · รายละเอียดการออกแบบและผล: `docs/design/tamper.md`

**9.1 เตรียมข้อมูล (ไม่อยู่ใน git)**
ดาวน์โหลดโฟลเดอร์ชุดข้อมูลจาก drive ทีม มาไว้**นอกโฟลเดอร์ repo** เช่น `~/slipdata/` ข้างในมี
```
slipdata/
├── labels_all.csv     # 443 แถว: file,bank,trans_ref,amount,datetime,split,is_fake,fake_type,source_file
├── Real/              # สลิปจริง 141 รูป
├── Fake/              # สลิปปลอมทำมือ 20 รูป
└── FakeGen/           # สลิปปลอมจากสคริปต์ 282 รูป (backend/scripts/make_fake_slips.py)
```
คอลัมน์ `file` เป็นชื่อไฟล์อย่างเดียว สคริปต์หารูปในโฟลเดอร์ย่อยเอง (ชื่อซ้ำกันในหลายโฟลเดอร์ = หยุด)

**9.2 ติดตั้ง**
```
cd ml/l5
python3 -m pip install -r requirements.txt
```

**9.3 ตั้ง config** — copy `config.yaml` เป็นไฟล์ของตัวเอง (เช่น `my.yaml` · ไม่ต้อง commit) แล้วแก้ 3 บรรทัด
```yaml
data:
  labels: /Users/<ชื่อ>/slipdata/labels_all.csv
  images: /Users/<ชื่อ>/slipdata
out_dir: /Users/<ชื่อ>/slipdata/runs     # อย่าใช้ /tmp (macOS ล้างตอนรีสตาร์ต)
```
ค่าอื่นใช้ตามเดิม: `input_size [448, 224]`, `epochs 30`, `batch_size 16`, `lr 0.0005`, `weight_decay 0.0001`,
`seeds [0, 1, 2]`, `max_fpr 0.03`, `resave_real_quality 92` (เพิ่มสลิปจริงบันทึก JPEG ซ้ำเป็นตัวควบคุม)

**9.4 รันตามลำดับ (จากโฟลเดอร์ `ml/l5/`)**

| ขั้น | คำสั่ง | ได้อะไร | เวลา* |
|---|---|---|---|
| เทสต์โค้ด | `python3 -m pytest tests -q` | 11 passed | ~2 วินาที |
| baseline ELA | `python3 ela_baseline.py --config my.yaml` | threshold ELA จาก train + ผลบน val → `<out_dir>/ela_baseline.json` | ~14 วินาที |
| ablation | `python3 ablation.py --config my.yaml` | เทรน RGB/ELA × seed 0,1,2 → `<out_dir>/<input>_seed<seed>/` (`best.pt`, `metrics.json`, `history.csv`) + ตารางสรุป mean ± sd + รอบที่แนะนำให้ export | ~3.0 ชม. (177 นาที) |
| เทรนรอบเดียว | `python3 train.py --config my.yaml --input ela --seed 2` | `<out_dir>/ela_seed2/best.pt` | ~30 นาที |
| export | `python3 export_onnx.py --run <out_dir>/ela_seed2 --out ../../backend/app/vision/models/l5_tamper.onnx` | ไฟล์ ONNX 6.09 MB + ฝัง threshold/ขนาดรูปใน metadata + เช็กว่าตรงกับ PyTorch | < 1 นาที |
| test (ครั้งเดียว) | `python3 evaluate_test.py --config my.yaml --model ../../backend/app/vision/models/l5_tamper.onnx --final` | `test_report.md` + `test_errors.csv` · สร้างไฟล์ล็อก `TEST_DONE.json` รันซ้ำไม่ได้ (ต้องใส่ `--rerun-reason`) | ~10 วินาที |

\* วัดบน Apple M2 (MacBook Air), RAM 8 GB, ไม่ใช้ GPU

**9.5 ผลที่ควรได้**

val (mean ± sd, 3 seeds):

| | AUC | จับปลอมได้ @ FPR ≤ 3% |
|---|---|---|
| ELA baseline (ไม่เทรน) | — | 0/34 |
| CNN + RGB | 0.939 ± 0.024 | 0.814 ± 0.045 |
| CNN + ELA | 0.960 ± 0.013 | 0.853 ± 0.078 |

test (`ela_seed2`, รันครั้งเดียว): จับปลอม 31/36 = 86% · สลิปจริงเตือนผิด 0/18 · สลิปจริงบันทึกซ้ำเตือนผิด 7/18 · ELA baseline 0/36

seed เดียวกัน + CPU → ได้ผลเดิม (ต่างเล็กน้อยได้ถ้าเครื่อง/เวอร์ชัน PyTorch ต่างกัน)

**9.6 ใช้ model ในระบบ**
- `.env` ต้องมีบรรทัด `TAMPER_MODEL_PATH=/app/app/vision/models/l5_tamper.onnx` (ดู `.env.example`) แล้ว `docker compose up -d --build`
- ไม่ได้ตั้ง → L5 ใช้ ELA (log บอก "ไม่ได้ตั้ง TAMPER_MODEL_PATH") · ตั้งแล้วโหลดไม่ได้ → log warning แล้วใช้ ELA (ไม่ล่ม)
- เช็กว่าใช้ model จริง: ดู log ของ api ต้องมี `L5: ใช้ model ...`

**ห้าม commit:** รูปสลิป, `labels_all.csv`, `runs/` (ผลเทรน/test), config ที่มี path ของเครื่องตัวเอง

## ใช้งานประจำวัน

- เปิดระบบแบบเบื้องหลัง: `docker compose up -d` · ดู log: `docker compose logs -f api`
- หยุด: `Ctrl+C` แล้ว `docker compose down` (ข้อมูลใน DB ยังอยู่ ถ้าอยากล้าง DB ใช้ `docker compose down -v`)
- แก้โค้ดใน `backend/` หรือ `frontend/` แล้ว reload เองอัตโนมัติ ไม่ต้อง build ใหม่
- ต้อง build ใหม่ (`docker compose up --build`) เมื่อแก้ `requirements.txt`, `Dockerfile` หรือ `package.json` (รวมถึงตอน pull ของคนอื่นที่แก้ไฟล์เหล่านี้ เช่น L5 เพิ่ม `onnxruntime`) · อาการ: `ModuleNotFoundError` ตอนรัน
- ถ้าแก้ `package.json` แล้วยังหา package ไม่เจอ ใช้ `docker compose up --build -V`

## รันไม่ขึ้น

| อาการ | แก้ |
|---|---|
| `port is already allocated` / `5432` ชน | เครื่องมี Postgres อยู่แล้ว ใส่ `POSTGRES_PORT=5433` ใน `.env` (ทำนองเดียวกัน `API_PORT`, `FRONTEND_PORT`) |
| `env_file ... must be a string` / `required` ไม่รู้จัก | Docker Compose เก่าเกิน อัปเดต Docker Desktop |
| `Cannot connect to the Docker daemon` / `error during connect` | ยังไม่ได้เปิด Docker Desktop หรือยังไม่ขึ้น Engine running |
| build เสร็จแล้วขึ้น `context canceled` / เปิดลิงก์ไม่ได้ | container สร้างแล้วแต่ยังไม่ start (เจอบ่อยครั้งแรก) รัน `docker compose up -d` แล้วเช็กด้วย `docker compose ps -a` |
| แก้โค้ดแล้วไม่ reload | ดู log ว่ามี error ไหม ถ้าไม่มี ลอง `docker compose restart api` |
| หน้าเว็บขึ้น "ยังเชื่อมต่อ API ไม่ได้" | เปิด http://localhost:8000/healthz ดูว่า API ขึ้นไหม แล้วดู `docker compose logs api` |
| clone แล้วขึ้น `Repository not found` | repo เป็น private Git ไม่รู้ว่าเป็นบัญชีไหน → `git clone https://<username>@github.com/realwee/ProjectCP463.git` หรือลบ `git:https://github.com` ใน Windows Credential Manager แล้วลองใหม่ |
| `OCR ใช้งานไม่ได้` ตอนรัน eval | รันนอก docker แต่เครื่องไม่มี Tesseract ภาษาไทย → รันผ่าน `docker compose run` ตามข้อ 8 |

## รันเทสต์ backend นอก docker (ไม่บังคับ)

```bash
cd backend
pip install -r requirements.txt
pytest
```

วิธีแบ่งงานและ push ดูที่ `CONTRIBUTING.md`
