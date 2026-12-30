"""Re-create the landing site's images from assets/icon.svg (needs the dev dependency Playwright + Chromium):

    python landing/make_images.py

  assets/og-image.png          1200 x 630 social preview (Open Graph / Twitter large card)
  assets/apple-touch-icon.png  180 x 180 home-screen icon (solid background, no transparency)

Both are compressed to a 256-colour palette with Pillow when it is installed (it is, via the app's requirements).
No web fonts, no network: system fonts and the local SVG only.
"""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
ICON = (ASSETS / "icon.svg").read_text(encoding="utf-8")

OG_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
* {{ box-sizing: border-box; margin: 0; }}
body {{ width: 1200px; height: 630px; overflow: hidden; color: #fff;
  font-family: "Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif;
  background: radial-gradient(700px 420px at 8% -10%, rgba(192,132,252,.28), transparent 60%),
              radial-gradient(700px 460px at 100% 0%, rgba(56,189,248,.24), transparent 60%),
              radial-gradient(600px 400px at 60% 120%, rgba(94,234,212,.14), transparent 60%), #0B0D17; }}
.wrap {{ position: absolute; inset: 64px 72px; display: flex; flex-direction: column; }}
.top {{ display: flex; align-items: center; gap: 24px; }}
.top svg {{ width: 112px; height: 112px; }}
.name {{ font-size: 64px; font-weight: 800; letter-spacing: -1.5px; }}
.name span {{ background: linear-gradient(100deg,#C084FC,#38BDF8 45%,#5EEAD4); -webkit-background-clip: text;
  color: transparent; }}
.tag {{ margin-top: 4px; font-size: 24px; color: #5EEAD4; letter-spacing: .5px; }}
h1 {{ margin-top: 40px; font-size: 50px; line-height: 1.12; font-weight: 760; letter-spacing: -1px; max-width: 1000px; }}
.chips {{ margin-top: auto; display: flex; flex-wrap: wrap; gap: 12px; }}
.chips span {{ padding: 10px 18px; border-radius: 999px; font-size: 22px; color: #E2E8F0;
  background: rgba(255,255,255,.07); border: 1px solid rgba(255,255,255,.16); }}
</style></head><body><div class="wrap">
<div class="top">{ICON}<div><div class="name">SatyaSetu <span>AI</span></div>
<div class="tag">BRIDGE OF TRUTH · 100% FREE</div></div></div>
<h1>Free Multi-Agent RAG, ResumeGrill &amp; AI&nbsp;Interviewer</h1>
<div class="chips"><span>Cited, fact-checked answers</span><span>Private Knowledge Base</span>
<span>Hindi &amp; 6 more voice languages</span><span>50 resume templates</span><span>Adaptive L1–L5 interviews</span></div>
</div></body></html>"""

TOUCH_HTML = f"""<!DOCTYPE html><html><head><style>
* {{ margin: 0; }} body {{ width: 180px; height: 180px; background: #0B0D17; }}
svg {{ width: 180px; height: 180px; display: block; }}
</style></head><body>{ICON}</body></html>"""


def shoot(page, markup: str, width: int, height: int, target: Path) -> None:
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(markup)
    page.screenshot(path=str(target), clip={"x": 0, "y": 0, "width": width, "height": height})


def compress(path: Path) -> None:
    try:
        from PIL import Image
    except ImportError:
        return
    img = Image.open(path).convert("RGB")
    img.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG).save(
        path, optimize=True)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(device_scale_factor=1)
        shoot(page, OG_HTML, 1200, 630, ASSETS / "og-image.png")
        shoot(page, TOUCH_HTML, 180, 180, ASSETS / "apple-touch-icon.png")
        browser.close()
    for name in ("og-image.png", "apple-touch-icon.png"):
        compress(ASSETS / name)
        print(f"{name}: {(ASSETS / name).stat().st_size / 1024:.1f} KB")


if __name__ == "__main__":
    main()
