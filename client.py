"""E/Ex gallery client adapted from exloli-plugin main (AGPL-3.0)."""

from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

CATEGORIES = dict(
    zip(
        [
            "Doujinshi",
            "Manga",
            "ArtistCG",
            "GameCG",
            "Western",
            "NonH",
            "ImageSet",
            "Cosplay",
            "AsianPorn",
            "Misc",
        ],
        [2, 4, 8, 16, 512, 256, 32, 64, 128, 1],
        strict=True,
    )
)


@dataclass
class Gallery:
    id: str
    link: str
    title: str = ""
    cover: str = ""
    pages: int = 0
    posted: str = ""
    uploader: str = ""
    star: float = 0
    tags: dict = field(default_factory=dict)
    favorite: str = ""


def site_url(url: str) -> str:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"e-hentai.org", "exhentai.org"}
        or parsed.username
        or parsed.port not in {None, 443}
    ):
        raise ValueError("仅支持 E-Hentai / ExHentai 的 HTTPS 链接")
    return url


def search_url(settings: dict, **overrides) -> str:
    cfg = settings | overrides
    cats = cfg["category"]
    if not cats or any(cat not in CATEGORIES for cat in cats):
        raise ValueError("请至少选择一个有效分类")
    query = {
        "f_search": ",".join(cfg["search_param"]),
        "advsearch": 1,
        "f_srdd": cfg["f_srdd"],
        "f_cats": 1023 - sum(CATEGORIES[c] for c in set(cats)),
        "f_spt": cfg["max_pages"],
    }
    return (
        ("https://exhentai.org/" if cfg["isEx"] else "https://e-hentai.org/")
        + "?"
        + urlencode(query)
    )


def cover_url(node, base):
    if not node:
        return ""
    image = node.select_one(".glthumb img, .gl3t img, img[data-src]") or node.select_one("img")
    if image:
        for key in ("data-src", "data-original", "src"):
            src = image.get(key, "").strip()
            if src and not src.startswith("data:") and not src.endswith("/g/td.png"):
                return urljoin(base, src)
    for el in node.select("[style*=url]"):
        match = re.search(r"""url\(\s*['"]?([^'")\s]+)""", el["style"])
        if match:
            return urljoin(base, match[1])
    return ""


def parse_page(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    galleries, seen = [], set()
    for link in soup.select("a[href]"):
        href = urljoin(url, link.get("href", ""))
        match = re.search(r"/g/(\d+)/[a-zA-Z0-9]+/?", href)
        title_node = link.select_one(".glink")
        if not match or title_node is None or match[1] in seen:
            continue
        site_url(href)
        seen.add(match[1])
        row = link.find_parent("tr") or link.find_parent("div", class_="gl1t") or link.parent
        text = row.get_text(" ", strip=True)
        pages = re.search(r"(\d+)\s+pages?", text)
        posted = row.select_one("[id^=posted_]")
        rating = row.select_one(".ir")
        star = 0
        if rating:
            pos = re.search(
                r"background-position:\s*(-?\d+)px\s+(-?\d+)px", rating.get("style", "")
            )
            if pos:
                star = (4.5 if int(pos[2]) == -21 else 5) + int(pos[1]) / 16
        galleries.append(
            asdict(
                Gallery(
                    match[1],
                    href,
                    title_node.get_text(strip=True),
                    cover_url(row, url),
                    int(pages[1]) if pages else 0,
                    posted.get_text(strip=True) if posted else "",
                    star=star,
                )
            )
        )
    result = {"comicList": galleries}
    for key in ("first", "prev", "next", "last"):
        anchor = soup.select_one("#d" + key)
        if anchor and anchor.get("href"):
            result[key] = site_url(urljoin(url, anchor["href"]))
    return result


class Client:
    def __init__(self, settings: dict, transport=None):
        self.settings = settings
        self.transport = transport

    def session(self, url: str):
        cookies = self.settings["ex_account"] if urlparse(url).hostname == "exhentai.org" else {}
        if urlparse(url).hostname == "exhentai.org" and not all(
            cookies.get(k) for k in ("ipb_member_id", "ipb_pass_hash", "igneous")
        ):
            raise ValueError("里站需要先在插件面板填写完整 Cookie")
        return httpx.AsyncClient(
            proxy=self.settings.get("proxy") or None,
            transport=self.transport,
            trust_env=self.transport is None,
            cookies=cookies,
            timeout=40,
            follow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://e-hentai.org/"},
        )

    async def html(self, url: str) -> str:
        site_url(url)
        for attempt in range(3):
            try:
                return await self._html_once(url)
            except httpx.HTTPStatusError as error:
                if attempt == 2 or error.response.status_code not in {408, 502, 503, 504}:
                    raise
            except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
                if attempt == 2:
                    raise
            await asyncio.sleep(2**attempt)

    async def _html_once(self, url: str) -> str:
        async with self.session(url) as http:
            response = await http.get(url)
            response.raise_for_status()
            body = response.text
            if (
                not body.strip()
                or "sadpanda" in body.lower()
                or "temporarily banned" in body.lower()
            ):
                raise ValueError("站点拒绝访问，请检查 Cookie、代理或访问限制")
            return body

    async def search(self, url: str) -> dict:
        return parse_page(await self.html(url), url)

    async def detail(self, gallery: dict) -> tuple[dict, list[str]]:
        gallery = dict(gallery)
        soup = BeautifulSoup(await self.html(gallery["link"]), "html.parser")
        if soup.select_one("#gdt") is None:
            raise ValueError("无法读取画廊，可能需要登录或访问权限")
        title = soup.select_one("#gj") or soup.select_one("#gn")
        if title:
            gallery["title"] = title.get_text(strip=True)
        for row in soup.select("#gdd tr"):
            cells = row.select("td")
            if len(cells) > 1 and "Length:" in cells[0].get_text():
                match = re.search(r"\d+", cells[1].get_text())
                if match:
                    gallery["pages"] = int(match[0])
        if not 0 < gallery["pages"] <= self.settings["max_pages"]:
            raise ValueError("画廊页数未知或超过最大页数设置")
        tags = {}
        for row in soup.select("#taglist tr"):
            namespace = row.select_one(".tc")
            if namespace:
                tags[namespace.get_text(strip=True).rstrip(":")] = [
                    a.get_text(strip=True) for a in row.select("a")
                ]
        gallery["tags"] = tags
        links = list(
            dict.fromkeys(urljoin(gallery["link"], a["href"]) for a in soup.select("#gdt a[href]"))
        )
        nav = {urljoin(gallery["link"], a["href"]) for a in soup.select(".ptt a[href]")}
        last = max(
            (int(parse_qs(urlparse(url).query).get("p", ["0"])[0]) for url in nav), default=0
        )
        if last > gallery["pages"]:
            raise ValueError("画廊分页数量异常")
        for index in range(1, last + 1):
            url = gallery["link"].rstrip("/") + "/?p=" + str(index)
            extra = BeautifulSoup(await self.html(site_url(url)), "html.parser")
            links.extend(urljoin(url, a["href"]) for a in extra.select("#gdt a[href]"))
        links = list(dict.fromkeys(links))
        if len(links) != gallery["pages"]:
            raise ValueError("图片页面数量与画廊页数不符，拒绝生成缺页 PDF")
        return gallery, links

    async def detail_cover(self, link):
        soup = BeautifulSoup(await self.html(link), "html.parser")
        return cover_url(soup.select_one("#gd1"), link)

    async def image(self, url: str, *, limit=32 * 1024 * 1024) -> bytes:
        # CDN requests deliberately receive no account cookies.
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("图片链接无效")
        async with httpx.AsyncClient(
            proxy=self.settings.get("proxy") or None,
            transport=self.transport,
            trust_env=self.transport is None,
            timeout=40,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://exhentai.org/"
                if self.settings.get("isEx")
                else "https://e-hentai.org/",
                "Accept": "image/webp,image/*,*/*;q=0.8",
            },
        ) as http:
            async with http.stream("GET", url) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        raise ValueError("单张图片超过大小限制")
                return bytes(data)

    async def picture(self, page: str) -> bytes:
        for attempt in range(3):
            try:
                # This loop already retries both the image page and the binary request.
                site_url(page)
                soup = BeautifulSoup(await self._html_once(page), "html.parser")
                image = soup.select_one("img#img")
                if not image or not image.get("src"):
                    raise ValueError("图片页面未返回原图")
                return await self.image(urljoin(page, image["src"]))
            except (httpx.HTTPError, ValueError):
                if attempt == 2:
                    raise
                await asyncio.sleep(attempt + 1)
