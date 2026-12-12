# ExLoli for AstrBot

将 [kafuuchinoi/exloli-plugin 的 main](https://github.com/kafuuchinoi/exloli-plugin/tree/main) 从云崽 JavaScript 重写为 AstrBot Python 插件。
参考提交：`90bc406a649b36e2334d162c463732224370ac82`。支持 AstrBot 4.30.3 及后续 4.x 版本。

## 安装

GitHub 上的 AstrBot 版本维护在 [`codex/astrbot` 分支](https://github.com/kafuuchinoi/exloli-plugin/tree/codex/astrbot)。安装包见 [AstrBot v1.0.9 发布页](https://github.com/kafuuchinoi/exloli-plugin/releases/tag/astrbot-v1.0.9)。仓库的 `main` 分支仍是云崽版本。

在 AstrBot「插件 → 安装插件 → 文件上传」导入 `astrbot_plugin_exloli.zip`，等待依赖安装，重载插件。手动安装时将本目录放在 `data/plugins/astrbot_plugin_exloli/`，用 AstrBot 的 Python 安装 `requirements.txt`。需要 Python >=3.11；AstrBot 本身的 Python 要求以其发布说明为准。

所有操作均要求 AstrBot 管理员权限，包括本地文件查看/删除。先发送 `#exloli帮助`。阅读随包的 `DISCLAIMER.md` 后，由管理员发送原项目确认语句，或在插件面板自行确认已阅读。确认之前只有帮助可用，且不会自动推送。

## 配置

在插件面板填写：

- `ex_account`：里站的 `ipb_member_id`、`ipb_pass_hash`、`igneous`；表站默认游客，不发送里站 Cookie。
- `quick_search` 默认开启，升级后沿用已有搜索配置。关闭后普通搜索也会逐步提问。此开关不影响定时订阅。
- `category`：分类名称列表，默认 `NonH`；`search_param`：默认关键词列表。
- `f_srdd`：最低星级，默认4；`max_pages`：最大漫画图片页数，默认50。
- `isEx`：默认站点，默认表站。
- `proxy`：HTTP/HTTPS 代理 URL，空表示沿用 HTTPX 系统代理环境。
- `password`：PDF拥有者密码，默认沿用原项目的114514；PDF打开密码为画廊编号。
- `push_pic`：发送PDF，默认关闭；关闭时仍获取、生成文件，消息仅发送模糊封面与信息。
- `local_save`：保留本地漫画，默认关闭；关闭时成功发送后清理，失败的文件保留供重试。
- `auto_push`：自动推送，默认开启；仅在确认须知、存在订阅会话后访问站点。
- `poll_seconds`：轮询秒数，默认300；首次自动检查只记录基线，不补发历史内容。

账号与代理通过配置面板设置，不支持在群聊中提交 Cookie。原云崽 Redis/YAML 不会自动导入。

搜索、翻页和详情页遇到网络连接异常、超时、远端协议错误或 HTTP 408、502、503、504 时，会等待 1 秒、2 秒各重试一次。消息发送不会随之重复。

## 自然语言调用

管理员确认使用须知后，可在支持工具调用的模型中启用 `exloli_gallery`。如果使用工具白名单，请将它加入当前人格的可用工具。配置项 `enable_llm_tool` 默认开启，关闭后拒绝模型调用，手动指令仍可使用。

在同一会话中依次说“用 ExLoli 搜索 touhou”“看下一页”“查看第 2 部详情”“把第 2 部发到这里”。模型搜索直接沿用默认筛选，共享手动搜索的当前页。发送遵循插件的 PDF 开关。搜索卡片默认显示清晰封面，群聊成员可见。

工具只接受 search、page、detail、send。不能修改设置、确认须知、管理订阅、删除文件或指定其他接收者。模型由当前提供商运行，是否调用取决于模型和工具配置。

## 命令

支持 `#exloli`、`/exloli`、无前缀 `exloli`，保持原项目主要命令格式。

| 命令 | 行为 |
| --- | --- |
| `#exloli搜索 [关键词]` | 直接使用默认筛选条件，省略关键词时使用默认关键词 |
| `#exloli高级搜索 [关键词]` | 逐步选择分类、星级和站点，回复“取消”退出。临时选择不会写回配置 |
| `#exloli上一页` / `下一页` / `第一页` / `最后一页` | 根据站点分页链接切页 |
| `#exloli推送1` | 下载当前搜索的第1项，发送到当前会话 |
| `#exloli推送` | 向已订阅窗口发送最新符合条件的1项 |
| `#exloli开启推送` / `关闭推送` | 订阅/退订当前会话 |
| `#exloli本地漫画` / `#exloli本地漫画第2页` | 每页20项，建立当前用户的编号快照 |
| `#exloli推送本地漫画1` / `推送所有本地漫画` | 发送保留的本地漫画 |
| `#exloli删除本地漫画1,2` / `删除全部本地漫画` | 按上次查看的编号清理，或清空漫画目录 |
| `#exloli开启发送漫画` / `关闭发送漫画` | 全局 PDF 开关 |
| `#exloli开启保存漫画` / `关闭保存漫画` | 本地保留开关 |
| `#exloli查看推送标签` | 查看10个分类序号和开关 |
| `#exloli开启推送标签6` / `关闭推送标签6` | 分类开关，至少保留1个分类 |
| `#exloli设置推送关键词 词1,词2` | 修改默认查询关键词，空参数清空 |
| `#exloli设置最低星级4` / `设置最大页码50` | 修改过滤条件 |
| `#exloli设置表站` / `设置里站` | 默认站点 |

搜索步骤60秒过期，翻页记录和本地编号快照1小时过期，按用户+会话隔离；各最多256份内存记录，重启清空。订阅和每个窗口的已发送编号持久保存。单个窗口失败不会丢失其他窗口的投递记录，失败窗口下周期重试；进程恰好在消息已发出但未落盘时崩溃，可能重复投递。

## 文件、缓存与平台

文件保存在 `data/plugin_data/astrbot_plugin_exloli/comics/<画廊编号>/`。PDF缓存按画廊链接、打开密码、拥有者密码指纹和页数校验后复用。图片缺失、数量不符或文件校验失败时不发送缺页PDF。下载过程使用临时目录；本地删除、下载、发送持有同一把任务锁。封面只保存模糊版本。文件没有每日自动清理或容量淘汰；开启保留后使用删除命令维护空间。

搜索每页一张图，默认 5 部，可用 results_per_page 设置 1–10。封面直接显示，未打码，发送前请注意会话范围。封面仅在内存缓存，容量 16 MiB。图片发送失败时回退一条文字。发送 `#exloli详情1` 查看当前页第一部的完整标题和链接。内置 Noto Sans SC 字体，许可见 OFL.txt。发送漫画采用 AstrBot 标准 File 组件，实际文件支持取决于适配器。AstrBot与NapCat等协议端分开部署时，需要共享文件路径，或正确配置 AstrBot 的文件回调地址；本插件不会自动复制文件到远端协议端。

## 与原版的差异

- 云崽/Redis/锅巴依赖替换为 AstrBot 配置与插件数据目录。
- 发送 `#exloli` 或 `#exloli帮助` 查看随包图片，发送 `#exloli文字帮助` 获取可复制指令。本地目录使用文字。修改 guide.py 后可在安装微软雅黑、楷体及 Segoe UI Symbol的电脑上运行 python guide.py 重新排版。

帮助卡采用东方 Project 同人主题，博丽灵梦及相关设定归上海爱丽丝幻乐团所有。页首为 AI 生成的非官方插画。

![幻想乡指令录](help.png)
- 使用本分支的带关键词交互搜索修复；默认选项真正继承插件设置。
- 分类数组与分类位掩码统一，修复按错误下标删除分类；所有分页和本地操作检查管理员权限。
- 自动推送首次建立基线、按会话确认发送状态；原版先更新全局时间戳可能漏发。
- 标签中文翻译使用原项目随附的离线库。原版定时在线更新翻译库、Git自更新和重启命令不执行，统一随新版插件更新。

## 验证与来源

本目录 `tests/` 包含模拟HTML、HTTP传输、生成的纯色图片及模拟AstrBot事件测试；测试不下载真实漫画。源码已按 v4.30.3 和 v4.30.4 公开接口核对，但未使用真实账号、QQ协议端进行在线验收。

运行：在本插件目录内，用安装了依赖及 pytest、pytest-asyncio 的 Python 执行 `python -m pytest tests -q`。

本移植保留原项目 GNU AGPLv3 许可证及 `DISCLAIMER.md`。标签数据来源为原项目附带的 [EhTagTranslation/Database](https://github.com/EhTagTranslation/Database)，保留数据库的来源、版本元数据；没有复制云崽字体和插画资源。修改部分：AstrBot 接入、Python客户端、缓存、投递及离线测试。
