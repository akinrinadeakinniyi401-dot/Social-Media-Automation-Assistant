import asyncio, os, subprocess, tempfile
from datetime import timedelta
from cryptography.fernet import Fernet
os.environ.update(DATA_DIR=tempfile.mkdtemp(), ENCRYPTION_KEY=Fernet.generate_key().decode())
import pytest, imageio_ffmpeg
from app import core, media, meta
from app.db import Base, engine, Session, User, Account, now

Base.metadata.create_all(engine)

def test_encryption_state_and_isolation():
    with Session() as db:
        db.add_all([User(id=1), User(id=2)]); db.commit()
        s = core.make_state(1, "facebook")
        assert core.use_state(db, s) == (1, "facebook")
        with pytest.raises(ValueError): core.use_state(db, s)
        core.set_plan(db.get(User, 1), "PRO")
        meta.save_accounts(db, 1, "facebook", [{"id": "9", "name": "P", "access_token": "secret"}], "", None, "usertoken")
        a = db.query(Account).one()
        assert a.token != "secret" and core.decrypt(a.token) == "secret"
        assert db.query(Account).filter_by(user_id=2).count() == 0

def test_expiry_and_quota():
    u = User(id=3, plan="FREE", videos=0, month="")
    core.set_plan(u, "PRO", 30)
    assert core.plan_of(u) == "PRO"
    u.expires = now() - timedelta(days=1)
    assert core.plan_of(u) == "FREE"
    assert [core.take_video(u) for _ in range(6)] == [True] * 5 + [False]

def test_render(tmp_path):
    src, logo, out = tmp_path / "a.mp4", tmp_path / "l.png", tmp_path / "o.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-f", "lavfi", "-i", "testsrc=d=1:s=640x360",
        "-f", "lavfi", "-i", "sine=d=1", str(src)], check=True, capture_output=True)
    media.watermark("Test", logo)
    asyncio.run(media.render(src, logo, out))
    assert out.stat().st_size > 0

def test_paywall_and_screens(monkeypatch):
    from app import bot
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "5")
    with Session() as db:
        db.add(User(id=5, username="boss")); db.commit()
    assert "Premium" in bot.screen(5, "fb")[0]
    bot.admin_act(["set", "5", "PRO"])
    for key in ("menu", "dash", "fb", "ig", "video", "brand", "sub", "help"):
        assert bot.screen(5, key)[0]
    for parts in (["admin"], ["pending"], ["users", "0"], ["user", "5"]):
        assert bot.admin_screen(parts)[0]
