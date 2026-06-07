#!/usr/bin/env python3
"""Extract an Archive.org text item into page-aware Markdown.

The script uses only public Archive.org endpoints or user-supplied local files.
It intentionally stops when Archive.org returns an unavailable/restricted page
instead of trying to work around access controls.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html
import json
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_ITEM_URL = "https://archive.org/details/dowstoryhistoryo00whit"
DEFAULT_IDENTIFIER = "dowstoryhistoryo00whit"
USER_AGENT = "dow-story-archive-extractor/1.0 (+https://archive.org/details/dowstoryhistoryo00whit)"


class ExtractionError(RuntimeError):
    """Base error for extraction failures."""


class ArchiveUnavailableError(ExtractionError):
    """Raised when Archive.org returns an unavailable/restricted HTML page."""


@dataclass(frozen=True)
class PageInfo:
    leaf: int
    page_number: str | None = None
    page_type: str | None = None
    add_to_access_formats: bool | None = None


@dataclass(frozen=True)
class PageText:
    leaf: int
    text: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract an Archive.org book item to page-aware Markdown.",
    )
    item = parser.add_mutually_exclusive_group()
    item.add_argument("--url", default=None, help="Archive.org details URL.")
    item.add_argument("--identifier", default=None, help="Archive.org item identifier.")

    parser.add_argument(
        "--output",
        default=f"outputs/{DEFAULT_IDENTIFIER}.md",
        help="Markdown output path.",
    )
    parser.add_argument(
        "--cache-dir",
        default=".cache/archive_org",
        help="Directory for downloaded metadata/OCR sidecar files.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-download remote metadata and OCR files even if cached.",
    )
    parser.add_argument(
        "--djvu-xml",
        default=None,
        help="Authorized local Archive.org *_djvu.xml or *_djvu.xml.gz file.",
    )
    parser.add_argument(
        "--djvu-txt",
        default=None,
        help="Authorized local Archive.org *_djvu.txt or *_djvu.txt.gz file.",
    )
    parser.add_argument(
        "--scandata-xml",
        default=None,
        help="Optional local *_scandata.xml file for page labels.",
    )
    parser.add_argument(
        "--extract-images",
        action="store_true",
        help="Download page JPEGs and embed local image links in the Markdown.",
    )
    parser.add_argument(
        "--image-dir",
        default=None,
        help="Directory for extracted page images. Defaults beside the Markdown file.",
    )
    parser.add_argument(
        "--image-width",
        type=int,
        default=1600,
        help="Archive.org page JPEG width used with --extract-images.",
    )
    parser.add_argument(
        "--limit-pages",
        type=int,
        default=None,
        help="Limit pages for a smoke test.",
    )
    return parser.parse_args()


def identifier_from_args(args: argparse.Namespace) -> str:
    if args.identifier:
        return args.identifier.strip()
    if args.url:
        return parse_archive_identifier(args.url)
    return DEFAULT_IDENTIFIER


def parse_archive_identifier(value: str) -> str:
    parsed = urllib.parse.urlparse(value)
    if not parsed.scheme:
        return value.strip().strip("/")

    parts = [part for part in parsed.path.split("/") if part]
    if "details" in parts:
        idx = parts.index("details")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    if "download" in parts:
        idx = parts.index("download")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    raise ExtractionError(f"Could not parse Archive.org identifier from {value!r}")


def archive_metadata_url(identifier: str) -> str:
    return f"https://archive.org/metadata/{urllib.parse.quote(identifier)}"


def archive_download_url(identifier: str, filename: str) -> str:
    return (
        "https://archive.org/download/"
        f"{urllib.parse.quote(identifier)}/{urllib.parse.quote(filename)}"
    )


def archive_page_image_url(identifier: str, leaf: int, width: int) -> str:
    return (
        "https://archive.org/download/"
        f"{urllib.parse.quote(identifier)}/page/n{leaf}_w{width}.jpg"
    )


def fetch_json(url: str, cache_path: Path, refresh: bool) -> dict[str, Any]:
    raw = fetch_bytes(url, cache_path, refresh)
    try:
        return json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Expected JSON from {url}") from exc


def fetch_bytes(url: str, cache_path: Path, refresh: bool) -> bytes:
    if cache_path.exists() and not refresh:
        return cache_path.read_bytes()

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            content_type = response.headers.get("content-type", "")
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise http_error_for_url(url, exc) from exc
    except urllib.error.URLError as exc:
        raise ExtractionError(f"Failed to download {url}: {exc}") from exc

    if looks_like_unavailable_page(raw, content_type):
        raise ArchiveUnavailableError(
            f"Archive.org did not provide {url}; it returned an unavailable-item page."
        )

    cache_path.write_bytes(raw)
    return raw


def download_file(url: str, output_path: Path, refresh: bool) -> None:
    if output_path.exists() and not refresh:
        return

    output_path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            content_type = response.headers.get("content-type", "")
            first_chunk = response.read(8192)
            if looks_like_unavailable_page(first_chunk, content_type):
                raise ArchiveUnavailableError(
                    f"Archive.org did not provide {url}; it returned an unavailable-item page."
                )
            with output_path.open("wb") as handle:
                handle.write(first_chunk)
                shutil.copyfileobj(response, handle)
    except urllib.error.HTTPError as exc:
        raise http_error_for_url(url, exc) from exc
    except urllib.error.URLError as exc:
        raise ExtractionError(f"Failed to download {url}: {exc}") from exc


def looks_like_unavailable_page(raw: bytes, content_type: str = "") -> bool:
    head = raw[:4096].lstrip().lower()
    if b"<html" not in head and b"<!doctype html" not in head:
        return False
    text = head.decode("utf-8", errors="ignore")
    return "item not available" in text or "not available due to issues" in text


def http_error_for_url(url: str, exc: urllib.error.HTTPError) -> ExtractionError:
    if exc.code in {401, 403}:
        return ArchiveUnavailableError(
            f"Archive.org did not provide {url}; HTTP {exc.code} indicates the file is restricted."
        )

    body = exc.read(4096)
    content_type = exc.headers.get("content-type", "") if exc.headers else ""
    if looks_like_unavailable_page(body, content_type):
        return ArchiveUnavailableError(
            f"Archive.org did not provide {url}; it returned an unavailable-item page."
        )
    return ExtractionError(f"Failed to download {url}: HTTP {exc.code}")


def maybe_decompress(raw: bytes, filename: str) -> bytes:
    if filename.endswith(".gz"):
        return gzip.decompress(raw)
    return raw


def load_local_bytes(path: str) -> bytes:
    raw = Path(path).read_bytes()
    return maybe_decompress(raw, path)


def find_file(metadata: dict[str, Any], *, suffixes: tuple[str, ...], formats: tuple[str, ...]) -> str | None:
    files = metadata.get("files", [])
    for entry in files:
        name = str(entry.get("name", ""))
        fmt = str(entry.get("format", ""))
        if name.endswith(suffixes) or fmt in formats:
            return name
    return None


def load_scandata(
    identifier: str,
    metadata: dict[str, Any],
    args: argparse.Namespace,
    cache_dir: Path,
) -> dict[int, PageInfo]:
    if args.scandata_xml:
        raw = load_local_bytes(args.scandata_xml)
        return parse_scandata(raw)

    filename = find_file(metadata, suffixes=("_scandata.xml",), formats=("Scandata",))
    if not filename:
        return {}

    try:
        raw = fetch_bytes(
            archive_download_url(identifier, filename),
            cache_dir / identifier / filename,
            args.refresh,
        )
    except ExtractionError as exc:
        print(f"warning: could not load scandata: {exc}", file=sys.stderr)
        return {}
    return parse_scandata(raw)


def parse_scandata(raw: bytes) -> dict[int, PageInfo]:
    root = ET.fromstring(raw)
    pages: dict[int, PageInfo] = {}
    for node in root.findall(".//pageData/page"):
        leaf_raw = node.attrib.get("leafNum")
        if leaf_raw is None:
            continue
        leaf = int(leaf_raw)
        page_number = text_or_none(node.findtext("pageNumber"))
        page_type = text_or_none(node.findtext("pageType"))
        access_raw = text_or_none(node.findtext("addToAccessFormats"))
        add_to_access_formats = None
        if access_raw is not None:
            add_to_access_formats = access_raw.lower() == "true"
        pages[leaf] = PageInfo(
            leaf=leaf,
            page_number=page_number,
            page_type=page_type,
            add_to_access_formats=add_to_access_formats,
        )
    return pages


def load_text_pages(
    identifier: str,
    metadata: dict[str, Any],
    args: argparse.Namespace,
    cache_dir: Path,
) -> tuple[list[PageText], str]:
    if args.djvu_xml:
        return parse_djvu_xml(load_local_bytes(args.djvu_xml)), args.djvu_xml
    if args.djvu_txt:
        return parse_djvu_txt(load_local_bytes(args.djvu_txt)), args.djvu_txt

    xml_filename = find_file(metadata, suffixes=("_djvu.xml",), formats=("Djvu XML",))
    if xml_filename:
        try:
            raw = fetch_bytes(
                archive_download_url(identifier, xml_filename),
                cache_dir / identifier / xml_filename,
                args.refresh,
            )
            return parse_djvu_xml(maybe_decompress(raw, xml_filename)), xml_filename
        except ArchiveUnavailableError as exc:
            print(f"warning: {exc}", file=sys.stderr)

    txt_filename = find_file(metadata, suffixes=("_djvu.txt",), formats=("DjVuTXT",))
    if txt_filename:
        try:
            raw = fetch_bytes(
                archive_download_url(identifier, txt_filename),
                cache_dir / identifier / txt_filename,
                args.refresh,
            )
            return parse_djvu_txt(maybe_decompress(raw, txt_filename)), txt_filename
        except ArchiveUnavailableError as exc:
            print(f"warning: {exc}", file=sys.stderr)

    raise ArchiveUnavailableError(
        "No public OCR text derivative was downloadable. "
        "For this access-restricted item, provide an authorized local OCR file with "
        "--djvu-xml or --djvu-txt."
    )


def parse_djvu_xml(raw: bytes) -> list[PageText]:
    root = ET.fromstring(raw)
    pages: list[PageText] = []
    objects = root.findall(".//OBJECT")
    if not objects and root.tag == "OBJECT":
        objects = [root]

    for index, obj in enumerate(objects):
        leaf = leaf_from_object(obj, index)
        text = text_from_djvu_object(obj)
        pages.append(PageText(leaf=leaf, text=text))
    return pages


def leaf_from_object(obj: ET.Element, fallback: int) -> int:
    for param in obj.findall("PARAM"):
        name = (param.attrib.get("name") or param.attrib.get("NAME") or "").lower()
        if name == "page":
            value = param.attrib.get("value") or param.attrib.get("VALUE") or ""
            match = re.search(r"_(\d{4,})\.(?:djvu|djv)$", value, flags=re.IGNORECASE)
            if match:
                return int(match.group(1))
            any_number = re.search(r"(\d+)", value)
            if any_number:
                return int(any_number.group(1))
    return fallback


def text_from_djvu_object(obj: ET.Element) -> str:
    paragraphs: list[str] = []
    paragraph_nodes = obj.findall(".//PARAGRAPH")
    if paragraph_nodes:
        for paragraph in paragraph_nodes:
            lines = [line_text(line) for line in paragraph.findall(".//LINE")]
            lines = [line for line in lines if line]
            if lines:
                paragraphs.append(" ".join(lines))
    else:
        lines = [line_text(line) for line in obj.findall(".//LINE")]
        lines = [line for line in lines if line]
        if lines:
            paragraphs.append(" ".join(lines))

    if not paragraphs:
        words = [normalize_text(word.text or "") for word in obj.findall(".//WORD")]
        words = [word for word in words if word]
        if words:
            paragraphs.append(" ".join(words))

    return "\n\n".join(paragraphs)


def line_text(line: ET.Element) -> str:
    words = [normalize_text(word.text or "") for word in line.findall(".//WORD")]
    return " ".join(word for word in words if word)


def parse_djvu_txt(raw: bytes) -> list[PageText]:
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    chunks = text.split("\f")
    if len(chunks) == 1:
        return [PageText(leaf=0, text=normalize_plain_text(text))]
    return [
        PageText(leaf=index, text=normalize_plain_text(chunk))
        for index, chunk in enumerate(chunks)
        if normalize_plain_text(chunk)
    ]


def normalize_plain_text(value: str) -> str:
    lines = [line.rstrip() for line in value.splitlines()]
    collapsed: list[str] = []
    blank = False
    for line in lines:
        if not line.strip():
            if not blank:
                collapsed.append("")
            blank = True
            continue
        collapsed.append(line)
        blank = False
    return "\n".join(collapsed).strip()


def normalize_text(value: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", value)).strip()


def text_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def build_page_sequence(
    text_pages: list[PageText],
    scandata: dict[int, PageInfo],
    limit_pages: int | None,
) -> list[int]:
    leaves = set(page.leaf for page in text_pages)
    if scandata:
        leaves.update(scandata.keys())
    ordered = sorted(leaves)
    if limit_pages is not None:
        return ordered[:limit_pages]
    return ordered


def download_images(
    identifier: str,
    leaves: list[int],
    output_md: Path,
    image_dir_arg: str | None,
    width: int,
    refresh: bool,
) -> dict[int, str]:
    image_dir = Path(image_dir_arg) if image_dir_arg else output_md.with_suffix("").parent / f"{output_md.stem}_images"
    image_paths: dict[int, str] = {}
    for offset, leaf in enumerate(leaves, start=1):
        target = image_dir / f"leaf_{leaf:04d}.jpg"
        print(f"image {offset}/{len(leaves)} leaf {leaf}", file=sys.stderr)
        download_file(archive_page_image_url(identifier, leaf, width), target, refresh)
        image_paths[leaf] = relative_markdown_path(target, output_md.parent)
    return image_paths


def relative_markdown_path(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def render_markdown(
    identifier: str,
    metadata: dict[str, Any],
    text_pages: list[PageText],
    scandata: dict[int, PageInfo],
    leaves: list[int],
    text_source: str,
    image_paths: dict[int, str],
) -> str:
    text_by_leaf = {page.leaf: page.text for page in text_pages}
    item_metadata = metadata.get("metadata", {})
    title = str(item_metadata.get("title") or identifier)

    lines = [
        "---",
        yaml_line("title", title),
        yaml_line("creator", item_metadata.get("creator")),
        yaml_line("publisher", item_metadata.get("publisher")),
        yaml_line("date", item_metadata.get("date")),
        yaml_line("archive_identifier", identifier),
        yaml_line("source_url", f"https://archive.org/details/{identifier}"),
        yaml_line("generated_at_utc", dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()),
        yaml_line("text_source", text_source),
        yaml_line("images_extracted", bool(image_paths)),
        "---",
        "",
        f"# {title}",
        "",
        f"Source: https://archive.org/details/{identifier}",
        "",
    ]

    for leaf in leaves:
        info = scandata.get(leaf, PageInfo(leaf=leaf))
        heading = page_heading(info)
        lines.extend([heading, ""])

        image_path = image_paths.get(leaf)
        if image_path:
            lines.extend([f"![Leaf {leaf}]({image_path})", ""])

        page_text = text_by_leaf.get(leaf, "").strip()
        if page_text:
            lines.extend([page_text, ""])
        else:
            lines.extend(["_No OCR text available for this leaf._", ""])

    return "\n".join(lines).rstrip() + "\n"


def yaml_line(key: str, value: Any) -> str:
    if value is None:
        return f"{key}: null"
    if isinstance(value, bool):
        return f"{key}: {str(value).lower()}"
    if isinstance(value, (list, tuple)):
        encoded = [str(item) for item in value]
        return f"{key}: {json.dumps(encoded, ensure_ascii=False)}"
    return f"{key}: {json.dumps(str(value), ensure_ascii=False)}"


def page_heading(info: PageInfo) -> str:
    parts = [f"Leaf {info.leaf}"]
    if info.page_number:
        parts.append(f"Page {info.page_number}")
    if info.page_type:
        parts.append(info.page_type)
    return "## " + " - ".join(parts)


def main() -> int:
    args = parse_args()
    identifier = identifier_from_args(args)
    cache_dir = Path(args.cache_dir)
    output_path = Path(args.output)

    metadata = fetch_json(
        archive_metadata_url(identifier),
        cache_dir / identifier / "metadata.json",
        args.refresh,
    )
    scandata = load_scandata(identifier, metadata, args, cache_dir)
    text_pages, text_source = load_text_pages(identifier, metadata, args, cache_dir)
    leaves = build_page_sequence(text_pages, scandata, args.limit_pages)

    image_paths: dict[int, str] = {}
    if args.extract_images:
        image_paths = download_images(
            identifier=identifier,
            leaves=leaves,
            output_md=output_path,
            image_dir_arg=args.image_dir,
            width=args.image_width,
            refresh=args.refresh,
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        render_markdown(
            identifier=identifier,
            metadata=metadata,
            text_pages=text_pages,
            scandata=scandata,
            leaves=leaves,
            text_source=text_source,
            image_paths=image_paths,
        ),
        encoding="utf-8",
    )
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ArchiveUnavailableError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except ExtractionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
