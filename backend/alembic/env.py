import os
from alembic import context
from sqlalchemy import create_engine
from app.models import Base

url = os.environ.get("DATABASE_URL", "sqlite:///./leads.db")

def run_offline():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction(): context.run_migrations()

def run_online():
    with create_engine(url).connect() as c:
        context.configure(connection=c, target_metadata=Base.metadata, render_as_batch=url.startswith("sqlite"))
        with context.begin_transaction(): context.run_migrations()

run_offline() if context.is_offline_mode() else run_online()
