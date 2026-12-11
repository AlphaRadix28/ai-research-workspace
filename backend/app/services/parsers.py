"""Hardened ZIP validation and document parsers for DOCX, PPTX, and EPUB."""

from __future__ import annotations

import logging
import posixpath
import stat
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from bs4 import BeautifulSoup

logger = logging.getLogger("workspace.parsers")

_ZIP_MAGIC_PREFIXES: tuple[bytes, ...] = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _validate_zip_entry_path(raw_name: str) -> str:
    """Reject empty paths, backslashes/drive letters, absolute paths, and '..' traversal."""
    normalized = raw_name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or normalized.startswith("~"):
        raise ValueError(f"Unsafe zip entry path: {raw_name!r}")
    if ":" in normalized.split("/", 1)[0]:
        raise ValueError(f"Unsafe zip drive-prefixed path: {raw_name!r}")
    parts = [p for p in normalized.split("/") if p]
    if any(part == ".." for part in parts):
        raise ValueError(f"Zip path traversal detected: {raw_name!r}")
    clean = posixpath.normpath(normalized)
    if clean == ".." or clean.startswith("../") or clean.startswith("/"):
        raise ValueError(f"Zip path traversal detected: {raw_name!r}")
    return clean


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    """Detect POSIX symlinks encoded in ZipInfo external_attr."""
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


def validate_and_inspect_zip(file_path: str, max_unzipped_bytes: int) -> list[str]:
    """Validate ZIP magic bytes, reject symlinks/traversal, and bound declared size."""
    with open(file_path, "rb") as fh:
        header = fh.read(4)
    if header not in _ZIP_MAGIC_PREFIXES:
        raise ValueError("Invalid ZIP-based document: missing PK zip signature.")
    if not zipfile.is_zipfile(file_path):
        raise ValueError("Corrupted ZIP-based document.")

    total_uncompressed = 0
    safe_names: list[str] = []
    with zipfile.ZipFile(file_path, "r") as zf:
        for info in zf.infolist():
            clean = _validate_zip_entry_path(info.filename)
            if _is_zip_symlink(info):
                raise ValueError(f"Zip symlink entry forbidden: {info.filename!r}")
            if info.file_size < 0:
                raise ValueError(f"Invalid negative size for zip entry: {info.filename!r}")
            total_uncompressed += info.file_size
            if total_uncompressed > max_unzipped_bytes:
                raise ValueError(
                    f"Uncompressed archive size exceeds MAX_UNZIPPED_BYTES ({max_unzipped_bytes} bytes)."
                )
            if not info.is_dir():
                safe_names.append(info.filename)
    return safe_names


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    member_name: str,
    remaining_budget: list[int],
    max_unzipped_bytes: int,
) -> bytes:
    """Stream-read a zip member incrementally so spoofed ZipInfo headers cannot bomb RAM."""
    chunks: list[bytes] = []
    with zf.open(member_name, "r") as member_fh:
        while True:
            buf = member_fh.read(65536)
            if not buf:
                break
            remaining_budget[0] -= len(buf)
            if remaining_budget[0] < 0:
                raise ValueError(
                    f"Actual uncompressed archive stream exceeds MAX_UNZIPPED_BYTES ({max_unzipped_bytes} bytes)."
                )
            chunks.append(buf)
    return b"".join(chunks)


def parse_docx_sections(
    file_path: str,
    max_unzipped_bytes: int,
    *,
    section_char_target: int = 2400,
) -> list[tuple[dict[str, int], str]]:
    """Extract DOCX paragraphs and tables into integer-indexed {'section': n} units."""
    import docx

    names = validate_and_inspect_zip(file_path, max_unzipped_bytes)
    if "word/document.xml" not in {n.replace("\\", "/") for n in names}:
        raise ValueError("Invalid DOCX file: missing word/document.xml.")

    # Stream-check actual uncompressed payload of XML entries to defeat spoofed headers
    with zipfile.ZipFile(file_path, "r") as zf:
        budget = [max_unzipped_bytes]
        for n in names:
            _read_zip_member_bounded(zf, n, budget, max_unzipped_bytes)

    document = docx.Document(file_path)
    units: list[tuple[dict[str, int], str]] = []
    buf: list[str] = []
    buf_chars = 0
    sec_num = 1

    def _flush() -> None:
        nonlocal buf, buf_chars, sec_num
        joined = "\n\n".join(buf).strip()
        if joined:
            units.append(({"section": sec_num}, joined))
            sec_num += 1
        buf = []
        buf_chars = 0

    for para in document.paragraphs:
        txt = para.text.strip()
        if not txt:
            continue
        style_name = str(getattr(para.style, "name", "") or "").lower()
        is_heading = style_name.startswith("heading")
        if is_heading and buf:
            _flush()
        buf.append(txt)
        buf_chars += len(txt)
        if not is_heading and buf_chars >= section_char_target:
            _flush()

    for table in document.tables:
        rows_text: list[str] = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows_text.append(" | ".join(cells))
        if rows_text:
            block = "\n".join(rows_text)
            buf.append(block)
            buf_chars += len(block)
            if buf_chars >= section_char_target:
                _flush()

    _flush()
    return units


def parse_pptx_slides(
    file_path: str,
    max_unzipped_bytes: int,
) -> list[tuple[dict[str, int], str]]:
    """Extract PPTX slide text, tables, and speaker notes with integer {'slide': n} locators."""
    from pptx import Presentation

    names = validate_and_inspect_zip(file_path, max_unzipped_bytes)
    if "ppt/presentation.xml" not in {n.replace("\\", "/") for n in names}:
        raise ValueError("Invalid PPTX file: missing ppt/presentation.xml.")

    with zipfile.ZipFile(file_path, "r") as zf:
        budget = [max_unzipped_bytes]
        for n in names:
            _read_zip_member_bounded(zf, n, budget, max_unzipped_bytes)

    prs = Presentation(file_path)
    units: list[tuple[dict[str, int], str]] = []
    for idx, slide in enumerate(prs.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                txt = shape.text_frame.text.strip()
                if txt:
                    parts.append(txt)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        parts.append(" | ".join(cells))

        if getattr(slide, "has_notes_slide", False):
            notes_tf = getattr(slide.notes_slide, "notes_text_frame", None)
            notes_txt = notes_tf.text.strip() if notes_tf is not None else ""
            if notes_txt:
                parts.append(f"[Speaker Notes]\n{notes_txt}")

        combined = "\n\n".join(parts).strip()
        if combined:
            units.append(({"slide": idx}, combined))
    return units


def parse_epub_chapters(
    file_path: str,
    max_unzipped_bytes: int,
) -> list[tuple[dict[str, int], str]]:
    """Extract EPUB chapters in spine order via zipfile + BeautifulSoup with integer {'section': n}."""
    safe_names = validate_and_inspect_zip(file_path, max_unzipped_bytes)
    name_map = {n.replace("\\", "/"): n for n in safe_names}

    units: list[tuple[dict[str, int], str]] = []
    budget = [max_unzipped_bytes]

    with zipfile.ZipFile(file_path, "r") as zf:
        spine_paths: list[str] = []
        container_key = name_map.get("META-INF/container.xml")
        if container_key:
            container_bytes = _read_zip_member_bounded(zf, container_key, budget, max_unzipped_bytes)
            container_root = ET.fromstring(container_bytes)
            rootfile = container_root.find(".//{*}rootfile")
            opf_raw = rootfile.attrib.get("full-path", "").strip() if rootfile is not None else ""
            if opf_raw:
                opf_clean = _validate_zip_entry_path(opf_raw)
                if opf_clean in name_map:
                    opf_bytes = _read_zip_member_bounded(
                        zf, name_map[opf_clean], budget, max_unzipped_bytes
                    )
                    opf_root = ET.fromstring(opf_bytes)
                    opf_dir = posixpath.dirname(opf_clean)
                    manifest: dict[str, str] = {}
                    for item in opf_root.findall(".//{*}manifest/{*}item"):
                        item_id = item.attrib.get("id", "").strip()
                        href = item.attrib.get("href", "").strip()
                        media_type = item.attrib.get("media-type", "").strip().lower()
                        if item_id and href and (
                            "html" in media_type or href.lower().endswith((".xhtml", ".html", ".htm"))
                        ):
                            joined = posixpath.join(opf_dir, href) if opf_dir else href
                            manifest[item_id] = _validate_zip_entry_path(joined)
                    for itemref in opf_root.findall(".//{*}spine/{*}itemref"):
                        idref = itemref.attrib.get("idref", "").strip()
                        target = manifest.get(idref)
                        if target and target in name_map and target not in spine_paths:
                            spine_paths.append(target)

        if not spine_paths:
            spine_paths = sorted(
                k for k in name_map if k.lower().endswith((".xhtml", ".html", ".htm"))
            )

        sec_idx = 1
        for chapter_path in spine_paths:
            raw_html = _read_zip_member_bounded(
                zf, name_map[chapter_path], budget, max_unzipped_bytes
            )
            soup = BeautifulSoup(raw_html.decode("utf-8", errors="replace"), "html.parser")
            for noise in soup(["script", "style", "noscript"]):
                noise.decompose()
            text = soup.get_text("\n", strip=True)
            if text:
                units.append(({"section": sec_idx}, text))
                sec_idx += 1

    return units


def extract_rich_document_units(
    file_path: str,
    source_type: str,
    max_unzipped_bytes: int,
) -> list[tuple[dict[str, Any], str]]:
    """Dispatch DOCX, PPTX, or EPUB extraction to its hardened parser."""
    if source_type == "docx":
        return parse_docx_sections(file_path, max_unzipped_bytes)
    if source_type == "pptx":
        return parse_pptx_slides(file_path, max_unzipped_bytes)
    if source_type == "epub":
        return parse_epub_chapters(file_path, max_unzipped_bytes)
    raise ValueError(f"Unsupported rich document type: {source_type}")
