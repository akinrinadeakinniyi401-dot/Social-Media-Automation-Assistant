import asyncio, imageio_ffmpeg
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
