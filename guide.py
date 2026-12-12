"""Command reference and optional help card typesetter."""

from pathlib import Path

CARD = Path(__file__).with_name("help.png")
GROUPS = [
    (
        "搜索与翻页",
        [
            ("搜索 星空", "直接搜索，省略关键词用默认值"),
            ("高级搜索 星空", "逐步选择分类、星级和站点"),
            ("上一页 / 下一页", "浏览相邻页"),
            ("第一页 / 最后一页", "跳到首尾页"),
            ("详情1 / 推送1", "查看当前页第 1 项链接或发送作品"),
        ],
    ),
    (
        "订阅与推送",
        [
            ("开启推送 / 关闭推送", "订阅或退订当前会话"),
            ("推送", "向所有订阅会话发送最新一项"),
            ("开启发送漫画 / 关闭发送漫画", "附上 PDF 或只发简介"),
            ("开启保存漫画 / 关闭保存漫画", "发送成功后保留或清理文件"),
        ],
    ),
    (
        "本地书库",
        [
            ("本地漫画2", "查看第 2 页，省略数字看首页"),
            ("推送本地漫画1 / 推送所有本地漫画", "发送指定项或全部"),
            ("删除本地漫画1,2", "删除列表中的第 1、2 项"),
            ("删除全部本地漫画", "立即清空书库，无法撤销"),
        ],
    ),
    (
        "筛选与站点",
        [
            ("查看推送标签", "查看分类编号和启用状态"),
            ("开启推送标签6 / 关闭推送标签6", "切换第 6 类"),
            ("设置推送关键词 星空,海洋", "用逗号分隔关键词"),
            ("设置最低星级4 / 设置最大页码50", "分别设置评分和页数限制"),
            ("设置表站 / 设置里站", "里站账号请在配置面板填写"),
        ],
    ),
]
TIP = "高级搜索中回复「默认」沿用配置，回复「取消」退出。"
NOTE = "PDF 打开密码是画廊编号，与列表序号不同。"


def reference():
    lines = ["ExLoli  ·  幻想乡指令录  |  管理员专用", "每次发送一条，例如 #exloli搜索 星空", TIP]
    for title, rows in GROUPS:
        lines.append(f"\n【{title}】")
        for commands, hint in rows:
            lines.extend("#exloli" + cmd for cmd in commands.split(" / "))
            lines.append("  " + hint)
    return "\n".join([*lines, "", NOTE])


def render(regular="msyh.ttc", bold="msyhbd.ttc"):
    """Rebuild the bundled PNG locally. Runtime needs no fonts."""
    from functools import lru_cache

    from PIL import Image, ImageDraw, ImageFont

    font = lru_cache(None)(ImageFont.truetype)
    ink, muted, paper = "#36201f", "#664b43", "#f6e6cb"
    canvas = Image.new("RGB", (1200, 2500), paper)
    d = ImageDraw.Draw(canvas)

    def label(x, y, line, size, color, strong=False, anchor="lm"):
        f = font(bold if strong else regular, size)
        d.text((x, y), line, font=f, fill=color, anchor=anchor)
        return d.textlength(line, font=f)

    red, gold, cream = "#a61d21", "#c49854", "#fffbef"
    with Image.open(CARD.with_name("shrine.png")) as banner:
        canvas.paste(banner.resize((1200, 400), Image.Resampling.LANCZOS), (0, 0))
    label(50, 75, "EXLOLI    ◆    ASTRBOT", 28, red, True)
    d.text(
        (42, 145),
        "幻想乡指令录",
        font=font("simkai.ttf", 77),
        fill=ink,
        stroke_width=1,
        anchor="lm",
    )
    d.line((50, 203, 484, 203), gold, 3)
    label(50, 249, "博丽神社  /  管理员专用", 32, red, True)
    d.rectangle((0, 400, 1200, 478), red)
    label(600, 438, "每条指令前加  #exloli     ◆     例如  #exloli搜索 星空", 33, cream, True, "mm")
    y = 500
    for i, (title, rows) in enumerate(GROUPS):
        bottom = y + 106 + len(rows) * 64
        d.rectangle((36, y, 1164, bottom), cream, outline=gold, width=2)
        d.polygon([(36, y), (466, y), (424, y + 80), (36, y + 80)], red)
        d.rectangle((56, y + 10, 118, y + 70), outline="#f5cf91", width=2)
        label(87, y + 39, "壹贰叁肆"[i], 36, cream, True, "mm")
        label(148, y + 38, title, 38, cream, True)
        d.line((476, y + 40, 912, y + 40), gold, 2)
        label(1130, y + 39, f"STAGE   0{i + 1}   ◆", 25, red, True, "rm")
        for j, (cmd, hint) in enumerate(rows):
            cy = y + 119 + j * 64
            if j:
                d.line((76, cy - 32, 1124, cy - 32), "#e7d4b8", 2)
            a = label(76, cy, cmd, 32, ink, True)
            b = label(
                1124, cy, hint, 29, "#b43140" if cmd.startswith("删除全部") else muted, False, "rm"
            )
            assert a + b < 1024, cmd
        y = bottom + 20
    label(64, y + 24, TIP, 29, ink)
    label(64, y + 73, NOTE, 29, ink)
    label(64, y + 133, "#exloli文字帮助   ·   获取可复制的完整指令", 30, "#a61d21", True)
    d.text((1110, y + 76), "☯", red, font=font("seguisym.ttf", 118), anchor="rm")
    d.rectangle((0, y + 178, 1200, y + 190), red)
    canvas.crop((0, 0, 1200, y + 190)).save(CARD, optimize=True)


if __name__ == "__main__":
    render()
