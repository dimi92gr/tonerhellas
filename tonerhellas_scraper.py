#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TonerHellas.com Scraper → XML → FTP Upload
(GitHub Actions version - FTP handled by Python)
"""

import requests
from bs4 import BeautifulSoup
import xml.etree.ElementTree as ET
from xml.dom import minidom
import re
import os
import sys
import time
import ftplib
from datetime import datetime

URL = "https://www.tonerhellas.com/analosima-ektipoton/toner/?filter_symbatothta=%cf%83%cf%85%ce%bc%ce%b2%ce%b1%cf%84%cf%8c"
DELAY = 1.5
OUTPUT_DIR = "output"
OUTPUT_FILE = "tonerhellas_toner_symbata.xml"
FTP_REMOTE_DIR = "/public_html/wp-content/uploads/wpallimport/files/"


def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")


def parse_price(text):
    text = text.replace("€", "").replace("\xa0", "").strip()
    text = re.sub(r'\.(\d{3})', r'\1', text)
    text = text.replace(",", ".")
    m = re.search(r'(\d+\.?\d*)', text)
    return float(m.group(1)) if m else 0.0


# ── SCRAPING ──

def scrape_page(session, url):
    resp = session.get(url)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    products = []

    for item in soup.find_all("div", class_=re.compile(r"product-grid-item")):
        p = {"title": "", "url": "", "sku": "", "price": "",
             "price_num": 0.0, "availability": "Σε απόθεμα", "image": ""}

        t = item.find(class_="wd-entities-title")
        if t:
            a = t.find("a")
            if a:
                p["title"] = a.get_text(strip=True)
                p["url"] = a.get("href", "")

        btn = item.find("a", class_=re.compile(r"add-to-cart"))
        if btn:
            p["sku"] = btn.get("data-product_sku", "")
        if not p["sku"]:
            p["sku"] = item.get("data-id", "")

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

        if "outofstock" in " ".join(item.get("class", [])):
            p["availability"] = "Εξαντλημένο"
        if item.find("span", class_=re.compile(r"out-of-stock")):
            p["availability"] = "Εξαντλημένο"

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


# ── XML ──

def to_xml(products, output_file):
    in_s = sum(1 for p in products if p["availability"] == "Σε απόθεμα")
    out_s = sum(1 for p in products if p["availability"] == "Εξαντλημένο")

    root = ET.Element("products")
    root.set("date", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    root.set("count", str(len(products)))
    root.set("in_stock", str(in_s))
    root.set("out_of_stock", str(out_s))
    root.set("source", "tonerhellas.com")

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


# ── FTP UPLOAD ──

def upload_ftp(local_file, host, user, password):
    log(f"FTP σύνδεση → {host}...")

    try:
        ftp = ftplib.FTP()
        ftp.connect(host, 21, timeout=30)
        log(f"  ✓ Σύνδεση OK")
    except Exception as e:
        log(f"  ✗ Αδύνατη σύνδεση στο {host}: {e}")
        return False

    try:
        ftp.login(user, password)
        log(f"  ✓ Login OK (user: {user})")
    except Exception as e:
        log(f"  ✗ Login FAILED (user: {user}): {e}")
        log(f"    Ελέγξτε τα FTP_USER και FTP_PASS secrets στο GitHub!")
        ftp.quit()
        return False

    # Δοκίμασε να μπεις στο φάκελο
    try:
        ftp.cwd(FTP_REMOTE_DIR)
        log(f"  ✓ Φάκελος: {FTP_REMOTE_DIR}")
    except:
        log(f"  ⚠ Ο φάκελος {FTP_REMOTE_DIR} δεν υπάρχει, δοκιμάζω εναλλακτικά...")
        # Δοκίμασε χωρίς /public_html
        alt_dirs = [
            "/httpdocs/wp-content/uploads/wpallimport/files/",
            "/wp-content/uploads/wpallimport/files/",
            "/www/wp-content/uploads/wpallimport/files/",
            "/htdocs/wp-content/uploads/wpallimport/files/",
        ]
        found = False
        for alt in alt_dirs:
            try:
                ftp.cwd(alt)
                log(f"  ✓ Φάκελος (alt): {alt}")
                found = True
                break
            except:
                continue

        if not found:
            # Δοκίμασε να δημιουργήσεις τον φάκελο
            log(f"  Δοκιμή δημιουργίας φακέλου...")
            try:
                dirs = FTP_REMOTE_DIR.strip("/").split("/")
                cur = "/"
                for d in dirs:
                    cur = cur.rstrip("/") + "/" + d
                    try:
                        ftp.cwd(cur)
                    except:
                        ftp.mkd(cur)
                        ftp.cwd(cur)
                log(f"  ✓ Δημιουργήθηκε: {FTP_REMOTE_DIR}")
            except Exception as e:
                log(f"  ✗ Αδύνατη δημιουργία φακέλου: {e}")
                # Upload στο root
                log(f"  → Upload στο root directory")
                try:
                    ftp.cwd("/")
                except:
                    pass

    # Upload
    try:
        with open(local_file, "rb") as f:
            ftp.storbinary(f"STOR {OUTPUT_FILE}", f)
        size = os.path.getsize(local_file)
        log(f"  ✓ Upload OK! ({size:,} bytes) → {OUTPUT_FILE}")
        ftp.quit()
        return True
    except Exception as e:
        log(f"  ✗ Upload FAILED: {e}")
        ftp.quit()
        return False


# ── MAIN ──

def main():
    log("=" * 55)
    log("TonerHellas Scraper START")
    log("=" * 55)

    start = time.time()
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "el-GR,el;q=0.9,en;q=0.8",
    })

    # Scrape
    products = scrape_all(session)

    if not products:
        log("⚠ Δεν βρέθηκαν προϊόντα!")
        sys.exit(1)

    in_s = sum(1 for p in products if p["availability"] == "Σε απόθεμα")
    out_s = sum(1 for p in products if p["availability"] == "Εξαντλημένο")

    # XML
    xml_path = os.path.join(OUTPUT_DIR, OUTPUT_FILE)
    to_xml(products, xml_path)
    log(f"✓ XML: {xml_path}")
    log(f"Σύνολο: {len(products)} | Απόθεμα: {in_s} | Εξαντλημένα: {out_s}")

    # FTP Upload
    ftp_host = os.environ.get("FTP_HOST", "")
    ftp_user = os.environ.get("FTP_USER", "")
    ftp_pass = os.environ.get("FTP_PASS", "")

    if ftp_host and ftp_user and ftp_pass:
        log("")
        success = upload_ftp(xml_path, ftp_host, ftp_user, ftp_pass)
        if not success:
            log("⚠ FTP upload απέτυχε! Το XML δημιουργήθηκε τοπικά.")
            sys.exit(1)
    else:
        log("")
        log("⚠ FTP credentials δεν βρέθηκαν (environment variables)")
        log("  Βεβαιωθείτε ότι τα secrets FTP_HOST, FTP_USER, FTP_PASS")
        log("  είναι σωστά ρυθμισμένα στο GitHub repository.")

    elapsed = time.time() - start
    log(f"\nΧρόνος: {int(elapsed//60)}λ {int(elapsed%60)}δ")
    log("=" * 55)


if __name__ == "__main__":
    main()
