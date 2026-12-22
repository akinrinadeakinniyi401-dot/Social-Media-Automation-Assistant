from alembic import op
from app.db import Pending

revision, down_revision = "0003", "0002"

def upgrade():
    Pending.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    Pending.__table__.drop(op.get_bind())
