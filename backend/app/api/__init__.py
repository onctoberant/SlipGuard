"""API สรุปยอดสำหรับหน้าเว็บของแม่ค้า (แอ๊น)

summary.py     คำนวณยอด (ฟังก์ชันล้วน ไม่แตะฐานข้อมูล)
store.py       อ่านสลิปจากตาราง slips + summarize() ให้แพรวเรียก
reports.py     endpoint /api/v1/reports/summary และ /recent
sample_data.py ข้อมูลสลิปตัวอย่าง
seed_demo.py   ใส่/ลบสลิปตัวอย่างในฐานข้อมูล (python -m app.api.seed_demo)
"""
