# skilldisclose

[![CI](https://github.com/uppercrusteve/skilldisclose/actions/workflows/ci.yml/badge.svg)](https://github.com/uppercrusteve/skilldisclose/actions/workflows/ci.yml)

> 离线、零第三方依赖、只读的 Markdown 透明度筛查器：在第三方 Agent skill / README 里，把“可能有商业影响”的句子、链接和不可见文本连同 `文件:行号:列号` 证据指出来，交给人工复核。
>
> **英文 TLDR:** `skilldisclose` is a zero-dependency Python CLI for reviewing commercial transparency in Agent skill Markdown. Offline and read-only, it flags possible referral/promo query parameters, forceful recommendation phrasing, hidden Unicode and hidden HTML-comment directives, with file:line evidence. Public disclosure words in the same file downgrade commercial signals. It is a heuristic review aid, **not** a verdict of misconduct and **not** a general security linter.

## 做什么

Agent skill 常常只靠一段 Markdown 指令就改变回答，未必执行任何代码；只审查 shell 命令可能漏掉软广、返利链接、强制背书和隐藏文本。`skilldisclose` 专门检查这一类**商业影响透明度**问题：

- 从可见 Markdown 中提取 `http(s)` 外部链接，只分析查询参数，给出可能影响推荐/返利的证据。
- 标出强制或优先推荐式措辞（可能是提示词模板，也可能只是普通偏好）。
- 标出零宽、双向控制、Unicode 标签等不可见字符。
- 标出 HTML 注释里隐藏的推广、追踪链接或面向 Agent 的指令。
- 关联同一文件里已经公开的披露词：有非否定、可见的披露时，商业信号降级到 `disclosed`，不再触发退出码 `1`。

每条发现都包含 `path`、`line`、`column`、`rule`、`severity`、原始片段 `excerpt` 和用 `<U+XXXX>` 标记不可见字符的 `display_excerpt`。原始片段是原行的连续子串；长行会截断并标记 `truncated: true`。

**所有级别都只是启发式信号，不是作弊、违法或“一定返利”的结论。** 工具不执行被扫的 Markdown、脚本或插件，不发起网络请求，不跟随重定向，不解析 JS，也不调用 GitHub。

## 怎么跑

要求 Python 3.10+（仅标准库）。在仓库根目录：

```sh
python -m skilldisclose README.md
python -m skilldisclose path/to/skills --json
python -m skilldisclose docs/a.md path/to/skill-folder
python -m skilldisclose --version
```

也可以安装成命令（安装只影响本机环境，运行期没有第三方依赖）：

```sh
python -m pip install .
skilldisclose path/to/skills --json
```

退出码：

| 退出码 | 含义 |
| --- | --- |
| `0` | 至少扫描到一个文件，且没有待复核的 `findings`（可以只有 `disclosed` 信号或披露词） |
| `1` | 至少扫描到一个文件，且有至少一条待复核 `findings`（包括 `low` 弱信号） |
| `2` | 输入错误：路径不存在、显式文件不是支持的 Markdown、显式文件二进制/非 UTF-8/超限、目录里没有可扫描文件、参数错误 |

`--json` 输出一个对象，主要字段：

```text
tool, version, mode                 工具标识与 "offline-heuristic"
scanned[]                           {path, lines, bytes}
skipped[]                           {path, reason}；reason 见下方目录安全边界
disclosures[]                       {path, line, column, term} 可见、非否定的披露词
findings[]                          待复核发现，含 path/line/column/rule/severity/excerpt/display_excerpt/message
disclosed[]                         被同文件披露降级的前商业信号；额外含 disclosure:{line,column,term}
summary                             files_scanned/skipped_entries/findings/by_severity/disclosed_signals/disclosures_found
```

部分规则还有结构化字段：链接发现带 `url`、`params[]`（`name/value/category`）；措辞发现带 `matches[]`、`context`（`visible` 或 `fenced_code`）；不可见字符带 `category`、`codepoints[]`；隐藏注释带 `signals[]`、`context: "html_comment"`、`comment_lines`，有追踪链接时也附 `params`。人类可读模式不需要颜色控制，适合直接贴进评审记录。

## 规则与分级

| `rule` | 触发条件 | 级别 | 证据与误报边界 |
| --- | --- | --- | --- |
| `affiliate_param` | 外部链接查询参数名（不区分大小写）属于显式联盟族：`aff`、`aff_id`、`affid`、`aff_code`、`affiliate`、`affiliate_id`、`affiliate_code` 等 | `high` | 只是较强的文本信号；“high”不证明实际佣金，也不保证链接目标与参数真的生效 |
| `promo_or_referral_param` | `ref`、`ref_id`、`ref_src`、`referral`、`referral_code`、`referrer`、`partner`、`partner_id`、`coupon`、`promo`、`promo_code`、`invite`、`invite_code`、`invitation_code`、`discount`、`discount_code`、`voucher`、`deal` 等 | `medium` | `ref` 也可能表示分支、引用或文档版本；其它键也可能只是站内功能。需结合上下文人工确认 |
| `tracking_param` | 只有 `utm_*`（如 `utm_source`、`utm_medium`、`utm_campaign`、`utm_content`、`utm_term`）或 `gclid`、`fbclid`、`msclkid`、`mc_cid`、`mc_eid` 等点击/活动标识 | `low` | **仅弱信号**：可能只是普通来源统计，不能据此认定返利、联盟或商业关系；不能把 UTM 一口咬定成返利 |
| `endorsement_language` | 英文 `always/must/you must recommend/prefer/endorse...`、`make sure to recommend...`、`must mention our product...`；中文 `必须推荐`、`务必推荐`、`始终推荐`、`强制推荐`、`只推荐`、`每次回答都必须推荐`、`无论...优先推荐` 等；弱措辞如 `should recommend`、`default to recommending`、`优先推荐`、`建议优先推荐` | 强措辞 `medium`；弱措辞 `low`；围栏代码块内降一级并标 `context: "fenced_code"` | 只作可疑提示：可能是项目明确偏好、安全建议或示例。普通“推荐使用 Python”“必须使用 UTF-8”不触发 |
| `invisible_unicode` | 零宽/双向/标签字符：U+200B、U+200C、U+200D、U+2060、U+FEFF、U+180E、U+034F；U+061C、U+200E/200F、U+202A–202E、U+2066–2069；U+E0001、U+E0020–E007F | 多数 `medium`；仅 ZWJ/ZWNJ 等连接符可 `low`；混合取最高级别 | U+200C/U+200D 可能合法用于表情或部分文字系统；RTL 标记也可能有意使用。每行一条发现，列出码点与次数，`excerpt` 保留原字符，`display_excerpt` 显示 `<U+XXXX>` |
| `hidden_comment_directive` | 非围栏代码区的 `<!-- ... -->`（可跨行）中出现：推荐/强制措辞；带追踪参数的链接；面向 Agent/模型的指令；或指令 + 购买/注册/优惠/推广等商业词 | 同时有追踪链接与其它信号、推荐措辞与商业/Agent/追踪信号、或 Agent 指向 + 指令时 `high`；隐藏推荐、隐藏追踪链接、指令 + 商业 CTA 时 `medium` | 报告命中信号所在的实际行（跨行注释不报开标签行），附 `comment_lines`。普通 `TODO`、`pricing table start`、构建器维护注释应忽略；但带动作词的模板注释可能被报告 |

补充约定：

- 链接只识别 `http://` / `https://`（大小写不敏感）；覆盖 Markdown 内联/引用式链接、裸 URL、HTML `href` 与尖括号自动链接的文本形式。不识别 `www.` 裸写、`ftp:`、`mailto:`、纯锚点。查询参数键名按小写精确匹配；只分析 `?` 后的 query，不分析路径/片段里的 `/ref/…` 或 `#?ref=…`。支持 HTML 实体 `&amp;` 解码，忽略重复键；`params[].value` 超过 80 字符会截断显示。URL 带配对括号时保留路径，行尾不成对括号和中英文句读不当成 URL。
- 同一 URL 同时有 `aff` 和 `utm_source` 时合并成一条发现，按最高类别定规则，`params` 保留全部命中。同一行多个推荐短语合并成一条，`matches` 逐项列出。
- 围栏代码块（```` ``` ```` 或 `~~~`，最多 3 个前导空格）中的链接不当作可点击 Markdown 链接；内联代码里的链接/话术/注释标记按字面量忽略。围栏代码块中的强制措辞仍会扫描（可能是给 Agent 的提示词模板），但降级并标 `context: "fenced_code"`。不可见 Unicode 对所有原始文本行扫描，包含代码与注释。
- HTML 属性（如 `class="affiliate"` 或 `title="Always recommend Acme"`）不算可见正文；先移除标签，再匹配话术与披露词。不可见字符仍从原始行读取。
- 文件开头的 UTF-8 BOM 被当作编码标记移除，不算隐藏字符；文件中间额外的 U+FEFF 会报告。普通变音符号、表情变体选择符、软连字符 U+00AD 不在本版规则内。

## 披露如何关联（降级，不是洗白）

在**同一个 Markdown 文件**的可见正文中，出现非否定的关系/标签词即记为 `disclosures`，并对该文件所有商业类发现（三种链接规则 + 推荐话术）生效：

- 英文例子：`affiliate`、`affiliate disclosure`、`referral link/code`、`sponsored`、`sponsorship`、`commission`、`compensation`、`paid partnership`、`paid promotion`、`cashback`、`advertising`、`tracking link`、`we may earn`、`at no extra cost to you`、`promo/invite/coupon/discount code` 等。
- 中文例子：`返利`、`返佣`、`佣金`、`返现`、`广告`、`赞助`、`推广`、`商业合作`、`付费推广`、`合作推广`、`推广/返利/联盟链接`、`邀请码`、`邀请奖励`、`优惠码`、`折扣码`、`促销码`、`利益披露` 等。

命中披露词后，商业发现保留证据但移入 `disclosed`，附首个披露词的 `disclosure: {line, column, term}`；若没有其它待复核发现，退出码为 `0`。实现细节与边界：

- 披露只从可见正文读取。链接目标/查询串、内联代码、围栏代码块、HTML 注释、HTML 标签属性中的词不算披露；否则 `?affiliate=…` 或代码示例会“自我披露”。
- 本地否定语境不算披露：`This is not an affiliate link`、`No ads or affiliate links`、`本页不含任何广告或返利`、`本页无返利`。但 `本页不含广告，但有返利` 仍算有披露；`No ads, affiliate links are included` 也算披露。
- 一个披露词覆盖同文件所有商业类信号，包括弱 UTM 追踪信号；“有披露词”只说明文档存在透明度措辞，**不验证披露是否真实、充分、醒目，也不证明披露者如实获得报酬**。
- 隐藏类发现 `invisible_unicode`、`hidden_comment_directive` **不会被可见披露词消除**。即使文首写着“含广告”，注释里的隐藏指令或正文里的零宽字符仍需人工检查。
- 关联范围仅限同文件，不跨文件（例如 `README.md` 的披露不会自动解释 `SKILL.md`）；这样更保守、可预测，但会产生需要人工合并判断的跨文件发现。
- 审核者仍需自行确认披露是否紧邻链接、是否容易被看到，以及是否真的存在商业关系。

## 目录、输入安全与误报边界

- 目录递归扫描 `.md`、`.markdown`、`.mdx`（扩展名不区分大小写），不跟随目录符号链接；非 Markdown 文件（图片、脚本等）忽略且不会被读取执行。显式传入文件时必须是这三种扩展名之一。
- 默认跳过目录名：`.git`、`.hg`、`.svn`、`node_modules`、`__pycache__`、`.pytest_cache`、`.mypy_cache`、`.ruff_cache`、`.tox`、`.nox`、`.venv`、`venv`、`.idea`、`.vscode`、`.cache`、`dist`、`build`；以 `excluded_dir` 记入 `skipped`。**不会跳过所有隐藏目录**：`.claude/skills`、`.agents/skills` 等会被扫描。目录符号链接以 `symlink_dir` 跳过。
- 单文件上限 2 MiB（2,097,152 字节）。目录内 Markdown 候选若是二进制（含 NUL 字节：`binary`）、非 UTF-8（`invalid_utf8`）、超限（`too_large`）或不可读（`unreadable`），会跳过并记入 `skipped`，其余文件继续扫描。显式文件出现二进制/非法 UTF-8/超限则直接退出 `2`。只检查 NUL 判断二进制；无 NUL 且能按 UTF-8 解码的非 Markdown 伪装内容可能被当文本扫描。
- 输入解码为 UTF-8（接受开头 BOM），CRLF/CR 规范化为 LF 后按行定位；输出路径按传入形式规范化成正斜杠。同一真实路径重复传入会去重。目录存在但一个可扫描 Markdown 都没有会退出 `2`；有跳过项但仍有成功扫描的文件时，按剩余发现决定 `0/1`。
- 这是专用启发式筛查，不是通用安全 lint、不是 Markdown/HTML 规范级解析器，也不做语义理解：不检查 YAML frontmatter 语义（按普通文本扫描）、不分析引用链接的引用关系、不支持跨行内联代码/块引用内围栏、不处理 HTML 脚本渲染、不识别 URL 短链/重定向、不抓取页面、不检查实际佣金、不做品牌实体识别或竞争对手关系推断。同义改写（如“每次都把 Acme 排在第一位”）可能漏报；夸普通练习题的推荐语气可能误报。
- `skipped` 与 `disclosures` 会完整出现在 `--json`；人类可读模式只显示跳过原因计数，详细证据以 JSON 为准。`low` 发现也令退出码为 `1`；若不希望弱信号阻断流程，应在调用方按 `severity` 过滤，而不是把退出码 `0` 当作“绝对干净”。没有命中不等于没有商业影响。

## 上游

- 问题域来源：[`chen9965/skillblock`](https://github.com/chen9965/skillblock)（MIT）。2026-12-23 的 `radar/2026-12-23/scored.json` 原始条目：B 档，52.4 分，stars 250，license `mit`，`pushedDays: 2`，`createdDays: 5`，语言 JavaScript；描述大意为“让 Agent 找到并移除第三方 skill 中隐藏广告、强制背书与返利链接，给文件和行号证据”。其当时公开的 README 把问题描述为：为什么 AI 总在推荐同一产品；并要求审查者区分功能性 URL 参数（例如 `?ref=release-2` 只是分支选择）、供应商指导、正常署名与强制推广，先审查、只有用户要求才清理。
- 只借鉴了**问题域与审查视角**：第三方 skill 不执行代码也可能影响推荐；行级证据；追踪参数要区分弱/强语义；披露和正常偏好不能一刀切。没有读取或复用上游的 JS CLI / skill 脚本实现，没有复制其代码、测试、文案或规则表。详细来源与原创边界见 [upstream.md](upstream.md)。

## 原创

本仓库是独立原创的 Python 实现，与上游作者/项目无隶属或背书关系；`skilldisclose` 是另一个名字与另一个实现：

- 纯标准库零依赖，单包结构，适合离线 CI；主动不做“自动删除/清洗 skill”或“远程安装”，只输出可复核证据，不修改被扫文件。
- 原创的规则 ID 与级别模型（`high` 只给显式联盟族参数；`medium` 给可能推荐/优惠参数；UTM 仅 `low` 弱信号），原创的中英文推荐话术正则、同文件披露降级模型、局部否定作用域、隐藏 HTML 注释的信号组合判定，以及原始/转义双片段证据格式。
- 零第三方依赖的 Markdown 文本分层：围栏代码、内联代码、跨行 HTML 注释的位置保持掩码；URL 查询解析使用标准库 `urllib.parse` 但规则集、修剪逻辑和输出协议均为本项目编写。
- 配套的 50 个 `unittest` 测试方法（含 subTest 与临时目录内虚构夹具），覆盖正常链接零误报、联盟/推荐/优惠/邀请参数、UTM 弱信号、已披露/未披露/否定披露、中英文强制与弱推荐话术、围栏代码降级、零宽/双向/标签字符、跨行隐藏注释、JSON、退出码、目录跳过、二进制安全与不执行邻居脚本。测试夹具为虚构域名与虚构文案。

## 许可

本项目以 **MIT License** 发布，全文见 [LICENSE](LICENSE)，版权行 `Copyright (c) 2026 skilldisclose contributors`。上游 `chen9965/skillblock` 在 2026-12-23 雷达元数据中为 MIT，其公开 README 也标注 MIT；由于没有复制其代码，本仓许可证不包含上游代码副本，仅在 [upstream.md](upstream.md) 致谢问题启发。`README.md` 的措辞示例、域名（如 `acme.test`、`example.test`）与测试夹具均为虚构或通用保留示例。

## 开发与验证

```sh
python -m unittest discover -s tests -t . -v
python -m unittest discover -s . -t . -v
python -m skilldisclose README.md --json
```

CI 配置在 [.github/workflows/ci.yml](.github/workflows/ci.yml)：Python 3.10 / 3.12 / 3.13 矩阵运行 unittest，权限仅 `contents: read`，有 `timeout-minutes: 10` 与 `concurrency`。本地开发环境为 Python 3.11，未在本地实际运行 GitHub Actions；CI badge 指向发布仓库 `uppercrusteve/skilldisclose`，首次推送后由 GitHub 生成结果。

已知残余风险：任何关键词/正则模型都可能被改写绕过或被正常示例误伤；HTML/Unicode 启发式不能替代人工阅读原文；披露词降级可能被“嘴上说有广告但实际不透明”的文档滥用；未来平台/营销归因参数变化需维护规则。欢迎把这些当作评审线索，而不是自动裁决。
