"""Validate and persist optional supplier ASN attachments."""

import base64
import binascii
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException

from app.common.persistence.models import AsnDocumentModel

MAX_ATTACHMENTS = 3
MAX_BYTES = 2 * 1024 * 1024
TYPES = {
    "pdf": ("%PDF-".encode(), "application/pdf"),
    "png": (b"\x89PNG\r\n\x1a\n", "image/png"),
    "jpg": (b"\xff\xd8\xff", "image/jpeg"),
    "jpeg": (b"\xff\xd8\xff", "image/jpeg"),
}


def attachment_format(filename: str):
    return TYPES.get(filename.rpartition(".")[2].lower())


def parse_asn_attachments(value) -> list[tuple[str, bytes]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ATTACHMENTS:
        raise HTTPException(422, f"Attach up to {MAX_ATTACHMENTS} documents.")
    validated = []
    for item in value:
        if not isinstance(item, dict):
            raise HTTPException(422, "Invalid ASN attachment.")
        name = item.get("file_name")
        encoded = item.get("base64")
        if (not isinstance(name, str) or not name.strip() or len(name) > 256
                or any(ord(char) < 32 or char in "/\\" for char in name)):
            raise HTTPException(422, "Invalid attachment filename.")
        media = attachment_format(name)
        if not media:
            raise HTTPException(422, "ASN attachments must be PDF, JPEG, or PNG.")
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
            raise HTTPException(422, "Each ASN attachment must be 2 MB or smaller.")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(422, "Unable to read the attachment.") from exc
        if not content.startswith(media[0]) or len(content) > MAX_BYTES:
            raise HTTPException(422, "Attachment contents must match its file type and be 2 MB or smaller.")
        validated.append((name, content))
    return validated


def new_asn_document(asn_id, name, content, uploader):
    document_id = uuid.uuid4()
    return AsnDocumentModel(
        id=document_id,
        document_type="Supplier attachment",
        file_name=name,
        file_url=f"/api/gate/asns/{asn_id}/documents/{document_id}/content",
        uploaded_by=uploader,
        uploaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
        content=content,
    )
