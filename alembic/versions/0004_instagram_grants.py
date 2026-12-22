from alembic import op
from app.db import InstagramGrant

revision, down_revision = "0004", "0003"

def upgrade():
    InstagramGrant.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    InstagramGrant.__table__.drop(op.get_bind())
