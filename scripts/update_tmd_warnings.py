#!/usr/bin/env python3
"""ดึง "ประกาศเตือนภัยลักษณะอากาศ" ล่าสุดจากเว็บกรมอุตุนิยมวิทยา -> tmd_warnings.json

แหล่งข้อมูล
  1) https://www.tmd.go.th/warning-and-events/warning-storm  (รายการประกาศ เลขที่ xxx/25xx)
  2) https://www.tmd.go.th/api/xml/CAP                       (การแจ้งเตือนภัยแบบ CAP ที่ยังมีผล)

ใช้ Python มาตรฐานอย่างเดียว ถ้าดึงไม่ได้ทั้งสองแหล่งจะไม่เขียนทับไฟล์เดิม (และ exit 0 ให้ workflow ไม่ล้ม)
"""
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin

BASE = "https://www.tmd.go.th"
LIST_URL = BASE + "/warning-and-events/warning-storm?page=1&show=20"
CAP_URL = BASE + "/api/xml/CAP"
OUT = "tmd_warnings.json"
TZ = timezone(timedelta(hours=7))
UA = "Mozilla/5.0 (compatible; WeatherForecastDaily/1.0; +https://github.com/nawakonnakhonchai-wq/WeatherForecastDaily)"

TH_MONTHS = {m: i + 1 for i, m in enumerate([
    "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"])}


def get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "th,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def text(fragment):
    s = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def thai_date(s):
    """'08 ธันวาคม 2569' -> '2026-12-08'"""
    m = re.search(r"(\d{1,2})\s+(\S+)\s+(\d{4})", s or "")
    if not m or m.group(2) not in TH_MONTHS:
        return None
    y = int(m.group(3))
    y = y - 543 if y > 2400 else y
    return f"{y:04d}-{TH_MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}"


def abs_url(href):
    # เข้ารหัสภาษาไทยใน path ให้เป็นลิงก์ที่ใช้ได้ทุกที่
    return quote(urljoin(BASE, html.unescape(href)), safe=":/?&=%#-_.~")


def parse_list(page):
    items = []
    blocks = re.split(r'<div class="link-list-content"', page)[1:]
    for b in blocks:
        t = re.search(r'class="link-list-title"[^>]*>\s*<a href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not t:
            continue
        title = text(t.group(2))
        d = re.search(r'class="link-list-description"[^>]*>(.*?)</div>', b, re.S)
        cap = re.search(r'class="link-list-caption[^"]*"[^>]*>(.*)', b, re.S)
        cap_txt = text(cap.group(1)) if cap else ""
        date_txt = re.search(r"วันที่ข้อมูล:?\s*(\d{1,2}\s+\S+\s+\d{4})", cap_txt)
        cat = re.search(r"หมวดหมู่:\s*(\S+)", cap_txt)
        dept = re.search(r"หน่วยงาน:\s*(\S+)", cap_txt)
        no = re.search(r"\((\d+\s*/\s*\d{4})\)\s*$", title)
        issue = re.search(r"ฉบับที่\s*(\d+)", title)
        topic = re.sub(r"\s*ฉบับที่\s*\d+.*$", "", title).strip() or title
        items.append({
            "title": title,
            "topic": topic,
            "issue": int(issue.group(1)) if issue else None,
            "number": no.group(1).replace(" ", "") if no else None,
            "date": thai_date(date_txt.group(1)) if date_txt else None,
            "date_th": date_txt.group(1) if date_txt else None,
            "summary": text(d.group(1)) if d else "",
            "category": cat.group(1) if cat else None,
            "department": dept.group(1) if dept else None,
            "url": abs_url(t.group(1)),
        })
    return items


def parse_cap(xml_text):
    root = ET.fromstring(xml_text.encode("utf-8"))
    out = []
    for it in root.iter("item"):
        g = lambda k: (it.findtext(k) or "").strip()
        pub = g("pubDate")
        try:
            iso = parsedate_to_datetime(pub).astimezone(TZ).isoformat(timespec="minutes")
        except Exception:
            iso = None
        out.append({"title": g("title"), "description": text(g("description")),
                    "published": iso, "url": g("link"), "id": g("guid")})
    return out


def main():
    result = {
        "updated_at": datetime.now(TZ).isoformat(timespec="minutes"),
        "source": BASE + "/warning-and-events/warning-storm",
        "announcements": [],
        "cap_alerts": [],
    }
    ok = False
    try:
        result["announcements"] = parse_list(get(LIST_URL))
        ok = ok or bool(result["announcements"])
        print(f"announcements: {len(result['announcements'])}")
    except Exception as e:
        print(f"WARN announcements: {e}", file=sys.stderr)
    try:
        result["cap_alerts"] = parse_cap(get(CAP_URL))
        ok = True
        print(f"cap alerts: {len(result['cap_alerts'])}")
    except Exception as e:
        print(f"WARN CAP: {e}", file=sys.stderr)

    if not ok:
        print("ดึงข้อมูลจาก TMD ไม่ได้ — คงไฟล์เดิมไว้", file=sys.stderr)
        return
    if not result["announcements"]:
        # รายการประกาศดึงไม่ได้รอบนี้ -> ใช้ของเดิมไว้ก่อน
        try:
            with open(OUT, encoding="utf-8") as f:
                result["announcements"] = json.load(f).get("announcements", [])
        except Exception:
            pass
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
