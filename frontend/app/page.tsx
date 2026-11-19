// หน้าสรุปยอดของแม่ค้า (แอ๊น) อ่านยอดจาก API ซึ่งอ่านจากตาราง slips
// แผนเร่ง: ตัด LIFF แล้ว demo หน้านี้บนเว็บ (localhost:3000)

import Link from "next/link";

const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

const MODES = [
  { key: "daily", label: "วันนี้" },
  { key: "monthly", label: "เดือนนี้" },
  { key: "yearly", label: "ปีนี้" },
] as const;

type Mode = (typeof MODES)[number]["key"];

type Summary = {
  mode: string;
  start: string;
  end: string;
  total_amount: string;
  slip_count: number;
  status_counts: { passed: number; suspicious: number; failed: number };
  series: { label: string; amount: string; slip_count: number }[];
};

// คืนยอด หรือข้อความบอกว่าทำไมอ่านไม่ได้
async function getSummary(mode: Mode): Promise<Summary | string> {
  try {
    const res = await fetch(`${API}/api/v1/reports/summary?mode=${mode}`, { cache: "no-store" });
    if (res.ok) return res.json();
    const body = await res.json().catch(() => null);
    return body?.detail ?? `API ตอบกลับ ${res.status}`;
  } catch {
    return "ยังเชื่อมต่อ API ไม่ได้";
  }
}

const baht = (v: string) =>
  Number(v).toLocaleString("th-TH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export default async function Home({ searchParams }: { searchParams: { mode?: string } }) {
  const mode: Mode = MODES.some((m) => m.key === searchParams.mode)
    ? (searchParams.mode as Mode)
    : "daily";
  const result = await getSummary(mode);
  const s = typeof result === "string" ? null : result;
  const max = s ? Math.max(1, ...s.series.map((b) => Number(b.amount))) : 1;

  return (
    <main style={{ maxWidth: 480 }}>
      <h1>SlipGuard</h1>

      <nav style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        {MODES.map((m) => (
          <Link
            key={m.key}
            href={`/?mode=${m.key}`}
            style={{
              padding: "6px 14px",
              borderRadius: 16,
              textDecoration: "none",
              background: m.key === mode ? "#06c755" : "#eee",
              color: m.key === mode ? "#fff" : "#333",
            }}
          >
            {m.label}
          </Link>
        ))}
      </nav>

      {!s ? (
        <p>{result as string}</p>
      ) : (
        <>
          <p style={{ fontSize: 32, fontWeight: 700, margin: "0 0 4px" }}>฿{baht(s.total_amount)}</p>
          <p style={{ margin: "0 0 16px", color: "#666" }}>
            จาก {s.slip_count} สลิปที่ผ่าน ({s.start === s.end ? s.start : `${s.start} ถึง ${s.end}`})
          </p>

          <ul style={{ listStyle: "none", padding: 0, display: "flex", gap: 16 }}>
            <li>✅ ผ่าน {s.status_counts.passed}</li>
            <li>⚠️ รอตรวจ {s.status_counts.suspicious}</li>
            <li>❌ ไม่ผ่าน {s.status_counts.failed}</li>
          </ul>

          {/* กราฟแท่งแบบง่าย ใช้ไปก่อนจนกว่าจะเลือกไลบรารีกราฟ */}
          <div style={{ display: "flex", alignItems: "flex-end", gap: 2, height: 120, marginTop: 16 }}>
            {s.series.map((b) => (
              <div
                key={b.label}
                title={`${b.label}: ฿${baht(b.amount)} (${b.slip_count} สลิป)`}
                style={{
                  flex: 1,
                  height: `${(Number(b.amount) / max) * 100}%`,
                  minHeight: 1,
                  background: "#06c755",
                  borderRadius: 2,
                }}
              />
            ))}
          </div>
        </>
      )}
    </main>
  );
}
