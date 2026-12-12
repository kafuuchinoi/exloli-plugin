"""Compose a single search response without writing covers to disk."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).parent


def fit_title(title, font):
    lines = []
    rest = " ".join(title.split())[:240]
    for i in range(3):
        if not rest:
            break
        lo, hi = 0, min(len(rest), 90)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.getlength(rest[:mid]) <= 782:
                lo = mid
            else:
                hi = mid - 1
        line, rest = rest[:lo], rest[lo:].lstrip()
        lines.append(line + ("…" if i == 2 and rest else ""))
    return lines


def normalize_cover(raw):
    from PIL import features

    if raw[8:12] == b"WEBP" and not features.check("webp"):
        raise RuntimeError("WebP")
    with Image.open(BytesIO(raw)) as src:
        if min(src.size) < 8 or src.width * src.height > 12000000:
            raise ValueError("Invalid thumbnail dimensions")
        thumb = ImageOps.contain(src, (176, 234), Image.Resampling.LANCZOS).convert("RGB")
        out = BytesIO()
        thumb.save(out, "JPEG", quality=91)
        return out.getvalue()


def render_results(items, covers, previous, following):
    paper, red, ink, gold = "#fff8e9", "#9d1a20", "#312022", "#c69958"
    image = Image.new("RGB", (1080, 422 + 270 * len(items)), "#f3e2c8")
    d = ImageDraw.Draw(image)

    def font(size, weight):
        face = ImageFont.truetype(str(ROOT / "NotoSansSC.ttf"), size)
        face.set_variation_by_axes([weight])
        return face

    heading, title, small = font(57, 800), font(34, 650), font(28, 500)
    with Image.open(ROOT / "shrine.png") as hero:
        image.paste(hero.resize((1080, 360), Image.Resampling.LANCZOS), (0, -35))
    d.text((42, 44), "EXLOLI    /    搜索结果", red, small)
    d.text((38, 98), "幻想乡书录", ink, heading)
    d.text((44, 202), f"本页 {len(items)} 部    ·    按序号选取", ink, small)
    y = 290
    for idx, (item, raw) in enumerate(zip(items, covers, strict=True), 1):
        d.rectangle((26, y, 1054, y + 254), paper, outline=gold, width=2)
        d.rectangle((40, y + 10, 216, y + 244), "#ede0cd")
        try:
            if not raw or isinstance(raw, str):
                raise ValueError
            with Image.open(BytesIO(raw)) as src:
                if src.width * src.height > 12000000:
                    raise ValueError
                thumb = ImageOps.contain(src, (176, 234), Image.Resampling.LANCZOS).convert("RGB")
                image.paste(thumb, (128 - thumb.width // 2, y + 127 - thumb.height // 2))
        except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
            d.text(
                (128, y + 127), raw if isinstance(raw, str) else "暂无封面", ink, small, anchor="mm"
            )
        d.rectangle((234, y + 13, 306, y + 60), red)
        d.text((270, y + 35), f"{idx:02}", paper, small, anchor="mm")
        star = item.get("star", 0)
        score = f"{star:g} 星" if star else "暂无评分"
        d.text((329, y + 15), f"{item.get('pages') or '—'} 页     /     {score}", red, small)
        d.text((1026, y + 34), item.get("posted", "")[:16], "#715348", small, anchor="rm")
        for j, line in enumerate(fit_title(item["title"], title)):
            d.text((234, y + 72 + j * 45), line, ink, title)
        y += 270
    d.rectangle((0, y, 1080, image.height), red)
    d.text((540, y + 39), "#exloli详情1     /     #exloli推送1", paper, title, anchor="mm")
    nav = (["#exloli上一页"] if previous else []) + (["#exloli下一页"] if following else [])
    d.text(
        (540, y + 93),
        "     ·     ".join(nav) or "已显示全部搜索结果",
        "#ffe3b5",
        small,
        anchor="mm",
    )
    output = BytesIO()
    image.save(output, "JPEG", quality=89)
    return output.getvalue()
