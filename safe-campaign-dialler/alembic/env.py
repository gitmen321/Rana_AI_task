import os

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

from app.models import Base


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == "dialler"
    return True


url = make_url(os.environ["DATABASE_URL"])
ssl = {"sslmode": "require"} if (url.host or "").endswith(".supabase.com") else {}
engine = create_engine(url, poolclass=pool.NullPool, connect_args=ssl)

with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()