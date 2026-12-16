"""
Alembic environment. Uses the app's own async engine URL (via Settings) and
imports every module's ORM models so `alembic revision --autogenerate`
picks up the whole schema in one pass.
"""
from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config.settings import get_settings
from app.database.base import Base

# Import every module's models so Base.metadata is fully populated.
from app.common.persistence import models as common_models  # noqa: F401
from app.common.persistence import material_packages  # noqa: F401
from app.events import outbox_model  # noqa: F401
from app.modules.receiving.infrastructure.persistence import models as receiving_models  # noqa: F401
from app.modules.returns.infrastructure.persistence import models as returns_models  # noqa: F401
from app.modules.notification.infrastructure.persistence import models as notification_models  # noqa: F401
from app.modules.gate.infrastructure.persistence import models as gate_models  # noqa: F401
from app.modules.hse import models as hse_models  # noqa: F401
from app.modules.dock.infrastructure.persistence import models as dock_models  # noqa: F401
from app.modules.assembly.infrastructure.persistence import models as assembly_models  # noqa: F401
from app.modules.warehouse.infrastructure.persistence import models as warehouse_models  # noqa: F401
from app.modules.storage.infrastructure.persistence import models as storage_models  # noqa: F401
from app.modules.quarantine.infrastructure.persistence import models as quarantine_models  # noqa: F401
from app.modules.dispatch.infrastructure.persistence import models as dispatch_models  # noqa: F401
from app.modules.admin.infrastructure.persistence import models as admin_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

settings = get_settings()
current_url = config.get_main_option("sqlalchemy.url")
if not current_url or current_url == "driver://user:pass@localhost/dbname":
    config.set_main_option("sqlalchemy.url", settings.database_url)


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_column_length=128,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    if connection.dialect.name == "postgresql":
        # Alembic must be able to record the repository's long revision IDs before
        # any migration executes.  Older installations may have an
        # alembic_version.version_num VARCHAR(32), so repair only that metadata
        # column before Alembic reads or updates the current revision.
        version_table_exists = connection.execute(
            text("SELECT to_regclass('public.alembic_version')")
        ).scalar_one_or_none()
        if version_table_exists is None:
            connection.execute(
                text(
                    """
                    CREATE TABLE public.alembic_version (
                        version_num VARCHAR(128) NOT NULL,
                        CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
                    )
                    """
                )
            )
        else:
            version_length = connection.execute(
                text(
                    """
                    SELECT character_maximum_length
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'alembic_version'
                      AND column_name = 'version_num'
                    """
                )
            ).scalar_one_or_none()
            if version_length is not None and version_length < 128:
                connection.execute(
                    text(
                        "ALTER TABLE public.alembic_version "
                        "ALTER COLUMN version_num TYPE VARCHAR(128)"
                    )
                )

        # The preflight DDL must be committed separately.  It runs before
        # Alembic's migration transaction and otherwise would be rolled back when
        # the async connection is closed.
        connection.commit()

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_column_length=128,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
