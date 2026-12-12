import asyncio
import importlib
import json
import logging
import sys
import types
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import httpx
import pikepdf
import pytest
from astrbot_plugin_exloli.client import Client, parse_page, search_url, site_url
from astrbot_plugin_exloli.storage import Library, State, export_pdf, valid_pdf
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def defaults():
    schema = json.loads((ROOT / "_conf_schema.json").read_text("utf-8"))
    cfg = {k: v.get("default") for k, v in schema.items()}
    cfg["ex_account"] = {k: "" for k in schema["ex_account"]["items"]}
    return cfg


def jpeg():
    out = BytesIO()
    with Image.new("RGB", (20, 30), "white") as image:
        image.save(out, "JPEG")
    return out.getvalue()


def gallery():
    return dict(id="123", link="https://e-hentai.org/g/123/abc/", title="test", pages=2)


def test_category_mask_and_keywords():
    cfg = defaults()
    params = parse_qs(urlparse(search_url(cfg, search_param=["two words", "one"])).query)
    assert params["f_cats"] == ["767"]
    assert params["f_search"] == ["two words,one"]
    with pytest.raises(ValueError):
        search_url(cfg, category=[])


@pytest.mark.parametrize(
    "url",
    [
        "http://e-hentai.org/",
        "https://evil.test/",
        "https://exhentai.org.evil.test/",
        "https://user@exhentai.org/",
    ],
)
def test_invalid_navigation_refused(url):
    with pytest.raises(ValueError):
        site_url(url)


def test_compact_search_parser_dedup_and_relative_pagination():
    html = """<table class="itg gltc"><tr><td><img data-src="https://cdn.example/cover.jpg"></td><td><a href="/g/123/abc/"><div class="glink">A &amp; B</div></a></td><td><div id="posted_123">2026-12-11 00:00</div>2 pages<div class="ir" style="background-position:-16px -21px"></div></td></tr></table><a id="dnext" href="/?next=123">Next</a>"""
    page = parse_page(html, "https://e-hentai.org/")
    assert page["comicList"][0]["pages"] == 2
    assert page["comicList"][0]["star"] == 3.5
    assert page["comicList"][0]["title"] == "A & B"
    assert page["next"] == "https://e-hentai.org/?next=123"


@pytest.mark.asyncio
async def test_http_cookie_does_not_leak_to_cover_cdn():
    seen = []

    async def handler(req):
        seen.append(req)
        return httpx.Response(200, content=b"test")

    cfg = defaults()
    cfg["ex_account"] = dict(ipb_member_id="1", ipb_pass_hash="hash", igneous="abc")
    client = Client(cfg, httpx.MockTransport(handler))
    await client.html("https://exhentai.org/")
    await client.image("https://cdn.example/a.jpg")
    assert "igneous=abc" in seen[0].headers["cookie"]
    assert "cookie" not in seen[1].headers


@pytest.mark.asyncio
async def test_gallery_detail_rejects_missing_page():
    html = '<div id="gdt"><a href="/s/abc/123-1">1</a></div><div id="gdd"><table><tr><td>Length:</td><td>2 pages</td></tr></table></div>'
    client = Client(defaults(), httpx.MockTransport(lambda req: httpx.Response(200, text=html)))
    with pytest.raises(ValueError, match="数量"):
        await client.detail(gallery())


def test_real_pdf_encryption_order_and_page_count(tmp_path):
    target = tmp_path / "test.pdf"
    export_pdf([jpeg(), jpeg()], target, "123", "owner")
    assert valid_pdf(target, "123", 2)
    assert not valid_pdf(target, "bad", 2)
    assert not valid_pdf(target, "123", 1)
    with pikepdf.open(target, password="owner") as pdf:
        assert len(pdf.pages) == 2


@pytest.fixture
def library(tmp_path):
    tags = tmp_path / "tags.json"
    tags.write_text('{"data": []}')
    return Library(tmp_path / "comics", tags)


@pytest.mark.asyncio
async def test_library_cache_reuse_and_password_change(library):
    client = SimpleNamespace(
        detail=AsyncMock(return_value=(gallery(), ["one", "two"])),
        picture=AsyncMock(return_value=jpeg()),
    )
    info, path = await library.prepare(client, gallery(), "owner")
    assert valid_pdf(path, "123", 2)
    assert "owner_password" not in info
    await library.prepare(client, gallery(), "owner")
    assert client.detail.await_count == 1
    await library.prepare(client, gallery(), "new-owner")
    assert client.detail.await_count == 2
    assert library.listing()[0]["id"] == "123"


@pytest.mark.asyncio
async def test_failed_download_publishes_no_partial_library(library):
    client = SimpleNamespace(
        detail=AsyncMock(return_value=(gallery(), ["one", "two"])),
        picture=AsyncMock(side_effect=[jpeg(), OSError("missing")]),
    )
    with pytest.raises(OSError):
        await library.prepare(client, gallery(), "owner")
    assert not library.listing()
    assert not list(library.root.glob(".download-*"))


def test_path_traversal_and_corrupt_state_refused(library, tmp_path):
    with pytest.raises(ValueError):
        library.delete("../elsewhere")
    state = tmp_path / "state.json"
    state.write_text("broken")
    with pytest.raises(ValueError):
        State(state)
    assert state.read_text() == "broken"


class Component:
    def __init__(self, text=None, **kwargs):
        self.text = text
        self.__dict__.update(kwargs)


class Event:
    def __init__(self, text, admin=True, origin="qq:GroupMessage:1", user="1"):
        self.text, self.admin = text, admin
        self.unified_msg_origin, self.user = origin, user
        self.sent = []

    def get_message_str(self):
        return self.text

    def get_group_id(self):
        return (
            self.unified_msg_origin.split(":")[-1]
            if ":GroupMessage:" in self.unified_msg_origin
            else ""
        )

    def get_platform_id(self):
        return "qq"

    def is_admin(self):
        return self.admin

    def get_sender_id(self):
        return self.user

    def get_self_id(self):
        return "999"

    def get_platform_name(self):
        return "aiocqhttp"

    def stop_event(self):
        pass

    def plain_result(self, text):
        return text

    def chain_result(self, chain):
        return chain

    async def send(self, result):
        self.sent.append(result)


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    for name in [
        "astrbot",
        "astrbot.api",
        "astrbot.api.event",
        "astrbot.api.star",
        "astrbot.api.message_components",
    ]:
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    api = sys.modules["astrbot.api"]
    api.AstrBotConfig = dict
    api.logger = logging.getLogger("test")
    components = sys.modules["astrbot.api.message_components"]
    api.message_components = components
    components.Plain = components.Node = components.File = Component
    components.Nodes = lambda nodes: nodes
    components.Image = SimpleNamespace(fromFileSystem=lambda path: path)
    event_module = sys.modules["astrbot.api.event"]
    event_module.AstrMessageEvent = Event
    event_module.MessageChain = lambda chain: chain
    event_module.filter = SimpleNamespace(
        llm_tool=lambda **kwargs: lambda f: f,
        regex=lambda *a, **k: lambda f: f,
        event_message_type=lambda *a, **k: lambda f: f,
        EventMessageType=SimpleNamespace(ALL="all"),
    )
    star = sys.modules["astrbot.api.star"]

    class Star:
        def __init__(self, context):
            self.context = context

    star.Star, star.Context = Star, object
    star.StarTools = SimpleNamespace(get_data_dir=lambda name: tmp_path)
    name = "astrbot_plugin_exloli.main"
    monkeypatch.delitem(sys.modules, name, raising=False)
    module = importlib.import_module(name)

    class Config(dict):
        def save_config(self):
            pass

    cfg = Config(defaults())
    cfg["accepted_terms"] = True
    p = module.ExLoli(SimpleNamespace(send_message=AsyncMock(return_value=True)), cfg)
    yield p
    sys.modules.pop(name, None)


@pytest.mark.asyncio
async def test_admin_gate_applies_to_local_delete(plugin):
    plugin.library.delete = lambda gid: pytest.fail("must not delete")
    event = Event("#exloli删除全部本地漫画", admin=False)
    await plugin.command(event)
    assert "管理员" in event.sent[-1]


@pytest.mark.asyncio
async def test_interactive_keyword_and_defaults(plugin):
    event = Event("#exloli高级搜索 two words")
    await plugin.command(event)
    assert plugin.get(plugin.wizards, plugin.key(event))["search_param"] == ["two words"]
    assert "分类" in event.sent[-1]
    event.text = "默认"
    await plugin.wizard(event)
    event.text = "bad"
    await plugin.wizard(event)
    assert "星级" in event.sent[-1]
    event.text = "默认"
    await plugin.wizard(event)
    plugin.search = AsyncMock()
    event.text = "否"
    await plugin.wizard(event)
    query = parse_qs(urlparse(plugin.search.await_args.args[1]).query)
    assert query["f_srdd"] == ["4"]
    assert query["f_cats"] == ["767"]
    assert not plugin.wizards


@pytest.mark.asyncio
async def test_keywords_not_truncated_and_settings_persist(plugin):
    event = Event("#exloli设置推送关键词 abc,def")
    await plugin.command(event)
    assert plugin.config["search_param"] == ["abc", "def"]
    event.text = "#exloli设置最低星级99"
    await plugin.command(event)
    assert plugin.config["f_srdd"] == 4


@pytest.mark.asyncio
async def test_push_baseline_and_failed_target_retry(plugin, monkeypatch):
    module = sys.modules["astrbot_plugin_exloli.main"]
    current = gallery()
    fake = SimpleNamespace(search=AsyncMock(return_value={"comicList": [current]}))
    monkeypatch.setattr(module, "Client", lambda cfg: fake)
    plugin.state.value["targets"] = ["target-a", "target-b"]
    plugin.library.prepare = AsyncMock(return_value=(current, Path("file.pdf")))
    plugin.library.delete = lambda gid: None
    plugin.deliver = AsyncMock(side_effect=[None, OSError("failure")])
    await plugin.push_once()
    plugin.deliver.assert_not_awaited()
    current["id"] = "124"
    await plugin.push_once()
    assert "124" in plugin.state.value["seen"]["target-a"]
    assert "124" not in plugin.state.value["seen"]["target-b"]
    plugin.deliver.side_effect = None
    await plugin.push_once()
    assert plugin.deliver.await_args.args[0] == "target-b"
    assert plugin.deliver.await_count == 3


@pytest.mark.asyncio
async def test_send_false_is_failure(plugin):
    plugin.context.send_message.return_value = False
    with pytest.raises(ValueError):
        await plugin.send_chain("missing", [])


@pytest.mark.asyncio
async def test_cancellation_waits_for_platform_upload(plugin):
    started, finish = asyncio.Event(), asyncio.Event()

    async def send(*args):
        started.set()
        await finish.wait()
        return True

    plugin.context.send_message.side_effect = send
    task = asyncio.create_task(plugin.send_chain("target", []))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_manual_push_first_preserves_failed_delivery_for_retry(plugin, monkeypatch):
    module = sys.modules["astrbot_plugin_exloli.main"]
    first, older = gallery(), gallery() | {"id": "122"}
    fake = SimpleNamespace(search=AsyncMock(return_value={"comicList": [first, older]}))
    monkeypatch.setattr(module, "Client", lambda cfg: fake)
    plugin.state.value["targets"] = ["target"]
    plugin.library.prepare = AsyncMock(return_value=(first, Path("file.pdf")))
    plugin.deliver = AsyncMock(side_effect=OSError("failure"))
    with pytest.raises(ValueError, match="部分窗口"):
        await plugin.push_once(manual=True)
    assert "122" in plugin.state.value["seen"]["target"]
    assert "123" not in plugin.state.value["seen"]["target"]


@pytest.mark.asyncio
async def test_all_thumbnail_pages_are_visited_with_zero_based_index():
    first = '<div id="gdt"><a href="/s/a/123-1">1</a></div><div id="gdd"><table><tr><td>Length:</td><td>3 pages</td></tr></table></div><table class="ptt"><tr><td><a href="?p=2">last</a></td></tr></table>'
    requests = []

    def handler(req):
        requests.append(str(req.url))
        index = parse_qs(req.url.query.decode()).get("p", ["0"])[0]
        return httpx.Response(
            200,
            text=first
            if index == "0"
            else f'<div id="gdt"><a href="/s/a/123-{int(index) + 1}">x</a></div>',
        )

    info, links = await Client(defaults(), httpx.MockTransport(handler)).detail(gallery())
    assert len(links) == info["pages"] == 3
    assert any("p=1" in url for url in requests)
    assert any("p=2" in url for url in requests)


@pytest.mark.asyncio
async def test_cache_rebuild_and_rollback(library, monkeypatch):
    import os

    client = SimpleNamespace(
        detail=AsyncMock(return_value=(gallery(), ["one", "two"])),
        picture=AsyncMock(return_value=jpeg()),
    )
    _, path = await library.prepare(client, gallery(), "owner")
    path.with_name("info.json").write_text("[]")
    assert not library.listing()
    await library.prepare(client, gallery(), "owner")
    assert client.detail.await_count == 2
    replace = os.replace

    def fail_publish(src, dest):
        if Path(src).name.startswith(".download-") and dest == path.parent:
            raise OSError("locked")
        replace(src, dest)

    monkeypatch.setattr(os, "replace", fail_publish)
    with pytest.raises(OSError, match="locked"):
        await library.prepare(client, gallery(), "new")
    assert valid_pdf(path, "owner", 2)
    assert len(library.listing()) == 1


@pytest.mark.asyncio
async def test_poll_isolates_errors_and_skips_unsubscribed(plugin, monkeypatch):
    module = sys.modules["astrbot_plugin_exloli.main"]
    fake = SimpleNamespace(
        search=AsyncMock(return_value={"comicList": [gallery(), gallery() | {"id": "122"}]})
    )
    monkeypatch.setattr(module, "Client", lambda cfg: fake)
    plugin.state.value = {"targets": ["a", "b"], "seen": {"a": [], "b": []}}

    async def prepare(client, comic, password):
        if comic["id"] == "122":
            raise OSError("gone")
        plugin.state.value["targets"].remove("b")
        plugin.state.value["seen"].pop("b")
        return comic, Path("file.pdf")

    plugin.library.prepare = prepare
    plugin.library.delete = lambda gid: None
    plugin.deliver = AsyncMock()
    await plugin.push_once()
    assert plugin.state.value["seen"] == {"a": ["123"]}
    plugin.deliver.assert_awaited_once()


@pytest.mark.asyncio
async def test_help_card_and_text(plugin):
    plugin.config["accepted_terms"] = False
    event = Event("#exloli帮助")
    await plugin.command(event)
    with Image.open(event.sent[0][0]) as card:
        card.verify()
    event = Event("/exloli文字帮助")
    await plugin.command(event)
    assert "#exloli推送1" in event.sent[0]
    assert "#exloli关闭保存漫画" in event.sent[0]


@pytest.mark.asyncio
async def test_help_fallback(plugin):
    event = Event("#exloli")
    event.send = AsyncMock(side_effect=[OSError("image unavailable"), None])
    await plugin.command(event)
    assert "#exloli搜索 星空" in event.send.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix, expected", [("", "saved"), (" touhou， sky ", "touhou,sky")])
async def test_quick_defaults(plugin, suffix, expected):
    plugin.config.update(search_param=["saved"], isEx=True, f_srdd=2, max_pages=80)
    plugin.search = AsyncMock()
    event = Event("#exloli高级搜索")
    await plugin.command(event)
    assert plugin.wizards
    event.text = "#exloli搜索" + suffix
    await plugin.command(event)
    url = urlparse(plugin.search.await_args.args[1])
    query = parse_qs(url.query)
    assert url.hostname == "exhentai.org"
    assert query["f_search"] == [expected]
    assert query["f_srdd"] == ["2"] and query["f_spt"] == ["80"]
    assert query["f_cats"] == ["767"]
    assert not plugin.wizards and plugin.config["search_param"] == ["saved"]
    assert len(event.sent) == 1


@pytest.mark.asyncio
async def test_quick_legacy_and_opt_out(plugin):
    plugin.config.pop("quick_search")
    plugin.search = AsyncMock()
    event = Event("#exloli搜索 sky")
    await plugin.command(event)
    plugin.search.assert_awaited_once()
    plugin.config["quick_search"] = False
    await plugin.command(event)
    assert "分类" in event.sent[-1]
    plugin.search.assert_awaited_once()


@pytest.mark.asyncio
async def test_cards_cache_navigation_and_index(plugin, monkeypatch):
    module = sys.modules["astrbot_plugin_exloli.main"]
    module.Comp.Image.fromBytes = lambda data: data
    items = [
        gallery() | dict(id=str(i), title=f"作品{i}", cover=f"https://cdn.example/{i}")
        for i in range(7)
    ]
    client = SimpleNamespace(
        search=AsyncMock(return_value={"comicList": items}), image=AsyncMock(return_value=jpeg())
    )
    monkeypatch.setattr(module, "Client", lambda cfg: client)
    event = Event("#exloli搜索 sky")
    await plugin.command(event)
    assert len(event.sent) == 1
    with Image.open(BytesIO(event.sent[0][0])) as card:
        assert card.width == 1080
        assert min(card.getpixel((128, 417))) > 245
    assert client.image.await_count == 5
    event.text = "#exloli下一页"
    await plugin.command(event)
    event.text = "#exloli详情1"
    await plugin.command(event)
    assert "作品5" in event.sent[-1]
    plugin.prepare_send = AsyncMock()
    event.text = "#exloli推送1"
    await plugin.command(event)
    assert plugin.prepare_send.await_args.args[0]["id"] == "5"
    event.text = "#exloli上一页"
    await plugin.command(event)
    assert client.image.await_count == 7
    client.search.assert_awaited_once()


@pytest.mark.asyncio
async def test_card_fallback(plugin, monkeypatch):
    module = sys.modules["astrbot_plugin_exloli.main"]
    module.Comp.Image.fromBytes = lambda data: data
    client = SimpleNamespace(image=AsyncMock(side_effect=OSError()))
    monkeypatch.setattr(module, "Client", lambda cfg: client)
    event = Event("#exloli搜索")
    event.send = AsyncMock(side_effect=[False, None])
    await plugin.show_page(
        event, {"comicList": [gallery() | {"cover": "https://example.org/test"}]}, 0, 5
    )
    assert event.send.await_args_list[0].args[0][0].startswith(b"\xff\xd8")
    assert "1. test" in event.send.await_args.args[0]


@pytest.mark.asyncio
async def test_bad_cover_not_cached_and_detail_retry(plugin):
    item = gallery() | {"cover": "https://cdn.example/stale"}
    client = SimpleNamespace(
        image=AsyncMock(side_effect=[b"bad", jpeg()]),
        detail_cover=AsyncMock(return_value="https://cdn.example/new"),
    )
    raw = await plugin.cover_bytes(client, item)
    assert raw.startswith(b"\xff\xd8")
    assert await plugin.cover_bytes(client, item) == raw
    assert client.image.await_count == 2


@pytest.mark.asyncio
async def test_css_detail_cover():
    client = Client(defaults())
    client.html = AsyncMock(
        return_value="""<div id="gd1"><div style="background:transparent url(https://ehgt.org/w/cover.webp) 0 0 no-repeat"></div></div>"""
    )
    assert await client.detail_cover(gallery()["link"]) == "https://ehgt.org/w/cover.webp"


@pytest.mark.asyncio
async def test_search_retry_connect_error(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    attempts = []

    def handler(req):
        attempts.append(req.url)
        if len(attempts) == 1:
            raise httpx.ConnectError("connection lost", request=req)
        if len(attempts) == 2:
            return httpx.Response(503)
        return httpx.Response(200, text='<a href="/g/123/abc/"><div class="glink">ok</div></a>')

    result = await Client(defaults(), httpx.MockTransport(handler)).search("https://e-hentai.org/")
    assert result["comicList"][0]["id"] == "123"
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert [c.args[0] for c in sleep.await_args_list] == [1, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize("status, count", [(403, 1), (429, 1), (504, 3)])
async def test_page_retry_budget(monkeypatch, status, count):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    handler = AsyncMock(return_value=httpx.Response(status))
    with pytest.raises(httpx.HTTPStatusError):
        await Client(defaults(), httpx.MockTransport(handler)).html("https://e-hentai.org/")
    assert handler.await_count == count


@pytest.mark.asyncio
async def test_model_search_and_send(plugin):
    event = Event("帮我搜索")
    plugin.config["quick_search"] = False
    plugin.search = AsyncMock()
    assert await plugin.exloli_gallery(event, "search", "two words")
    plugin.config["push_pic"] = True
    assert parse_qs(urlparse(plugin.search.await_args.args[1]).query)["f_search"] == ["two words"]
    plugin.remember(plugin.sessions, plugin.key(event), {"comicList": [gallery()]}, 3600)
    await plugin.exloli_gallery(event, "detail", "1")
    assert gallery()["link"] in event.sent[-1]
    plugin.prepare_send = AsyncMock()
    await plugin.exloli_gallery(event, "send", "1")
    plugin.prepare_send.assert_awaited_once_with(gallery(), [event.unified_msg_origin])
    assert not plugin.busy and not plugin.active


@pytest.mark.asyncio
async def test_model_tool_guards(plugin):
    event = Event("测试", admin=False, origin="qq:FriendMessage:1")
    plugin.dispatch = AsyncMock()
    assert await plugin.exloli_gallery(event, "search", "a")
    event.admin = True
    for action, value in [
        ("send", ""),
        ("page", "删除全部本地漫画"),
        ("send", "1,2"),
        ("config", "开启推送"),
    ]:
        assert await plugin.exloli_gallery(event, action, value)
    plugin.config["accepted_terms"] = False
    assert await plugin.exloli_gallery(event, "search", "a")
    plugin.config.update(accepted_terms=True, enable_llm_tool=False)
    assert await plugin.exloli_gallery(event, "search", "a")
    plugin.dispatch.assert_not_awaited()


@pytest.mark.asyncio
async def test_member_search_ai_shared_cooldown(plugin):
    plugin.config.update(group_access=True, allow_members=True, member_ai=True)
    e = Event("#exloli搜索 sky", admin=False)
    plugin.search = AsyncMock()
    await plugin.command(e)
    await plugin.exloli_gallery(e, "search", "a")
    assert "秒" in e.sent[-1]
    plugin.config.update(member_ai=False, search_cooldown=0)
    assert "权限" in await plugin.exloli_gallery(e, "search", "a")
    plugin.search.assert_awaited_once()
    await plugin.command(e)
    assert plugin.search.await_count == 2


@pytest.mark.asyncio
async def test_member_quota_persistence(plugin):
    plugin.config.update(group_access=True, allow_members=True, member_ai=True)
    plugin.config["daily_downloads"] = 1
    plugin.config["push_pic"] = True
    plugin.prepare_send = AsyncMock(side_effect=[ValueError("失败"), None])
    for origin in ("qq:GroupMessage:1", "qq:GroupMessage:2"):
        e = Event("#exloli推送1", admin=False, origin=origin)
        plugin.remember(plugin.sessions, plugin.key(e), {"comicList": [gallery()]}, 3600)
        await plugin.command(e)
        if origin.endswith("1"):
            await plugin.exloli_gallery(e, "send", "1")
            plugin.state = State(plugin.state.path)
    assert "上限" in e.sent[-1]
    assert plugin.prepare_send.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "admin"])
async def test_manager_access(plugin, role):
    plugin.config.update(group_access=True, allow_members=True, member_ai=True)
    e = Event("#exloli开启推送", admin=False)
    e.message_obj = SimpleNamespace(raw_message={"sender": {"role": role}})
    plugin.config.update(allow_members=False, group_allowlist=["1"])
    await plugin.command(e)
    assert plugin.state.value["targets"] == [e.unified_msg_origin]
    e.text = "#exloli设置最低星级1"
    await plugin.command(e)
    assert plugin.config["f_srdd"] == 4
    plugin.config["group_blocklist"] = ["1"]
    assert not plugin.role(e)
    await plugin.push_once()
    plugin.config.update(group_blocklist=[], group_allowlist=["2"])
    assert not plugin.role(e)


@pytest.mark.asyncio
async def test_member_privileges(plugin):
    plugin.config.update(group_access=True, allow_members=True, member_ai=True)
    e = Event("#exloli高级搜索 sky", admin=False)
    await plugin.command(e)
    assert plugin.wizards
    e.text = "默认"
    await plugin.wizard(e)
    assert "星级" in e.sent[-1]
    for cmd in ("开启推送", "推送", "推送所有本地漫画", "本地漫画", "设置表站", "删除全部本地漫画"):
        e.text = "#exloli" + cmd
        await plugin.command(e)
        assert "管理员" in e.sent[-1]
    plugin.config["accepted_terms"] = False
    e.text = sys.modules["astrbot_plugin_exloli.main"].AGREE
    await plugin.command(e)
    assert not plugin.config["accepted_terms"]
    plugin.config["allow_members"] = False
    assert not plugin.role(e)


@pytest.mark.asyncio
async def test_upgrade_keeps_admin_only(plugin):
    e = Event("#exloli搜索 sky", admin=False)
    e.message_obj = SimpleNamespace(raw_message={"sender": {"role": "owner"}})
    assert plugin.role(e) is None
    for key in ("group_access", "allow_members", "member_ai"):
        assert plugin.config.pop(key) is False
    assert plugin.role(e) is None
    plugin.config["group_access"] = True
    assert plugin.role(e) == "manager"
    assert "权限" in await plugin.exloli_gallery(e, "search", "a")
    e.message_obj = None
    assert plugin.role(e) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("attach", [True, False])
async def test_pdf_caption(plugin, tmp_path, attach):
    plugin.config.update(push_pic=attach, password="private-owner")
    path = tmp_path / "123.pdf"
    if attach:
        export_pdf([jpeg(), jpeg()], path, "123", "private-owner")
    await plugin.deliver("target", gallery(), path)
    calls = plugin.context.send_message.await_args_list
    assert len(calls) == 1 + int(attach)
    caption = calls[0].args[1][0].text
    assert "private-owner" not in caption
    assert "文件名中的数字" not in caption
    if attach:
        assert "漫画 ID：123" in caption and "PDF 打开密码：123" in caption
        assert calls[1].args[1][0].name == "123.pdf"
        assert valid_pdf(path, "123", 2)
    else:
        assert "密码" not in caption


@pytest.mark.asyncio
async def test_missing_pdf_no_caption(plugin, tmp_path):
    plugin.config["push_pic"] = True
    with pytest.raises(ValueError, match="PDF"):
        await plugin.deliver("target", gallery(), tmp_path / "123.pdf")
    plugin.context.send_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["我要看第二个", "@灵梦 我要看第二个", "下载第2本"])
async def test_ai_read_second(plugin, text):
    event = Event(text)
    plugin.config["push_pic"] = True
    second = gallery() | {"id": "456"}
    plugin.remember(plugin.sessions, plugin.key(event), {"comicList": [gallery(), second]}, 3600)
    plugin.prepare_send = AsyncMock()
    assert await plugin.exloli_gallery(event, "detail", "2")
    plugin.prepare_send.assert_awaited_once_with(second, [event.unified_msg_origin])


@pytest.mark.asyncio
async def test_ai_disabled_pdf_and_link_only(plugin):
    event = Event("我要看第二个")
    plugin.prepare_send = AsyncMock()
    plugin.remember(plugin.sessions, plugin.key(event), {"comicList": [gallery(), gallery()]}, 3600)
    await plugin.exloli_gallery(event, "detail", "2")
    assert "未开启" in event.sent[-1]
    plugin.config["push_pic"] = True
    event.text = "我要看第二个的链接"
    await plugin.exloli_gallery(event, "send", "2")
    assert gallery()["link"] in event.sent[-1]
    plugin.prepare_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_delivery_blur_slider(plugin, monkeypatch):
    module = sys.modules["astrbot_plugin_exloli.main"]
    module.Comp.Image.fromBytes = lambda data: data
    buf = BytesIO()
    source = Image.new("RGB", (120, 120), "white")
    source.paste("black", (0, 0, 60, 120))
    source.save(buf, "PNG")
    client = SimpleNamespace(image=AsyncMock(return_value=buf.getvalue()))
    monkeypatch.setattr(module, "Client", lambda cfg: client)
    item = gallery() | {"cover": "https://example.org/cover"}
    folder = plugin.library.folder("123")
    folder.mkdir()
    pixels = []
    for radius in [0, 10, 50]:
        plugin.config["cover_blur"] = radius
        data = await plugin.delivery_cover(item, plugin.settings())
        pixels.append(Image.open(BytesIO(data)).getpixel((50, 50))[0])
        if not radius:
            assert not list(folder.iterdir())
    assert pixels[0] < pixels[1] < pixels[2]
    assert await plugin.delivery_cover(item, plugin.settings()) == str(folder / "cover-50.jpg")
    assert client.image.await_count == 3
    plugin.config["cover_blur"] = 10
    assert await plugin.delivery_cover(item, plugin.settings()) == str(folder / "cover.jpg")
    plugin.config["cover_blur"] = 51
    with pytest.raises(ValueError):
        plugin.settings()
