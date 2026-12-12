"""Command reference and optional help card typesetter."""

from pathlib import Path

CARD = Path(__file__).with_name("help.png")
GROUPS = [
    (
        "搜索与翻页",
        [
            ("搜索 星空", "按提示选分类、星级和站点"),
            ("上一页 / 下一页", "浏览相邻页"),
            ("第一页 / 最后一页", "跳到首尾页"),
            ("推送1", "把搜索结果第 1 项发到当前会话"),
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
TIP = "搜索中回复「默认」沿用配置，回复「取消」退出。"
NOTE = "PDF 打开密码是画廊编号，与列表序号不同。"


def reference():
    lines = ["ExLoli  ·  管理员指令", "每次发送一条，例如 #exloli搜索 星空", TIP]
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
    ink, muted, paper = "#20244c", "#545d7a", "#f2f3fa"
    canvas = Image.new("RGB", (1200, 2040), paper)
    d = ImageDraw.Draw(canvas)

    def label(x, y, line, size, color, strong=False, anchor="lm"):
        f = font(bold if strong else regular, size)
        d.text((x, y), line, font=f, fill=color, anchor=anchor)
        return d.textlength(line, font=f)

    d.rectangle((0, 0, 1200, 310), ink)
    for radius in (150, 196, 242):
        d.ellipse(
            (1010 - radius, 114 - radius, 1010 + radius, 114 + radius), outline="#414571", width=2
        )
    for x, y, r, c in [
        (965, 97, 60, "#b8acf9"),
        (1078, 159, 28, "#74dfcc"),
        (859, 49, 9, "#ffce86"),
        (1124, 47, 7, "white"),
    ]:
        d.ellipse((x - r, y - r, x + r, y + r), c)
    label(64, 51, "EXLOLI     /     ASTRBOT     +     管理员专用", 26, "#a8eadd", True)
    label(60, 133, "指令手册", 68, "white", True)
    label(64, 222, "每条指令前加  #exloli     例如  #exloli搜索 星空", 34, "white")
    y = 276
    for i, (title, rows) in enumerate(GROUPS):
        color = ("#6353bd", "#08796e", "#ae5036", "#4260ac")[i]
        bottom = y + 106 + len(rows) * 64
        d.rounded_rectangle((40, y, 1160, bottom), 30, "white")
        d.rounded_rectangle((72, y + 24, 140, y + 76), 14, color)
        label(106, y + 49, f"0{i + 1}", 27, "white", True, "mm")
        label(162, y + 48, title, 38, ink, True)
        for j, (cmd, hint) in enumerate(rows):
            cy = y + 119 + j * 64
            if j:
                d.line((76, cy - 32, 1124, cy - 32), "#e4e7f1", 2)
            a = label(76, cy, cmd, 32, ink, True)
            b = label(
                1124, cy, hint, 29, "#b43140" if cmd.startswith("删除全部") else muted, False, "rm"
            )
            assert a + b < 1024, cmd
        y = bottom + 20
    label(64, y + 24, TIP, 29, ink)
    label(64, y + 73, NOTE, 29, ink)
    label(64, y + 133, "#exloli文字帮助   ·   获取可复制的完整指令", 30, "#5647aa", True)
    canvas.crop((0, 0, 1200, y + 190)).save(CARD, optimize=True)


if __name__ == "__main__":
    render()
