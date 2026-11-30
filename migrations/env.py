"""Alembic environment: runs migrations against FATIN_DATABASE_URL (or the url passed by fatin.storage)."""
from alembic import context
from sqlalchemy import create_engine

from fatin.config import settings
from fatin.schema import metadata

url = context.config.get_main_option("sqlalchemy.url") or settings.db_url


def run():
    engine = create_engine(url)
    with engine.begin() as conn:
        context.configure(connection=conn, target_metadata=metadata, render_as_batch=url.startswith("sqlite"))
        with context.begin_transaction():
            context.run_migrations()


run()
