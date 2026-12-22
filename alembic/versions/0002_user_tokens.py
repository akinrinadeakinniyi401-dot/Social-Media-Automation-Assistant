from alembic import op
from app.db import UserToken

revision, down_revision = "0002", "0001"

def upgrade():
    UserToken.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    UserToken.__table__.drop(op.get_bind())
