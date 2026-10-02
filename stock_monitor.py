#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
stock_monitor.py — เฝ้าราคาหุ้นพอร์ตส่วนตัว แจ้งเตือนผ่าน Telegram
================================================================
ราคา / % / สถานะ / การแจ้งเตือน ทำงานแบบ deterministic ล้วน ไม่ผ่าน AI
ข้อมูลออกนอกเครื่อง: Finnhub (ดึงราคา+ข่าว), Telegram (ส่งข้อความ)
และ Gemini เฉพาะ "หัวข้อข่าวสาธารณะ" เพื่อแปลเป็นไทย (ปิดได้ที่ NEWS_TRANSLATE_TH)

โหมดการใช้งาน:
    python3 stock_monitor.py            # เช็คราคา + แจ้งเตือนถ้าสถานะเปลี่ยน
    python3 stock_monitor.py --summary  # ส่งสรุปพอร์ต + ข่าว (ใช้ตอนเช้า)
    python3 stock_monitor.py --news     # ทดสอบดึงข่าวอย่างเดียว
    python3 stock_monitor.py --test     # ทดสอบว่าส่ง Telegram ได้จริง
    python3 stock_monitor.py --dry-run  # เช็คแต่ไม่ส่ง (พิมพ์ผลออกจอ)

หมายเหตุเรื่องข่าว: ดึงหัวข้อข่าวจริงจาก Finnhub แล้วให้ Gemini "แปล" เป็นไทย
อย่างเดียว (ไม่สรุป ไม่เลือกข่าว ไม่แตะราคา) เรียกวันละ 1 ครั้งตอนสรุปเช้า
ถ้าแปลไม่สำเร็จ หรือคำแปลมีตัวเลขที่ไม่มีในต้นฉบับ จะแสดงหัวข้ออังกฤษเดิมแทน
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

# ============================================================
# ส่วนที่ 1: ตั้งค่าพอร์ต — แก้ตรงนี้เวลาซื้อเพิ่ม/ขายออก/เปลี่ยนต้นทุน
# ============================================================

PORTFOLIO = {
    "AMD":  {"cost": 354.21},
    "MU":   {"cost": 799.58},
    "SPCX": {"cost": 161.86},
    # RKLB ขายออกไปแล้ว 1 ก.ย. 2026 (ต้นทุน $99.58 ขายที่ ~$63.92 = -35.81%)
    # ถ้าซื้อกลับเมื่อไหร่ ให้ลบ # ข้างหน้าบรรทัดล่างแล้วแก้ต้นทุนให้ตรง
    # "RKLB": {"cost": 99.58},
}

# เกณฑ์แจ้งเตือน (หน่วย: % เทียบต้นทุน)
HARD_STOP     = -15.0   # หลุดแนวนี้ = ฉุกเฉิน แจ้งทุกเวลารวมถึงกลางดึก
SOFT_WARNING  = -8.0    # เตือนล่วงหน้า
PROFIT_1      = +30.0   # กำไรระดับ 1
PROFIT_2      = +75.0   # กำไรระดับ 2

# ช่วงเวลาเงียบ (เวลาไทย) — ในช่วงนี้ส่งเฉพาะ HARD_STOP เท่านั้น
QUIET_START_HOUR = 0    # 00:00 น.
QUIET_END_HOUR   = 6    # ถึง 06:00 น.

# การดึงข่าว
NEWS_ENABLED       = True   # False = ไม่ต้องส่งข่าวเลย (เหลือแต่ราคา)
NEWS_TRANSLATE_TH  = True   # True = แปลหัวข้อข่าวเป็นไทยด้วย Gemini, False = อังกฤษต้นฉบับ
GEMINI_MODEL       = "gemini-flash-lite-latest"   # โมเดลที่ใช้แปล (ตัวเดียวกับที่ Hermes ใช้)
NEWS_LOOKBACK_DAYS = 3   # ย้อนหลังกี่วัน
NEWS_PER_STOCK     = 2   # เอาข่าวล่าสุดกี่ชิ้นต่อหุ้น 1 ตัว
NEWS_TOTAL_MAX     = 6   # รวมทั้งหมดไม่เกินกี่ชิ้น (กันข้อความยาวเกิน)
NEWS_SHOW_LINK     = True  # แสดงลิงก์ข่าวด้วยหรือไม่

# การทนต่อ API สะดุด — กันข้อความ "API พัง" เด้งบ่อยเกินจำเป็น
QUOTE_RETRIES        = 3   # ลองดึงราคาซ้ำกี่ครั้งต่อ 1 รอบ ก่อนถือว่าล้มเหลว
QUOTE_RETRY_WAIT     = 3   # เว้นกี่วินาทีระหว่างการลองซ้ำ
FAIL_STREAK_TO_ALERT = 2   # ต้องล้มเหลวติดกันกี่รอบถึงจะแจ้งเตือน (2 รอบ = ~30 นาที)

# ============================================================
# ส่วนที่ 2: ที่อยู่ไฟล์ต่างๆ (ปกติไม่ต้องแก้)
# ============================================================

HOME       = os.path.expanduser("~")
HERMES_ENV = os.path.join(HOME, ".hermes", ".env")
MY_ENV     = os.path.join(HOME, ".stock-monitor", "env")
STATE_FILE = os.path.join(HOME, ".stock-monitor", "state.json")
LOG_FILE   = os.path.join(HOME, ".stock-monitor", "monitor.log")

BANGKOK = timezone(timedelta(hours=7))


# ============================================================
# ส่วนที่ 3: เครื่องมือพื้นฐาน
# ============================================================

def log(message):
    """เขียน log ลงไฟล์ + พิมพ์ออกจอ"""
    stamp = datetime.now(BANGKOK).strftime("%Y-%m-%d %H:%M:%S")
    line = "[{}] {}".format(stamp, message)
    print(line)
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_env_file(path):
    """อ่านไฟล์ .env แบบง่ายๆ รองรับ KEY=value, มี/ไม่มี quote, มี/ไม่มี export"""
    result = {}
    if not os.path.exists(path):
        return result
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key:
                    result[key] = value
    except Exception as e:
        log("อ่านไฟล์ {} ไม่ได้: {}".format(path, e))
    return result


def get_secrets():
    """
    หา FINNHUB_API_KEY / TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
    ลำดับการค้นหา: ตัวแปรระบบ -> ~/.stock-monitor/env -> ~/.hermes/.env
    """
    merged = {}
    merged.update(load_env_file(HERMES_ENV))
    merged.update(load_env_file(MY_ENV))
    merged.update({k: v for k, v in os.environ.items() if v})

    def pick(*names):
        for n in names:
            if merged.get(n):
                return merged[n]
        return None

    return {
        "finnhub": pick("FINNHUB_API_KEY", "FINNHUB_KEY"),
        "gemini":  pick("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "token":   pick("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN", "BOT_TOKEN"),
        "chat_id": pick("TELEGRAM_CHAT_ID", "CHAT_ID", "TELEGRAM_ALLOWLIST"),
    }


def http_get_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "stock-monitor/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_telegram(token, chat_id, text):
    """ส่งข้อความเข้า Telegram (ลองซ้ำ 3 ครั้งถ้าเน็ตสะดุด)"""
    url = "https://api.telegram.org/bot{}/sendMessage".format(token)
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode("utf-8")

    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, data=payload)
            with urllib.request.urlopen(req, timeout=20) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                if result.get("ok"):
                    return True
                log("Telegram ตอบกลับผิดปกติ: {}".format(result))
        except Exception as e:
            log("ส่ง Telegram ไม่สำเร็จ (ครั้งที่ {}): {}".format(attempt, e))
        if attempt < 3:
            time.sleep(3)
    return False


# ============================================================
# ส่วนที่ 4: ตรรกะหลัก
# ============================================================

def fetch_quote(symbol, api_key):
    """
    ดึงราคาปัจจุบันจาก Finnhub — ลองซ้ำหลายครั้งก่อนยอมแพ้
    คืน None ถ้าดึงไม่ได้จริงๆ
    """
    url = "https://finnhub.io/api/v1/quote?symbol={}&token={}".format(
        urllib.parse.quote(symbol), urllib.parse.quote(api_key))

    for attempt in range(1, QUOTE_RETRIES + 1):
        try:
            data = http_get_json(url)
            price = data.get("c")
            # Finnhub คืน c=0 เมื่อ symbol ผิดหรือไม่มีข้อมูล
            if price and price > 0:
                return float(price)
            log("ราคา {} ที่ได้ไม่ถูกต้อง (ครั้งที่ {}): {}".format(
                symbol, attempt, data))
        except Exception as e:
            log("ดึงราคา {} ไม่สำเร็จ (ครั้งที่ {}): {}".format(symbol, attempt, e))

        if attempt < QUOTE_RETRIES:
            time.sleep(QUOTE_RETRY_WAIT)

    return None


def fetch_news(symbol, api_key):
    """
    ดึงหัวข้อข่าวล่าสุดของหุ้น 1 ตัวจาก Finnhub
    คืนค่าเป็น list ของ dict {headline, source, url} เรียงใหม่ไปเก่า
    ไม่มีการสรุป/ตีความใดๆ — ส่งต่อหัวข้อดิบตามที่สำนักข่าวเขียนมา
    """
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=NEWS_LOOKBACK_DAYS)
    url = ("https://finnhub.io/api/v1/company-news"
           "?symbol={}&from={}&to={}&token={}").format(
               urllib.parse.quote(symbol), start.isoformat(),
               today.isoformat(), urllib.parse.quote(api_key))
    try:
        data = http_get_json(url)
    except Exception as e:
        log("ดึงข่าว {} ไม่สำเร็จ: {}".format(symbol, e))
        return []

    if not isinstance(data, list):
        return []

    items = []
    for entry in data:
        headline = (entry.get("headline") or "").strip()
        if not headline:
            continue
        items.append({
            "headline": headline,
            "source": (entry.get("source") or "").strip(),
            "url": (entry.get("url") or "").strip(),
            "ts": entry.get("datetime") or 0,
        })

    items.sort(key=lambda x: x["ts"], reverse=True)
    return items[:NEWS_PER_STOCK]


def collect_news(api_key):
    """ดึงข่าวของทุกตัวในพอร์ต คืนเป็น dict {symbol: [ข่าว...]}"""
    result = {}
    for symbol in PORTFOLIO:
        news = fetch_news(symbol, api_key)
        if news:
            result[symbol] = news
        time.sleep(0.4)   # เว้นจังหวะกัน rate limit ฝั่ง Finnhub
    return result


def _numbers_in(text):
    """ดึงตัวเลขที่มี 2 หลักขึ้นไปออกมา (ตัดจุลภาค/จุดท้าย) ใช้ตรวจคำแปล"""
    found = set()
    for token in re.findall(r"\d[\d,.]*", text):
        digits = token.replace(",", "").rstrip(".")
        if len(digits.replace(".", "")) >= 2:
            found.add(digits)
    return found


def translate_headlines(headlines, gemini_key):
    """
    แปลหัวข้อข่าวเป็นภาษาไทยด้วย Gemini — เรียกครั้งเดียวต่อทั้งชุด
    คืน list ความยาวเท่าเดิม: ช่องไหนแปลผ่านการตรวจจะเป็นข้อความไทย
    ช่องไหนไม่ผ่านจะเป็น None (ผู้เรียกจะใช้อังกฤษเดิมแทน)
    คืน None ทั้งก้อนถ้าเรียก Gemini ไม่สำเร็จ
    """
    if not headlines or not gemini_key:
        return None

    prompt = (
        "Translate each English news headline in the JSON array below into Thai.\n"
        "Rules:\n"
        "- Translate only. Do not summarize, explain, or add anything.\n"
        "- Keep company names, ticker symbols, people's names and all numbers "
        "exactly as in the original.\n"
        "- Return ONLY a JSON array of strings, same length and same order.\n\n"
        + json.dumps(headlines, ensure_ascii=False)
    )
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           "{}:generateContent".format(GEMINI_MODEL))
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0,
                             "responseMimeType": "application/json"},
    }).encode("utf-8")

    result = None
    for attempt in range(1, 3):
        try:
            req = urllib.request.Request(url, data=body, headers={
                "Content-Type": "application/json",
                "x-goog-api-key": gemini_key,
            })
            with urllib.request.urlopen(req, timeout=40) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            if text.startswith("```"):
                text = text.strip("`").strip()
                if text.lower().startswith("json"):
                    text = text[4:].strip()
            result = json.loads(text)
            break
        except Exception as e:
            log("แปลข่าวไม่สำเร็จ (ครั้งที่ {}): {}".format(attempt, e))
            if attempt < 2:
                time.sleep(5)

    if not isinstance(result, list) or len(result) != len(headlines):
        if result is not None:
            log("คำแปลที่ได้รูปแบบไม่ถูกต้อง — ใช้หัวข้อต้นฉบับแทน")
        return None

    checked = []
    for original, thai in zip(headlines, result):
        if not isinstance(thai, str) or not thai.strip():
            checked.append(None)
            continue
        thai = " ".join(thai.split())
        # กันการแต่งตัวเลข: เลขทุกตัวในคำแปลต้องมีอยู่ในต้นฉบับ
        if not _numbers_in(thai) <= _numbers_in(original):
            log("คำแปลมีตัวเลขที่ไม่มีในต้นฉบับ — ใช้อังกฤษเดิม: {}".format(original))
            checked.append(None)
            continue
        checked.append(thai)
    return checked


def format_news_section(news_by_symbol, gemini_key=None):
    """จัดรูปแบบข่าวเป็นข้อความ — แปลไทยถ้าเปิดไว้และแปลสำเร็จ"""
    if not NEWS_ENABLED or not news_by_symbol:
        return []

    # จัดคิวแบบวนรอบ: ให้ทุกตัวได้ข่าวชิ้นแรกก่อน แล้วค่อยวนรอบถัดไป
    # เพื่อไม่ให้หุ้นตัวท้ายๆ ตกขบวนเพราะโควตาข้อความเต็มก่อน
    queue = []
    for round_index in range(NEWS_PER_STOCK):
        for symbol in PORTFOLIO:
            items = news_by_symbol.get(symbol, [])
            if round_index < len(items):
                queue.append((symbol, items[round_index]))

    selected = queue[:NEWS_TOTAL_MAX]
    if not selected:
        return []

    thai = None
    if NEWS_TRANSLATE_TH:
        thai = translate_headlines([item["headline"] for _, item in selected],
                                   gemini_key)

    if thai and any(thai):
        header = "📰 ข่าวล่าสุด (แปลไทยอัตโนมัติ — ต้นฉบับอยู่ในลิงก์)"
    elif NEWS_TRANSLATE_TH:
        header = "📰 ข่าวล่าสุด (รอบนี้แปลไม่สำเร็จ แสดงหัวข้อต้นฉบับ)"
    else:
        header = "📰 ข่าวล่าสุด (หัวข้อจากต้นทางโดยตรง)"

    lines = ["", header]
    for index, (symbol, item) in enumerate(selected):
        headline = (thai[index] if thai and thai[index] else item["headline"])
        source = " — {}".format(item["source"]) if item["source"] else ""
        lines.append("")
        lines.append("[{}] {}{}".format(symbol, headline, source))
        if NEWS_SHOW_LINK and item["url"]:
            lines.append(item["url"])

    if len(queue) > len(selected):
        lines.append("")
        lines.append("(แสดงเท่าที่พอดีข้อความ ยังมีข่าวอื่นอีก {} ชิ้น)".format(
            len(queue) - len(selected)))
    return lines


def classify(pct):
    """แปลง % กำไร/ขาดทุน เป็นระดับสถานะ"""
    if pct <= HARD_STOP:
        return "hard_stop"
    if pct <= SOFT_WARNING:
        return "warning"
    if pct >= PROFIT_2:
        return "profit_2"
    if pct >= PROFIT_1:
        return "profit_1"
    return "normal"


STATUS_LABEL = {
    "hard_stop": "🔴 หลุดจุดตัดขาดทุน",
    "warning":   "🟠 เข้าเขตเฝ้าระวัง",
    "profit_2":  "🟢 กำไรเกิน 75%",
    "profit_1":  "🟢 กำไรเกิน 30%",
    "normal":    "⚪ ปกติ",
}


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log("บันทึก state ไม่สำเร็จ: {}".format(e))


def in_quiet_hours(now):
    return QUIET_START_HOUR <= now.hour < QUIET_END_HOUR


def collect_prices(api_key):
    """ดึงราคาทุกตัว คืน (ผลลัพธ์, รายชื่อตัวที่ดึงไม่ได้)"""
    results = {}
    failed = []
    for symbol, cfg in PORTFOLIO.items():
        price = fetch_quote(symbol, api_key)
        if price is None:
            failed.append(symbol)
            continue
        cost = cfg["cost"]
        pct = (price - cost) / cost * 100.0
        results[symbol] = {
            "price": price,
            "cost": cost,
            "pct": pct,
            "status": classify(pct),
        }
        time.sleep(0.4)   # เว้นจังหวะกัน rate limit ฝั่ง Finnhub
    return results, failed


def format_line(symbol, info):
    return "{} | ${:,.2f} | {:+.2f}% | {}".format(
        symbol, info["price"], info["pct"], STATUS_LABEL[info["status"]])


# ============================================================
# ส่วนที่ 5: โหมดการทำงาน
# ============================================================

def run_check(secrets, dry_run=False):
    """เช็คราคา แจ้งเตือนเฉพาะตัวที่สถานะ 'เปลี่ยน' เพื่อไม่ให้สแปม"""
    now = datetime.now(BANGKOK)
    quiet = in_quiet_hours(now)

    results, failed = collect_prices(secrets["finnhub"])
    state = load_state()
    prev_statuses = state.get("statuses", {})
    alerts = []

    for symbol, info in results.items():
        old = prev_statuses.get(symbol)
        new = info["status"]
        if old == new:
            continue          # สถานะเดิม ไม่ต้องเตือนซ้ำ
        if new == "normal" and old in (None, "normal"):
            continue
        # ช่วงเวลาเงียบ: ส่งเฉพาะเรื่องฉุกเฉินจริงๆ
        if quiet and new != "hard_stop":
            prev_statuses[symbol] = new   # จำไว้ แต่ไม่ส่ง
            continue
        alerts.append((symbol, info, old))
        prev_statuses[symbol] = new

    # --- แจ้งเตือน API พัง ---
    # เตือนต่อเมื่อล้มเหลว "ติดกันหลายรอบ" เท่านั้น เพื่อไม่ให้ Finnhub
    # สะดุดแค่แป๊บเดียวแล้วเด้งข้อความรบกวน และเตือนครั้งเดียวจนกว่าจะหาย
    api_alerted = state.get("api_failure_alerted", False)
    fail_streak = state.get("api_fail_streak", 0)
    fail_streak = fail_streak + 1 if failed else 0

    if failed and fail_streak >= FAIL_STREAK_TO_ALERT and not api_alerted and not quiet:
        msg = ("⚠️ ปัญหาทางเทคนิค\n\n"
               "ดึงราคาไม่สำเร็จ: {}\n"
               "ล้มเหลวติดกัน {} รอบแล้ว\n"
               "อาจเกิดจาก API key หมดอายุ, ชนลิมิต Finnhub หรือเน็ตสะดุด\n"
               "ระบบจะพยายามใหม่อัตโนมัติในรอบถัดไป").format(
                   ", ".join(failed), fail_streak)
        if dry_run:
            print(msg)
        else:
            send_telegram(secrets["token"], secrets["chat_id"], msg)
        state["api_failure_alerted"] = True
    elif not failed and api_alerted:
        # กลับมาปกติแล้ว แจ้งให้รู้แล้วรีเซ็ตธง
        msg = "✅ ระบบดึงราคากลับมาทำงานปกติแล้ว"
        if dry_run:
            print(msg)
        else:
            send_telegram(secrets["token"], secrets["chat_id"], msg)
        state["api_failure_alerted"] = False

    state["api_fail_streak"] = fail_streak

    # --- ส่งการแจ้งเตือนราคา ---
    if alerts:
        lines = ["📊 แจ้งเตือนพอร์ตหุ้น", ""]
        for symbol, info, old in alerts:
            lines.append(format_line(symbol, info))
            if old and old != "normal":
                lines.append("   (เปลี่ยนจาก: {})".format(STATUS_LABEL.get(old, old)))
        lines.append("")
        lines.append("เวลา {} น.".format(now.strftime("%d/%m/%Y %H:%M")))
        lines.append("")
        lines.append("คำเตือน: ข้อมูลนี้จัดทำเพื่อการติดตามพอร์ตส่วนตัวเท่านั้น "
                     "มิใช่คำแนะนำในการซื้อขายหลักทรัพย์")
        msg = "\n".join(lines)
        if dry_run:
            print(msg)
        else:
            ok = send_telegram(secrets["token"], secrets["chat_id"], msg)
            log("ส่งแจ้งเตือน {} รายการ: {}".format(len(alerts), "สำเร็จ" if ok else "ล้มเหลว"))
    else:
        log("เช็คแล้ว ไม่มีสถานะเปลี่ยน ({} ตัว{})".format(
            len(results), ", ดึงไม่ได้ " + ",".join(failed) if failed else ""))

    state["statuses"] = prev_statuses
    state["last_check"] = now.isoformat()
    if not dry_run:
        save_state(state)


def run_summary(secrets, dry_run=False):
    """สรุปพอร์ตทั้งหมด — ใช้ตอนเช้า 07:00 ส่งทุกวันไม่ว่าสถานะจะเปลี่ยนหรือไม่"""
    now = datetime.now(BANGKOK)
    results, failed = collect_prices(secrets["finnhub"])

    lines = ["📈 สรุปพอร์ตประจำวัน {}".format(now.strftime("%d/%m/%Y")), ""]
    for symbol in PORTFOLIO:
        if symbol in results:
            lines.append(format_line(symbol, results[symbol]))
        else:
            lines.append("{} | ดึงราคาไม่สำเร็จ".format(symbol))

    if results:
        need_attention = [s for s, i in results.items()
                          if i["status"] in ("hard_stop", "warning")]
        lines.append("")
        if need_attention:
            lines.append("⚠️ ต้องดู: {}".format(", ".join(need_attention)))
        else:
            lines.append("✅ ไม่มีตัวไหนหลุดเกณฑ์เฝ้าระวัง")

    if NEWS_ENABLED:
        lines.extend(format_news_section(collect_news(secrets["finnhub"]),
                                         secrets.get("gemini")))

    lines.append("")
    lines.append("คำเตือน: ข้อมูลนี้จัดทำเพื่อการติดตามพอร์ตส่วนตัวเท่านั้น "
                 "มิใช่คำแนะนำในการซื้อขายหลักทรัพย์")
    msg = "\n".join(lines)

    if dry_run:
        print(msg)
        return

    ok = send_telegram(secrets["token"], secrets["chat_id"], msg)
    log("ส่งสรุปเช้า: {}".format("สำเร็จ" if ok else "ล้มเหลว"))

    # อัปเดต state ให้ตรงกับความจริง จะได้ไม่เตือนซ้ำในรอบถัดไป
    state = load_state()
    statuses = state.get("statuses", {})
    for symbol, info in results.items():
        statuses[symbol] = info["status"]
    state["statuses"] = statuses
    save_state(state)


def run_news(secrets, dry_run=False):
    """ดึงข่าวอย่างเดียว — ใช้ทดสอบว่าดึงข่าวได้ไหม"""
    if not NEWS_ENABLED:
        print("ปิดข่าวไว้ (NEWS_ENABLED = False)")
        return
    if NEWS_TRANSLATE_TH and not secrets.get("gemini"):
        print("⚠️ หา GEMINI_API_KEY / GOOGLE_API_KEY ไม่เจอ — จะแสดงหัวข้ออังกฤษ")
    news = collect_news(secrets["finnhub"])
    lines = format_news_section(news, secrets.get("gemini"))
    if not lines:
        print("ไม่พบข่าวในช่วง {} วันที่ผ่านมา (หรือดึงไม่สำเร็จ)".format(
            NEWS_LOOKBACK_DAYS))
        return
    msg = "\n".join(lines).lstrip()
    if dry_run:
        print(msg)
    else:
        ok = send_telegram(secrets["token"], secrets["chat_id"], msg)
        log("ส่งข่าว: {}".format("สำเร็จ" if ok else "ล้มเหลว"))


def run_test(secrets):
    now = datetime.now(BANGKOK)
    msg = ("🔧 ทดสอบระบบเฝ้าราคา\n\n"
           "ถ้าคุณเห็นข้อความนี้ แปลว่า script ติดตั้งถูกต้องแล้ว\n"
           "เวลาบนเครื่อง: {} น.").format(now.strftime("%d/%m/%Y %H:%M"))
    ok = send_telegram(secrets["token"], secrets["chat_id"], msg)
    print("ส่งข้อความทดสอบ: {}".format("สำเร็จ ✅" if ok else "ล้มเหลว ❌"))
    return ok


# ============================================================
# ส่วนที่ 6: จุดเริ่มต้นโปรแกรม
# ============================================================

def main():
    args = sys.argv[1:]
    dry_run = "--dry-run" in args

    secrets = get_secrets()

    missing = [name for name, key in
               [("FINNHUB_API_KEY", "finnhub"),
                ("TELEGRAM_BOT_TOKEN", "token"),
                ("TELEGRAM_CHAT_ID", "chat_id")]
               if not secrets[key]]
    if missing:
        print("❌ หาค่าต่อไปนี้ไม่เจอ: {}".format(", ".join(missing)))
        print("   ให้ใส่ไว้ในไฟล์ {}".format(MY_ENV))
        print("   รูปแบบ:  KEY=value  (บรรทัดละ 1 ค่า)")
        sys.exit(1)

    try:
        if "--test" in args:
            sys.exit(0 if run_test(secrets) else 1)
        elif "--summary" in args:
            run_summary(secrets, dry_run=dry_run)
        elif "--news" in args:
            run_news(secrets, dry_run=dry_run)
        else:
            run_check(secrets, dry_run=dry_run)
    except Exception as e:
        log("เกิดข้อผิดพลาดที่ไม่คาดคิด: {}".format(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
