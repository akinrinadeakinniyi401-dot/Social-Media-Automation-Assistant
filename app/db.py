from datetime import datetime, timezone
from sqlalchemy import create_engine, String, BigInteger, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from .config import env, DATA

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

class Base(DeclarativeBase): pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str] = mapped_column(String(64), default="")
    brand: Mapped[str] = mapped_column(String(40), default="")
    plan: Mapped[str] = mapped_column(String(10), default="FREE")
    expires: Mapped[datetime | None]
    requested: Mapped[str] = mapped_column(String(10), default="")
    banned: Mapped[bool] = mapped_column(default=False)
    videos: Mapped[int] = mapped_column(default=0)
    month: Mapped[str] = mapped_column(String(7), default="")

class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("user_id", "platform", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    platform: Mapped[str] = mapped_column(String(10))
    external_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    token: Mapped[str] = mapped_column(String(2000))
    permissions: Mapped[str] = mapped_column(String(1000), default="")
    expires: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(20), default="connected")
    checked: Mapped[datetime] = mapped_column(default=now)

class UserToken(Base):
    __tablename__ = "user_tokens"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    platform: Mapped[str] = mapped_column(String(10), primary_key=True)
    token: Mapped[str] = mapped_column(String(2000))
    expires: Mapped[datetime | None]

class Pending(Base):
    __tablename__ = "pending"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    platform: Mapped[str] = mapped_column(String(10), primary_key=True)
    data: Mapped[str] = mapped_column(String)

class InstagramGrant(Base):
    __tablename__ = "instagram_grants"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    external_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    business_id: Mapped[str] = mapped_column(String(64))
    config_id: Mapped[str] = mapped_column(String(64))

class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    account_id: Mapped[int | None]
    file: Mapped[str] = mapped_column(String(500))
    caption: Mapped[str] = mapped_column(String(2200), default="")
    status: Mapped[str] = mapped_column(String(12), default="draft")
    due: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(default=0)
    external_id: Mapped[str] = mapped_column(String(64), default="")

class Article(Base):
    __tablename__ = "articles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    headline: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(String)
    caption: Mapped[str] = mapped_column(String(2200))
    created: Mapped[datetime] = mapped_column(default=now)
    def data(self): return {"headline": self.headline, "body": self.body}

class Style(Base):
    __tablename__ = "styles"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    text: Mapped[str] = mapped_column(String(500))

class Feed(Base):
    __tablename__ = "feeds"
    url: Mapped[str] = mapped_column(String(500), primary_key=True)
    category: Mapped[str] = mapped_column(String(20))

class Source(Base):
    __tablename__ = "article_sources"
    article_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    url: Mapped[str] = mapped_column(String(1000))

class AutoSetting(Base):
    __tablename__ = "auto_settings"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    enabled: Mapped[bool]
    approve: Mapped[bool]
    accounts: Mapped[str] = mapped_column(String(300))
    categories: Mapped[str] = mapped_column(String(200))
    times: Mapped[str] = mapped_column(String(100))
    daily: Mapped[int]

class Seen(Base):
    __tablename__ = "auto_seen"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    key: Mapped[str] = mapped_column(String(220), primary_key=True)

class UsedState(Base):
    __tablename__ = "used_states"
    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)

class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    action: Mapped[str] = mapped_column(String(300))

url = env("DATABASE_URL") or f"sqlite:///{DATA}/database/app.db"
if url.startswith("sqlite:///"):
    from pathlib import Path
    Path(url[10:]).parent.mkdir(parents=True, exist_ok=True)
engine = create_engine(url, hide_parameters=True)
Session = sessionmaker(engine, expire_on_commit=False)
