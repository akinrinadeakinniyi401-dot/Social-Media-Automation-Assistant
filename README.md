# Naija Pulse

Working: button interface, paid-plan lock, admin panel, separate Facebook and Instagram connection, video watermarking.

Not built: publishing, scheduling, AI content, uniqueness engine, news sourcing, AI video creator, subtitles, intro/outro, thumbnails, logo upload, broadcast, expiry reminders, rate limiting, backups.

## Render
1. Push to a private GitHub repo. In Render: New > Web Service > the repo, Python runtime.
2. Use a paid instance (persistent disks need one). Add a disk mounted at `/var/data`.
3. Build command: `pip install -r requirements.txt`
4. Start command: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --no-access-log`
5. Health check path: `/health`
6. Environment: everything in `.env.example`, plus `PYTHON_VERSION=3.12.8`.
   - BOT_TOKEN: from @BotFather
   - ADMIN_TELEGRAM_ID: your numeric ID (from @userinfobot)
   - ENCRYPTION_KEY: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`
     Keep a copy; changing it makes stored tokens unreadable.
   - Optional limits: `PLAN_FREE=accounts,videos_per_month,storage_MB` (also PLAN_PRO, PLAN_BUSINESS)

## Meta and Render variables
```
META_APP_ID=
META_APP_SECRET=
META_REDIRECT_URI=https://social-media-automation-assistant.onrender.com/oauth/meta/callback
META_CONFIGURATION_ID_INSTAGRAM=1821014925621267
META_CONFIGURATION_ID_FACEBOOK=   # a different configuration
META_GRAPH_VERSION=v26.0
```
- Instagram: Unified Login, System-user access token, instagram_basic and instagram_content_publish.
- Facebook: User access token; pages_show_list, pages_read_engagement, pages_manage_posts
  (business_management only if portfolio Pages do not appear).
- Customers need Advanced Access (App Review) and Live mode. Instagram needs a business portfolio.

## Admin
Send /admin, or press Admin Panel in the menu.

## Tests
`pip install -r requirements.txt && python -m pytest`
