# วิธีทำงานร่วมกัน

## ใครดูแลส่วนไหน

| คน | GitHub | โฟลเดอร์ / ไฟล์ | ชื่อ branch ขึ้นต้นด้วย |
|---|---|---|---|
| แพรว | @muppygogo | `backend/app/line/` | `feature/line-` |
| บีม | @Saruchawiri | `backend/app/vision/` (precheck, qr, ocr), `backend/scripts/eval_vision.py`, `docker-compose.yml`, Dockerfile | `feature/vision-`, `feature/core-docker` |
| ชิชา | @pattarathidacharujitchamroen-bit | `backend/app/vision/` (layout, tamper), `datasets/`, `ml/` | `feature/vision-` |
| วี | @realwee | `backend/app/verify/`, `backend/app/core/contracts.py` | `feature/verify-`, `feature/core-contracts` |
| แอ๊น | @onctoberant | `backend/app/api/`, `frontend/`, `.github/workflows/` (CI) | `feature/api-`, `feature/liff-` |

- แก้เฉพาะส่วนของตัวเอง ถ้าจำเป็นต้องแก้ของคนอื่น ให้บอกเจ้าของก่อน
- `core/contracts.py` แก้ได้เมื่อ**ทุกคนตกลงกันแล้ว** วีเป็นคนแก้
- `backend/app/main.py` ใช้ร่วมกัน แก้ได้แค่เพิ่ม router ของตัวเอง แล้วบอกในกลุ่ม
- งานที่ไม่ใช่ฟีเจอร์ใช้ `chore/...` `fix/...` `docs/...`

## Branch

- `main` = branch หลักอันเดียว **ห้าม push ตรง** ทุกงานต้องผ่าน PR (ไม่มี `develop`)
- `feature/...` = งานของแต่ละคน แตกจาก `main` ล่าสุด

## ขั้นตอนทุกครั้งที่เริ่มงาน

```bash
git switch main
git pull
git switch -c feature/line-webhook        # ชื่อ branch ของงานนี้

# ... เขียนโค้ด ...
docker compose run --rm api pytest -q    # รันเทสต์ให้ผ่านก่อน

git add backend/app/line
git commit -m "feat(line): receive image message"
git push -u origin feature/line-webhook
```

แล้วเปิด Pull Request บน GitHub จาก branch ของตัวเอง → `main`

ถ้า PR ขึ้นว่า branch ล้าหลัง `main` หรือมี conflict:
```bash
git fetch
git merge origin/main      # แก้ conflict (ถ้ามี) แล้ว commit
git push
```

## รีวิวและ merge

- **คนรีวิวแบบวน:** แพรว → บีม → ชิชา → วี → แอ๊น → แพรว (แพรวรีวิวของบีม, บีมรีวิวของชิชา, …)
- merge ได้เมื่อ: คนรีวิวประจำ **Approve 1 คน + CI ผ่าน**
- ถ้าคนรีวิวประจำไม่ตอบภายใน 24 ชม. → ขอใครก็ได้ที่ไม่ใช่เจ้าของ PR รีวิวแทน
- **เจ้าของ PR เป็นคนกด merge เอง** คนรีวิวกดแค่ Approve
- ใช้ปุ่ม **"Create a merge commit"** เท่านั้น ไม่ใช้ Squash หรือ Rebase เพราะบาง branch แตกต่อจาก branch อื่น
- merge แล้วบอกในกลุ่ม แล้วลบ branch ได้ ถ้าไม่มี branch อื่นแตกต่อจากมัน
- ระหว่างรอรีวิว ทำงานอื่นบน branch ใหม่ต่อได้เลย ไม่ต้องรอ

## Commit message

`<type>(<ส่วน>): <ทำอะไร>` เช่น `feat(vision): read QR on slip`, `fix(api): wrong monthly total`

type ที่ใช้: `feat` `fix` `test` `docs` `chore`

## ห้าม

- ห้าม commit ไฟล์ `.env`, LINE channel secret / access token, API key
- ห้าม commit รูปสลิปจริง, `labels.csv` ตัวจริง, เลขบัญชีหรือชื่อคนจริง → เก็บใน drive ทีม (แชร์เฉพาะ 5 คน)
- ห้าม push ตรงเข้า `main`