from alembic import op
from app.db import Post

revision, down_revision = "0005", "0004"

def upgrade():
    Post.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    Post.__table__.drop(op.get_bind())
