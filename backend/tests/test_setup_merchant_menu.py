"""เทสต์เมนูดูยอดของแม่ค้า (แพรว) — ไม่เรียก LINE จริง เช็กแค่หน้าตาเมนู"""
import importlib.util
from pathlib import Path

import cv2

from app.line import webhook

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "setup_merchant_menu.py"
spec = importlib.util.spec_from_file_location("setup_merchant_menu", SCRIPT)
menu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(menu)


def test_buttons_match_webhook_commands():
    # ถ้าใครแก้ข้อความปุ่มหรือคำสั่งใน webhook ฝั่งเดียว เทสต์นี้จะพัง
    assert menu.BUTTONS == list(webhook.PERIOD_COMMANDS)


def test_areas_cover_full_width_without_overlap():
    areas = menu.build_menu()["areas"]
    xs = [(a["bounds"]["x"], a["bounds"]["x"] + a["bounds"]["width"]) for a in areas]
    assert xs[0][0] == 0 and xs[-1][1] == menu.WIDTH
    assert all(xs[i][1] == xs[i + 1][0] for i in range(len(xs) - 1))
    assert [a["action"]["text"] for a in areas] == menu.BUTTONS


def test_menu_image_size_matches():
    image = cv2.imread(str(menu.IMAGE))
    assert image is not None
    assert image.shape[1] == menu.WIDTH and image.shape[0] == menu.HEIGHT
