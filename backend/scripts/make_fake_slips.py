"""สร้างสลิปปลอมจากสลิปจริง 4 แบบ ให้ชิชาใช้เทรน/วัดผล L5 (แพรวเขียน)

แบบที่ทำ (ชื่อตรงกับ fake_type ทางการของชิชา):
- edit_amount : หาตัวเลขยอดเงินบนรูปด้วย tesseract แล้วระบายทับ เขียนยอดใหม่ลงไป (QR เดิม)
- edit_qr     : แก้เลขอ้างอิงใน QR 1 ตัวอักษร แล้ววาด QR ใหม่ทับที่เดิม
                **ไม่คำนวณ CRC ใหม่** → L2 ของบีมต้องได้ bad_checksum
- copy_move   : ก๊อปชิ้นส่วนในรูปเดียวกันไปแปะอีกที่
- splice      : ตัดชิ้นส่วนจากสลิปจริงใบอื่น (split เดียวกันเท่านั้น) มาแปะ

กติกากัน leakage:
- สลิปปลอมได้ split เดียวกับสลิปต้นฉบับเสมอ (source_file)
- splice เอาชิ้นส่วนจากสลิปที่อยู่ split เดียวกันเท่านั้น
- บันทึกเป็นนามสกุลเดียวกับต้นฉบับ (jpg → jpg, png → png)

ใช้ (ใน docker เพราะต้องมี tesseract):
    docker compose run --rm -v "<โฟลเดอร์ข้อมูลในเครื่อง>:/data" api \
        python scripts/make_fake_slips.py --labels /data/labels.csv \
        --images /data --out /data/FakeGen

--images ใส่โฟลเดอร์บนสุดของชุดข้อมูลได้เลย script หารูปในโฟลเดอร์ย่อย (Real/, Fake/ ฯลฯ) ให้เอง
บน Google Colab: mount drive แล้วใช้ path /content/drive/MyDrive/... แทน /data

ได้ไฟล์:
- <out>/<ชื่อเดิม>__<fake_type>.<นามสกุลเดิม>  รูปสลิปปลอม
- <out>/fake_labels.csv  แถว label ของสลิปปลอม (คอลัมน์เดียวกับ labels.csv) ให้ชิชาต่อท้าย labels
- <out>/fake_log.csv     รายละเอียดว่าแก้อะไร (เช่น ยอดที่แสดงใหม่, เลขอ้างอิงเดิม → ใหม่)

หมายเหตุ label ของสลิปปลอม: bank / trans_ref / amount / datetime = ค่าของธุรกรรมจริง
(ค่าของต้นฉบับ) ไม่ใช่ค่าที่ถูกแก้บนรูป · ค่าที่ถูกแก้ดูได้ใน fake_log.csv
"""
from __future__ import annotations

import argparse
import csv
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

import cv2
import numpy as np

FAKE_TYPES = ("edit_amount", "edit_qr", "copy_move", "splice")
LABEL_COLUMNS = [
    "file", "bank", "trans_ref", "amount", "datetime",
    "split", "is_fake", "fake_type", "source_file",
]
SPLITS = {"train", "val", "test"}
# ตัวเลขเงิน เช่น 1,250.00 หรือ 1250.00 (ทศนิยม 2 ตำแหน่งเสมอ)
MONEY_RE = re.compile(r"^(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})$")


class FakeSkip(Exception):
    """ทำสลิปปลอมแบบนี้กับใบนี้ไม่ได้ (เช่น หา QR ไม่เจอ) → ไปลองแบบถัดไป"""


# ---------------------------------------------------------------- อ่าน/เขียนรูป
def read_image(path: Path) -> np.ndarray | None:
    """อ่านรูปเป็น BGR · ใช้ np.fromfile เพื่อให้อ่านชื่อไฟล์ภาษาไทยได้"""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def write_image(path: Path, image: np.ndarray, jpeg_quality: int) -> None:
    """บันทึกตามนามสกุล: jpg/jpeg → JPEG คุณภาพ jpeg_quality, อื่นๆ → PNG"""
    ext = path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
    else:
        ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"บันทึกรูปไม่ได้: {path}")
    path.write_bytes(buf.tobytes())


IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


def build_image_index(root: Path, skip: Path | None = None) -> dict[str, Path]:
    """หารูปทุกไฟล์ใต้ root (รวมโฟลเดอร์ย่อย เช่น Real/, Fake/) → {ชื่อไฟล์: path}

    labels_all.csv มีแค่ชื่อไฟล์ ส่วนรูปจริงกระจายอยู่หลายโฟลเดอร์ใน drive ของชิชา
    ชื่อเดียวกันอยู่หลายที่ = error ไม่เดาว่าใบไหน (แบบเดียวกับ eval_vision ของบีม)
    skip = โฟลเดอร์ output ของเราเอง (ไม่เอาสลิปปลอมที่เคยสร้างมาปน)
    """
    index: dict[str, Path] = {}
    duplicates: dict[str, list[Path]] = {}
    skip = skip.resolve() if skip else None
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in IMAGE_EXTS or not path.is_file():
            continue
        if skip and skip in path.resolve().parents:
            continue
        if path.name in index:
            duplicates.setdefault(path.name, [index[path.name]]).append(path)
        else:
            index[path.name] = path
    if duplicates:
        lines = [f"  {name}: {', '.join(str(p) for p in paths)}" for name, paths in duplicates.items()]
        raise SystemExit("มีรูปชื่อซ้ำหลายโฟลเดอร์ ไม่รู้จะใช้ใบไหน:\n" + "\n".join(lines))
    return index


def has_content(patch: np.ndarray, min_std: float = 20.0) -> bool:
    """ชิ้นส่วนนี้มีอะไรอยู่ไหม (ไม่ใช่พื้นขาวล้วน) — ดูจากความกระจายของสี"""
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    return float(gray.std()) >= min_std


# ---------------------------------------------------------------- edit_qr
def parse_tlv(text: str) -> list[tuple[str, str]]:
    """แยกข้อความ TLV: tag 2 หลัก + ความยาว 2 หลัก + ค่า (แบบเดียวกับ qr.py ของบีม)"""
    items = []
    i = 0
    while i < len(text):
        head = text[i:i + 4]
        if len(head) < 4 or not head[2:].isdigit():
            raise ValueError("ไม่ใช่ TLV")
        length = int(head[2:])
        value = text[i + 4:i + 4 + length]
        if len(value) != length:
            raise ValueError("ค่าขาด")
        items.append((head[:2], value))
        i += 4 + length
    return items


def build_tlv(items: list[tuple[str, str]]) -> str:
    """ประกอบ TLV กลับเป็นข้อความ"""
    return "".join(f"{tag}{len(value):02d}{value}" for tag, value in items)


def change_one_char(text: str, rng: random.Random) -> str:
    """เปลี่ยนตัวอักษร 1 ตัว (เลือกตัวเลขก่อน) ให้เป็นค่าอื่น ความยาวเท่าเดิม"""
    digit_pos = [i for i, c in enumerate(text) if c.isdigit()]
    alpha_pos = [i for i, c in enumerate(text) if c.isalpha()]
    if digit_pos:
        i = rng.choice(digit_pos)
        new = rng.choice([d for d in "0123456789" if d != text[i]])
    elif alpha_pos:
        i = rng.choice(alpha_pos)
        new = rng.choice([c for c in "ABCDEFGHJKLMNPQRSTUVWXYZ" if c != text[i].upper()])
    else:
        raise FakeSkip("เลขอ้างอิงไม่มีตัวเลข/ตัวอักษรให้แก้")
    return text[:i] + new + text[i + 1:]


def tamper_qr_payload(payload: str, rng: random.Random) -> tuple[str, str, str]:
    """แก้เลขอ้างอิง (tag 00 → sub-tag 02) 1 ตัวอักษร · CRC (tag 91) คงค่าเดิม

    คืน (ข้อความ QR ใหม่, เลขอ้างอิงเดิม, เลขอ้างอิงใหม่)
    """
    try:
        items = parse_tlv(payload.strip())
    except ValueError as exc:
        raise FakeSkip(f"QR ไม่ใช่รูปแบบสลิป: {exc}") from exc
    tags = [tag for tag, _ in items]
    if "00" not in tags or "91" not in tags:
        raise FakeSkip("QR ไม่มี tag 00 หรือ 91 (ไม่ใช่ QR สลิป)")

    old_ref = new_ref = None
    out = []
    for tag, value in items:
        if tag == "00":
            sub = parse_tlv(value)
            new_sub = []
            for sub_tag, sub_value in sub:
                if sub_tag == "02" and sub_value:
                    old_ref = sub_value
                    new_ref = change_one_char(sub_value, rng)
                    sub_value = new_ref
                new_sub.append((sub_tag, sub_value))
            value = build_tlv(new_sub)
        out.append((tag, value))  # tag 91 (CRC) ผ่านไปแบบเดิม ไม่คำนวณใหม่
    if old_ref is None:
        raise FakeSkip("QR ไม่มีเลขอ้างอิง (sub-tag 02)")
    return build_tlv(out), old_ref, new_ref


def find_qr(image: np.ndarray) -> tuple[str, np.ndarray]:
    """หา QR ในรูป คืน (ข้อความ, มุม 4 จุด) · ลองรูปเดิม แล้วลองขยาย 2 เท่า"""
    detector = cv2.QRCodeDetector()
    for scale in (1.0, 2.0):
        img = image if scale == 1.0 else cv2.resize(
            image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        text, points, _ = detector.detectAndDecode(img)
        if text and points is not None:
            return text, points.reshape(4, 2).astype(np.float32) / scale
    raise FakeSkip("หา/อ่าน QR ไม่ได้")


def render_qr(payload: str) -> np.ndarray:
    """สร้างรูป QR (ขาวดำ 1 พิกเซลต่อ 1 ช่อง) แล้วตัดขอบขาว (quiet zone) ออก"""
    qr = cv2.QRCodeEncoder.create().encode(payload)
    ys, xs = np.where(qr < 128)
    return qr[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def make_edit_qr(image, row, ctx, rng):
    payload, corners = find_qr(image)
    new_payload, old_ref, new_ref = tamper_qr_payload(payload, rng)

    qr = render_qr(new_payload)
    cells = qr.shape[1]                       # จำนวนช่อง (module) ต่อด้าน
    # ขยายก่อน (ช่องละ 16 พิกเซล) แล้วค่อยบิดลงที่เดิมแบบเฉลี่ยสี → ขอบช่องไม่เพี้ยน
    qr = cv2.resize(qr, None, fx=16, fy=16, interpolation=cv2.INTER_NEAREST)
    h, w = qr.shape
    # มุมของรูป QR ใหม่ → มุม 4 จุดของ QR เดิมในสลิป (บนซ้าย บนขวา ล่างขวา ล่างซ้าย)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    # มุมที่ detector ให้มาเป็นพิกเซลสุดท้ายของ QR (นับรวม) → ดันขวา/ล่างออก 1 พิกเซล
    dst = corners + np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    matrix = cv2.getPerspectiveTransform(src, dst)
    size = (image.shape[1], image.shape[0])
    warped = cv2.warpPerspective(qr, matrix, size, flags=cv2.INTER_AREA, borderValue=255)
    mask = cv2.warpPerspective(np.full_like(qr, 255), matrix, size, flags=cv2.INTER_NEAREST)
    # ขยาย mask ออกไปครึ่งช่อง → ทับขอบ QR เดิมให้มิด (นอกกรอบเป็นสีขาวเหมือน quiet zone)
    module = max(1, int(np.linalg.norm(corners[1] - corners[0]) / cells))
    grow = max(3, module // 2 * 2 + 1)
    mask = cv2.dilate(mask, np.ones((grow, grow), np.uint8))

    out = image.copy()
    region = mask > 0
    out[region] = cv2.cvtColor(warped, cv2.COLOR_GRAY2BGR)[region]

    # เช็กว่า QR ที่วาดทับอ่านได้เป็นข้อความใหม่จริง ไม่งั้นถือว่าทำไม่สำเร็จ
    try:
        check, _ = find_qr(out)
    except FakeSkip:
        raise FakeSkip("วาด QR ใหม่แล้วอ่านไม่ได้") from None
    if check != new_payload:
        raise FakeSkip("วาด QR ใหม่แล้วอ่านได้ไม่ตรง")
    return out, f"ref {old_ref} -> {new_ref} (CRC เดิม)"


# ---------------------------------------------------------------- edit_amount
def to_decimal(text: str) -> Decimal | None:
    try:
        return Decimal(str(text).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def ocr_words(image: np.ndarray, lang: str) -> list[dict]:
    """เรียก tesseract แบบ TSV ได้คำ + กรอบของแต่ละคำ"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "slip.png"
        cv2.imwrite(str(path), image)
        try:
            result = subprocess.run(
                ["tesseract", str(path), "stdout", "-l", lang, "--psm", "4", "tsv"],
                capture_output=True, text=True, timeout=60, check=True,
            )
        except (FileNotFoundError, subprocess.SubprocessError) as exc:
            raise FakeSkip(f"tesseract ใช้ไม่ได้: {exc}") from exc
    words = []
    for line in result.stdout.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) < 12 or not cols[11].strip():
            continue
        words.append({
            "text": cols[11].strip(),
            "x": int(cols[6]), "y": int(cols[7]), "w": int(cols[8]), "h": int(cols[9]),
        })
    return words


def find_amount_box(words: list[dict], label_amount: Decimal | None) -> dict:
    """เลือกคำที่เป็นยอดเงิน: ตรงกับยอดใน label ก่อน ไม่มีค่อยเอาตัวที่ใหญ่สุด (ไม่ใช่ 0.00)"""
    money = []
    for word in words:
        text = word["text"].replace("฿", "").replace("บาท", "").strip()
        if MONEY_RE.match(text):
            value = to_decimal(text)
            if value and value > 0:
                money.append({**word, "value": value})
    if not money:
        raise FakeSkip("หาตัวเลขยอดเงินบนรูปไม่เจอ")
    if label_amount is not None:
        exact = [m for m in money if m["value"] == label_amount]
        if exact:
            return max(exact, key=lambda m: m["h"])
    return max(money, key=lambda m: m["h"])


def new_amount(old: Decimal, rng: random.Random) -> Decimal:
    """ยอดปลอม: คูณ 10 / คูณ 2 / บวกเพิ่ม (แบบที่คนโกงทำ: ทำให้ยอดมากขึ้น)"""
    how = rng.choice(["x10", "x2", "plus"])
    if how == "x10":
        return old * 10
    if how == "x2":
        return old * 2
    return old + rng.choice([Decimal(100), Decimal(500), Decimal(1000)])


def draw_text_in_box(image: np.ndarray, box: dict, text: str) -> np.ndarray:
    """ระบายกรอบเดิมด้วยสีพื้น แล้วเขียนข้อความใหม่ความสูงเท่าเดิม สีเดียวกับตัวหนังสือเดิม"""
    out = image.copy()
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    pad = max(2, h // 6)
    y0, y1 = max(0, y - pad), min(out.shape[0], y + h + pad)
    x0, x1 = max(0, x - pad), min(out.shape[1], x + w + pad)

    region = out[y0:y1, x0:x1].reshape(-1, 3)
    gray = region.mean(axis=1)
    bg = np.median(region[gray >= np.percentile(gray, 60)], axis=0)    # สีพื้น = ส่วนที่สว่าง
    fg = np.median(region[gray <= np.percentile(gray, 10)], axis=0)    # สีตัวหนังสือ = ส่วนที่มืดสุด

    out[y0:y1, x0:x1] = bg.astype(np.uint8)
    font = cv2.FONT_HERSHEY_SIMPLEX
    (_, base_h), _ = cv2.getTextSize("0", font, 1.0, 1)
    scale = h / base_h
    thickness = max(1, round(h / 12))
    cv2.putText(out, text, (x, y + h), font, scale,
                tuple(int(c) for c in fg), thickness, cv2.LINE_AA)
    return out


def make_edit_amount(image, row, ctx, rng):
    words = ocr_words(image, ctx["ocr_lang"])
    box = find_amount_box(words, to_decimal(row.get("amount", "")))
    fake = new_amount(box["value"], rng)
    text = f"{fake:,.2f}"
    return draw_text_in_box(image, box, text), f"amount {box['text']} -> {text}"


# ---------------------------------------------------------------- copy_move / splice
def pick_patch(image: np.ndarray, rng: random.Random, ph: int, pw: int,
               tries: int = 50) -> tuple[int, int]:
    """สุ่มมุมบนซ้ายของชิ้นขนาด ph x pw ที่มีเนื้อหา (ไม่ใช่พื้นขาว) ในช่วงกลางรูป"""
    h, w = image.shape[:2]
    y_lo, y_hi = int(h * 0.1), int(h * 0.9) - ph
    x_hi = w - pw
    if y_hi <= y_lo or x_hi <= 0:
        raise FakeSkip("รูปเล็กเกินไป")
    for _ in range(tries):
        y = rng.randint(y_lo, y_hi)
        x = rng.randint(0, x_hi)
        if has_content(image[y:y + ph, x:x + pw]):
            return y, x
    raise FakeSkip("หาชิ้นส่วนที่มีเนื้อหาไม่เจอ")


def patch_size(image: np.ndarray, rng: random.Random) -> tuple[int, int]:
    """ขนาดชิ้น: สูง 4–8% ของรูป กว้าง 15–35% ของรูป (ประมาณ 1 บรรทัดข้อความ)"""
    h, w = image.shape[:2]
    ph = rng.randint(max(8, int(h * 0.04)), max(9, int(h * 0.08)))
    pw = rng.randint(max(16, int(w * 0.15)), max(17, int(w * 0.35)))
    return ph, pw


def pick_target(image: np.ndarray, rng: random.Random, ph: int, pw: int,
                avoid: tuple[int, int] | None = None) -> tuple[int, int]:
    """สุ่มตำแหน่งที่จะแปะ (ถ้ามี avoid ต้องไม่ทับที่ต้นทาง)"""
    h, w = image.shape[:2]
    for _ in range(100):
        y = rng.randint(int(h * 0.1), int(h * 0.9) - ph)
        x = rng.randint(0, w - pw)
        if avoid is None or abs(y - avoid[0]) >= ph or abs(x - avoid[1]) >= pw:
            return y, x
    raise FakeSkip("หาที่แปะไม่ได้")


def make_copy_move(image, row, ctx, rng):
    ph, pw = patch_size(image, rng)
    sy, sx = pick_patch(image, rng, ph, pw)
    ty, tx = pick_target(image, rng, ph, pw, avoid=(sy, sx))
    out = image.copy()
    out[ty:ty + ph, tx:tx + pw] = image[sy:sy + ph, sx:sx + pw]
    return out, f"copy ({sx},{sy}) -> ({tx},{ty}) size {pw}x{ph}"


def make_splice(image, row, ctx, rng):
    # ใบอื่นที่อยู่ split เดียวกันเท่านั้น (กัน leakage ข้าม split)
    donors = [r for r in ctx["real_rows"]
              if r["split"] == row["split"] and r["file"] != row["file"]]
    if not donors:
        raise FakeSkip("ไม่มีสลิปใบอื่นใน split เดียวกันให้ตัดชิ้นส่วน")
    donor_row = rng.choice(donors)
    donor_path = ctx["index"].get(donor_row["file"])
    donor = read_image(donor_path) if donor_path else None
    if donor is None:
        raise FakeSkip(f"เปิดรูป donor ไม่ได้: {donor_row['file']}")
    # ปรับ donor ให้กว้างเท่ารูปเป้าหมาย ชิ้นส่วนจะได้ขนาดตัวหนังสือใกล้กัน
    scale = image.shape[1] / donor.shape[1]
    donor = cv2.resize(donor, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    ph, pw = patch_size(image, rng)
    sy, sx = pick_patch(donor, rng, ph, pw)
    ty, tx = pick_target(image, rng, ph, pw)
    out = image.copy()
    out[ty:ty + ph, tx:tx + pw] = donor[sy:sy + ph, sx:sx + pw]
    return out, f"from {donor_row['file']} ({sx},{sy}) -> ({tx},{ty}) size {pw}x{ph}"


MAKERS = {
    "edit_amount": make_edit_amount,
    "edit_qr": make_edit_qr,
    "copy_move": make_copy_move,
    "splice": make_splice,
}


# ---------------------------------------------------------------- labels + วางแผน
def is_fake_value(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def load_real_rows(labels_path: Path) -> list[dict]:
    """อ่าน labels.csv เอาเฉพาะสลิปจริง เรียงตามชื่อไฟล์ (ผลเหมือนเดิมทุกครั้ง)"""
    with labels_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = set(LABEL_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"labels.csv ขาดคอลัมน์: {sorted(missing)}")
        rows = [r for r in reader if not is_fake_value(r["is_fake"])]
    for row in rows:
        if row["split"] not in SPLITS:
            raise SystemExit(f"split ไม่ถูก ({row['split']!r}) ที่ไฟล์ {row['file']}")
    return sorted(rows, key=lambda r: r["file"])


def type_order(index: int) -> list[str]:
    """ลำดับแบบที่จะลองของสลิปใบที่ index: หมุนทีละ 1 → แต่ละแบบได้จำนวนใกล้กัน
    ใบ 0: edit_amount, edit_qr, … · ใบ 1: edit_qr, copy_move, … · ใบ 2: copy_move, splice, …"""
    k = index % len(FAKE_TYPES)
    return list(FAKE_TYPES[k:] + FAKE_TYPES[:k])


def fake_label(row: dict, fake_file: str, fake_type: str) -> dict:
    """แถว label ของสลิปปลอม: ค่าธุรกรรม + split ตามต้นฉบับ"""
    return {
        "file": fake_file,
        "bank": row["bank"],
        "trans_ref": row["trans_ref"],
        "amount": row["amount"],
        "datetime": row["datetime"],
        "split": row["split"],
        "is_fake": "1",
        "fake_type": fake_type,
        "source_file": row["file"],
    }


def fake_name(source_file: str, fake_type: str) -> str:
    path = Path(source_file)
    ext = path.suffix.lower() if path.suffix.lower() in (".jpg", ".jpeg", ".png") else ".png"
    return f"{path.stem}__{fake_type}{ext}"


def generate(real_rows, images: Path, out: Path, per_slip: int, seed: int,
             jpeg_quality: int, ocr_lang: str):
    out.mkdir(parents=True, exist_ok=True)
    image_index = build_image_index(images, skip=out)
    # สลิปจริงที่หารูปไม่เจอ ไม่ใช้เป็นต้นฉบับ และไม่ใช้เป็น donor ของ splice
    missing = [r["file"] for r in real_rows if r["file"] not in image_index]
    for name in missing:
        print(f"[ข้าม] หารูปไม่เจอ: {name}", file=sys.stderr)
    real_rows = [r for r in real_rows if r["file"] in image_index]
    ctx = {"real_rows": real_rows, "index": image_index, "ocr_lang": ocr_lang}
    labels, logs = [], []
    for index, row in enumerate(real_rows):
        image = read_image(image_index[row["file"]])
        if image is None:
            print(f"[ข้าม] เปิดรูปไม่ได้: {row['file']}", file=sys.stderr)
            continue
        made = 0
        for fake_type in type_order(index):
            if made >= per_slip:
                break
            # seed ต่อ (ใบ, แบบ) → รันซ้ำได้ผลเดิม และไม่ขึ้นกับลำดับใบอื่น
            rng = random.Random(f"{seed}:{row['file']}:{fake_type}")
            try:
                fake, detail = MAKERS[fake_type](image, row, ctx, rng)
            except FakeSkip as exc:
                logs.append({"file": "", "source_file": row["file"],
                             "fake_type": fake_type, "status": "skip", "detail": str(exc)})
                continue
            name = fake_name(row["file"], fake_type)
            write_image(out / name, fake, jpeg_quality)
            labels.append(fake_label(row, name, fake_type))
            logs.append({"file": name, "source_file": row["file"],
                         "fake_type": fake_type, "status": "ok", "detail": detail})
            made += 1
        if made < per_slip:
            print(f"[ไม่ครบ] {row['file']}: ได้ {made}/{per_slip} แบบ", file=sys.stderr)
    return labels, logs


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="สร้างสลิปปลอม 4 แบบจากสลิปจริง")
    parser.add_argument("--labels", type=Path, required=True, help="labels.csv ของชิชา")
    parser.add_argument("--images", type=Path, required=True,
                        help="โฟลเดอร์ชุดข้อมูล (หารูปในโฟลเดอร์ย่อยให้เอง เช่น Real/)")
    parser.add_argument("--out", type=Path, required=True, help="โฟลเดอร์เก็บสลิปปลอม")
    parser.add_argument("--per-slip", type=int, default=2, help="กี่แบบต่อสลิป 1 ใบ")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--jpeg-quality", type=int, default=92)
    parser.add_argument("--ocr-lang", default="tha+eng")
    args = parser.parse_args(argv)

    if args.out.resolve() == args.images.resolve():
        raise SystemExit("--out ต้องไม่ใช่โฟลเดอร์เดียวกับ --images (กันทับรูปจริง)")

    real_rows = load_real_rows(args.labels)
    labels, logs = generate(real_rows, args.images, args.out, args.per_slip,
                            args.seed, args.jpeg_quality, args.ocr_lang)
    write_csv(args.out / "fake_labels.csv", labels, LABEL_COLUMNS)
    write_csv(args.out / "fake_log.csv", logs,
              ["file", "source_file", "fake_type", "status", "detail"])

    print(f"สลิปจริง {len(real_rows)} ใบ → สลิปปลอม {len(labels)} ใบ")
    count = Counter((r["split"], r["fake_type"]) for r in labels)
    for split in ("train", "val", "test"):
        parts = ", ".join(f"{t} {count[(split, t)]}" for t in FAKE_TYPES)
        print(f"  {split}: {parts}")
    skips = Counter(l["fake_type"] for l in logs if l["status"] == "skip")
    if skips:
        print(f"  ทำไม่ได้ (ข้ามไปแบบถัดไป): {dict(skips)} · ดูเหตุผลใน fake_log.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
