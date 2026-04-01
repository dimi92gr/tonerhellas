#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TonerHellas.com → XML → FTP → WP All Import
=============================================
1. Scrape κατηγορία (τίτλος, SKU, τιμή, διαθεσιμότητα)
2. XML εξαγωγή
3. FTP upload στο WordPress server
4. WP All Import τραβάει αυτόματα

pip install requests beautifulsoup4 lxml

Χρήση:
    python tonerhellas_scraper.py              (scrape + FTP upload)
    python tonerhellas_scraper.py --no-upload  (μόνο scrape, χωρίς FTP)
    python tonerhellas_scraper.py --setup      (ρύθμιση καθημερινής εκτέλεσης)
"""

import requests
from bs4 import BeautifulSoup
import xml.etree.ElementTree as ET
from xml.dom import minidom
import re
import sys
import os
import time
import ftplib
from datetime import datetime
from pathlib import Path


# ══════════════════════════════════════════════════════════════════
#  ΡΥΘΜΙΣΕΙΣ — ΑΛΛΑΞΕ ΕΔΩ
# ══════════════════════════════════════════════════════════════════

# URL κατηγορίας
URL = "https://www.tonerhellas.com/analosima-ektipoton/toner/?filter_symbatothta=%cf%83%cf%85%ce%bc%ce%b2%ce%b1%cf%84%cf%8c"

# FTP στοιχεία
FTP_HOST = "185.25.23.17"           # π.χ. ftp.e-avgoustis.gr
FTP_PORT = 21
FTP_USER = "avgou_333249"
FTP_PASS = "mTt2Bm#5fW%tjo4m"
FTP_PATH = "/public_html/wp-content/uploads/wpallimport/files/"
FTP_FILENAME = "tonerhellas_toner_symbata.xml"

# Καθυστέρηση μεταξύ σελίδων (δευτερόλεπτα)
DELAY = 1.5

# Όνομα τοπικού XML
OUTPUT_NAME = "tonerhellas_toner_symbata"

# ══════════════════════════════════════════════════════════════════

SCRIPT_DIR = Path(__file__).parent


def log(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(SCRIPT_DIR / "tonerhellas_log.txt", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now().strftime('%Y-%m-%d')} {line}\n")


def parse_price(text):
    text = text.replace("€", "").replace("\xa0", "").strip()
    text = re.sub(r'\.(\d{3})', r'\1', text)
    text = text.replace(",", ".")
    m = re.search(r'(\d+\.?\d*)', text)
    return float(m.group(1)) if m else 0.0


# ══════════════════════════════════════════════════════════════════
#  1. SCRAPING
# ══════════════════════════════════════════════════════════════════

def scrape_page(session, url):
    resp = session.get(url)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    products = []

    for item in soup.find_all("div", class_=re.compile(r"product-grid-item")):
        p = {"title": "", "url": "", "sku": "", "price": "",
             "price_num": 0.0, "availability": "Σε απόθεμα", "image": ""}

        # Τίτλος + URL
        t = item.find(class_="wd-entities-title")
        if t:
            a = t.find("a")
            if a:
                p["title"] = a.get_text(strip=True)
                p["url"] = a.get("href", "")

        # SKU
        btn = item.find("a", class_=re.compile(r"add-to-cart"))
        if btn:
            p["sku"] = btn.get("data-product_sku", "")
        if not p["sku"]:
            p["sku"] = item.get("data-id", "")

        # Τιμή
        ps = item.find("span", class_="price")
        if ps:
            ins = ps.find("ins")
            if ins:
                bdi = ins.find("bdi")
            else:
                d = ps.find("del")
                if d:
                    d.decompose()
                bdi = ps.find("bdi")
            if bdi:
                p["price"] = bdi.get_text(strip=True)
                p["price_num"] = parse_price(p["price"])

        # Διαθεσιμότητα
        if "outofstock" in " ".join(item.get("class", [])):
            p["availability"] = "Εξαντλημένο"
        if item.find("span", class_=re.compile(r"out-of-stock")):
            p["availability"] = "Εξαντλημένο"

        # Εικόνα
        img_a = item.find("a", class_="product-image-link")
        if img_a:
            img = img_a.find("img")
            if img:
                src = img.get("src", "")
                if src and "svg" not in src:
                    p["image"] = src

        if p["title"]:
            products.append(p)

    return products, soup


def get_pages(soup):
    pg = soup.find("ul", class_=re.compile(r"page-numbers"))
    if pg:
        mx = 1
        for el in pg.find_all(["a", "span"]):
            t = el.get_text(strip=True)
            if t.isdigit():
                mx = max(mx, int(t))
        return mx
    return 1


def scrape_all(session):
    all_p = []

    log("Σελίδα 1...")
    products, soup = scrape_page(session, URL)
    all_p.extend(products)
    log(f"  → {len(products)} προϊόντα")

    total = get_pages(soup)
    log(f"Σύνολο σελίδων: {total}")

    for pg in range(2, total + 1):
        time.sleep(DELAY)

        if "?" in URL:
            base, params = URL.split("?", 1)
            url = f"{base.rstrip('/')}/page/{pg}/?{params}"
        else:
            url = f"{URL.rstrip('/')}/page/{pg}/"

        log(f"Σελίδα {pg}/{total}...")
        try:
            products, _ = scrape_page(session, url)
            all_p.extend(products)
            log(f"  → {len(products)} (σύνολο: {len(all_p)})")
        except Exception as e:
            log(f"  ✗ Σφάλμα: {e}")

    return all_p


# ══════════════════════════════════════════════════════════════════
#  2. XML EXPORT
# ══════════════════════════════════════════════════════════════════

def to_xml(products, output_file):
    in_s = sum(1 for p in products if p["availability"] == "Σε απόθεμα")
    out_s = sum(1 for p in products if p["availability"] == "Εξαντλημένο")

    root = ET.Element("products")
    root.set("date", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    root.set("count", str(len(products)))
    root.set("in_stock", str(in_s))
    root.set("out_of_stock", str(out_s))

    for p in products:
        pr = ET.SubElement(root, "product")
        ET.SubElement(pr, "title").text = p["title"]
        ET.SubElement(pr, "sku").text = p["sku"]
        ET.SubElement(pr, "price").text = p["price"]
        ET.SubElement(pr, "price_numeric").text = f"{p['price_num']:.2f}"
        ET.SubElement(pr, "availability").text = p["availability"]
        ET.SubElement(pr, "image").text = p["image"]
        ET.SubElement(pr, "url").text = p["url"]

    xml_str = ET.tostring(root, encoding="unicode")
    pretty = minidom.parseString(xml_str).toprettyxml(indent="  ", encoding="UTF-8").decode("UTF-8")
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(pretty)


# ══════════════════════════════════════════════════════════════════
#  3. FTP UPLOAD
# ══════════════════════════════════════════════════════════════════

def upload_ftp(local_file):
    log(f"FTP Upload → {FTP_HOST}...")
    try:
        ftp = ftplib.FTP()
        ftp.connect(FTP_HOST, FTP_PORT, timeout=30)
        ftp.login(FTP_USER, FTP_PASS)

        # Πήγαινε στο φάκελο
        try:
            ftp.cwd(FTP_PATH)
        except:
            dirs = FTP_PATH.strip("/").split("/")
            cur = "/"
            for d in dirs:
                cur = cur.rstrip("/") + "/" + d
                try:
                    ftp.cwd(cur)
                except:
                    try:
                        ftp.mkd(cur)
                        ftp.cwd(cur)
                    except:
                        pass

        with open(local_file, "rb") as f:
            ftp.storbinary(f"STOR {FTP_FILENAME}", f)

        ftp.quit()
        size = os.path.getsize(local_file)
        log(f"✓ Upload OK! ({size:,} bytes)")
        return True
    except Exception as e:
        log(f"✗ FTP σφάλμα: {e}")
        return False


# ══════════════════════════════════════════════════════════════════
#  4. SCHEDULED TASK
# ══════════════════════════════════════════════════════════════════

def setup_task():
    script_path = os.path.abspath(__file__)
    python_path = sys.executable
    task_name = "TonerHellas_Daily_Sync"

    print()
    print("=" * 55)
    print("  Ρύθμιση καθημερινής εκτέλεσης")
    print("=" * 55)
    print(f"\n  Python: {python_path}")
    print(f"  Script: {script_path}\n")

    run_time = input("  Ώρα εκτέλεσης (π.χ. 06:00): ").strip() or "06:00"

    cmd = (
        f'schtasks /create /tn "{task_name}" '
        f'/tr "\"{python_path}\" \"{script_path}\"" '
        f'/sc daily /st {run_time} /f'
    )

    print(f"\n  {cmd}\n")
    if input("  Δημιουργία; (y/n): ").strip().lower() == "y":
        os.system(cmd)
        print(f"\n  ✓ Θα τρέχει κάθε μέρα στις {run_time}")
        print(f"  Διαγραφή: schtasks /delete /tn \"{task_name}\" /f")
    else:
        print("  Ακυρώθηκε.")


# ══════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════

def main():
    print()
    print("=" * 55)
    print("  TonerHellas → XML → FTP → WP All Import")
    print("=" * 55)
    print()

    if "--setup" in sys.argv:
        setup_task()
        return

    no_upload = "--no-upload" in sys.argv

    # Ελεγχος FTP config
    if not no_upload and "ΒΑΛΕ" in FTP_HOST:
        log("⚠ Συμπλήρωσε τα FTP στοιχεία στο πάνω μέρος του script!")
        log("  Θα τρέξει μόνο scrape χωρίς upload.")
        no_upload = True

    start = time.time()

    # Session
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "el-GR,el;q=0.9,en;q=0.8",
    })

    # ── SCRAPE ──
    products = scrape_all(session)

    if not products:
        log("⚠ Δεν βρέθηκαν προϊόντα!")
        sys.exit(1)

    in_s = sum(1 for p in products if p["availability"] == "Σε απόθεμα")
    out_s = sum(1 for p in products if p["availability"] == "Εξαντλημένο")
    today = datetime.now().strftime("%Y%m%d")

    # ── XML ──
    xml_stable = SCRIPT_DIR / f"{OUTPUT_NAME}.xml"
    to_xml(products, str(xml_stable))

    xml_backup = SCRIPT_DIR / f"{OUTPUT_NAME}_{today}.xml"
    to_xml(products, str(xml_backup))

    log(f"\n✓ XML: {xml_stable}")
    log(f"✓ Backup: {xml_backup}")

    # ── FTP UPLOAD ──
    if no_upload:
        log("\nΠαράλειψη FTP upload.")
    else:
        log("")
        if upload_ftp(str(xml_stable)):
            log(f"\n✓ Το XML είναι online!")
            log(f"  Βάλε στο WP All Import αυτό το URL:")
            log(f"  https://SITE-SOY.gr/wp-content/uploads/wpallimport/files/{FTP_FILENAME}")

    # ── ΑΝΑΦΟΡΑ ──
    elapsed = time.time() - start
    print()
    log(f"{'='*55}")
    log(f"ΟΛΟΚΛΗΡΩΘΗΚΕ!")
    log(f"Σύνολο: {len(products)} | Απόθεμα: {in_s} | Εξαντλημένα: {out_s}")
    log(f"Χρόνος: {int(elapsed//60)}λ {int(elapsed%60)}δ")
    log(f"{'='*55}")


if __name__ == "__main__":
    main()
