import asyncio, logging, re, imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from .config import env

log = logging.getLogger(__name__)
lock = asyncio.Semaphore(1)  # one render at a time

def watermark(text, path):
    font = ImageFont.load_default(size=52)
    box = font.getbbox(text)
    img = Image.new("RGBA", (box[2] + 40, box[3] + 40))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), 16, fill=(0, 0, 0, 150))
    d.text((20, 20), text, font=font, fill="white")
    img.thumbnail((900, 200)); img.save(path)

async def render(src, logo, out, start=0.0, end=None, crop=False, report=None):
    """9:16 MP4 with watermark and level audio. Logged, time-limited, stall-detected."""
    w = int(env("VIDEO_WIDTH", "720")); h = w * 16 // 9
    fit = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}" if crop else
           f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
    graph = (f"[0:v]{fit},setsar=1,fps=30[v];[1:v]scale='min(iw,{w * 6 // 10})':-1[l];"
             "[v][l]overlay=W-w-24:40,format=yuv420p")
    length = min((end or 10 ** 6) - start, 180)
    args = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-filter_complex_threads", "1", "-ss", str(start), "-i", str(src), "-i", str(logo),
            "-filter_complex", graph, "-af", "loudnorm", "-t", str(length), "-threads", "1",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "25", "-c:a", "aac", "-ar", "44100",
            "-movflags", "+faststart", "-progress", "pipe:1", str(out)]
    if lock.locked(): log.info("Render queued behind another video")
    async with lock:
        log.info("FFmpeg start exe=%s in=%s out=%s size=%dx%d", args[0], src.name, out.name, w, h)
        p = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        errors = asyncio.create_task(p.stderr.read())
        async def watch():
            while line := await asyncio.wait_for(p.stdout.readline(), float(env("RENDER_STALL", "90"))):
                if line.startswith(b"out_time_us=") and line[12:].strip().isdigit():
                    if report: await report(int(line[12:]) / 1e6)
            await p.wait()
        try:
            await asyncio.wait_for(watch(), float(env("RENDER_TIMEOUT", "600")))
        except asyncio.TimeoutError:
            p.kill(); await p.wait()
            log.error("FFmpeg timed out: %s", (await errors).decode(errors="ignore")[-1500:])
            raise ValueError("Editing timed out. Send a shorter or lower-resolution video.")
        tail = (await errors).decode(errors="ignore")[-1500:]
        log.info("FFmpeg exit=%s %s", p.returncode, tail)
    if p.returncode == -9:
        raise ValueError("The server ran out of memory. Send a smaller video.")
    if p.returncode:
        raise ValueError("FFmpeg could not edit this video: " + (tail.strip().splitlines() or ["unknown"])[-1][:200])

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
