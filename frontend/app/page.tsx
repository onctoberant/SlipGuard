// หน้าแรกของหลังบ้าน (คน E)
// TODO คน E: เลือกโหมด รายวัน/รายเดือน/รายปี/กำหนดช่วงเอง, กราฟ, คิวรอตรวจ, ตั้งค่า, LIFF

const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

async function getSummary() {
  try {
    const res = await fetch(`${API}/api/v1/reports/summary?mode=daily`, { cache: "no-store" });
    return res.ok ? res.json() : null;
  } catch {
    return null;
  }
}

export default async function Home() {
  const s = await getSummary();
  return (
    <main>
      <h1>SlipGuard</h1>
      {s ? (
        <p>
          ยอดวันนี้ {s.total_amount} บาท จาก {s.slip_count} สลิป
        </p>
      ) : (
        <p>ยังเชื่อมต่อ API ไม่ได้</p>
      )}
    </main>
  );
}
