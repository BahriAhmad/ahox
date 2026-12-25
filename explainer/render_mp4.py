"""Render halaman animasi -> MP4 (1920x1080, 30 fps, dengan audio).
Jalankan dari folder explainer:
  ../.venv/bin/python render_mp4.py                                   (ahox_explainer, 120 s)
  ../.venv/bin/python render_mp4.py qim_pipeline 95                   (<nama>.html + <nama>_audio.m4a -> <nama>.mp4)"""
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

NAME = sys.argv[1] if len(sys.argv) > 1 else "ahox_explainer"
DUR = float(sys.argv[2]) if len(sys.argv) > 2 else 120.0
FPS = 30
here = Path(__file__).resolve().parent
url = (here / f"{NAME}.html").as_uri() + "#render"
audio = here / ("ahox_audio.m4a" if NAME == "ahox_explainer" else f"{NAME}_audio.m4a")

ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg", "-r", str(FPS),
                       "-i", "-", "-i", str(audio), "-c:v", "libx264", "-preset", "medium",
                       "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest", "-movflags", "+faststart",
                       str(here / f"{NAME}.mp4")], stdin=subprocess.PIPE)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--autoplay-policy=user-gesture-required"])
    pg = b.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=1.5)
    pg.goto(url)
    pg.wait_for_function("window.ready !== false")
    # video tanpa bar kontrol
    pg.add_style_tag(content="#ctl{display:none!important}#stage{inset:0!important}")
    n = int(DUR * FPS)
    for k in range(n):
        pg.evaluate(f"seek({k / FPS})")
        ff.stdin.write(pg.screenshot(type="jpeg", quality=92))
        if k % (FPS * 10) == 0:
            print(f"{k / FPS:.0f}s", flush=True)
    b.close()
ff.stdin.close()
ff.wait()
print("selesai:", here / f"{NAME}.mp4")
