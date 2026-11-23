// หน้าสรุปยอดของแม่ค้า (แอ๊น) — โทนสีมิ้นต์/เทาเข้มแบบ flat ผสมกับเลย์เอาต์การ์ดแบบเดิม
// - อ่านยอดจาก API /api/v1/reports/summary และสลิปล่าสุดจาก /api/v1/reports/recent
// - API อ่านจากตาราง slips (ของวี) → ส่งสลิปใน LINE แล้วยอดบนหน้านี้เปลี่ยนตาม
// - แผนเร่ง: ตัด LIFF แล้ว demo หน้านี้บนเว็บ (http://localhost:3000)
//
// - ข้อมูลทุกตัวเลขบนหน้านี้มาจากตาราง slips ของวีเท่านั้น (ไม่มีข้อมูลปลอมใน API)
//
// โครงหน้า (บนลงล่าง): แถบเมนูสีเข้ม → เลื่อนช่วง ‹ › → การ์ดยอดรวม + การ์ด 3 สถานะ
//                     → กราฟแท่ง (วัน/ปี) หรือปฏิทิน (เดือน) → ตารางสลิปล่าสุด + ตัวกรอง → ท้ายหน้าสีเข้ม
//
// หน้านี้เป็น "Server Component" (ไม่มี "use client") แปลว่าโค้ดทั้งไฟล์รันใน server ของ Next.js
// ไม่ได้รันในเบราว์เซอร์ → เรียก API ด้วยชื่อ service ของ docker (http://api:8000) ได้
// และเบราว์เซอร์ได้รับ HTML ที่มีตัวเลขครบแล้ว ไม่ต้องรอโหลดข้อมูลเอง

import Link from "next/link";

import AutoRefresh from "./AutoRefresh";

// ที่อยู่ของ API: ใน docker ตั้งไว้ใน docker-compose.yml = http://api:8000
// ถ้ารัน npm run dev บนเครื่องเอง (ไม่ใช้ docker) จะใช้ http://localhost:8000
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

// เมนูด้านบน: key = ค่า mode ที่ส่งให้ API, label = ข้อความที่แสดง
const MODES = [
  { key: "daily", label: "วันนี้" },
  { key: "monthly", label: "เดือนนี้" },
  { key: "yearly", label: "ปีนี้" },
] as const;

// type ของ mode = "daily" | "monthly" | "yearly" (ดึงจาก MODES ข้างบน จะได้ไม่ต้องพิมพ์ซ้ำ)
type Mode = (typeof MODES)[number]["key"];
type Verdict = "passed" | "suspicious" | "failed";
// ตัวกรองตารางสลิปล่าสุด: "all" = ทุกผล
type Filter = Verdict | "all";

// รูปแบบข้อมูลที่ API /summary ส่งกลับ (ต้องตรงกับ build_summary() ใน backend/app/api/summary.py)
type Summary = {
  mode: string;
  start: string; // วันแรกของช่วง "YYYY-MM-DD"
  end: string; // วันสุดท้ายของช่วง (รวมวันนั้น)
  total_amount: string; // เป็นข้อความ เช่น "3098.00" กันทศนิยมเพี้ยน
  slip_count: number; // จำนวนสลิปที่ผ่าน
  status_counts: Record<Verdict, number>;
  series: { label: string; amount: string; slip_count: number }[]; // ข้อมูลกราฟ/ปฏิทิน
};

// 1 แถวของตารางสลิปล่าสุด (ต้องตรงกับ recent_item() ใน backend/app/api/store.py)
type RecentSlip = {
  received_at: string; // เวลาไทยแบบ ISO เช่น "2026-11-19T21:05+07:00"
  bank: string | null;
  amount: string | null; // null = OCR อ่านยอดไม่ได้
  verdict: Verdict;
  fraud_score: number;
  reasons: string[];
  reviewed: boolean;
};

// ป้ายของแต่ละผลตรวจ: ไอคอน + ข้อความ + ชื่อ class สี (สีอยู่ใน globals.css)
const VERDICT: Record<Verdict, { icon: string; text: string; tone: string }> = {
  passed: { icon: "✅", text: "ผ่าน", tone: "ok" },
  suspicious: { icon: "⚠️", text: "รอตรวจ", tone: "warn" },
  failed: { icon: "❌", text: "ไม่ผ่าน", tone: "bad" },
};

// ปุ่มตัวกรองของตารางสลิปล่าสุด (เหมือนเมนู "SORT BY FILTER" ใน UI kit)
const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "ทั้งหมด" },
  { key: "passed", label: "✅ ผ่าน" },
  { key: "suspicious", label: "⚠️ รอตรวจ" },
  { key: "failed", label: "❌ ไม่ผ่าน" },
];

// ชื่อวันย่อสำหรับหัวปฏิทิน เริ่มวันอาทิตย์ (ตรงกับ getUTCDay(): 0 = อาทิตย์)
const WEEKDAYS = ["อา", "จ", "อ", "พ", "พฤ", "ศ", "ส"];

// จำนวนสลิปที่แสดงในตาราง และจำนวนที่ดึงมาก่อนกรอง (ดึงเผื่อไว้ กรองแล้วจะยังเหลือพอแสดง)
const SHOW_ROWS = 8;
const FETCH_ROWS = 50; // = ค่าสูงสุดที่ API /recent ยอม

// เรียก API แล้วคืนข้อมูล หรือคืน "ข้อความ" บอกว่าทำไมอ่านไม่ได้ (หน้าเว็บจะได้ไม่พังทั้งหน้า)
async function getJson<T>(path: string): Promise<T | string> {
  try {
    // no-store = ไม่ cache ทุกครั้งที่เปิดหน้าได้ยอดล่าสุดจากฐานข้อมูล
    const res = await fetch(`${API}${path}`, { cache: "no-store" });
    if (res.ok) return (await res.json()) as T;
    // API ตอบ error (เช่น 503 ยังไม่ได้สร้างตาราง) → เอาข้อความ detail ที่ backend เขียนไว้มาแสดง
    const body = await res.json().catch(() => null);
    return body?.detail ?? `API ตอบกลับ ${res.status}`;
  } catch {
    // ต่อ API ไม่ได้เลย (API ยังไม่เปิด / ชื่อ host ผิด)
    return `ยังเชื่อมต่อ API ไม่ได้ (${API})`;
  }
}

// ---------- ตัวช่วยเรื่องวันที่ (ทำงานกับข้อความ "YYYY-MM-DD" ตลอด กันปัญหา timezone) ----------

// วันนี้ตามเวลาไทย เป็น "YYYY-MM-DD" (locale en-CA จัดรูปแบบวันที่เป็น ปี-เดือน-วัน พอดี)
function todayInBangkok(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Bangkok" }).format(new Date());
}

// "YYYY-MM-DD" → Date ตอนเที่ยงคืน UTC (ใช้ UTC ทั้งไฟล์ วันที่จะได้ไม่เลื่อนตาม timezone ของเครื่อง)
const toDate = (iso: string) => new Date(`${iso}T00:00:00Z`);
const toIso = (d: Date) => d.toISOString().slice(0, 10);

// เลื่อนช่วงไปข้างหน้า (step = 1) หรือย้อนหลัง (step = -1) ตามโหมด คืนวันแรกของช่วงใหม่
function shiftPeriod(mode: Mode, startIso: string, step: number): string {
  const d = toDate(startIso);
  if (mode === "daily") d.setUTCDate(d.getUTCDate() + step);
  if (mode === "monthly") d.setUTCMonth(d.getUTCMonth() + step, 1); // วันที่ 1 ของเดือนใหม่
  if (mode === "yearly") d.setUTCFullYear(d.getUTCFullYear() + step, 0, 1); // 1 ม.ค. ของปีใหม่
  return toIso(d);
}

// วันแรกของช่วงที่ "วันนี้" อยู่ ใช้เช็กว่ากดถัดไปได้ไหม (ห้ามไปอนาคต)
function currentPeriodStart(mode: Mode, today: string): string {
  if (mode === "monthly") return `${today.slice(0, 8)}01`; // "2026-11-01"
  if (mode === "yearly") return `${today.slice(0, 4)}-01-01`;
  return today;
}

// หัวข้อของช่วง แบบไทย พ.ศ. เช่น "19 พ.ย. 2569", "พฤศจิกายน 2569", "ปี 2569"
// toLocaleDateString("th-TH") ใช้ปฏิทินพุทธ (พ.ศ.) ให้อัตโนมัติ
function periodTitle(mode: Mode, startIso: string): string {
  const d = toDate(startIso);
  if (mode === "daily")
    return d.toLocaleDateString("th-TH", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  if (mode === "monthly") return d.toLocaleDateString("th-TH", { month: "long", year: "numeric", timeZone: "UTC" });
  return `ปี ${d.getUTCFullYear() + 543}`;
}

// ป้ายใต้แท่งกราฟ: รายวัน = ชั่วโมง, รายปี = ชื่อเดือนย่อ
function axisLabel(mode: Mode, label: string): string {
  if (mode === "daily") return label.slice(0, 2); // "09:00" → "09"
  return toDate(`${label}-01`).toLocaleDateString("th-TH", { month: "short", timeZone: "UTC" }); // "2026-01" → "ม.ค."
}

// แสดงป้ายทุกกี่แท่ง (รายวันมี 24 แท่ง ถ้าแสดงทุกแท่ง ตัวหนังสือจะชนกัน)
const showTick = (mode: Mode, index: number) => mode !== "daily" || index % 3 === 0;

// จัดรูปแบบเงินบาท: "3098.5" → "3,098.50"
const baht = (v: string) =>
  Number(v).toLocaleString("th-TH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// เงินแบบสั้นสำหรับช่องปฏิทินที่แคบ: 1250 → "1.3k", 890 → "890"
const shortBaht = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(Math.round(v)));

// ความเข้มสีของช่องปฏิทิน 0–4 ตามยอดเทียบกับวันที่ยอดสูงสุด (0 = ไม่มียอด)
const heat = (amount: number, peak: number) => (amount <= 0 ? 0 : Math.min(4, Math.ceil((amount / peak) * 4)));

// เวลาของสลิปในตาราง: วันนี้แสดงแค่ "21:05" วันอื่นแสดง "18 พ.ย. 21:05"
function slipTime(iso: string, today: string): string {
  const hhmm = iso.slice(11, 16); // ISO จาก API เป็นเวลาไทยอยู่แล้ว ตัดเอาส่วน HH:MM ได้เลย
  const day = iso.slice(0, 10);
  if (day === today) return hhmm;
  return `${toDate(day).toLocaleDateString("th-TH", { day: "numeric", month: "short", timeZone: "UTC" })} ${hhmm}`;
}

// ค่าจาก URL อาจเป็น string, string[] (ใส่ซ้ำ) หรือไม่มี → เอาตัวแรกเสมอ
const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

// สร้างลิงก์ของหน้านี้ โดยใส่เฉพาะค่าที่มี (ไม่มี date/filter ก็ไม่ใส่ลง URL)
function href(mode: Mode, date?: string, filter?: Filter): string {
  const q = new URLSearchParams({ mode });
  if (date) q.set("date", date);
  if (filter && filter !== "all") q.set("filter", filter);
  return `/?${q}`;
}

// ---------- หน้าเว็บ ----------

export default async function Home({
  searchParams,
}: {
  searchParams: { [key: string]: string | string[] | undefined };
}) {
  // 1) อ่านค่าจาก URL เช่น /?mode=monthly&date=2026-10-01&filter=failed (ค่าแปลกๆ ใช้ค่าเริ่มต้น)
  const rawMode = first(searchParams.mode);
  const mode: Mode = MODES.some((m) => m.key === rawMode) ? (rawMode as Mode) : "daily";
  const rawDate = first(searchParams.date);
  const date = rawDate && /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : undefined; // กันค่าที่ไม่ใช่วันที่
  const rawFilter = first(searchParams.filter);
  const filter: Filter = FILTERS.some((f) => f.key === rawFilter) ? (rawFilter as Filter) : "all";
  const today = todayInBangkok();

  // 2) เรียก API 2 ตัวพร้อมกัน (Promise.all) ไม่ต้องรอตัวแรกเสร็จก่อน → หน้าโหลดเร็วขึ้น
  const query = new URLSearchParams({ mode, ...(date ? { date } : {}) });
  const [summaryResult, recentResult] = await Promise.all([
    getJson<Summary>(`/api/v1/reports/summary?${query}`),
    getJson<{ items: RecentSlip[] }>(`/api/v1/reports/recent?limit=${FETCH_ROWS}`),
  ]);
  // ถ้าได้ข้อความ (string) แปลว่า error → ตั้งเป็น null แล้วแสดงกล่อง error แทน
  const s = typeof summaryResult === "string" ? null : summaryResult;
  const recentAll = typeof recentResult === "string" ? null : recentResult.items;
  // กรองตามปุ่มที่เลือก แล้วเอาแค่ SHOW_ROWS ใบแรก (API เรียงใหม่ → เก่ามาให้แล้ว)
  const recent = recentAll?.filter((r) => filter === "all" || r.verdict === filter).slice(0, SHOW_ROWS) ?? null;

  // 3) เตรียมค่าที่ใช้วาด
  const peak = s ? Math.max(0, ...s.series.map((b) => Number(b.amount))) : 0; // ยอดของช่องที่สูงที่สุด
  const max = Math.max(1, peak); // แท่งสูงสุด = 100% (อย่างน้อย 1 กันหารด้วย 0 ตอนไม่มียอด)
  const prev = s ? shiftPeriod(mode, s.start, -1) : undefined;
  const next = s ? shiftPeriod(mode, s.start, 1) : undefined;
  const canGoNext = !!next && next <= currentPeriodStart(mode, today); // ห้ามกดไปช่วงในอนาคต
  // ปฏิทิน: ช่องว่างหน้าวันที่ 1 = วันในสัปดาห์ของวันที่ 1 (เช่น วันพุธ = 3 ช่อง)
  const leadingBlanks = s && mode === "monthly" ? toDate(s.start).getUTCDay() : 0;
  const updatedAt = new Date().toLocaleTimeString("th-TH", { timeZone: "Asia/Bangkok" });

  return (
    <>
      {/* แถบเมนูสีเข้มด้านบน: โลโก้ซ้าย เมนูขวา (เมนูที่เลือกอยู่เป็นสีมิ้นต์) */}
      <nav className="topbar">
        <div className="topbar-inner">
          <span className="logo">
            SLIP<b>GUARD</b>
          </span>
          <div className="menu">
            {MODES.map((m) => (
              // กดเมนูแล้วกลับไปช่วงปัจจุบันเสมอ จึงไม่ใส่ date
              <Link key={m.key} href={href(m.key)} className={m.key === mode ? "menu-item active" : "menu-item"}>
                {m.label}
              </Link>
            ))}
          </div>
        </div>
      </nav>

      <main className="page">
        {/* หัวข้อหน้า + ป้ายรีเฟรชอัตโนมัติ */}
        <header className="header">
          <p className="muted">สรุปยอดรับเงินผ่านสลิป</p>
          {/* รีเฟรชข้อมูลเองทุก 15 วินาที ตอน demo ส่งสลิปใน LINE แล้วจะเห็นขึ้นเองไม่ต้องกด */}
          <AutoRefresh seconds={15} />
        </header>

        {!s ? (
          // อ่านยอดไม่ได้: บอกเหตุผล + วิธีเช็กที่ใช้บ่อย
          <section className="card error">
            <strong>อ่านยอดไม่ได้</strong>
            <p>{summaryResult as string}</p>
            <ul>
              <li>
                เปิด <code>http://localhost:8000/healthz</code> ต้องเห็น <code>{'{"status":"ok"}'}</code>
              </li>
              <li>
                docker: <code>docker compose logs api --tail 50</code>
              </li>
              <li>
                ยังไม่มีตาราง: <code>python -m app.verify.db</code> (หรือรัน <code>run-local.bat</code>)
              </li>
            </ul>
          </section>
        ) : (
          <>
            {/* เลื่อนดูช่วงก่อนหน้า / ถัดไป */}
            <div className="period">
              <Link className="arrow" href={href(mode, prev, filter)} aria-label="ช่วงก่อนหน้า">
                ‹
              </Link>
              <span className="period-title">{periodTitle(mode, s.start)}</span>
              {canGoNext ? (
                <Link className="arrow" href={href(mode, next, filter)} aria-label="ช่วงถัดไป">
                  ›
                </Link>
              ) : (
                <span className="arrow disabled">›</span>
              )}
              {date && (
                <Link className="back" href={href(mode, undefined, filter)}>
                  กลับไปปัจจุบัน
                </Link>
              )}
            </div>

            {/* การ์ดยอดรวม (กว้าง) + การ์ด 3 สถานะ เรียงในแถวเดียว */}
            <section className="stats">
              <div className="card total">
                <span className="muted">ยอดรับ (สลิปที่ผ่าน)</span>
                <strong className="amount">฿{baht(s.total_amount)}</strong>
                <span className="muted">จาก {s.slip_count.toLocaleString("th-TH")} สลิป</span>
                {/* ยอด 0 แต่มีสลิปรอตรวจ = ยังไม่มีใบไหนผ่าน ✅ (เช่น ไม่มี key EasySlip → ระบบห้าม ✅ ทุกใบ)
                    เจอตอนทดสอบ LINE 21 พ.ย.: ยอด ฿0.00 ถูกต้อง แต่คนดูเข้าใจว่าหน้าเว็บพัง → บอกเหตุผลไว้ตรงนี้ */}
                {s.slip_count === 0 && s.status_counts.suspicious + s.status_counts.failed > 0 && (
                  <span className="hint">
                    ยังไม่มีสลิปที่ธนาคารยืนยัน ✅ · ⚠️ {s.status_counts.suspicious.toLocaleString("th-TH")} ใบรอร้านตรวจ
                  </span>
                )}
              </div>
              {(Object.keys(VERDICT) as Verdict[]).map((v) => (
                <div key={v} className={`card count ${VERDICT[v].tone}`}>
                  <span>
                    {VERDICT[v].icon} {VERDICT[v].text}
                  </span>
                  <strong>{s.status_counts[v].toLocaleString("th-TH")}</strong>
                  <span className="muted">ใบ</span>
                </div>
              ))}
            </section>

            {mode === "monthly" ? (
              // โหมดเดือน: ปฏิทิน ช่องไหนยอดมากสีเข้ม (แบบการ์ดปฏิทินใน UI kit)
              <section className="card">
                <div className="card-title">
                  <strong>ยอดรายวัน</strong>
                  <span className="muted">สูงสุด ฿{baht(String(peak))}</span>
                </div>
                <div className="calendar">
                  {/* หัวคอลัมน์ อา–ส */}
                  {WEEKDAYS.map((w) => (
                    <span key={w} className="cal-weekday">
                      {w}
                    </span>
                  ))}
                  {/* ช่องว่างก่อนวันที่ 1 ให้วันที่ 1 ตรงกับวันในสัปดาห์ที่ถูกต้อง */}
                  {Array.from({ length: leadingBlanks }, (_, i) => (
                    <span key={`blank-${i}`} />
                  ))}
                  {s.series.map((b) => {
                    const amount = Number(b.amount);
                    const classes = [
                      "cal-day",
                      `heat-${heat(amount, max)}`,
                      b.label === today ? "today" : "", // วันนี้มีกรอบ
                      b.label > today ? "future" : "", // วันที่ยังมาไม่ถึงจางลง
                    ].join(" ");
                    return (
                      <div key={b.label} className={classes} title={`฿${baht(b.amount)} (${b.slip_count} สลิป)`}>
                        <span className="cal-num">{Number(b.label.slice(8, 10))}</span>
                        <span className="cal-amount">{amount > 0 ? shortBaht(amount) : ""}</span>
                      </div>
                    );
                  })}
                </div>
              </section>
            ) : (
              // โหมดวัน/ปี: กราฟแท่ง ทำด้วย div + CSS ไม่ต้องลงไลบรารีกราฟเพิ่ม
              <section className="card">
                <div className="card-title">
                  <strong>ยอดราย{mode === "daily" ? "ชั่วโมง" : "เดือน"}</strong>
                  <span className="muted">สูงสุด ฿{baht(String(peak))}</span>
                </div>
                <div className="chart">
                  {s.series.map((b, i) => (
                    <div key={b.label} className="col">
                      {/* title = ข้อความที่ขึ้นตอนเอาเมาส์ชี้แท่ง */}
                      <div
                        className="bar"
                        title={`${b.label}: ฿${baht(b.amount)} (${b.slip_count} สลิป)`}
                        style={{ height: `${(Number(b.amount) / max) * 100}%` }}
                      />
                      <span className="tick">{showTick(mode, i) ? axisLabel(mode, b.label) : ""}</span>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </>
        )}

        {/* ตารางสลิปล่าสุด + ปุ่มกรองตามผล (ไม่ขึ้นกับช่วงที่เลือก) */}
        <section className="card">
          <div className="card-title">
            <strong>สลิปล่าสุด</strong>
          </div>
          <div className="filters">
            {FILTERS.map((f) => (
              <Link key={f.key} href={href(mode, date, f.key)} className={f.key === filter ? "chip active" : "chip"}>
                {f.label}
              </Link>
            ))}
          </div>
          {recent === null ? (
            <p className="muted">{recentResult as string}</p>
          ) : recent.length === 0 ? (
            <p className="muted">
              {filter === "all" ? "ยังไม่มีสลิป ลองส่งรูปสลิปเข้า LINE OA ของร้าน" : "ไม่มีสลิปแบบนี้ในรายการล่าสุด"}
            </p>
          ) : (
            // ห่อด้วย div ที่เลื่อนซ้ายขวาได้ จอมือถือแคบตารางจะได้ไม่ล้นออกนอกการ์ด
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>เวลา</th>
                    <th>ธนาคาร</th>
                    <th className="num">ยอด</th>
                    <th>ผล</th>
                    <th>เหตุผล</th>
                  </tr>
                </thead>
                <tbody>
                  {recent.map((r, i) => (
                    // ใช้ index เป็น key ได้เพราะรายการไม่ถูกเรียงใหม่/ลบบนหน้านี้
                    <tr key={i}>
                      <td>{slipTime(r.received_at, today)}</td>
                      <td>{r.bank ?? "–"}</td>
                      <td className="num">{r.amount ? `฿${baht(r.amount)}` : "อ่านไม่ได้"}</td>
                      <td>
                        <span className={`badge ${VERDICT[r.verdict].tone}`}>
                          {VERDICT[r.verdict].icon} {VERDICT[r.verdict].text}
                        </span>
                        {r.reviewed && <span className="muted small"> (ร้านตรวจแล้ว)</span>}
                      </td>
                      <td className="reason">{r.reasons.join(" · ") || "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </main>

      {/* ท้ายหน้าสีเข้ม */}
      <footer className="footer">
        SlipGuard · ข้อมูลจากระบบตรวจสลิปใน LINE OA · อัปเดตเมื่อ {updatedAt} น. (เวลาไทย)
      </footer>
    </>
  );
}
