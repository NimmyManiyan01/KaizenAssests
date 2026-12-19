import base64
import hashlib
import os
import secrets
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config.settings import Settings
from app.database import session
from app.middleware.auth_enforcement import AuthenticationEnforcementMiddleware
from app.modules.gate.infrastructure.api.router import preview_router
from app.modules.receiving.infrastructure.api import router as receiving
from app.modules.receiving.infrastructure.api.router import router
from app.security import dependencies
from app.services import grn_documents

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jS1cAAAAASUVORK5CYII="
)


@pytest.mark.asyncio
async def test_grn_download_policy_on_isolated_postgres(monkeypatch, tmp_path):
    database_url = os.getenv("WMS_GRN_DOCUMENT_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set WMS_GRN_DOCUMENT_TEST_DATABASE_URL to the isolated PostgreSQL database")
    target = make_url(database_url)
    assert (target.host, target.port, target.database, target.username) == (
        "127.0.0.1", 55432, "wms_enterprise_test", "wms_enterprise_app",
    )
    media = tmp_path / "media_uploads"
    legacy = media / "grn_documents"
    legacy.mkdir(parents=True)
    legacy_name = "doc_11111111_2222.png"
    (legacy / legacy_name).write_bytes(PNG)
    (media / "public-fixture.txt").write_text("Public asset", encoding="utf-8")
    monkeypatch.setattr(grn_documents, "MEDIA_ROOT", media)
    monkeypatch.setattr(grn_documents, "PRIVATE_ROOT", tmp_path / "private_grn_documents")
    monkeypatch.setattr(grn_documents, "get_settings", lambda: Settings(environment="test"))
    monkeypatch.setattr(dependencies, "get_settings", lambda: Settings(environment="test"))

    app = FastAPI()
    app.include_router(router)
    app.include_router(preview_router)
    app.add_middleware(AuthenticationEnforcementMiddleware)
    app.mount("/media", grn_documents.PublicMediaFiles(directory=media))
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            try:
                assert (await conn.execute(text("SELECT current_database(), inet_server_port()"))).one() == (
                    "wms_enterprise_test", 55432,
                )
                factory = async_sessionmaker(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
                monkeypatch.setattr(session, "AsyncSessionFactory", factory)
                warehouse, warehouse_code = (await conn.execute(text(
                    "SELECT id, warehouse_code FROM warehouse_configuration WHERE status='ACTIVE'"
                ))).one()
                good_grn, other_grn, document, other_document, bad_file, supplier = (
                    uuid.uuid4() for _ in range(6)
                )
                for grn, code in ((good_grn, warehouse_code), (other_grn, "FILE06-OTHER-WAREHOUSE")):
                    await conn.execute(text(
                        "INSERT INTO grn (id,status,warehouse_id) VALUES (:id,'DRAFT',:code)"
                    ), {"id": grn, "code": code})
                for doc, grn, path in (
                    (document, good_grn, f"/media/grn_documents/{legacy_name}"),
                    (other_document, other_grn, f"/media/grn_documents/{legacy_name}"),
                    (bad_file, good_grn, "/media/grn_documents/../public-fixture.txt"),
                ):
                    await conn.execute(text("""
                        INSERT INTO grn_document (id,grn_id,document_type,file_name,file_path,uploaded_by,uploaded_at)
                        VALUES (:id,:grn,'INVOICE COPY','synthetic.png',:path,'FILE06',now())
                    """), {"id": doc, "grn": grn, "path": path})

                async def issue_session(role, *, expired=False, supplier_login=False):
                    account = uuid.uuid4()
                    identity = f"file06-{account.hex[:12]}"
                    if supplier_login:
                        await conn.execute(text("""
                            INSERT INTO supplier (id,supplier_name,registered_company_name,vendor_type,industry,gstin,supplier_code)
                            VALUES (:id,:label,:label,'SUPPLIER','Synthetic',:label,:label)
                        """), {"id": supplier, "label": identity})
                        await conn.execute(text("""
                            INSERT INTO supplier_user (id,supplier_id,username,password_hash)
                            VALUES (:id,:supplier,:name,'unused fixture hash')
                        """), {"id": account, "supplier": supplier, "name": identity})
                    else:
                        await conn.execute(text("""
                            INSERT INTO user_account
                              (id,employee_id,username,full_name,email,password_hash,role,warehouse_ref_id)
                            VALUES (:id,:name,:name,:name,:email,'unused fixture hash',:role,:warehouse)
                        """), {"id": account, "name": identity, "email": f"{identity}@example.invalid",
                               "role": role, "warehouse": warehouse})
                    raw = secrets.token_urlsafe(48)
                    await conn.execute(text("""
                        INSERT INTO user_session (id,user_id,user_type,token_hash,created_at,last_activity_at,expires_at,is_active)
                        VALUES (:id,:account,:type,:hash,now(),now(),now()+make_interval(mins=>:minutes),true)
                    """), {"id": uuid.uuid4(), "account": account,
                           "type": "SUPPLIER" if supplier_login else "STAFF",
                           "hash": hashlib.sha256(raw.encode()).hexdigest(), "minutes": -5 if expired else 5})
                    prefix = "supplier-db-token-" if supplier_login else "mock-jwt-db-user-"
                    return {"Authorization": f"Bearer {prefix}{raw}"}

                reader = await issue_session("GRN")
                non_reader = await issue_session("ASSEMBLY")
                expired = await issue_session("GRN", expired=True)
                unrelated = await issue_session("SUPPLIER", supplier_login=True)

                def content(grn_id, doc_id):
                    return f"/api/receiving/grn/{grn_id}/documents/{doc_id}/content"

                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
                ) as client:
                    good = content(good_grn, document)
                    cases = [
                        ("authorized", good, reader, 200),
                        ("anonymous", good, {}, 401),
                        ("invalid", good, {"Authorization": "Bearer invalid-fixture-token"}, 401),
                        ("expired", good, expired, 401),
                        ("untrusted role header", good, {"X-User-Roles": "ADMIN"}, 401),
                        ("missing read permission", good, non_reader, 403),
                        ("different warehouse", content(other_grn, other_document), reader, 404),
                        ("unrelated supplier", good, unrelated, 403),
                        ("wrong parent", content(good_grn, other_document), reader, 404),
                        ("missing document", content(good_grn, uuid.uuid4()), reader, 404),
                        ("invalid stored path", content(good_grn, bad_file), reader, 404),
                        ("legacy public path blocked anonymously", f"/media/grn_documents/{legacy_name}", {}, 404),
                        ("legacy public path blocked when signed in", f"/media/grn_documents/{legacy_name}", reader, 404),
                        ("ASN anonymous", "/api/gate/asns/FILE06-FIXTURE/pdf", {}, 401),
                    ]
                    for label, path, headers, expected in cases:
                        response = await client.get(path, headers=headers)
                        print(f"{label}: {response.status_code}; document bytes={response.content == PNG}")
                        assert response.status_code == expected, (label, response.text)
                        if expected == 200:
                            assert response.content == PNG
                            assert response.headers["cache-control"] == "private, no-store"
                        else:
                            assert PNG not in response.content
                    public = await client.get("/media/public-fixture.txt")
                    assert public.status_code == 200 and public.text == "Public asset"
                    print("public asset: 200; public contents verified")
                    upload = await client.post(
                        f"/api/receiving/grn/{good_grn}/documents", headers=reader,
                        data={"document_type": "Invoice Copy"},
                        files={"file": ("new-fixture.png", PNG, "image/png")},
                    )
                    assert upload.status_code == 200, upload.text
                    metadata = upload.json()
                    path = metadata.get("file_path") or metadata["filePath"]
                    assert path.startswith(f"/api/receiving/grn/{good_grn}/documents/")
                    downloaded = await client.get(path, headers=reader)
                    assert downloaded.status_code == 200 and downloaded.content == PNG
                    assert len(list((tmp_path / "private_grn_documents").iterdir())) == 1
                    assert list(legacy.iterdir()) == [legacy / legacy_name]
                    print("upload and authenticated download: 200 / 200; bytes matched")
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_supplier_grn_scope_requires_consistent_parent_ownership(monkeypatch):
    supplier, other_supplier = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(receiving, "supplier_id_for_user", AsyncMock(return_value=supplier))
    user = dependencies.CurrentUser("fixture", "fixture", ["SUPPLIER"], ["receiving:read"], {})
    grn = SimpleNamespace(asn_id=uuid.uuid4(), po_id=uuid.uuid4())
    uow = SimpleNamespace(session=SimpleNamespace(scalar=AsyncMock(side_effect=[supplier, supplier])))
    await receiving._require_grn_document_scope(grn, user, uow)
    uow.session.scalar.side_effect = [supplier, other_supplier]
    with pytest.raises(receiving.HTTPException) as error:
        await receiving._require_grn_document_scope(grn, user, uow)
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_blob_configuration_refuses_a_public_container(monkeypatch):
    from contextlib import asynccontextmanager

    container = SimpleNamespace(
        get_container_properties=AsyncMock(return_value=SimpleNamespace(public_access="blob")),
        get_blob_client=AsyncMock(),
    )

    @asynccontextmanager
    async def client():
        yield SimpleNamespace(get_container_client=lambda _: container)

    monkeypatch.setattr(grn_documents, "_azure_private_storage", lambda: SimpleNamespace(
        _get_blob_service_client=client, container_name="fixture-container",
    ))
    with pytest.raises(RuntimeError, match="public access disabled"):
        await grn_documents.save_grn_document(PNG)
    container.get_blob_client.assert_not_called()
