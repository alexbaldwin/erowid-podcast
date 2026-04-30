"""One-time fetcher for the ws4kp-music bed library.

Downloads non-holiday root MP3s from https://github.com/netbymatt/ws4kp-music
into data/audio/beds/, and records source metadata in config/beds.yaml.
"""
from __future__ import annotations

import json
import sys
import urllib.request
import urllib.error
from pathlib import Path

import yaml

REPO = "netbymatt/ws4kp-music"
ROOT = Path(__file__).resolve().parents[1]
BEDS_DIR = ROOT / "data" / "audio" / "beds"
BEDS_MANIFEST = ROOT / "config" / "beds.yaml"


def github_contents(path: str = "") -> list[dict]:
    url = f"https://api.github.com/repos/{REPO}/contents/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "erowid-podcast/0.0.1"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def download(url: str, dest: Path) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "erowid-podcast/0.0.1"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    dest.write_bytes(data)
    return len(data)


def main() -> int:
    BEDS_DIR.mkdir(parents=True, exist_ok=True)
    contents = github_contents()
    tracks = [c for c in contents if c["type"] == "file" and c["name"].lower().endswith(".mp3")]

    manifest = {
        "source_repo": f"https://github.com/{REPO}",
        "attribution": f"Music: ws4kp-music collection by netbymatt — https://github.com/{REPO}",
        "tracks": [],
    }

    print(f"Found {len(tracks)} root-level MP3 tracks (Holiday/ excluded by directory listing).")
    for t in tracks:
        dest = BEDS_DIR / t["name"]
        if dest.exists() and dest.stat().st_size == t["size"]:
            print(f"  ✓ {t['name']} (cached)")
        else:
            size = download(t["download_url"], dest)
            print(f"  ↓ {t['name']} ({size:,} bytes)")
        manifest["tracks"].append({"filename": t["name"], "sha": t["sha"], "size": t["size"]})

    BEDS_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    BEDS_MANIFEST.write_text(yaml.safe_dump(manifest, sort_keys=False))
    print(f"\nWrote manifest → {BEDS_MANIFEST.relative_to(ROOT)}")
    print(f"Total tracks in {BEDS_DIR.relative_to(ROOT)}: {len(tracks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
