"""Requirements document intake: validation, safe storage, text extraction.

SECURITY_AND_SAFETY.md §4: validate extension, MIME type and size; generate a
safe server-side filename; store outside any public web root; parse safely and
never execute. Uploaded content is untrusted data (§6).
"""

from __future__ import annotations

import logging
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.errors import ValidationFailed

log = logging.getLogger("verity.docs")

# extension -> accepted MIME types. Both must agree.
ALLOWED_TYPES: dict[str, set[str]] = {
    ".md": {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"},
    ".markdown": {"text/markdown", "text/plain", "application/octet-stream"},
    ".txt": {"text/plain", "application/octet-stream"},
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "application/octet-stream",
    },
}

# Leading bytes that must match the claimed type, so a renamed file is caught.
MAGIC = {".pdf": b"%PDF-", ".docx": b"PK\x03\x04"}

MAX_EXTRACT_CHARS = 1_000_000


@dataclass(slots=True)
class ExtractedDocument:
    text: str
    page_or_para_count: int
    truncated: bool
    warnings: list[str]


def validate_upload(filename: str, content_type: str, size_bytes: int) -> str:
    """Validate and return the normalised extension. Raises on rejection."""
    if size_bytes <= 0:
        raise ValidationFailed("The uploaded file is empty.")
    if size_bytes > settings.max_upload_bytes:
        raise ValidationFailed(
            f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB upload limit.",
            details=[{"size_bytes": size_bytes, "limit": settings.max_upload_bytes}],
        )

    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_TYPES:
        raise ValidationFailed(
            f"Unsupported file type '{ext or 'unknown'}'. "
            f"Supported: {', '.join(sorted(ALLOWED_TYPES))}.",
        )

    claimed = (content_type or "").split(";")[0].strip().lower()
    if claimed and claimed not in ALLOWED_TYPES[ext]:
        raise ValidationFailed(
            f"The content type '{claimed}' does not match a '{ext}' file.",
        )
    return ext


def safe_storage_path(project_id: str, ext: str) -> Path:
    """Server-generated path. The client's filename never reaches the filesystem."""
    # project_id is a hex uuid from our own DB, so it cannot traverse.
    safe_project = "".join(c for c in project_id if c.isalnum())[:32] or "unknown"
    directory = settings.uploads_dir / safe_project
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{uuid.uuid4().hex}{ext}"


def sanitize_display_name(filename: str) -> str:
    """Keep a readable name for the UI without letting it affect the filesystem."""
    name = Path(filename or "document").name
    name = unicodedata.normalize("NFKC", name)
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '\\/:*?"<>|')
    return (name.strip() or "document")[:200]


def check_magic(ext: str, head: bytes) -> None:
    expected = MAGIC.get(ext)
    if expected and not head.startswith(expected):
        raise ValidationFailed(
            f"The file contents do not look like a valid '{ext}' file."
        )


def extract_text(path: Path, ext: str) -> ExtractedDocument:
    """Parse a stored document. Never executes it."""
    warnings: list[str] = []
    if ext in (".txt", ".md", ".markdown"):
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
            warnings.append("Some characters could not be decoded as UTF-8 and were replaced.")
        count = text.count("\n\n") + 1
    elif ext == ".pdf":
        text, count, warnings = _extract_pdf(path)
    elif ext == ".docx":
        text, count, warnings = _extract_docx(path)
    else:  # pragma: no cover - validate_upload gates this
        raise ValidationFailed(f"No parser for '{ext}'.")

    truncated = len(text) > MAX_EXTRACT_CHARS
    if truncated:
        text = text[:MAX_EXTRACT_CHARS]
        warnings.append(
            f"Document text was truncated to {MAX_EXTRACT_CHARS:,} characters for processing."
        )
    if not text.strip():
        warnings.append(
            "No text could be extracted. The document may be a scanned image; "
            "Verity QA does not perform OCR."
        )
    return ExtractedDocument(text=text, page_or_para_count=count, truncated=truncated,
                             warnings=warnings)


def _extract_pdf(path: Path) -> tuple[str, int, list[str]]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    warnings: list[str] = []
    try:
        reader = PdfReader(str(path))
    except PdfReadError as exc:
        raise ValidationFailed(f"The PDF could not be read: {exc}") from exc

    if reader.is_encrypted:
        # Try the empty password; many PDFs are "encrypted" with no password.
        try:
            if reader.decrypt("") == 0:
                raise ValidationFailed(
                    "The PDF is password protected. Remove the password and upload again."
                )
        except (NotImplementedError, PdfReadError) as exc:
            raise ValidationFailed("The PDF uses unsupported encryption.") from exc

    # Guard against a PDF with an absurd page count (resource exhaustion).
    pages = reader.pages
    if len(pages) > 2000:
        warnings.append(f"Only the first 2000 of {len(pages)} pages were read.")
        pages = pages[:2000]

    chunks: list[str] = []
    for i, page in enumerate(pages):
        try:
            chunks.append(page.extract_text() or "")
        except Exception as exc:  # noqa: BLE001 - one bad page must not kill the upload
            log.warning("pdf page %d extraction failed: %s", i, type(exc).__name__)
            warnings.append(f"Page {i + 1} could not be parsed.")
    return "\n\n".join(c for c in chunks if c.strip()), len(pages), warnings


def _extract_docx(path: Path) -> tuple[str, int, list[str]]:
    import zipfile

    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError

    warnings: list[str] = []
    # A .docx is a zip; refuse an archive bomb before python-docx expands it.
    try:
        with zipfile.ZipFile(path) as zf:
            total = sum(info.file_size for info in zf.infolist())
            if total > 400 * 1024 * 1024:
                raise ValidationFailed(
                    "The document expands to an unreasonable size and was rejected."
                )
            for info in zf.infolist():
                if info.filename.startswith("/") or ".." in info.filename:
                    raise ValidationFailed("The document contains unsafe archive paths.")
    except zipfile.BadZipFile as exc:
        raise ValidationFailed("The .docx file is not a valid Word document.") from exc

    try:
        doc = Document(str(path))
    except PackageNotFoundError as exc:
        raise ValidationFailed("The .docx file could not be opened.") from exc

    parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
    # Requirements are often in tables; losing them would lose the spec.
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts), len(parts), warnings
