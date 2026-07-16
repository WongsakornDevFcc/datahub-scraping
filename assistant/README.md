# MICE Data Assistant

แชท AI (Streamlit + Azure OpenAI) ที่ตอบคำถามโดย**อ้างอิงข้อมูล MICE ที่ scrape มา**
ในโฟลเดอร์ [`../output`](../output/README.md) — ต่อยอดจาก `scrape.py`

## ติดตั้ง & รัน

```bash
cd assistant
pip install -r requirements.txt
cp .env.example .env        # แล้วกรอกค่า Azure จริง
python -m streamlit run app.py
```

> ใช้ `python -m streamlit ...` (ไม่ใช่ `streamlit ...`) เพราะ Python จาก Microsoft
> Store ไม่ได้ใส่โฟลเดอร์ `Scripts` ลง PATH — เรียกผ่าน module จึงไม่ต้องแก้ PATH

ต้องมีข้อมูลก่อน — ถ้ายังไม่มี `../output` ให้รัน `python ../scrape.py` ก่อน

## ตั้งค่า (`.env`)

| ตัวแปร | คือ |
|---|---|
| `AZURE_OPENAI_ENDPOINT` | `https://<resource>.openai.azure.com` |
| `AZURE_OPENAI_API_KEY` | คีย์ของ resource |
| `AZURE_OPENAI_DEPLOYMENT` | ชื่อ deployment (เช่น `gpt5.6terra`) |
| `AZURE_OPENAI_API_VERSION` | ค่าเริ่มต้น `2024-12-01-preview` — ถ้าโมเดลใหม่กว่านี้ให้ใช้เวอร์ชันที่ deployment รองรับ |
| `AZURE_OPENAI_MAX_TOKENS` | เพดาน token ของคำตอบ (ใช้ `max_completion_tokens`) |
| `AZURE_OPENAI_REASONING_EFFORT` | ตั้งเฉพาะ deployment ที่เป็น reasoning model |

## ทำงานยังไง

1. `knowledge.py` โหลดข้อมูลจาก `../output` → สร้างดัชนีในหน่วยความจำ
2. ทุกคำถาม: จับคู่ชุดข้อมูลที่เกี่ยวข้องด้วย **character 3-gram overlap**
   (เบา ไม่ต้องมี vector DB และรองรับภาษาไทยที่ไม่มีช่องว่างระหว่างคำ)
3. ยัด "สารบัญข้อมูลทั้งหมด" + ตาราง CSV ของชุดข้อมูลที่ตรงที่สุด (สูงสุด ~60k ตัวอักษร)
   เข้าไปใน system prompt แล้วให้โมเดลตอบโดยอ้างอิงข้อมูลนั้น
4. คำตอบ stream แบบ real-time; system prompt กำชับให้ตอบเฉพาะจากข้อมูลจริง ไม่เดา

## หมายเหตุการออกแบบ

- ไม่ส่ง `temperature` (โมเดล reasoning ตระกูล gpt-5/o-series มักรับได้แค่ค่า default)
  และใช้ `max_completion_tokens` ตามที่ Azure กำหนดสำหรับโมเดลรุ่นใหม่
- retrieval แบบ 3-gram เหมาะกับ corpus เล็ก (9 datasets) — ถ้าข้อมูลโตขึ้นมากค่อยเปลี่ยน
  ไปใช้ embeddings + vector store
- ตรวจ logic แบบ offline (ไม่ต้องต่อ Azure): `python knowledge.py`
