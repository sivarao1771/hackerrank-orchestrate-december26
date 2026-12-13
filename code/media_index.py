"""Deterministic inventory and metadata cache for all challenge media assets."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
from pathlib import Path
from typing import Any


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_jpeg_dimensions(data: bytes) -> tuple[int | None, int | None]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None, None
    pos = 2
    n = len(data)
    while pos + 4 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if pos + 7 <= n:
                height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
                return int(width), int(height)
            break
        if seg_len < 2:
            break
        pos += seg_len
    return None, None


def _parse_mp4_metadata(data: bytes) -> tuple[float | None, int | None, int | None]:
    def iter_atoms(start: int, end: int):
        pos = start
        while pos + 8 <= end:
            size, typ = struct.unpack(">I4s", data[pos : pos + 8])
            if size == 1 and pos + 16 <= end:
                size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
                hdr = 16
            elif size == 0:
                size = end - pos
                hdr = 8
            else:
                hdr = 8
            if size < hdr or pos + size > end:
                break
            yield typ.decode("latin1"), pos + hdr, pos + size
            pos += size

    duration_sec: float | None = None
    dims: list[tuple[int, int]] = []

    def walk(start: int, end: int) -> None:
        nonlocal duration_sec
        for typ, a_start, a_end in iter_atoms(start, end):
            if typ in ("moov", "trak", "mdia"):
                walk(a_start, a_end)
            elif typ == "mvhd" and a_start < a_end:
                ver = data[a_start]
                if ver == 0 and a_start + 20 <= a_end:
                    timescale, dur = struct.unpack(">II", data[a_start + 12 : a_start + 20])
                    if timescale > 0:
                        duration_sec = round(dur / timescale, 3)
                elif ver == 1 and a_start + 32 <= a_end:
                    timescale, dur = struct.unpack(">IQ", data[a_start + 20 : a_start + 32])
                    if timescale > 0:
                        duration_sec = round(dur / timescale, 3)
            elif typ == "tkhd" and a_start < a_end:
                ver = data[a_start]
                off = a_start + (88 if ver == 1 else 76)
                if off + 8 <= a_end:
                    w_fp, h_fp = struct.unpack(">II", data[off : off + 8])
                    w, h = int(w_fp >> 16), int(h_fp >> 16)
                    if w > 0 and h > 0:
                        dims.append((w, h))

    walk(0, len(data))
    w, h = dims[0] if dims else (None, None)
    return duration_sec, w, h


def build_media_manifest(root: Path) -> dict[str, Any]:
    """Deterministically index all files in dataset/media/ and link ad catalog provenance."""
    root = Path(root)
    dataset_dir = root / "dataset"
    media_dir = dataset_dir / "media"
    ads_db = dataset_dir / "ads.sqlite"

    ads_by_media: dict[str, list[dict[str, str]]] = {}
    if ads_db.is_file():
        with sqlite3.connect(f"file:{ads_db.as_posix()}?mode=ro", uri=True) as conn:
            for ad_id, campaign_id, brand, ad_source, media_path in conn.execute(
                "SELECT ad_id, campaign_id, brand, ad_source, media_path FROM ads ORDER BY ad_id"
            ):
                if media_path:
                    ads_by_media.setdefault(str(media_path), []).append(
                        {
                            "ad_id": str(ad_id),
                            "campaign_id": str(campaign_id),
                            "brand": str(brand),
                            "ad_source": str(ad_source),
                        }
                    )

    assets: dict[str, dict[str, Any]] = {}
    files = sorted(
        (p for p in media_dir.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(dataset_dir).as_posix(),
    )
    image_count = 0
    video_count = 0

    for path in files:
        rel_path = path.relative_to(dataset_dir).as_posix()
        suffix = path.suffix.lower()
        raw = path.read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        width: int | None = None
        height: int | None = None
        duration_sec: float | None = None
        media_type = "other"

        if suffix in {".jpg", ".jpeg"}:
            media_type = "image"
            image_count += 1
            width, height = _parse_jpeg_dimensions(raw)
        elif suffix == ".mp4":
            media_type = "video"
            video_count += 1
            duration_sec, width, height = _parse_mp4_metadata(raw)

        aspect_ratio = round(width / height, 4) if width and height else None
        linked_ads = ads_by_media.get(rel_path, [])
        assets[rel_path] = {
            "media_path": rel_path,
            "media_type": media_type,
            "suffix": suffix,
            "bytes": len(raw),
            "sha256": sha256,
            "width": width,
            "height": height,
            "aspect_ratio": aspect_ratio,
            "duration_sec": duration_sec,
            "ad_ids": [a["ad_id"] for a in linked_ads],
            "brands": sorted({a["brand"] for a in linked_ads}),
            "visual_inspection": {
                "dimensions_verified": width is not None and height is not None,
                "duration_verified": duration_sec is not None if media_type == "video" else False,
                "semantic_visual_inspection_status": "not_performed_without_vlm",
                "note": (
                    "Only deterministic container/header metadata extracted. "
                    "Semantic visual details (text legibility, objects, UI state) require VLM inspection."
                ),
            },
        }

    return {
        "schema_version": 1,
        "summary": {
            "total_assets": len(assets),
            "image_count": image_count,
            "video_count": video_count,
        },
        "assets": assets,
    }


def save_media_manifest(root: Path, output_path: Path | None = None) -> Path:
    root = Path(root)
    target = output_path or (root / "code" / "media_manifest.json")
    manifest = build_media_manifest(root)
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def load_or_build_media_manifest(root: Path, cache_path: Path | None = None) -> dict[str, Any]:
    """Load cached media manifest only if paths AND SHA-256 digests match disk, else rebuild."""
    root = Path(root)
    target = cache_path or (root / "code" / "media_manifest.json")
    media_dir = root / "dataset" / "media"
    current_paths = (
        sorted(p.relative_to(root / "dataset").as_posix() for p in media_dir.rglob("*") if p.is_file())
        if media_dir.is_dir()
        else None
    )
    if target.is_file():
        cached = json.loads(target.read_text(encoding="utf-8"))
        cached_assets = cached.get("assets", {})
        if current_paths is None:
            return cached
        if sorted(cached_assets.keys()) == current_paths:
            all_hashes_match = all(
                cached_assets[rel].get("sha256") == _sha256(root / "dataset" / rel)
                for rel in current_paths
            )
            if all_hashes_match:
                return cached
    manifest = build_media_manifest(root)
    try:
        target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        # Allow execution in read-only extracted bundles without crashing
        pass
    return manifest


def load_media_observations(root: Path, obs_path: Path | None = None) -> dict[str, Any]:
    """Load verified multimodal visual observations if present, else empty dict."""
    root = Path(root)
    target = obs_path or (root / "code" / "media_observations.json")
    if not target.is_file():
        return {"schema_version": 1, "assets": {}}
    return json.loads(target.read_text(encoding="utf-8"))
