"""ตั้ง Rich Menu "ดูยอด" ให้แม่ค้าเห็นคนเดียว (แพรว)

ทำไมไม่ตั้งในหน้า LINE OA Manager: เมนูที่ตั้งตรงนั้นขึ้นให้ "ทุกคน" รวมลูกค้า
แต่ยอดขายเป็นของแม่ค้าคนเดียว → สร้างเมนูผ่าน Messaging API แล้ว "ผูกกับ userId ของแม่ค้า" เท่านั้น
ลูกค้าคนอื่นจะไม่เห็นเมนูนี้เลย (และถ้าพิมพ์คำสั่งเอง webhook ก็ตอบว่าใช้ได้เฉพาะเจ้าของร้าน)

ขั้นตอน (Messaging API):
1) ลบเมนูชื่อเดิมของเราที่เคยสร้าง (รันซ้ำได้ ไม่สร้างเมนูซ้อน)
2) สร้างเมนู 3 ปุ่ม → ได้ richMenuId
3) อัปโหลดรูปเมนู (scripts/merchant_menu.png 2500x843)
4) ผูกเมนูกับ userId ของแม่ค้า (SHOP_MERCHANT_USER_ID ใน .env)

รัน:
    docker compose run --rm api python scripts/setup_merchant_menu.py
ต้องมีใน .env: LINE_CHANNEL_ACCESS_TOKEN, SHOP_MERCHANT_USER_ID
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

API = "https://api.line.me/v2/bot"
API_DATA = "https://api-data.line.me/v2/bot"
MENU_NAME = "slipguard-merchant-menu"
IMAGE = Path(__file__).resolve().parent / "merchant_menu.png"   # รูปอยู่โฟลเดอร์เดียวกับ script
WIDTH, HEIGHT = 2500, 843
# ข้อความที่ปุ่มส่ง ต้องตรงกับ PERIOD_COMMANDS ใน app/line/webhook.py (มีเทสต์เช็ก)
BUTTONS = ["ยอดวันนี้", "ยอดเดือนนี้", "ยอดปีนี้"]


def build_menu(buttons: list[str] = BUTTONS) -> dict:
    """เมนูกว้าง 2500 สูง 843 แบ่งเป็นช่องเท่ากันเรียงแนวนอน · กดแล้วส่งข้อความตามปุ่ม"""
    width = WIDTH // len(buttons)
    areas = []
    for i, text in enumerate(buttons):
        x = i * width
        w = WIDTH - x if i == len(buttons) - 1 else width   # ช่องสุดท้ายเก็บเศษให้ครบ 2500
        areas.append({
            "bounds": {"x": x, "y": 0, "width": w, "height": HEIGHT},
            "action": {"type": "message", "label": text, "text": text},
        })
    return {
        "size": {"width": WIDTH, "height": HEIGHT},
        "selected": True,              # เปิดเมนูให้เลยตอนเข้าแชต
        "name": MENU_NAME,             # ชื่อไว้หาตอนลบ (ผู้ใช้ไม่เห็น)
        "chatBarText": "ดูยอด",
        "areas": areas,
    }


def main() -> int:
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")
    merchant = os.environ.get("SHOP_MERCHANT_USER_ID", "")
    if not token or not merchant:
        print("ต้องตั้ง LINE_CHANNEL_ACCESS_TOKEN และ SHOP_MERCHANT_USER_ID ใน .env ก่อน", file=sys.stderr)
        return 1
    headers = {"Authorization": f"Bearer {token}"}

    with httpx.Client(headers=headers, timeout=15) as client:
        # 1) ลบเมนูเก่าชื่อเดียวกัน
        old = client.get(f"{API}/richmenu/list")
        old.raise_for_status()
        for menu in old.json().get("richmenus", []):
            if menu.get("name") == MENU_NAME:
                client.delete(f"{API}/richmenu/{menu['richMenuId']}").raise_for_status()
                print(f"ลบเมนูเก่า {menu['richMenuId']}")

        # 2) สร้างเมนู
        created = client.post(f"{API}/richmenu", json=build_menu())
        created.raise_for_status()
        menu_id = created.json()["richMenuId"]

        # 3) อัปโหลดรูป
        client.post(f"{API_DATA}/richmenu/{menu_id}/content",
                    content=IMAGE.read_bytes(),
                    headers={"Content-Type": "image/png"}).raise_for_status()

        # 4) ผูกกับแม่ค้าคนเดียว (ไม่ตั้งเป็น default → ลูกค้าไม่เห็น)
        client.post(f"{API}/user/{merchant}/richmenu/{menu_id}").raise_for_status()

    print(f"เสร็จ: เมนู {menu_id} ผูกกับแม่ค้า …{merchant[-4:]} แล้ว (ปิดแชตแล้วเปิดใหม่ถ้ายังไม่ขึ้น)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
