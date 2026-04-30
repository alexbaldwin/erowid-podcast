"""Polite Erowid Experience Vault scraper.

Rate-limited to ≤2 req/sec. Stores raw HTML on disk and parses metadata into
SQLite. Reads seed index URLs from config/substances.yaml.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import httpx
import yaml
from bs4 import BeautifulSoup

from ... import paths
from . import db


VAULT_BASE = "https://www.erowid.org/experiences/"
USER_AGENT = "erowid-podcast/0.0.1 (sleep-narration archive; see https://github.com/anonymous; permission on file)"
MIN_INTERVAL_SECONDS = 0.6   # ~1.66 req/sec, safely under the 2/sec ceiling


@dataclass
class Report:
    id: str
    url: str
    title: str | None
    substances: list[str]
    dose_text: str | None
    weight_text: str | None
    gender: str | None
    age: int | None
    year: int | None
    rating: int
    word_count: int
    body_text: str
    raw_html_path: str


class _RateLimiter:
    def __init__(self, min_interval: float = MIN_INTERVAL_SECONDS) -> None:
        self.min_interval = min_interval
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait_for = self.min_interval - (now - self._last)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last = time.monotonic()


def _parse_year(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"\b(19|20)\d{2}\b", text)
    return int(m.group(0)) if m else None


def _parse_int(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"\d+", text)
    return int(m.group(0)) if m else None


def _parse_rating(soup: BeautifulSoup) -> int:
    """Erowid uses small star images; map alt-text density. Default 0."""
    star_imgs = soup.find_all("img", alt=re.compile(r"star", re.I))
    return len(star_imgs) if star_imgs else 0


def parse_report(html: str, report_id: str, url: str, raw_html_path: str) -> Report:
    soup = BeautifulSoup(html, "lxml")

    # Title — Erowid uses <div class="title">
    title_div = soup.find("div", class_="title")
    if title_div:
        title = title_div.get_text(" ", strip=True)
    else:
        # Fallback: <title>SUBSTANCE - Erowid Exp - 'Title'</title>
        t = soup.find("title")
        title = None
        if t:
            tt = t.get_text(strip=True)
            m = re.search(r"'([^']+)'\s*$", tt)
            if m:
                title = m.group(1)

    # Substances: prefer the dosechart-substance cells (real, per-substance list);
    # fall back to <div class="substance"> summary line.
    substances: list[str] = []
    seen: set[str] = set()
    for cell in soup.find_all("td", class_="dosechart-substance"):
        s = cell.get_text(" ", strip=True)
        # strip parenthesized clarifications like "(plant material)"
        s = re.sub(r"\s*\([^)]*\)\s*", "", s).strip()
        if s and s.lower() not in seen and s.lower() not in {"-", "&nbsp;"}:
            seen.add(s.lower())
            substances.append(s)
    if not substances:
        sub_div = soup.find("div", class_="substance")
        if sub_div:
            for s in re.split(r"[,&]| and ", sub_div.get_text(" ", strip=True)):
                s = s.strip()
                if s and s.lower() not in seen:
                    seen.add(s.lower())
                    substances.append(s)

    # Dose summary — first dosechart-amount cell
    dose_text = None
    first_dose = soup.find("td", class_="dosechart-amount")
    if first_dose:
        dose_text = first_dose.get_text(" ", strip=True) or None

    # Footdata cells: footdata-expyear, footdata-gender, footdata-ageofexp, footdata-bodyweight
    weight_text = None
    gender = None
    age: int | None = None
    year: int | None = None
    for cell in soup.find_all("td"):
        cls = " ".join(cell.get("class", []))
        text = cell.get_text(" ", strip=True)
        if "footdata-expyear" in cls:
            year = _parse_year(text)
        elif "footdata-gender" in cls:
            m = re.search(r"Gender:\s*(.+)$", text)
            if m:
                gender = m.group(1).strip()
        elif "footdata-ageofexp" in cls:
            age = _parse_int(text)
        elif "footdata-bodyweight" in cls or "footdata-weight" in cls:
            weight_text = text.split(":", 1)[-1].strip() if ":" in text else text

    # Body text — the actual report narrative is in <div class="report-text-surround">
    body_text = ""
    body_tag = soup.find("div", class_="report-text-surround")
    if body_tag:
        body_text = body_tag.get_text("\n", strip=True)
    else:
        # Last resort: longest <p> paragraphs we can find
        body_text = " ".join(p.get_text(" ", strip=True) for p in soup.find_all("p"))

    word_count = len(body_text.split())
    rating = _parse_rating(soup)

    return Report(
        id=report_id,
        url=url,
        title=title,
        substances=substances,
        dose_text=dose_text,
        weight_text=weight_text,
        gender=gender,
        age=age,
        year=year,
        rating=rating,
        word_count=word_count,
        body_text=body_text,
        raw_html_path=raw_html_path,
    )


async def fetch_report(
    client: httpx.AsyncClient,
    rl: _RateLimiter,
    report_id: str,
    raw_dir: Path = paths.RAW_DIR,
) -> Report | None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    url = f"{VAULT_BASE}exp.php?ID={report_id}"
    raw_path = raw_dir / f"{report_id}.html"
    if raw_path.exists():
        html = raw_path.read_text(errors="replace")
    else:
        await rl.wait()
        try:
            r = await client.get(url, follow_redirects=True, timeout=30)
        except httpx.HTTPError as e:
            print(f"  ! {report_id}: fetch error {e}")
            return None
        if r.status_code != 200 or "experience" not in r.text.lower():
            print(f"  ! {report_id}: HTTP {r.status_code}")
            return None
        html = r.text
        raw_path.write_text(html)
    try:
        return parse_report(html, report_id, url, str(raw_path))
    except Exception as e:  # noqa: BLE001
        print(f"  ! {report_id}: parse error {e}")
        return None


def upsert(conn, report: Report) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO reports
        (id, url, fetched_at, title, substances, dose_text, weight_text, gender,
         age, year, rating, word_count, body_text, raw_html_path)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            report.id, report.url, int(time.time()), report.title,
            json.dumps(report.substances), report.dose_text, report.weight_text,
            report.gender, report.age, report.year, report.rating,
            report.word_count, report.body_text, report.raw_html_path,
        ),
    )


async def scrape(report_ids: Iterable[str]) -> int:
    """Fetch and parse each report id; persist to SQLite. Returns count saved."""
    rl = _RateLimiter()
    headers = {"User-Agent": USER_AGENT}
    saved = 0
    async with httpx.AsyncClient(headers=headers) as client:
        tasks = [fetch_report(client, rl, rid) for rid in report_ids]
        with db.connect() as conn:
            for coro in asyncio.as_completed(tasks):
                report = await coro
                if report is not None:
                    upsert(conn, report)
                    saved += 1
                    print(f"  ✓ {report.id}: {report.title or '(no title)'} — {report.word_count} words")
    return saved


async def discover_ids(seed_urls: list[str], target_count: int) -> list[str]:
    """Walk seed listing pages and harvest exp IDs until we have target_count."""
    rl = _RateLimiter()
    found: list[str] = []
    seen: set[str] = set()
    pat = re.compile(r"exp\.php\?ID=(\d+)")
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}) as client:
        for url in seed_urls:
            if len(found) >= target_count:
                break
            await rl.wait()
            try:
                r = await client.get(url, follow_redirects=True, timeout=30)
            except httpx.HTTPError as e:
                print(f"  ! {url}: {e}")
                continue
            if r.status_code != 200:
                print(f"  ! {url}: HTTP {r.status_code}")
                continue
            for m in pat.findall(r.text):
                if m not in seen:
                    seen.add(m)
                    found.append(m)
                    if len(found) >= target_count:
                        break
    return found


def load_seed_urls(substances_yaml: Path = paths.SUBSTANCES_YAML) -> list[str]:
    raw = yaml.safe_load(substances_yaml.read_text())
    return raw.get("seed_urls", []) or []


__all__ = ["scrape", "discover_ids", "load_seed_urls", "parse_report", "Report"]
