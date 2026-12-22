from alembic import op
from app.db import Article, Style, Feed

revision, down_revision = "0006", "0005"

def upgrade():
    for m in (Article, Style, Feed):
        m.__table__.create(op.get_bind(), checkfirst=True)

def downgrade():
    for m in (Article, Style, Feed):
        m.__table__.drop(op.get_bind())
