// ตัวรีเฟรชข้อมูลอัตโนมัติ (แอ๊น)
// "use client" = ไฟล์นี้รันในเบราว์เซอร์ (ต้องใช้ setInterval ซึ่งฝั่ง server ทำไม่ได้)
// router.refresh() ขอให้ server render page.tsx ใหม่ → ได้ยอดล่าสุดโดยไม่ต้องโหลดทั้งหน้า/ไม่กระพริบ
"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function AutoRefresh({ seconds }: { seconds: number }) {
  const router = useRouter();

  useEffect(() => {
    // ตั้งเวลาให้รีเฟรชทุก `seconds` วินาที
    const id = setInterval(() => router.refresh(), seconds * 1000);
    // ปิดตัวจับเวลาเมื่อออกจากหน้า (ไม่งั้นจะรีเฟรชค้างอยู่เบื้องหลัง)
    return () => clearInterval(id);
  }, [router, seconds]); // ตั้งใหม่เฉพาะตอนค่าพวกนี้เปลี่ยน

  return <span className="live">● อัปเดตอัตโนมัติทุก {seconds} วินาที</span>;
}
