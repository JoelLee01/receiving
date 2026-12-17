from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path, PurePosixPath


MAX_ZIP_MEMBERS = 200
MAX_PDFS_PER_ZIP = 50
MAX_MEMBER_BYTES = 40 * 1024 * 1024


class ZipIngestError(ValueError):
    """Raised when a ZIP archive cannot be safely converted into PDF uploads."""


def extract_pdf_members(zip_bytes: bytes) -> list[tuple[str, bytes]]:
    """Return `(safe_filename, pdf_bytes)` for each PDF member in a ZIP.

    Non-PDF members are skipped. Nested folders are flattened to the basename.
    Path traversal and oversized members are rejected.
    """
    if not zip_bytes.startswith(b"PK"):
        raise ZipIngestError("유효한 ZIP 파일이 아닙니다.")

    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ZipIngestError("ZIP을 열 수 없습니다.") from exc

    with archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > MAX_ZIP_MEMBERS:
            raise ZipIngestError(f"ZIP 항목이 너무 많습니다(최대 {MAX_ZIP_MEMBERS}).")

        extracted: list[tuple[str, bytes]] = []
        used_names: dict[str, int] = {}

        for info in infos:
            member_name = _decode_member_name(info)
            if not _is_pdf_member(member_name):
                continue
            if info.file_size > MAX_MEMBER_BYTES:
                raise ZipIngestError(f"ZIP 내부 PDF가 너무 큽니다: {member_name}")
            if ".." in PurePosixPath(member_name.replace("\\", "/")).parts:
                raise ZipIngestError(f"위험한 경로가 포함된 ZIP 항목입니다: {member_name}")

            raw_name = PurePosixPath(member_name.replace("\\", "/")).name
            safe_name = _safe_pdf_basename(raw_name)
            if safe_name in used_names:
                used_names[safe_name] += 1
                stem = Path(safe_name).stem
                safe_name = f"{stem}-{used_names[safe_name]}.pdf"
            else:
                used_names[safe_name] = 1

            try:
                payload = archive.read(info)
            except Exception as exc:
                raise ZipIngestError(f"ZIP 내부 파일을 읽지 못했습니다: {member_name}") from exc
            if not payload.startswith(b"%PDF-"):
                raise ZipIngestError(f"ZIP 내부 파일이 PDF가 아닙니다: {member_name}")

            extracted.append((safe_name, payload))
            if len(extracted) > MAX_PDFS_PER_ZIP:
                raise ZipIngestError(f"ZIP 내부 PDF가 너무 많습니다(최대 {MAX_PDFS_PER_ZIP}).")

    if not extracted:
        raise ZipIngestError("ZIP 안에 PDF가 없습니다.")
    return extracted


def _decode_member_name(info: zipfile.ZipInfo) -> str:
    raw_name = info.filename
    if info.flag_bits & 0x800:
        return raw_name
    try:
        return raw_name.encode("cp437").decode("cp949")
    except UnicodeError:
        return raw_name


def _is_pdf_member(member_name: str) -> bool:
    return member_name.lower().endswith(".pdf")


def _safe_pdf_basename(filename: str) -> str:
    basename = filename.replace("\\", "/").split("/")[-1]
    basename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", basename).strip(" .")
    if not basename.lower().endswith(".pdf"):
        basename = f"{basename or 'receipt'}.pdf"
    stem = Path(basename).stem[:150] or "receipt"
    return f"{stem}.pdf"
