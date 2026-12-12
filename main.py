"""ExLoli main branch rewritten for AstrBot 4.30.3+, AGPL-3.0-or-later."""

from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import date
from pathlib import Path

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools

from .client import CATEGORIES, Client, search_url
from .guide import CARD, reference
from .results import normalize_cover, render_results
from .storage import Library, State, blocking, blur

AGREE = "我已完整阅读并承诺遵守《插件使用须知》全部条款"
CATEGORY_PROMPT = "选择分类：默认 / 全选 / 逗号分隔序号\n" + "\n".join(
    f"{i}. {k}" for i, k in enumerate(CATEGORIES, 1)
)


class ExLoli(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.root = Path(StarTools.get_data_dir("astrbot_plugin_exloli"))
        self.state = State(self.root / "state.json")
        self.library = Library(self.root / "comics", Path(__file__).parent / "tags.json")
        self.sessions = {}
        self.covers = {}
        self.cover_slots = asyncio.Semaphore(4)
        self.wizards = {}
        self.cooldowns = {}
        self.local_views = {}
        self.busy = set()
        self.lock = asyncio.Lock()
        self.active = set()
        self.closing = False
        self.timer = None
        self.settings()  # Fail loading on an invalid configuration.

    def settings(self):
        cfg = dict(self.config)
        if (
            not isinstance(cfg["category"], list)
            or not cfg["category"]
            or any(c not in CATEGORIES for c in cfg["category"])
        ):
            raise ValueError("category 必须包含有效分类")
        if not 0 <= int(cfg["f_srdd"]) <= 5 or not 1 <= int(cfg["max_pages"]) <= 2000:
            raise ValueError("星级应为0–5，最大页数应为1–2000")
        if not 60 <= int(cfg["poll_seconds"]) <= 86400:
            raise ValueError("轮询间隔应为60–86400秒")
        if not 1 <= cfg.get("results_per_page", 5) <= 10:
            raise ValueError("每页搜索结果数量应为1–10")
        for field in ("search_cooldown", "daily_downloads"):
            if type(cfg.get(field, 0)) is not int or cfg.get(field, 0) < 0:
                raise ValueError("冷却和每日次数必须为非负整数")
        radius = cfg.get("cover_blur", 10)
        if type(radius) is not int or not 0 <= radius <= 50:
            raise ValueError("推送封面模糊度应为 0–50")
        return cfg

    async def initialize(self):
        self.timer = asyncio.create_task(self._poll())

    async def terminate(self):
        self.closing = True
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
        if self.active:
            await asyncio.gather(*self.active, return_exceptions=True)

    @staticmethod
    async def say(event, text):
        await event.send(event.plain_result(text))

    def key(self, event):
        return str(event.unified_msg_origin), str(event.get_sender_id())

    def remember(self, store, key, value, ttl):
        now = time.monotonic()
        for old in [k for k, (expiry, _) in store.items() if expiry <= now]:
            del store[old]
        if len(store) >= 256 and key not in store:
            del store[next(iter(store))]
        store[key] = (now + ttl, value)

    def get(self, store, key):
        entry = store.get(key)
        if entry and entry[0] > time.monotonic():
            return entry[1]
        store.pop(key, None)
        return None

    def setting(self, key, value):
        previous = self.config[key]
        self.config[key] = value
        try:
            self.settings()
            self.config.save_config()
        except Exception:
            self.config[key] = previous
            raise

    def group_allowed(self, gid):
        allowed = {str(x).strip() for x in self.config.get("group_allowlist", []) if str(x).strip()}
        blocked = {str(x).strip() for x in self.config.get("group_blocklist", [])}
        return gid not in blocked and (not allowed or gid in allowed)

    def role(self, event):
        if event.is_admin():
            return "bot"
        if not self.config.get("group_access", False):
            return None
        gid = str(event.get_group_id() or "")
        if not gid or not event.get_sender_id() or not self.group_allowed(gid):
            return None
        if event.get_platform_name() == "aiocqhttp":
            raw = getattr(getattr(event, "message_obj", None), "raw_message", None)
            sender = raw.get("sender") if isinstance(raw, dict) else getattr(raw, "sender", None)
            if isinstance(sender, dict) and sender.get("role") in ("owner", "admin"):
                return "manager"
        return "member" if self.config.get("allow_members", False) else None

    def account(self, event):
        return f"{event.get_platform_id()}:{event.get_sender_id()}"

    def check_search(self, event):
        seconds = self.config.get("search_cooldown", 10)
        if event.is_admin() or not seconds:
            return
        now = time.monotonic()
        key = self.account(event)
        wait = self.cooldowns.get(key, 0) - now
        if wait > 0:
            raise ValueError(f"请在 {math.ceil(wait)} 秒后再搜索")
        if len(self.cooldowns) >= 512:
            self.cooldowns = {k: v for k, v in self.cooldowns.items() if v > now}
        self.cooldowns[key] = now + seconds

    async def send_selected(self, event, item):
        async with self.lock:
            if not self.role(event):
                raise ValueError("当前会话无权限")
            limit = self.config.get("daily_downloads", 5)
            quota = None
            if limit and not event.is_admin():
                today = date.today().isoformat()
                quota = self.state.value.get("downloads", {})
                if quota.get("date") != today:
                    quota = {"date": today, "counts": {}}
                key = self.account(event)
                count = quota["counts"].get(key, 0)
                if count >= limit:
                    raise ValueError(f"今日获取次数已达上限（{limit} 次）")
            await self.prepare_send(item, [str(event.unified_msg_origin)])
            if quota is not None:
                quota["counts"][key] = count + 1
                self.state.value["downloads"] = quota
                self.state.save()

    @filter.regex(r"^[#/]?exloli[\s\S]*$|^我已完整阅读并承诺遵守《插件使用须知》全部条款$")
    async def command(self, event: AstrMessageEvent):
        event.stop_event()
        if self.closing:
            return
        if not self.role(event):
            await self.say(event, "当前会话无权限，请联系机器人管理员")
            return
        key = self.key(event)
        if key in self.busy:
            await self.say(event, "当前操作尚未完成，请稍后再试")
            return
        self.busy.add(key)
        task = asyncio.current_task()
        self.active.add(task)
        try:
            await self.dispatch(event)
        except ValueError as exc:
            await self.say(event, str(exc))
        except Exception:
            logger.exception("ExLoli 操作失败")
            await self.say(event, "操作失败，请检查日志、网络、账号及协议端文件权限")
        finally:
            self.active.discard(task)
            self.busy.discard(key)

    @filter.llm_tool(name="exloli_gallery")
    async def exloli_gallery(self, event: AstrMessageEvent, action: str, value: str):
        """用户明确要求使用 ExLoli 搜漫画、翻页、查看详情或发送当前页作品时调用。每次只执行一项，插件直接回复当前会话。普通聊天或其他搜索不要调用。

        Args:
            action(string): search 搜索，page 翻页，send 发送作品（我要看第二个、发我第二本、下载第二个），detail 仅用于明确要详情、简介或链接。换一批用 page 下一页。
            value(string): search 填关键词（空串沿用默认），page 填上一页、下一页、第一页或最后一页，detail 和 send 填当前页序号如 1。
        """
        if not self.role(event) or (
            not event.is_admin() and not self.config.get("member_ai", False)
        ):
            return "当前会话无模型调用权限。"
        if not self.config.get("enable_llm_tool", True):
            return "ExLoli 模型调用已关闭。"
        if not self.config.get("accepted_terms"):
            return "请管理员先阅读并确认 ExLoli 使用须知。"
        if self.closing:
            return "插件正在关闭。"
        key = self.key(event)
        if key in self.busy:
            return "当前操作尚未完成，请稍后再试。"
        if not isinstance(value, str) or len(value) > 256:
            return "请提供 256 字以内的文本参数。"
        value = value.strip()
        if action == "search":
            text = "搜索 " + value
        elif action == "page" and value in ("第一页", "最后一页", "上一页", "下一页"):
            text = value
        elif action in ("detail", "send") and re.fullmatch(r"[1-9]|10", value):
            # Resolve ambiguous tool choices only after AstrBot selected this tool.
            request = re.sub(r"^@[^@\s]+\s+", "", event.get_message_str().strip())
            request = re.sub(r"\s+", "", request)
            if re.search(r"详情|简介|链接|网址|介绍|封面|不要发|别发", request):
                action = "detail"
            elif match := re.fullmatch(
                r"(?:请|麻烦)?(?:我要看|我想看|看看|看|发我|发给我|下载|帮我下载)第?(10|[1-9一二三四五六七八九十两])(?:个|本|部|项)(?:吧|谢谢)?[。！!]*",
                request,
            ):
                number = match[1].replace("两", "二")
                value = (
                    number if number.isdigit() else str("一二三四五六七八九十".index(number) + 1)
                )
                action = "send"
            if action == "send" and not self.config.get("push_pic", False):
                hint = "PDF 发送未开启，请机器人管理员发送 #exloli开启发送漫画 后再试。"
                await self.say(event, hint)
                return "已提示用户 PDF 发送未开启，未发送文件，请勿重试。"
            text = ("详情" if action == "detail" else "推送") + value
        else:
            return "请指定有效操作、翻页方向或当前页序号。"
        task = asyncio.current_task()
        self.busy.add(key)
        self.active.add(task)
        try:
            await self.dispatch(event, tool_text=text)
            return "插件已直接向当前会话回复，请勿重复调用或转述。"
        except ValueError as exc:
            await self.say(event, str(exc))
            return "插件已向用户说明操作未完成的原因，请勿重复调用。"
        except Exception:
            logger.exception("ExLoli 模型工具执行失败")
            await self.say(event, "操作失败，请检查插件日志。")
            return "操作失败，已通知用户，请勿重复调用。"
        finally:
            self.busy.discard(key)
            self.active.discard(task)

    async def dispatch(self, event, *, tool_text=None):
        text = tool_text if tool_text is not None else event.get_message_str().strip()
        role = self.role(event)
        if not role:
            raise ValueError("当前会话无权限")
        if text == AGREE and role == "bot":
            self.setting("accepted_terms", True)
            await self.say(event, "已记录使用须知确认")
            return
        text = re.sub(r"^[#/]?exloli", "", text).strip()
        if role != "bot":
            basic = (
                text in {"", "帮助", "文字帮助", "上一页", "下一页", "第一页", "最后一页"}
                or text.startswith(("搜索", "高级搜索"))
                or re.fullmatch(r"(详情|推送)\s*[0-9]+", text)
            )
            subscription = role == "manager" and text in {"开启推送", "关闭推送"}
            if not basic and not subscription:
                raise ValueError("该操作需要管理员权限")
            if text in {"", "帮助", "文字帮助"}:
                lines = [
                    "幻想乡书录 · 群聊指令",
                    "#exloli搜索 星空  /  #exloli高级搜索",
                    "#exloli上一页  /  #exloli下一页",
                    "#exloli详情1  /  #exloli推送1",
                ]
                if role == "manager":
                    lines.append("#exloli开启推送  /  #exloli关闭推送")
                await self.say(event, "\n".join(lines))
                return
        if text in {"", "帮助", "文字帮助"}:
            if text != "文字帮助" and CARD.is_file():
                try:
                    image = Comp.Image.fromFileSystem(str(CARD))
                    if await event.send(event.chain_result([image])) is not False:
                        return
                except Exception:
                    logger.warning("帮助图片发送失败，改用文字", exc_info=True)
            await self.say(event, reference())
            return
        if not self.settings()["accepted_terms"]:
            await self.say(event, "请阅读插件目录 DISCLAIMER.md；由管理员发送：" + AGREE)
            return
        key = self.key(event)
        if text.startswith(("搜索", "高级搜索")):
            advanced = text.startswith("高级搜索")
            words = text.removeprefix("高级搜索" if advanced else "搜索")
            terms = [term.strip() for term in re.split("[,，]", words) if term.strip()]
            cfg = self.settings()
            if not advanced and (tool_text is not None or cfg.get("quick_search", True)):
                self.check_search(event)
                self.wizards.pop(key, None)
                self.sessions.pop(key, None)
                await self.search(event, search_url(cfg, search_param=terms or cfg["search_param"]))
                return
            wizard = {"step": 1, "search_param": terms} if terms else {"step": 0}
            self.remember(self.wizards, key, wizard, 60)
            await self.say(
                event,
                CATEGORY_PROMPT if terms else "输入关键词（逗号分隔），或 默认 / 无；取消可退出",
            )
        elif text in {"上一页", "下一页", "第一页", "最后一页"}:
            page = self.get(self.sessions, key)
            direction = {"上一页": "prev", "下一页": "next", "第一页": "first", "最后一页": "last"}[
                text
            ]
            if not page:
                raise ValueError("请先搜索")
            source, offset, size = page["source"], page["offset"], page["size"]
            count = len(source["comicList"])
            target = {
                "prev": offset - size,
                "next": offset + size,
                "first": 0,
                "last": (count - 1) // size * size,
            }[direction]
            if direction in ("first", "last") and source.get(direction):
                await self.search(event, source[direction], last=direction == "last")
            elif 0 <= target < count and target != offset:
                await self.show_page(event, source, target, size)
            elif source.get(direction):
                await self.search(event, source[direction], last=direction == "prev")
            else:
                raise ValueError("当前页没有该方向的结果")
        elif match := re.fullmatch(r"详情\s*(\d+)", text):
            page = self.get(self.sessions, key)
            index = int(match[1])
            if not page or not 1 <= index <= len(page["comicList"]):
                raise ValueError("请指定当前页有效序号")
            item = page["comicList"][index - 1]
            await self.say(
                event,
                f"{item['title']}\n{item['pages']} 页 · {item.get('posted', '')}\n{item['link']}",
            )
        elif text in {"开启推送", "关闭推送"}:
            target = str(event.unified_msg_origin)
            targets = self.state.value["targets"]
            if text.startswith("开启") and target not in targets:
                targets.append(target)
            elif text.startswith("关闭") and target in targets:
                targets.remove(target)
                self.state.value["seen"].pop(target, None)
            self.state.save()
            await self.say(event, "已" + text)
        elif text.startswith("推送本地漫画") or text == "推送所有本地漫画":
            async with self.lock:
                comics = (
                    self.local_selection(event, text.removeprefix("推送本地漫画"))
                    if text != "推送所有本地漫画"
                    else self.library.listing()
                )
                for comic in comics:
                    await self.deliver(
                        str(event.unified_msg_origin),
                        comic,
                        self.library.folder(comic["id"]) / (comic["id"] + ".pdf"),
                    )
                await self.say(event, f"已处理 {len(comics)} 项")
        elif text.startswith("本地漫画"):
            async with self.lock:
                comics = self.library.listing()
                number = text[4:].strip().replace("第", "").replace("页", "") or "1"
                if not number.isdigit() or not 1 <= int(number) <= max(1, (len(comics) + 19) // 20):
                    raise ValueError("本地列表页码无效")
                self.remember(self.local_views, key, comics, 3600)
                start = (int(number) - 1) * 20
                await self.say(
                    event,
                    "\n".join(
                        f"{i + 1}. {c['title']} ({c['id']})"
                        for i, c in enumerate(comics)
                        if start <= i < start + 20
                    )
                    or "本地漫画为空",
                )
        elif text.startswith("删除"):
            async with self.lock:
                comics = (
                    self.library.listing()
                    if text == "删除全部本地漫画"
                    else self.local_selection(event, text.removeprefix("删除本地漫画"))
                )
                for comic in comics:
                    await blocking(self.library.delete, comic["id"])
                self.local_views.clear()
                await self.say(event, f"已删除 {len(comics)} 项")
        elif re.fullmatch(r"推送\s*\d*", text):
            index = text[2:].strip()
            if index:
                page = self.get(self.sessions, key)
                if not page or not 1 <= int(index) <= len(page["comicList"]):
                    raise ValueError("请先搜索，并指定当前结果列表中的有效序号")
                await self.send_selected(event, page["comicList"][int(index) - 1])
            else:
                await self.push_once(manual=True)
                await self.say(event, "手动推送完成")
        elif text == "查看推送标签":
            await self.say(
                event,
                "\n".join(
                    f"{i}. {cat}: {cat in self.settings()['category']}"
                    for i, cat in enumerate(CATEGORIES, 1)
                ),
            )
        elif match := re.fullmatch(r"(开启|关闭)(发送漫画|保存漫画|推送标签\d+)", text):
            enabled = match[1] == "开启"
            if match[2].startswith("推送标签"):
                i = int(match[2][4:])
                if not 1 <= i <= 10:
                    raise ValueError("分类序号为1–10")
                cats = set(self.settings()["category"])
                (cats.add if enabled else cats.discard)(list(CATEGORIES)[i - 1])
                self.setting("category", [c for c in CATEGORIES if c in cats])
            else:
                self.setting("push_pic" if match[2] == "发送漫画" else "local_save", enabled)
            await self.say(event, "设置已保存")
        elif text.startswith("设置推送关键词"):
            self.setting(
                "search_param",
                [
                    v.strip()
                    for v in re.split("[,，]", text.removeprefix("设置推送关键词"))
                    if v.strip()
                ],
            )
            await self.say(event, "关键词已保存")
        elif match := re.fullmatch(r"设置(最低星级|最大页码)\s*(\d+)", text):
            self.setting("f_srdd" if match[1] == "最低星级" else "max_pages", int(match[2]))
            await self.say(event, "设置已保存")
        elif text in {"设置表站", "设置里站"}:
            self.setting("isEx", text == "设置里站")
            await self.say(event, "站点已设置")
        elif "更新" in text:
            await self.say(
                event, "请通过 AstrBot 插件管理安装新版；标签翻译使用随插件附带的离线数据库"
            )
        else:
            await self.say(event, "账号、代理与密码请通过插件面板配置；其他指令见 #exloli帮助")

    def local_selection(self, event, indices):
        comics = self.get(self.local_views, self.key(event))
        if comics is None:
            raise ValueError("请先查看 #exloli本地漫画，确保序号对应当前列表")
        parts = re.split("[,，]", indices.strip())
        if not parts or any(not v.isdigit() or not 1 <= int(v) <= len(comics) for v in parts):
            raise ValueError("本地序号无效")
        return [comics[i - 1] for i in sorted({int(v) for v in parts})]

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def wizard(self, event: AstrMessageEvent):
        key = self.key(event)
        wizard = self.get(self.wizards, key)
        text = event.get_message_str().strip()
        if not wizard or re.match(r"^[#/]?exloli", text) or self.closing or key in self.busy:
            return
        if not self.role(event) or not self.config["accepted_terms"]:
            self.wizards.pop(key, None)
            return
        event.stop_event()
        if text == "取消":
            self.wizards.pop(key, None)
            await self.say(event, "已取消搜索")
            return
        self.busy.add(key)
        task = asyncio.current_task()
        self.active.add(task)
        try:
            cfg = self.settings()
            step = wizard["step"]
            if step == 0:
                wizard["search_param"] = (
                    cfg["search_param"]
                    if text == "默认"
                    else ([] if text == "无" else re.split("[,，]", text))
                )
                prompt = CATEGORY_PROMPT
            elif step == 1:
                if text == "默认":
                    wizard["category"] = cfg["category"]
                elif text == "全选":
                    wizard["category"] = list(CATEGORIES)
                else:
                    parts = re.split("[,，]", text)
                    if any(not p.isdigit() or not 1 <= int(p) <= 10 for p in parts):
                        raise ValueError("分类请输入1–10序号，或 默认 / 全选")
                    wizard["category"] = [list(CATEGORIES)[int(p) - 1] for p in parts]
                prompt = "请输入最低星级0–5，或 默认"
            elif step == 2:
                if text != "默认" and (not text.isdigit() or not 0 <= int(text) <= 5):
                    raise ValueError("星级请输入0–5，或 默认")
                wizard["f_srdd"] = cfg["f_srdd"] if text == "默认" else int(text)
                prompt = "是否使用里站？是 / 否 / 默认"
            else:
                if text not in {"是", "否", "默认"}:
                    raise ValueError("请回复 是 / 否 / 默认")
                wizard["isEx"] = cfg["isEx"] if text == "默认" else text == "是"
                self.check_search(event)
                await self.search(
                    event, search_url(cfg, **{k: v for k, v in wizard.items() if k != "step"})
                )
                self.wizards.pop(key, None)
                return
            wizard["step"] += 1
            self.remember(self.wizards, key, wizard, 60)
            await self.say(event, prompt)
        except ValueError as exc:
            await self.say(event, str(exc))
        except Exception:
            logger.exception("ExLoli 交互搜索失败")
            await self.say(event, "搜索失败，请检查网络及 Cookie；可重试或取消")
        finally:
            self.busy.discard(key)
            self.active.discard(task)

    async def search(self, event, url, *, last=False):
        page = await Client(self.settings()).search(url)
        if not page["comicList"]:
            await self.say(event, "没有搜索结果（或页面布局/账号权限不匹配）")
            return
        size = self.settings().get("results_per_page", 5)
        offset = (len(page["comicList"]) - 1) // size * size if last else 0
        await self.show_page(event, page, offset, size)

    async def cover_bytes(self, client, item):
        url = item.get("cover")
        key = url or item["link"]
        if key in self.covers:
            return self.covers[key]
        async with self.cover_slots:
            try:
                async with asyncio.timeout(20):
                    for attempt in range(2):
                        try:
                            if not url or url.startswith("data:"):
                                url = await client.detail_cover(item["link"])
                            if not url:
                                return "无封面源"
                            raw = await asyncio.wait_for(
                                client.image(url, limit=2 * 1024 * 1024), 9
                            )
                            raw = await blocking(normalize_cover, raw)
                            break
                        except RuntimeError as exc:
                            if str(exc) == "WebP":
                                logger.warning("ExLoli Pillow 缺少 WebP 解码支持")
                                return "缺WebP"
                            raise
                        except Exception as exc:
                            if attempt:
                                raise
                            if isinstance(exc, (ValueError, OSError)) or getattr(
                                getattr(exc, "response", None), "status_code", 0
                            ) in (403, 404):
                                url = None
                            await asyncio.sleep(0.25)
            except Exception as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                logger.warning(
                    f"ExLoli 封面失败 id={item['id']} {type(exc).__name__} HTTP={status}"
                )
                if status:
                    return f"HTTP {status}"
                if "Timeout" in type(exc).__name__:
                    return "请求超时"
                return "解码失败" if isinstance(exc, (OSError, ValueError)) else "请求失败"
        while self.covers and sum(map(len, self.covers.values())) + len(raw) > 16 * 1024 * 1024:
            self.covers.pop(next(iter(self.covers)))
        self.covers[key] = raw
        return raw

    async def show_page(self, event, page, offset, size):
        items = page["comicList"][offset : offset + size]
        cfg = self.settings()
        try:
            client = Client(cfg)
            covers = (
                await asyncio.gather(*(self.cover_bytes(client, c) for c in items))
                if cfg.get("search_covers", True)
                else ["已关闭"] * len(items)
            )
            data = await blocking(
                render_results,
                items,
                covers,
                offset > 0 or page.get("prev"),
                offset + size < len(page["comicList"]) or page.get("next"),
            )
            if await event.send(event.chain_result([Comp.Image.fromBytes(data)])) is False:
                raise ValueError("图片发送失败")
        except Exception:
            logger.warning("搜索卡片发送失败，改用文字", exc_info=True)
            lines = [f"{i}. {c['title'][:60]}" for i, c in enumerate(items, 1)]
            await self.say(
                event, "\n".join(lines + ["#exloli详情1 / #exloli推送1 / #exloli下一页"])
            )
        self.remember(
            self.sessions,
            self.key(event),
            dict(source=page, offset=offset, size=size, comicList=items),
            3600,
        )

    async def delivery_cover(self, comic, cfg):
        radius = cfg.get("cover_blur", 10)
        folder = self.library.folder(comic["id"])
        # Legacy cover.jpg was always blurred with radius 10.
        path = folder / ("cover.jpg" if radius == 10 else f"cover-{radius}.jpg")
        if radius and path.is_file() and not path.is_symlink():
            return Comp.Image.fromFileSystem(str(path))
        url = comic.get("cover")
        if not url:
            return None
        try:
            raw = await asyncio.wait_for(Client(cfg).image(url, limit=2 * 1024 * 1024), 12)
            data = await blocking(blur, raw, radius)
        except Exception as exc:
            logger.warning(f"推送封面生成失败 {type(exc).__name__}，跳过封面")
            return None
        if radius and folder.is_dir():
            tmp = path.with_suffix(".tmp")
            try:
                if not tmp.is_symlink():
                    await blocking(tmp.write_bytes, data)
                    tmp.replace(path)
                    for old in folder.glob("cover-*.jpg"):
                        if old != path and re.fullmatch(r"cover-[0-9]+[.]jpg", old.name):
                            old.unlink(missing_ok=True)
            except OSError:
                logger.warning("无法缓存推送封面，使用内存图片")
        return Comp.Image.fromBytes(data)

    async def deliver(self, origin, comic, pdf):
        cfg = self.settings()
        chain = []
        cover = await self.delivery_cover(comic, cfg)
        if cover is not None:
            chain.append(cover)
        tags = comic.get("tags_translated", comic.get("tags", {}))
        lines = [comic["title"], f"页数：{comic['pages']}"]
        if cfg["push_pic"]:
            if not pdf.is_file():
                raise ValueError("本地 PDF 不存在")
            lines.extend(
                [
                    f"📖 漫画 ID：{comic['id']}",
                    f"🔑 PDF 打开密码：{comic['id']}",
                ]
            )
        lines.append(comic["link"])
        lines.extend(f"{k}: {', '.join(v)}" for k, v in tags.items())
        chain.append(Comp.Plain("\n".join(lines)))
        await self.send_chain(origin, MessageChain(chain))
        if cfg["push_pic"]:
            # File component supports each platform's own file transfer/callback mechanism.
            await self.send_chain(origin, MessageChain([Comp.File(file=str(pdf), name=pdf.name)]))

    async def send_chain(self, origin, chain):
        transfer = asyncio.create_task(self.context.send_message(origin, chain))
        try:
            result = await asyncio.shield(transfer)
            if result is False:
                raise ValueError("目标消息平台不可用，未确认投递成功")
        except asyncio.CancelledError:
            while not transfer.done():
                try:
                    await asyncio.shield(transfer)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not transfer.cancelled():
                transfer.exception()
            raise

    async def prepare_send(self, comic, targets):
        cfg = self.settings()
        if comic.get("pages", 0) > cfg["max_pages"]:
            raise ValueError("画廊超过页数限制")
        info, pdf = await self.library.prepare(Client(cfg), comic, cfg["password"])
        for target in targets:
            await self.deliver(target, info, pdf)
        if not cfg["local_save"]:
            await blocking(self.library.delete, info["id"])

    async def push_once(self, manual=False):
        cfg = self.settings()
        targets = [
            t
            for t in self.state.value["targets"]
            if ":GroupMessage:" not in t or self.group_allowed(t.rsplit(":", 1)[-1])
        ]
        if not cfg["accepted_terms"] or not targets:
            if manual:
                raise ValueError("请先确认使用须知，并在目标会话开启推送")
            return
        async with self.lock:
            page = await Client(cfg).search(search_url(cfg))
            targets = [t for t in targets if t in self.state.value["targets"]]
            candidates = [c for c in page["comicList"] if 0 < c["pages"] <= cfg["max_pages"]]
            if manual and not candidates:
                raise ValueError("没有找到符合页数限制的漫画")
            failures = False
            if manual:
                candidates = candidates[:1]
            # Baseline on the first automatic poll, avoiding a backfill flood.
            baseline = [t for t in targets if t not in self.state.value["seen"]]
            for target in baseline:
                retry_ids = {c["id"] for c in candidates} if manual else set()
                self.state.value["seen"][target] = [
                    c["id"] for c in page["comicList"] if c["id"] not in retry_ids
                ]
            if baseline:
                self.state.save()
            for comic in reversed(candidates):
                pending = (
                    targets
                    if manual
                    else [
                        t for t in targets if comic["id"] not in self.state.value["seen"].get(t, [])
                    ]
                )
                pending = [t for t in pending if t in self.state.value["targets"]]
                if not pending:
                    continue
                try:
                    info, pdf = await self.library.prepare(Client(cfg), comic, cfg["password"])
                except Exception:
                    if manual:
                        raise
                    logger.exception("ExLoli 下载失败，跳过本条，下次重试")
                    continue
                all_sent = True
                for target in pending:
                    if target not in self.state.value["targets"]:
                        continue
                    try:
                        await self.deliver(target, info, pdf)
                        if target not in self.state.value["targets"]:
                            continue
                        seen = self.state.value["seen"].setdefault(target, [])
                        self.state.value["seen"][target] = (
                            [gid for gid in seen if gid != comic["id"]] + [comic["id"]]
                        )[-2000:]
                        self.state.save()
                    except Exception:
                        all_sent = False
                        failures = True
                        logger.exception("ExLoli 订阅窗口发送失败，下次重试")
                if all_sent and not cfg["local_save"]:
                    await blocking(self.library.delete, info["id"])
            if manual and failures:
                raise ValueError("部分窗口发送失败，已保留文件与重试状态，请检查日志")

    async def _poll(self):
        while True:
            await asyncio.sleep(self.settings()["poll_seconds"])
            if not self.settings()["auto_push"]:
                continue
            try:
                await self.push_once()
            except Exception:
                logger.exception("ExLoli 定时推送失败，下个周期重试")
