from alembic import context

from twerz.adapters.database import database
from twerz.config import Admin

with database(Admin()).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
