"""Fetching article pages and images from news links, refusing private addresses."""
import asyncio, ipaddress, re, socket
from html import unescape
from urllib.parse import urljoin, urlparse
import httpx
from PIL import Image

async def safe_get(url, limit=8_000_000):
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "NaijaPulse/1.0"}) as c:
        for _ in range(4):
            u = urlparse(url)
            if u.scheme not in ("http", "https") or not u.hostname:
                break
            infos = await asyncio.get_running_loop().getaddrinfo(u.hostname, None)
            if not all(ipaddress.ip_address(i[4][0]).is_global for i in infos):
                break
            async with c.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"]); continue
                r.raise_for_status()
                data = b""
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > limit: raise ValueError("Too large")
                return data, r.headers.get("content-type", ""), url
    raise ValueError("Unsafe or unreachable link")

def parse_article(html, base):
    text = [unescape(re.sub(r"<[^>]+>", "", p)).strip() for p in re.findall(r"<p[\s>].*?</p>", html, re.S)]
    image = ""
    for tag in re.findall(r"<meta[^>]+>", html):
        if re.search(r"""(property|name)=["'](og:image|twitter:image)["']""", tag):
            if m := re.search(r"""content=["']([^"']+)""", tag):
                image = urljoin(base, unescape(m[1])); break
    return "\n".join(p for p in text if len(p) > 60)[:5000], image

async def article(link):
    try:
        data, _, final = await safe_get(link)
        return parse_article(data.decode(errors="ignore"), final)
    except Exception:
        return "", ""

async def news_image(link, dst):
    """Save the article's own lead image; False if there is no usable one."""
    _, url = await article(link)
    if not url: return False
    try:
        data, kind, _ = await safe_get(url)
        if not kind.startswith("image/"): return False
        dst.write_bytes(data)
        with Image.open(dst) as im:
            if im.width >= 400 and im.height >= 250: return True
    except Exception:
        pass
    dst.unlink(missing_ok=True)
    return False
