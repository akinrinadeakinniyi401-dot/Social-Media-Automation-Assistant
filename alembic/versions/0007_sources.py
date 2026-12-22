from alembic import op
from app.db import Source

revision, down_revision = "0007", "0006"

def upgrade():
    Source.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    Source.__table__.drop(op.get_bind())
