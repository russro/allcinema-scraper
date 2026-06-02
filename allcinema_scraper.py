#!/usr/bin/env python3
"""
Scrape movies/TV from allcinema.net.

Usage:
  uv run python scripts/allcinema_scraper.py search "star wars" [--limit 10] [--out results.json]
  uv run python scripts/allcinema_scraper.py detail 163027 [--out movie.json]
  uv run python scripts/allcinema_scraper.py batch 163027 405610 2484 [--out batch.json]
"""

import argparse
import json
import re
import sys
import time
from typing import Optional
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept-Language": "ja,en;q=0.9",
}
BASE_URL = "https://www.allcinema.net"


def fetch(url: str) -> str:
    resp = httpx.get(url, headers=HEADERS, follow_redirects=True, timeout=15)
    resp.raise_for_status()
    return resp.text


def search(query: str, limit: int = 20) -> list[dict]:
    """Search allcinema and return list of movie dicts from embedded JSON."""
    url = f"{BASE_URL}/search/?send_type=form&search_word={quote(query)}"
    html = fetch(url)
    match = re.search(r"var searchJson\s*=\s*(\{.*?\});", html, re.DOTALL)
    if not match:
        return []
    data = json.loads(match.group(1))
    movies = data.get("search", {}).get("searchmovies", {}).get("movies", [])
    results = []
    for item in movies[:limit]:
        m = item["movie"]
        appraisal = m.get("appraisalAll", {})
        results.append(
            {
                "id": m["cinemaid"],
                "url": f"{BASE_URL}/cinema/{m['cinemaid']}",
                "title_ja": m["maintitle"]["japanesetitle"],
                "title_roman": m["maintitle"].get("roman", ""),
                "year": m.get("productyear", ""),
                "media": m.get("media", ""),
                "runtime_min": m.get("runtime", ""),
                "rating_avg": appraisal.get("avgpoint", ""),
                "rating_count": appraisal.get("appcount", ""),
            }
        )
    return results


def parse_js_var(html: str, varname: str) -> str:
    """Extract a string value from PageSetting JS assignments."""
    pattern = rf'this\.{varname}\s*=\s*"((?:[^"\\]|\\.)*)"\s*;'
    match = re.search(pattern, html)
    return match.group(1) if match else ""


def scrape_detail(cinema_id: int) -> dict:
    """Scrape full details from a cinema detail page."""
    url = f"{BASE_URL}/cinema/{cinema_id}"
    html = fetch(url)
    soup = BeautifulSoup(html, "html.parser")

    # Basic fields from HTML
    title_el = soup.find("h1", class_="movie-title")
    title_ja = ""
    year = ""
    if title_el:
        year_el = title_el.find("span", class_="movie-productYear")
        year = year_el.get_text(strip=True) if year_el else ""
        if year_el:
            year_el.extract()
        title_ja = title_el.get_text(strip=True)

    etitle_el = soup.find("span", class_="movie-etitle")
    title_en = etitle_el.get_text(strip=True) if etitle_el else ""

    genres = [el.get_text(strip=True) for el in soup.find_all("div", class_="label")]

    country_el = soup.find("span", class_="movie-country")
    country = country_el.get_text(strip=True) if country_el else ""

    color_el = soup.find("span", class_="movie-color")
    color = color_el.get_text(strip=True) if color_el else ""

    # Credits (director, cast) — parse nodes between job-label spans
    director = ""
    cast = []
    credit_div = soup.find(id="area-movie-credit-small-top")
    if credit_div:
        current_job = None
        current_names: list[str] = []
        for node in credit_div.children:
            if hasattr(node, "get") and "movie-credit-small-job" in (node.get("class") or []):
                # Save previous group
                if current_job is not None:
                    if "監督" in current_job and not director:
                        director = ", ".join(current_names)
                    elif "出演" in current_job and not cast:
                        cast = current_names[:]
                current_job = node.get_text(strip=True)
                current_names = []
            elif hasattr(node, "get") and node.name == "a" and "/person/" in (node.get("href") or ""):
                name = node.get_text(strip=True)
                if name:
                    current_names.append(name)
        # Save last group
        if current_job is not None:
            if "監督" in current_job and not director:
                director = ", ".join(current_names)
            elif "出演" in current_job and not cast:
                cast = current_names[:]

    # Release info
    spec_theater = soup.find("div", class_="movie-area-spec-theater")
    release_date = ""
    eirin = ""
    distributor = ""
    if spec_theater:
        spec_text = spec_theater.get_text(" ", strip=True)
        date_match = re.search(r"(\d{4}/\d{2}/\d{2})", spec_text)
        if date_match:
            release_date = date_match.group(1)
        eirin_match = re.search(r"映倫[：:](.+?)(?:\s|$)", spec_text)
        if eirin_match:
            eirin = eirin_match.group(1).strip()

    # Synopsis and other JS vars
    synopsis = parse_js_var(html, "synopsis").replace("\\u3000", "　")
    # Unescape unicode escapes
    try:
        synopsis = synopsis.encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
    except Exception:
        pass
    time_el = soup.find("time", attrs={"itemprop": "duration"})
    runtime = ""
    if time_el:
        dt = time_el.get("datetime", "")
        m = re.search(r"PT(\d+)M", dt)
        runtime = m.group(1) if m else time_el.get_text(strip=True).replace("分", "")

    return {
        "id": cinema_id,
        "url": url,
        "title_ja": title_ja,
        "title_en": title_en,
        "year": year,
        "country": country,
        "color": color,
        "genres": genres,
        "director": director,
        "cast": cast,
        "release_date": release_date,
        "eirin": eirin,
        "runtime_min": runtime,
        "synopsis": synopsis,
    }


def main():
    parser = argparse.ArgumentParser(description="Scrape allcinema.net")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("search", help="Search for movies/TV")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--out", help="Output JSON file (default: stdout)")

    dp = sub.add_parser("detail", help="Scrape one cinema page")
    dp.add_argument("id", type=int)
    dp.add_argument("--out")

    bp = sub.add_parser("batch", help="Scrape multiple cinema pages")
    bp.add_argument("ids", type=int, nargs="+")
    bp.add_argument("--out")
    bp.add_argument("--delay", type=float, default=1.0, help="Seconds between requests")

    args = parser.parse_args()

    if args.cmd == "search":
        results = search(args.query, args.limit)
        output = json.dumps(results, ensure_ascii=False, indent=2)
    elif args.cmd == "detail":
        result = scrape_detail(args.id)
        output = json.dumps(result, ensure_ascii=False, indent=2)
    elif args.cmd == "batch":
        results = []
        for i, cid in enumerate(args.ids):
            print(f"Scraping {cid} ({i+1}/{len(args.ids)})...", file=sys.stderr)
            try:
                results.append(scrape_detail(cid))
            except Exception as e:
                print(f"  Error: {e}", file=sys.stderr)
            if i < len(args.ids) - 1:
                time.sleep(args.delay)
        output = json.dumps(results, ensure_ascii=False, indent=2)

    if getattr(args, "out", None):
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(output)
        print(f"Saved to {args.out}", file=sys.stderr)
    else:
        print(output)


if __name__ == "__main__":
    main()
