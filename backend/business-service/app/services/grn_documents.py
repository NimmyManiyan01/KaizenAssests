"""Storage and static isolation for private GRN attachments."""

import re
from pathlib import Path
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from app.config.settings import get_settings
from app.services.storage import AzureBlobStorageService

LEGACY_FOLDER = "grn_documents"
MEDIA_ROOT = Path("media_uploads")
PRIVATE_ROOT = Path("private_grn_documents")
LEGACY_NAME = re.compile(r"doc_[0-9a-f]{8}_[0-9a-f]{4}(?:\.[A-Za-z0-9_-]{1,24})?", re.IGNORECASE)
PRIVATE_NAME = re.compile(r"[0-9a-f]{32}")


class PublicMediaFiles(StaticFiles):
    def lookup_path(self, path):
        parts = Path(path).parts
        if parts and parts[0].rstrip(" .").casefold() == LEGACY_FOLDER:
            return "", None
        full_path, stat_result = super().lookup_path(path)
        if not full_path:
            return full_path, stat_result
        root = MEDIA_ROOT.resolve()
        resolved = Path(full_path).resolve()
        if not resolved.is_relative_to(root):
            return "", None
        relative = resolved.relative_to(root)
        if relative.parts and relative.parts[0].casefold() == LEGACY_FOLDER:
            return "", None
        return full_path, stat_result


def _contained_file(root: Path, name: str) -> Path:
    root = root.resolve()
    candidate = (root / name).resolve()
    if candidate.parent != root:
        raise FileNotFoundError("Invalid GRN storage reference")
    return candidate


def _private_local_file(name: str) -> Path:
    if PRIVATE_ROOT.resolve().is_relative_to(MEDIA_ROOT.resolve()):
        raise FileNotFoundError("Private GRN storage must be outside public media")
    return _contained_file(PRIVATE_ROOT, name)


def _azure_private_storage() -> AzureBlobStorageService | None:
    settings = get_settings()
    if not settings.is_production_like or not settings.azure_storage_connection_string:
        return None
    container = settings.azure_grn_private_container
    if not container or container == settings.azure_storage_container_name:
        raise RuntimeError("A separate private GRN Blob container must be configured")
    return AzureBlobStorageService(
        connection_string=settings.azure_storage_connection_string, container_name=container,
    )


async def save_grn_document(contents: bytes) -> str:
    key = uuid4().hex
    azure = _azure_private_storage()
    if azure is not None:
        async with azure._get_blob_service_client() as client:
            container = client.get_container_client(azure.container_name)
            if (await container.get_container_properties()).public_access:
                raise RuntimeError("The GRN Blob container must have public access disabled")
            await container.get_blob_client(key).upload_blob(contents, overwrite=False)
        return f"grn-blob:{key}"

    path = _private_local_file(key)
    await run_in_threadpool(path.parent.mkdir, parents=True, exist_ok=True)
    await run_in_threadpool(path.write_bytes, contents)
    return f"grn-local:{key}"


async def read_grn_document(reference: str) -> bytes:
    prefix, separator, key = reference.partition(":")
    if separator and PRIVATE_NAME.fullmatch(key):
        if prefix == "grn-local":
            return await run_in_threadpool(_private_local_file(key).read_bytes)
        if prefix == "grn-blob":
            azure = _azure_private_storage()
            if azure is None:
                raise FileNotFoundError("GRN Blob storage is unavailable")
            from azure.core.exceptions import ResourceNotFoundError

            try:
                async with azure._get_blob_service_client() as client:
                    container = client.get_container_client(azure.container_name)
                    if (await container.get_container_properties()).public_access:
                        raise RuntimeError("The GRN Blob container must have public access disabled")
                    stream = await container.get_blob_client(key).download_blob()
                    return await stream.readall()
            except ResourceNotFoundError as exc:
                raise FileNotFoundError("GRN file not found") from exc

    legacy_name = reference.removeprefix(f"/media/{LEGACY_FOLDER}/")
    if reference != legacy_name and LEGACY_NAME.fullmatch(legacy_name):
        legacy_root = MEDIA_ROOT.resolve() / LEGACY_FOLDER
        if legacy_root.resolve() != legacy_root:
            raise FileNotFoundError("Invalid legacy GRN directory")
        path = _contained_file(legacy_root, legacy_name)
        return await run_in_threadpool(path.read_bytes)
    raise FileNotFoundError("Invalid GRN storage reference")
