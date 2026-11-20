# model L5

วาง `l5_tamper.onnx` (export จาก `ml/l5/export_onnx.py`) ไว้ในโฟลเดอร์นี้แล้ว commit (ทีมตกลง 19 พ.ย.: model ≤ 20 MB commit ได้)

backend ใช้ผ่าน `.env`: `TAMPER_MODEL_PATH=/app/app/vision/models/l5_tamper.onnx`
ไม่มีไฟล์ / ไม่ตั้ง env → `check_tamper()` ใช้ ELA baseline แทน (ไม่ error)
