#!/usr/bin/env python3
"""Export the challenge dataset for offline schema/data review.

This is a temporary development utility. It reads the supplied dataset without
modifying it and emits a compact artifact for the agent's audit.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset"
OUT = ROOT / "inspection"
OUT.mkdir(exist_ok=True)

def dump_database(path: Path) -> dict:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    result = {"file": str(path.relative_to(ROOT)), "tables": {}}
    try:
        names = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )]
        for name in names:
            escaped = '"' + name.replace('"', '""') + '"'
            create_sql = con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (name,)
            ).fetchone()[0]
            columns = [dict(r) for r in con.execute(f"PRAGMA table_info({escaped})")]
            rows = [dict(r) for r in con.execute(f"SELECT * FROM {escaped}")]
            result["tables"][name] = {
                "create_sql": create_sql,
                "columns": columns,
                "row_count": len(rows),
                "rows": rows,
            }
    finally:
        con.close()
    return result

databases = []
for path in sorted(DATA.rglob("*.sqlite")):
    databases.append(dump_database(path))

csv_data = {}
for name in ("marketing_requests.csv", "sample_marketing_requests.csv", "sample_output.csv"):
    path = DATA / name
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        csv_data[name] = {"fieldnames": reader.fieldnames, "rows": list(reader)}

briefs = {}
for path in sorted((DATA / "campaign_briefs").glob("*.md")):
    briefs[path.name] = path.read_text(encoding="utf-8")

media_files = sorted((DATA / "media").rglob("*"))
media_manifest = [
    {"path": str(p.relative_to(ROOT)), "suffix": p.suffix.lower(), "bytes": p.stat().st_size}
    for p in media_files if p.is_file()
]

payload = {
    "databases": databases,
    "csv": csv_data,
    "campaign_briefs": briefs,
    "media_manifest": media_manifest,
}
json_path = OUT / "dataset-inspection.json.gz"
with gzip.open(json_path, "wt", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

# Generate one labeled contact sheet. Images use their full content; videos
# contribute a frame from the middle when ffmpeg is available.
try:
    from PIL import Image, ImageDraw
    tiles = []
    for item in media_manifest:
        p = ROOT / item["path"]
        suffix = item["suffix"]
        frame_path = None
        try:
            if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
                im = Image.open(p).convert("RGB")
            elif suffix == ".mp4" and shutil.which("ffmpeg"):
                frame_path = OUT / (p.stem + "_frame.jpg")
                subprocess.run(
                    ["ffmpeg", "-loglevel", "error", "-y", "-ss", "00:00:02",
                     "-i", str(p), "-frames:v", "1", str(frame_path)],
                    check=True, timeout=30,
                )
                im = Image.open(frame_path).convert("RGB")
            else:
                continue
            im.thumbnail((220, 135))
            tile = Image.new("RGB", (240, 180), "white")
            tile.paste(im, ((240 - im.width) // 2, 4))
            draw = ImageDraw.Draw(tile)
            label = p.parent.name + "/" + p.name
            draw.text((5, 144), label[:36], fill="black")
            tiles.append(tile)
        except Exception as exc:
            print(f"preview skipped {p}: {exc}")
        finally:
            if frame_path and frame_path.exists():
                frame_path.unlink()
    if tiles:
        cols = 4
        rows = (len(tiles) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * 240, rows * 180), "#dddddd")
        for i, tile in enumerate(tiles):
            sheet.paste(tile, ((i % cols) * 240, (i // cols) * 180))
        sheet.save(OUT / "media-contact-sheet.jpg", quality=88)
except ImportError:
    print("Pillow unavailable; media contact sheet skipped")

with (OUT / "media-manifest.csv").open("w", encoding="utf-8", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=["path", "suffix", "bytes"])
    writer.writeheader()
    writer.writerows(media_manifest)

archive = ROOT / "dataset-inspection.zip"
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
    for path in sorted(OUT.iterdir()):
        if path.is_file():
            z.write(path, path.relative_to(ROOT))
print(f"Created {archive} ({archive.stat().st_size} bytes)")
print(f"Databases: {len(databases)}; CSV rows: {sum(len(v['rows']) for v in csv_data.values())}; media: {len(media_manifest)}")
