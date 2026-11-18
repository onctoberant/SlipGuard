# วิธีทำงานร่วมกัน

## ใครดูแลส่วนไหน

| คน | โฟลเดอร์ | ชื่อ branch ขึ้นต้นด้วย |
|---|---|---|
| A | `backend/app/core/`, `backend/app/main.py`, `docker-compose.yml`, `.github/` | `feature/core-` |
| B | `backend/app/line/` | `feature/line-` |
| C | `backend/app/vision/` | `feature/vision-` |
| D | `backend/app/verify/`, `backend/app/api/` | `feature/verify-`, `feature/api-` |
| E | `frontend/` | `feature/dashboard-` |

แก้เฉพาะโฟลเดอร์ของตัวเอง ถ้าต้องแก้ `core/contracts.py` หรือ `main.py` ให้บอกคน A ก่อน

## Branch

- `main` = โค้ดที่ใช้งานจริง ห้าม push ตรง
- `develop` = รวมงานทุกคน ห้าม push ตรง
- `feature/...` = งานของแต่ละคน แตกจาก `develop`

## ขั้นตอนทุกครั้งที่เริ่มงาน

```bash
git switch develop
git pull origin develop
git switch -c feature/line-webhook        # ชื่อ branch ของงานนี้

# ... เขียนโค้ด ...
git add backend/app/line
git commit -m "feat(line): receive image message"

git pull --rebase origin develop          # เอางานล่าสุดของคนอื่นมาก่อน
git push -u origin feature/line-webhook
```

แล้วเปิด Pull Request บน GitHub จาก branch ของตัวเอง → `develop` รอคนรีวิวกด approve แล้วค่อย merge

## Commit message

`<type>(<ส่วน>): <ทำอะไร>` เช่น `feat(vision): read QR on slip`, `fix(api): wrong monthly total`

type ที่ใช้: `feat` `fix` `test` `docs` `chore`

## ห้าม

- ห้าม commit ไฟล์ `.env`, token ของ LINE, API key
- ห้าม commit รูปสลิปจริงของลูกค้า
