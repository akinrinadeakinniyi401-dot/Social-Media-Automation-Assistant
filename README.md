# Naija Pulse (phase 1)

Working: registration, dashboard, brand watermark, vertical video branding, Meta account
connection (encrypted tokens), plan requests and admin approval, quotas.

Not built yet: publishing, scheduling, AI content and uniqueness engine, RSS sourcing,
AI video creator, subtitles/intro/outro/thumbnails, custom logo upload, broadcast and
user lists, token refresh alerts, rate limiting, backups and cleanup.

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

## Meta
- Create a Business app, add Facebook Login for Business, create a configuration and copy its ID.
- Permissions: pages_show_list, pages_read_engagement, pages_manage_posts, instagram_basic,
  instagram_content_publish, business_management (if Pages sit in a business portfolio).
- Add META_REDIRECT_URI under Valid OAuth Redirect URIs.
- Instagram must be a professional account linked to a Facebook Page.
- Customers without a role on your app need App Review (Advanced Access) and business verification.
- Check META_GRAPH_VERSION against Meta's current version.

## Admin
/approve ID PRO 30 (also extends or upgrades), /reject ID, /downgrade ID, /ban ID, /unban ID, /pending, /stats

## Tests
`pip install -r requirements.txt && python -m pytest`
