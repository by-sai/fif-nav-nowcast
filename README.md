# FIF Pre-NAV Nowcast & Buy/Sell Zone Analyzer

ระบบวิเคราะห์ราคากองทุนรวมต่างประเทศ (Thai FIF) ล่วงหน้าที่ยังไม่ประกาศ NAV ทางการ เพื่อหาจังหวะเข้าซื้อ/ขายทำกำไรก่อนเวลาตัดยอด (Cut-off 15:30 น.) แทนการรอประกาศ NAV ทางการซึ่งมักล่าช้า 1–3 วันทำการ

## สถาปัตยกรรมโมเดล 3 ชั้น (3-Layer Pre-NAV Nowcasting Engine)

1. **Layer 1 — Master Fund + FX Hedge Bridge (`Official T_nav → Master T_master`)**
   - ดึง NAV ทางการย้อนหลังจาก Finnomena API และราคาปิดกองทุนหลัก + ค่าเงิน `USD/THB` (`THB=X`) จาก Yahoo Finance
   - ใช้ Ridge/OLS Regression 120 วันทำการล่าสุดคำนวณ $\alpha$, $\beta_{\text{master}}$, $\beta_{\text{fx}}$ เพื่อตรวจจับ **สัดส่วนป้องกันความเสี่ยงค่าเงิน (Implied FX Hedge Ratio)** อัตโนมัติ (เช่น `B-INNOTECH` ตรวจจับได้ ~75% Hedged ส่วน `SCBS&P500` เป็น Unhedged/Low Hedge)
2. **Layer 2 — Top Holdings + Valuation-Clock + Regional ETFs (`Master T_master → Today`)**
   - สำหรับกองทุนจดทะเบียนในลักเซมเบิร์กอย่าง **Fidelity Funds - Global Technology Fund Class Y-ACC-USD (`0P00019SEJ`)** ที่ตัดยอด ~16:00 CET (22:00 น. ไทย / ~10:00 น. นิวยอร์ก) ระบบผสาน **Bottom-Up Top 10 Holdings Attribution** (ปรับค่าเงิน `TWD`, `KRW`, `EUR` เป็น `USD` ครบถ้วน) กับ **Valuation-Clock Ridge Model** (แยกผลตอบแทน US Prev-Intraday / Overnight / Current-Intraday / EU / Asia)
   - สำหรับกองทุนอิง ETF สหรัฐฯ (`K-USXNDQ-A(A)` → `QQQ`, `SCBS&P500` → `IVV`) ระบบเชื่อมราคาปิด ETF และเสริมด้วย **Overnight Futures (`NQ=F` / `ES=F`) + ค่าเงิน `THB=X` ล่าสุดช่วงเช้าไทย**
3. **Layer 3 — Buy/Sell Zone Analyzer & Strictly Causal Backtester**
   - คำนวณ Technical Indicators ต่อเนื่องบนเส้นราคาคาดการณ์ (Drawdown จาก 52W High, RSI-14, EMA 20/50/200, Bollinger Bands, 60d Z-Score) และสรุปเป็น **Buy/Sell Zone Score (0–100)** พร้อมระดับราคาเป้าหมาย (Deep Value, Buy Zone, Fair Value, Take Profit)
   - ทดสอบย้อนหลังแบบ **No-Lookahead Walk-Forward** เปรียบเทียบกลยุทธ์ **Pre-NAV Tactical Dip-Buy** เทียบกับ **รอ NAV ทางการ (T+lag)**, **Monthly DCA** และ **Buy & Hold**

## กองทุนที่รองรับในระบบ

- **`B-INNOTECH`** — กองทุนเปิดบัวหลวงโกลบอลอินโนเวชั่นและเทคโนโลยี (Master: Fidelity Funds - Global Technology Fund Class Y-ACC-USD)
- **`B-INNOTECHRMF`** — กองทุนเปิดบัวหลวงโกลบอลอินโนเวชั่นและเทคโนโลยีเพื่อการเลี้ยงชีพ
- **`K-USXNDQ-A(A)`** — กองทุนเปิดเค หุ้นยูเอส ดัชนีเอ็นดีคิว 100-A (Master: Invesco QQQ)
- **`SCBS&P500`** — กองทุนเปิดไทยพาณิชย์ หุ้นยูเอส (Master: iShares Core S&P 500 IVV)
- **`K-ATECH`** — กองทุนเปิดเค เอเชีย เทคโนโลยี หุ้นทุน (Master: JPMorgan Pacific Technology Fund Class C USD)
- **`K-CHINA-A(D)`** — กองทุนเปิดเค ไชน่า หุ้นทุน-A ชนิดจ่ายเงินปันผล (Master: JPMorgan Funds - China Fund Class I USD)
- สามารถค้นหาและเพิ่มกองทุน FIF อื่น ๆ จาก Finnomena ได้ผ่านหน้า Web UI (`+ เพิ่มกองทุน`) หรือ `config/funds.json`

## วิธีใช้งาน CLI

```bash
# 1. วิเคราะห์ Pre-NAV และโซนราคาปัจจุบัน
python3 cli.py analyze B-INNOTECH

# 2. รัน Backtest เปรียบเทียบ Pre-NAV กับการรอ NAV ทางการ T+2
python3 cli.py backtest B-INNOTECH --years 2 --lag 2 --buy-threshold 60

# 3. ส่งออกรายงาน Markdown และ CSV ไปยังโฟลเดอร์ reports/
python3 cli.py report B-INNOTECH

# 4. อัปโหลดรายงานเข้า Google Drive โฟลเดอร์ Fund/ (เมื่อสั่งด้วยตนเอง)
python3 cli.py export-drive B-INNOTECH

# 5. เปิด FastAPI Web Dashboard (http://127.0.0.1:8000)
python3 cli.py serve --port 8000
```

## REST API Endpoints

- `GET /api/funds` — รายชื่อกองทุนทั้งหมด
- `GET /api/funds/{code}/analysis?range=1Y&refresh=false` — วิเคราะห์ 3-Layer Pre-NAV, Holdings Attribution, โซนราคา, ความแม่นยำย้อนหลัง
- `GET /api/funds/{code}/backtest?years=2&lag=2&buy_threshold=60` — ผลทดสอบย้อนหลัง 4 กลยุทธ์
- `POST /api/funds/{code}/simulate` — จำลองสถานการณ์ What-If ตลาดโลกและอัตราแลกเปลี่ยน
- `GET /api/search-funds?q=...` — ค้นหากองทุนจาก Finnomena
- `POST /api/funds/custom` — เพิ่มกองทุนใหม่เข้า `config/funds.json`
- `GET /api/export/{code}?format=csv|md` — ดาวน์โหลด CSV / Markdown Report

## การทดสอบระบบ

```bash
pytest -v tests/test_engine.py
```

## การใช้งานจากทุกที่ (Anywhere Access: Colab / GitHub Pages / Render / Portable HTML)

1. **Google Colab (เปิดจากมือถือ/แท็บเล็ต/เบราว์เซอร์ทุกเครื่อง พร้อมดึงราคาล่าสุด):**
   - เปิดไฟล์ `FIF_PreNAV_Nowcast_Colab.ipynb` ใน Google Drive โฟลเดอร์ `Fund/` แล้วเลือก **Runtime → Run all**
   - ดึงราคาจริงจาก Yahoo Finance + Finnomena แบบสด, แสดงแดชบอร์ด Interactive ในโน้ตบุ๊ก, บันทึกไฟล์ `FIF_PreNAV_Dashboard_Portable.html` กลับขึ้น Drive และเปิดเว็บแอป FastAPI ผ่าน Colab Port Forwarding ได้ในคลิกเดียว
2. **Portable Zero-Dependency HTML (`docs/index.html` / `reports/FIF_PreNAV_Dashboard_Portable.html`):**
   - เปิดดูแบบออฟไลน์ได้ทันทีจากทุกเบราว์เซอร์ (รองรับ Dark/Light Mode, สลับ 4 กองทุน, What-If Simulator, Backtest และกราฟ Canvas 2D)
   - สร้างใหม่ได้ด้วยคำสั่ง:
     ```bash
     python3 scripts/build_static_dashboard.py --refresh --output docs/index.html
     ```
3. **GitHub Pages (เว็บไซต์อัปเดตอัตโนมัติวันละ 3 รอบ + ปุ่มบังคับอัปเดตบนหน้าเว็บ):**
   - เวิร์กโฟลว์ `.github/workflows/daily-pages.yml` จะรัน `build_static_dashboard.py --refresh` อัตโนมัติจันทร์–ศุกร์ เวลา **09:30 / 14:30 / 15:00 น.** (เวลาไทย) และ deploy โฟลเดอร์ `docs/` ขึ้น GitHub Pages
   - บนหน้าเว็บมีปุ่ม **`↻ อัปเดตราคา`** เพื่อตรวจสอบสถานะรันล่าสุดบน GitHub Actions, สั่งบังคับอัปเดตทันที, หรือรีโหลดล้างแคชได้ตลอดเวลา
4. **Render / Docker (เว็บแอป FastAPI 24/7):**
   - ใช้ `render.yaml` (Render Blueprint Free Tier) หรือ `Dockerfile` เพื่อ deploy เซิร์ฟเวอร์ FastAPI + Web UI เต็มรูปแบบ (`uvicorn src.api:app --host 0.0.0.0 --port ${PORT:-8000}`)
