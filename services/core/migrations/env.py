from alembic import context

from twerz.adapters.database import database
from twerz.config import MigrationSettings

with database(MigrationSettings()).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
