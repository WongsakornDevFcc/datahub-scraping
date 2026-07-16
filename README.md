# datahub-scraping

Web scraper สำหรับ **TCEB MICE DataHub** — https://datahub.tceb.or.th
(ระบบสารสนเทศเพื่อจัดเก็บและวิเคราะห์ข้อมูลขนาดใหญ่ของอุตสาหกรรมไมซ์ โดย สสปน.)

เว็บเป็น React SPA ที่คุยกับ JSON backend ของตัวเองที่ `/core-api/...`
สคริปต์จึงยิงตรงเข้า API นั้น — ได้ข้อมูลเป็นโครงสร้างสะอาด ไม่ต้อง parse HTML

## วิธีใช้

ต้องมี **Python 3.8+** (ไม่ต้องลง dependency ใด ๆ — ใช้ standard library ล้วน)

```bash
python scrape.py            # ดึงข้อมูลทั้งหมดลงโฟลเดอร์ ./output
python scrape.py my_dir     # กำหนดโฟลเดอร์ปลายทางเอง
python scrape.py --selftest # ตรวจ logic แบบ offline (ไม่ยิงเน็ต)
```

**ข้อมูลในแดชบอร์ด (Power BI)** — แยกสคริปต์ต่างหาก เพราะต้องใช้ browser (ดู
[`scrape_dashboards_data.py`](scrape_dashboards_data.py)):

```bash
pip install playwright && playwright install chromium   # ครั้งเดียว
python scrape_dashboards_data.py            # ดึงตัวเลขเบื้องหลังทุกแดชบอร์ด
python scrape.py --with-dashboard-data      # หรือรันพ่วงท้าย scrape.py ทีเดียว
```

> เว็บอยู่หลัง Cloudflare — สคริปต์ตั้ง browser User-Agent ไว้แล้ว (ถ้าใช้ UA
> เริ่มต้นของ urllib จะโดน 403) เข้าถึงแบบสาธารณะ ไม่ต้อง login

## API map (endpoint ที่ใช้ทั้งหมด)

Base: `https://datahub.tceb.or.th/core-api`

| ส่วน | list | detail | data |
|---|---|---|---|
| Datasets | `/datasource/public?IsActivated=true` | `/datasource/by-url-slug?urlSlug=` | `/datasource/by-url-slug/download?urlSlug=&type=json\|csv` |
| Dashboards | `/dashboard/public?IsActivated=true` | `/dashboard/by-url-slug?urlSlug=` | — (embed viz) |
| Insight reports | `/insight-reports/public?IsActivated=true` | `/insight-reports/by-url-slug?urlSlug=` | ไฟล์แนบผ่าน `srcUrl` |
| Trade associations | `/datasource/association-list` | — | — |
| Reference | `/mst-datasource-category`, `/data-source-tags`, `/mst-insight-category`, `/insight-report-tags`, `/insight-reports/public/year` | | |

## โครงสร้างผลลัพธ์ (`output/`)

```
output/
├── catalog/            metadata ของชุดข้อมูล (list + นิยาม field ราย dataset)
│   ├── datasets.json
│   └── datasets/<slug>.json
├── data/               ★ ข้อมูลจริง — rows ของแต่ละ dataset (.json + .csv)
│   ├── <slug>.json
│   └── <slug>.csv
├── dashboards/         รายการ + detail ของแดชบอร์ด (มี embedSrc)
│   ├── _list.json
│   ├── <slug>.json
│   └── data/<slug>.json   ★ ตัวเลขเบื้องหลังแต่ละ visual (Power BI querydata/DSR ดิบ)
├── insight-reports/    รายงานวิเคราะห์ + ไฟล์แนบ
│   ├── _list.json
│   ├── <slug>.json
│   └── files/<name>
├── reference/          ตารางอ้างอิง: หมวดหมู่ / tag / ปี
└── trade-associations.json   ไดเรกทอรีสมาคมการค้า (15 กลุ่ม)
```

แต่ละโฟลเดอร์มี `README.md` อธิบายเนื้อหาของส่วนนั้นโดยเฉพาะ

## ขอบเขต & ข้อจำกัด

- ดึงเฉพาะข้อมูล **สาธารณะ** (`IsActivated=true`) เท่านั้น
- **Open API** `/api/v1/...` ต้องลงทะเบียนขอ access token — สคริปต์ไม่แตะ ใช้ปุ่ม
  "ดาวน์โหลดข้อมูล" ที่เป็น public แทน (endpoint `/datasource/by-url-slug/download`)
- Dashboard เป็น **Power BI publish-to-web** (สาธารณะ ไม่ต้อง login) — `embedSrc`
  ฝัง iframe จาก Power BI cloud ตัวเลขจริงมาจาก `querydata` API ของ Power BI ไม่ใช่
  `/core-api` ดึงด้วย `scrape_dashboards_data.py` (ได้ผลลัพธ์ DSR ดิบ) แล้วแปลงเป็น
  CSV ด้วย `dsr_flatten.py` (รองรับ card / ตารางแบน / matrix ชั้นเดียว — shape ที่ยัง
  ไม่รองรับจะข้ามพร้อมเก็บ raw ไว้) หลายแดชบอร์ด (กลุ่ม MICE performance) ใช้ข้อมูลชุด
  เดียวกับ `data/*.csv` ที่โหลดไว้แล้ว — ที่ได้เพิ่มจริงคือกลุ่ม TPSO/การค้า
- โปรดเคารพ [ข้อกำหนดการให้บริการ](https://datahub.tceb.or.th/terms-and-condition)
  ของเว็บ — สคริปต์หน่วง 0.5 วินาทีต่อ request เพื่อไม่ให้ยิงถี่เกินไป
