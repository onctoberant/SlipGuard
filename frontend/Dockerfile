# image ของหน้าเว็บ (Next.js) ใช้ตอน docker compose up
# node 20 บน alpine (Linux ขนาดเล็ก) เวอร์ชันเดียวกับใน CI
FROM node:20-alpine

# โฟลเดอร์ทำงานใน container (docker-compose.yml mount ./frontend มาที่นี่)
WORKDIR /app

# copy แค่ไฟล์รายชื่อ package ก่อน แล้วค่อย npm install
# docker จะ cache ขั้นนี้ไว้ แก้โค้ดแล้ว build ใหม่ไม่ต้องลง package ใหม่ทุกครั้ง
# (package-lock.json* มีดอกจัน = ถ้าไม่มีไฟล์นี้ก็ไม่ error)
COPY package.json package-lock.json* ./
RUN npm install

# copy โค้ดที่เหลือเข้า image
COPY . .

# รันแบบ dev (แก้โค้ดแล้ว reload เอง) port 3000 ตั้งไว้ใน package.json
CMD ["npm", "run", "dev"]
