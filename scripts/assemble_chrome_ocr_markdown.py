#!/usr/bin/env python3
"""Assemble Chrome BookReader screenshot captures into OCR-backed Markdown."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import copy
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="OCR a Chrome BookReader capture manifest and write Markdown.",
    )
    parser.add_argument("--manifest", required=True, help="Path to capture manifest.json.")
    parser.add_argument(
        "--output",
        default="outputs/dowstoryhistoryo00whit_chrome_ocr.md",
        help="Markdown output path.",
    )
    parser.add_argument(
        "--embed-images",
        action="store_true",
        help="Embed captured page image links in the Markdown.",
    )
    parser.add_argument(
        "--force-ocr",
        action="store_true",
        help="Re-run OCR even when a cached .txt sidecar exists.",
    )
    parser.add_argument(
        "--limit-pages",
        type=int,
        default=None,
        help="Limit pages for smoke testing.",
    )
    parser.add_argument(
        "--tesseract",
        default="tesseract",
        help="Tesseract binary path.",
    )
    parser.add_argument(
        "--language",
        default="eng",
        help="Tesseract language code.",
    )
    parser.add_argument(
        "--psm",
        default="6",
        help="Tesseract page segmentation mode.",
    )
    return parser.parse_args()


def run_tesseract(
    image_path: Path,
    text_path: Path,
    *,
    tesseract: str,
    language: str,
    psm: str,
    force: bool,
) -> str:
    if text_path.exists() and not force:
        return text_path.read_text(encoding="utf-8")

    command = [
        tesseract,
        str(image_path),
        "stdout",
        "-l",
        language,
        "--psm",
        str(psm),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"Tesseract failed for {image_path} with exit {result.returncode}:\n{result.stderr}"
        )

    text = normalize_ocr_text(result.stdout)
    text_path.write_text(text, encoding="utf-8")
    return text


def normalize_ocr_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def md_rel(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def yaml_line(key: str, value: Any) -> str:
    if value is None:
        return f"{key}: null"
    if isinstance(value, bool):
        return f"{key}: {str(value).lower()}"
    return f"{key}: {json.dumps(str(value), ensure_ascii=False)}"


def page_sort_key(page: dict[str, Any]) -> tuple[int, int]:
    leaf = page.get("leaf")
    if isinstance(leaf, int):
        return (0, leaf)
    return (1, int(page.get("spreadIndex", 0)))


def normalized_pages(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    start_leaf = int(manifest.get("startLeaf") or 1)
    spreads = {spread.get("spreadIndex"): spread for spread in manifest.get("spreads", [])}
    normalized: list[dict[str, Any]] = []

    pages_by_spread: dict[int, list[dict[str, Any]]] = {}
    for original in manifest.get("pages", []):
        spread_index = int(original.get("spreadIndex", 0))
        pages_by_spread.setdefault(spread_index, []).append(original)

    for spread_index in sorted(pages_by_spread):
        spread_pages = sorted(
            pages_by_spread[spread_index],
            key=lambda item: ((item.get("rect") or {}).get("x", 0), item.get("image", "")),
        )
        for order_index, original in enumerate(spread_pages):
            page = copy.deepcopy(original)
            if not isinstance(page.get("leaf"), int):
                if len(spread_pages) > 1:
                    side_index = min(order_index, 1)
                else:
                    side_index = side_index_from_page(page, spreads.get(spread_index))
                page["leaf"] = start_leaf + spread_index * 2 + side_index
                page["side"] = "left" if side_index == 0 else "right"
            normalized.append(page)

    by_leaf: dict[int, dict[str, Any]] = {}
    for page in sorted(normalized, key=page_sort_key):
        leaf = page["leaf"]
        current = by_leaf.get(leaf)
        if current is None or page_score(page) >= page_score(current):
            by_leaf[leaf] = page
    return [by_leaf[leaf] for leaf in sorted(by_leaf)]


def side_index_from_page(page: dict[str, Any], spread: dict[str, Any] | None) -> int:
    rect = page.get("rect") or {}
    reader = (spread or {}).get("readerRect") or {}
    x = rect.get("x")
    reader_x = reader.get("x")
    reader_width = reader.get("width")
    if isinstance(x, (int, float)) and isinstance(reader_x, (int, float)) and isinstance(reader_width, (int, float)):
        return 0 if x < reader_x + reader_width / 2 else 1
    side = page.get("side")
    return 1 if side == "right" else 0


def page_score(page: dict[str, Any]) -> int:
    score = 0
    if str(page.get("image", "")).startswith("images/leaf_"):
        score += 2
    if page.get("recapturedAt"):
        score += 1
    return score


def main() -> int:
    args = parse_args()
    manifest_path = Path(args.manifest)
    capture_dir = manifest_path.parent
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if shutil.which(args.tesseract) is None:
        raise RuntimeError(f"Tesseract binary not found: {args.tesseract}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = normalized_pages(manifest)
    if args.limit_pages is not None:
        pages = pages[: args.limit_pages]

    lines = [
        "---",
        yaml_line("title", "The Dow story; the history of the Dow Chemical Company"),
        yaml_line("archive_identifier", manifest.get("identifier")),
        yaml_line("source_url", manifest.get("sourceUrl")),
        yaml_line("generated_at_utc", dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()),
        yaml_line("source", "logged-in Chrome BookReader screenshots + Tesseract OCR"),
        yaml_line("images_embedded", args.embed_images),
        yaml_line("page_count", len(pages)),
        "---",
        "",
        "# The Dow story; the history of the Dow Chemical Company",
        "",
        f"Source: {manifest.get('sourceUrl')}",
        "",
    ]

    for index, page in enumerate(pages, start=1):
        leaf = page.get("leaf")
        image_path = capture_dir / page["image"]
        text_path = image_path.with_suffix(".txt")
        print(f"OCR {index}/{len(pages)} {image_path}", file=sys.stderr)
        text = run_tesseract(
            image_path,
            text_path,
            tesseract=args.tesseract,
            language=args.language,
            psm=args.psm,
            force=args.force_ocr,
        )

        heading = f"## Leaf {leaf}" if leaf is not None else f"## Captured Page {index}"
        lines.extend([heading, ""])
        if args.embed_images:
            lines.extend([f"![{heading.removeprefix('## ')}]({md_rel(image_path, output_path.parent)})", ""])
        lines.extend([text.strip() if text.strip() else "_No OCR text detected._", ""])

    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
