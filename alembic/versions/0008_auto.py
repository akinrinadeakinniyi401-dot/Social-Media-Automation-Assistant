from alembic import op
from app.db import AutoSetting, Seen

revision, down_revision = "0008", "0007"

def upgrade():
    for m in (AutoSetting, Seen):
        m.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    for m in (AutoSetting, Seen):
        m.__table__.drop(op.get_bind())
