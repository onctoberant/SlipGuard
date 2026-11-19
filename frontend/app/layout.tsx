// โครงหน้าเว็บที่ทุกหน้าใช้ร่วมกัน (แอ๊น)
// Next.js (App Router) จะเอาเนื้อหาของแต่ละหน้า (เช่น page.tsx) มาใส่ตรง {children}

import "./globals.css"; // สไตล์ทั้งเว็บ (สี, ขนาดตัวอักษร, การ์ด, กราฟ)

// ชื่อแท็บของเบราว์เซอร์
export const metadata = { title: "SlipGuard หลังบ้าน" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // lang="th" ให้เบราว์เซอร์/โปรแกรมอ่านหน้าจอรู้ว่าเนื้อหาเป็นภาษาไทย
    <html lang="th">
      <body>{children}</body>
    </html>
  );
}
