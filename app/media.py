import asyncio, re, imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

lock = asyncio.Semaphore(1)  # one render at a time

def watermark(text, path):
    font = ImageFont.load_default(size=52)
    box = font.getbbox(text)
    img = Image.new("RGBA", (box[2] + 40, box[3] + 40))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), 16, fill=(0, 0, 0, 150))
    d.text((20, 20), text, font=font, fill="white")
    img.thumbnail((900, 200)); img.save(path)

async def render(src, logo, out):
    """9:16, 1080x1920, watermark, loudness normalised. The source is untouched."""
    graph = ("[0:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
             "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1[v];[v][1:v]overlay=W-w-40:60")
    async with lock:
        p = await asyncio.create_subprocess_exec(
            imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(src), "-i", str(logo),
            "-filter_complex", graph, "-af", "loudnorm", "-t", "180", "-threads", "2",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "44100", "-movflags", "+faststart", str(out),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            code = await asyncio.wait_for(p.wait(), 600)
        except asyncio.TimeoutError:
            p.kill(); raise RuntimeError("render timed out")
    if code:
        raise RuntimeError("render failed")

MIN_SECONDS = 3  # Instagram Reels minimum

async def probe(path):
    """Duration in seconds; raises ValueError with a message for the user."""
    p = await asyncio.create_subprocess_exec(imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    out = (await asyncio.wait_for(p.communicate(), 60))[1].decode(errors="ignore")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not m or "Video:" not in out:
        raise ValueError("This file isn't a readable video. Send an MP4 or MOV.")
    seconds = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    if seconds < MIN_SECONDS:
        raise ValueError(f"The video is {seconds:.2f}s long. Send at least {MIN_SECONDS} seconds.")
    return seconds

def prepare_image(src, dst):
    """JPEG within Instagram's 4:5 to 1.91:1 shape, padded rather than cropped."""
    with Image.open(src) as im:
        im = im.convert("RGB")
    im.thumbnail((1440, 1440))
    w, h = im.size
    size = (max(w, round(h * 0.8)), max(h, round(w / 1.91)))
    canvas = Image.new("RGB", size)
    canvas.paste(im, ((size[0] - w) // 2, (size[1] - h) // 2))
    canvas.save(dst, "JPEG", quality=90)
