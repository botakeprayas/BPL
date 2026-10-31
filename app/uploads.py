import uuid
from pathlib import Path

from fastapi import UploadFile

from app.config import UPLOAD_DIR
from app.services import ValidationError

ALLOWED = {".png", ".jpg", ".jpeg", ".webp"}
MAX_BYTES = 2 * 1024 * 1024


def _looks_like_image(data: bytes) -> bool:
    """Check the file's first bytes, not just its name."""
    return (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"\xff\xd8\xff")
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


async def save_image(file: UploadFile | None) -> str | None:
    """Returns a path relative to /static (e.g. 'uploads/abc.png') or None if no file was sent."""
    if not file or not file.filename:
        return None
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED:
        raise ValidationError("Image must be PNG, JPG or WEBP.")
    data = await file.read(MAX_BYTES + 1)  # never read more than the limit + 1 byte
    if not data:
        return None
    if len(data) > MAX_BYTES:
        raise ValidationError("Image must be 2 MB or smaller.")
    if not _looks_like_image(data):
        raise ValidationError("File content is not a valid PNG, JPG or WEBP image.")
    Path(UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (Path(UPLOAD_DIR) / name).write_bytes(data)
    return f"uploads/{name}"