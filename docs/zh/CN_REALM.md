# 国服角色、物品过滤器与物价

首次交互使用 CLI 时选择 **cn（国服）** 或 **international（国际服）**，可以随时运行 `uv run poe2 init cn` 或 `uv run poe2 init international` 切换。下载镜像与游戏区服分别设置。CLI 与 MCP 共用区服选择，各区服分别保存角色槽。

## 把自己的国服角色导入 PoB2

手机端或客户端找不到「一键分享」时，用电脑打开 [WeGame 网页助手的角色页](https://www.wegame.com.cn/helper/poe2/#/role)。也可以用 `poe2 pob load` 导入剪贴板里的 PoB 码、PoB2 XML 文件或暗黑核（d2core）链接。

1. 在 WeGame 的《流放之路：降临》专区打开「数据 → 角色」，选择角色，用「一键分享」复制分享链接（含 `#/share/…`）。[WeGame 游戏助手](https://www.wegame.com.cn/helper/poe2/)
2. 在项目目录直接将 WeGame 分享链接传给 `poe2 pob import-character`（或 `poe2 pob load` / `poe2 pob audit`），即可免登录、免中转载入装备、双武器组天赋、珠宝、技能与主线任务奖励；也支持传入 [PoE2DB 转换](https://poe2db.tw/cn/account) 后的角色页（`/cn/qq_build?name=…`）或桌面 PoB2 导出的 PoB Code。已有桌面 PoB2 存档可用 `uv run poe2 pob import-local --list` 查找。

```sh
uv run poe2 init cn
uv run poe2 pob import-character "https://www.wegame.com.cn/helper/poe2/#/share/<你的分享码>" --lang zh --json
uv run poe2 pob stats --lang zh
uv run poe2 pob audit --lang zh --json
```

公开角色分享接口不返回游戏内持续精魂光环的右键开关状态，导入时默认开启全部镶嵌技能。若未保留精魂显示为负数，可对照 `audit` 输出中的 `spirit_reservations` 明细确认游戏内关闭了哪一个备用持续增益。只有槽位或备注的规划器 `.build` 文件缺少实际装备，无法计算实装面板。

读档结果的 `skill_groups` 列出各组可计算的技能。若玩家常用技能和默认算伤技能不同，在 `poe2_pob_load` 中传入对应的 `skill_group`，或运行 `poe2 pob load "<原角色页或原码>" --skill-group <组号> --lang zh`。随后审计同一个槽。

国际服和国服都可以用中文读档。在 MCP 调用中传 `lang="zh"`，结果的 `names_zh` 提供本次读档用到的中英文实体名。词表使用本赛季编年史的中英文实体链接、腾讯和国际服交易属性 ID，以及固定版本的 Exiled Exchange 2 数据。未知实体保留原名。[词表生成与更新](../../scripts/sync_build_names_zh.py) · [上游许可](../../data/ee2/LICENSE.Exiled-Exchange-2)

## 暗黑核（d2core.com）构筑

`https://www.d2core.com/poe2/planner?bd=<编号>`（可带 `&var=N` 选择第 N 个变体）可直接传给 `poe2 pob load` / `poe2 pob audit`，装备、魂核与符文、技能、双武器组天赋、珠宝和属性点选择会合成 PoB2 存档。只想看攻略正文、变体说明与置顶/作者评论时，用 `poe2 pob notes`（MCP：`poe2_pob_notes`），不会启动 PoB2：

```sh
uv run poe2 pob notes "https://www.d2core.com/poe2/planner?bd=<编号>" --var 1
uv run poe2 pob audit "https://www.d2core.com/poe2/planner?bd=<编号>" --lang zh --json
```

每次只读取一个链接对应的公开构筑与第一页评论，不批量抓取。

## 中文极严刷图版

适合已经在刷 15 阶引路石的角色。用下面的命令按国际服赛季物价生成独立文件。简繁体客户端都保留英文 `BaseType` 和 `Class`，分区、拾取提示和命令行摘要用中文。

```sh
poe2 filter generate --preset cn-very-strict --league "Conquerors of Wraeclast" \
  --min-currency-ex 1 --min-unique-ex 3 --output poe2brain_CN_VeryStrict_Live.filter
poe2 filter validate poe2brain_CN_VeryStrict_Live.filter --json
```

从游戏设置打开过滤器目录，把文件放进去，选中后点「重载」。更新行情时重新生成并重载。`--strictness very-strict` 也可以选中这套预设。想用原有的自由配色、PoB2 或自定义规则，沿用 `--strictness very_strict`。

- 通货看单件报价。T0 取半颗神圣石和 100 崇高中的较低值，T1 取一颗混沌石和 25 崇高中的较低值，T2 从 5 崇高起，其余达标通货归 T3。镜子、神圣石和悉妮蔻拉的发丝始终高亮。缺报价时保留掉落。
- 暗金按底材匹配。粉色框代表多件暗金共用底材，按最高报价提示。即使只有一件有报价，也保留整个共享底材。想多捡便宜暗金，可把 `--min-unique-ex` 调低到 `1`。
- 白底是冰青方块，蓝底是宝蓝菱形，黄底是琥珀六边形。底材、珠宝、钥匙和高阶地图用 45 号字。T3 通货和单一暗金用 43 号字，共享暗金用 45 号字。
- 按目标 T1 词缀筛选底材。魔杖、法杖、权杖、箭袋和项链从物等 80 起，鞋子从 82 起，其余精选底材从 81 起。胸甲、头盔、手套、鞋子分别覆盖六种防御组合。珠宝、品质超过 20、至少三孔、破裂或未鉴定四至五阶的装备不受这些物等门槛限制。
- 默认用游戏内置音效。选用 `--sound-mode neversink-custom` 时，请先将自备的 NeverSink 音包放在输出目录。沿用其文件名约定，需有 `1maybevaluable.mp3`、`2currency.mp3`、`3uniques.mp3`、`4maps.mp3`、`5highmaps.mp3`、`6veryvaluable.mp3` 和 `7chancing.mp3`。程序只引用文件名。

加 `--json` 可查看 `prices_as_of`、`price_source`、`price_summary` 和 `validation`。加 `--offline-snapshot market.json` 可在本地复现相同分级，支持经济服务导出的单赛季 JSON 或 gzip 快照。下例只提供两条示范报价，其他底材走缺价规则。

```json
{
  "league": "Conquerors of Wraeclast",
  "entries": [
    {"name": "Breach Splinter", "category": "fragments", "quote": {"exalted": 0.5}},
    {"name": "Headhunter", "category": "accessory", "base_type": "Heavy Belt", "quote": {"exalted": 500}}
  ]
}
```

## 从现有过滤器开始

优先沿用你当前满意的 `.filter` 和配套音效。第一次使用可从 **NeverSink 的 PoE2 半严格版**开始。另存为自己的文件，再针对要保留的底材、想听的音效或隐藏规则逐项修改。国服中文名可用于解释规则；文件中的 `BaseType`、`Class` 保留底稿使用的内部名称。[NeverSink PoE2](https://github.com/NeverSinkDev/NeverSink-Filter-for-PoE2) · [国服过滤器作者的格式说明](https://github.com/panyanyu/Poe2FilterEditor)

```sh
uv run poe2 filter restyle semi_strict --base-only --out my-guofu.filter
uv run poe2 filter validate my-guofu.filter --json
```

用已有文件时，将 `semi_strict` 换成原 `.filter` 的路径，另取输出文件名。底稿本身可能来自国际服；保留原分级只表示保留作者的判断，不代表取得了国服价格。

在 WeGame「助手设置 → 游戏辅助」关闭「物品掉落过滤」，再从**国服客户端**的设置打开过滤器目录。把自己的 `.filter` 放到该目录顶层，按原相对路径放好自定义音效，在游戏里选择并重载副本。WeGame 会还原其管理的 `WeGameFilters` 目录；使用个人副本可以保留改动。命令行校验后，还需要在实际国服客户端确认载入和声音。[《流放之路：降临》官方过滤器助手说明（17173 转载）](https://news.17173.com/content/09122025/104535435.shtml)

## 在腾讯市集查装备和通货

只想这次查国服时，用 `--realm cn`。也可以给 CLI 或 MCP 进程设置 `POE2_REALM=cn`。下面两条命令分别查找生命上限至少 80、火焰抗性至少 30%、价格不超过 2 神圣石的蓝玉戒指，以及用崇高石换神圣石的挂单。

```sh
poe2 --realm cn trade link --base 蓝玉戒指 --stat '生命上限:80' --stat '火焰抗性:30' --sort price_asc --max-price 2神圣石 --offline --json
poe2 --realm cn trade link --want 神圣石 --have 崇高石 --json
```

在浏览器打开 `trade_url`。如果登录后筛选条件丢失，请重新打开链接，按 `cn_filter_guide` 核对。国服装备搜索使用「立即购买」。两种链接都在本地生成，`verified=false` 表示没有读取挂单。无需向工具提供登录信息。

`trade check`、`trade upgrades`、`trade plan`、`econ price` 和 `econ rates` 无法自动获取国服报价时会返回 `RealmUnavailableError`。使用 JSON 中的 `browser_url` 去市集核价。已有报价时可按下方示例用 `--offers` 在本地试穿。

## 国服物价能接到什么程度

| 来源 | 可用范围 | 产品接入建议 |
| --- | --- | --- |
| 腾讯官方市集 | 玩家可登录网页查找国服挂单。本次匿名访问被带到登录页；未找到公开授权给第三方应用读取国服挂单的接口文档。GGG 的角色 API 也未列出腾讯区服。 | 从工具打开官方市集，由玩家查看报价、复制装备。直接查询国服稀有装备挂单和账号角色，需要确认腾讯提供的接口和使用范围。[腾讯市集](https://poe.game.qq.com/trade2) · [GGG 开发文档](https://www.pathofexile.com/developer/docs/reference#characters) |
| POE 通货经济数据库 | 社区 API 的 `GET /api/summary?version=2` 提供国服 PoE2 交易所物品的中英文名、买卖价、单位、异常标记和北京时间。汇总缓存一小时。2026-11-27 匿名读取成功，返回 20 类、559 条，其中 151 条标有异常。 | 适合先验证国服通货过滤分级；保留赛季、采样时间和计价单位。异常、缺失或过期的数据应保留底稿分级。站方声明仅限个人非商业使用，托管网站展示、缓存或分发前需确认授权。该数据源不提供单件稀有装备的可买挂单。[API 文档](https://poecurrency.top/api.html) · [站方使用说明](https://poecurrency.top/) |

目前 poe2brain 的内置实时市集、经济数据和 poe.ninja 榜单来自国际服。国服玩家可以在本地解析中文装备、比较 PoB2 配装、编辑过滤器；价格建议应显示来源、赛季与时间。

想按预算比较多件装备时，先在腾讯市集确认每件的标价，再把 PoB2 可读取的装备文本（英文底材与词缀）、部位、挂单标识和折合崇高的价格放入 JSON 数组，运行 `poe2 trade plan --slot main --offers offers.json --budget 25 --budget 100 --json`。规划器在本地 PoB2 中试穿整套装备，每个预算分别给出选择。国服使用玩家提供的报价。[报价文件示例](../../.agents/skills/poe2brain/references/trade.md#multi-slot-budget-plans)

如需托管国服行情，先向数据提供方确认可用字段、刷新频率、缓存期限与公开展示权。若要直接对接腾讯，可通过 WeGame 开发者联络渠道请求转介《流放之路：降临》团队，分别询问玩家主动分享的角色数据和只读市集数据授权。[数据提供方](https://poecurrency.top/) · [WeGame 开发者联系方式](https://developer.wegame.com/developer/static/faq_cn.html)
