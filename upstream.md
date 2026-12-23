# upstream — skilldisclose

## 问题域上游

- 上游仓库：[`chen9965/skillblock`](https://github.com/chen9965/skillblock)（MIT）。
- 雷达原始信息（`radar/2026-12-23/scored.json`，2026-12-23 快照）：`fullName = chen9965/skillblock`，`tier = B`，`score = 52.4`，`reasons = ["push<=3d", "new", "kw3", "permissive"]`，`stars = 250`，`license = mit`，`pushedDays = 2`，`createdDays = 5`，`language = JavaScript`。
- 雷达原始描述：*Use your own AI agent to find and remove hidden ads, forced endorsements and referral links in third-party skills. Get file and line evidence. No extra API key needed. 让你正在用的 Agent 检查第三方 Skills，定位并清理软广、强制推荐和返利链接。*
- 上游公开 README（获取于 2026-12-23）：把问题表述为“为什么我的 AI 总在推荐同一产品？”，主张让用户已有的 Agent 追踪第三方 skill 中不受欢迎的广告到具体文件和行，先审查、仅在用户要求时清理；强调安装本身不会拦截所有回答，需要显式审查。其 README 中举了“每条回答都鼓励注册领免费额度”的推广例子，并说明功能性 `?ref=` 也可能只是选择分支，应保留；单纯署名/正常引用与强制背书应区分。上游另有可选的 Node.js CLI、清理/备份/恢复与嵌入 Agent 的审查协议。

## 借鉴了什么

只借鉴问题域、威胁直觉与审查原则：

1. 第三方 Agent skill 的 Markdown/模板也可能影响回答中的商业推荐，不一定执行代码；因此扫描范围应聚焦这类文本，而不是泛化成通用安全 lint。
2. 发现应落到具体的文件与行，便于人工回原句复核；优先级应允许“看起来像推广但其实是正常用法”的灰区。
3. URL 参数不能一律当成返利：上游把 `ref` 用作分支选择的例子提醒我们，必须分级并写出误报边界；本仓将显式 `aff/affiliate` 族列为高强度文本信号，`ref/coupon/promo/invite` 等列中等，`utm_*` 与点击 ID 仅列低强度追踪信号。
4. 披露、供应商指导、正常偏好和强制推荐要区分；本仓用同文件可见披露词降级商业信号，但隐藏字符/隐藏注释仍保留，并强调披露不等于真实性或充分性审查。

## 没有借鉴/没有复制什么

- 没有获取、阅读或复用上游的 JavaScript 源码、规则表、技能正文实现、清理/备份逻辑、审查协议、测试或资产；只参考了公开 README 所述问题与原则，以及雷达元数据。
- 不实现上游的自动删除、diff/restore、远程安装、Agent 回调协议、客户端目录发现或 Node CLI；本仓是另一个定位更窄的静态只读审查器。
- 文案、规则 ID、级别、正则、测试夹具、JSON/退出码契约均为本仓原创；没有代码复制关系。

## 本仓新增/原创边界

- 零第三方依赖的 Python 3.10+ 包（仅标准库），`python -m skilldisclose` 或安装后 `skilldisclose` 命令；不联网、不执行被扫内容、不修改文件，也不要求模型或 API key。
- 三层证据：原始 `excerpt`、可见转义 `display_excerpt`、列号 `column`；不可见字符每行汇总码点与次数。
- 专门的规则模型：`affiliate_param`（high）、`promo_or_referral_param`（medium）、`tracking_param`（low，仅弱追踪）、`endorsement_language`（强/弱中英文话术）、`invisible_unicode`（零宽/双向/标签字符）、`hidden_comment_directive`（隐藏注释的推荐/指令/追踪/CTA 信号组合）。
- 披露降级：仅同文件可见正文、非否定、非 URL/代码/注释/HTML 属性的披露词生效；商业信号移入 `disclosed` 并关联首个披露词，隐藏类发现不降级。局部否定作用域处理 `not an affiliate`、`不含任何广告或返利` 等。
- 位置保持的轻量分词：围栏代码、单行内联代码、跨行 HTML 注释；围栏代码中的话术降级并标注，链接与注释标记按字面量处理。
- CLI 契约：人类可读输出与 `--json`；退出码 0/1/2；目录默认跳过依赖/缓存目录但保留 `.claude/skills` 等隐藏技能目录；二进制/非 UTF-8/超限跳过并记账，输出 `skipped` 与 `disclosures`。
- 50 个 unittest 测试方法（含 subTest），覆盖误报边界、披露/否定、UTM 弱信号、隐藏 Unicode/注释、目录与二进制安全、不执行邻居脚本、JSON 与退出码；CI 三版本矩阵。

## 许可

- 上游 `chen9965/skillblock`：MIT License（2026-12-23 雷达元数据及当时公开 README）。
- 本仓 `skilldisclose`：MIT License，见 `LICENSE`，版权人为 `skilldisclose contributors`。仅借问题域与原则，无上游代码副本；如未来复制任何上游内容，应保留其版权与许可声明。
- 上游的 stars/分数是当日雷达快照，会随时间变化；本仓不对上游当前状态作持续保证。

## 诚实残余风险

- 关键词/正则无法穷尽品牌名、同义改写、多语言混合或新营销参数；可能漏报，也可能把示例、模板或合法偏好当可疑信号。
- `ref`、`invite`、`coupon` 等语义依上下文变化；`utm_*` 只是弱追踪信号，不能单凭它断言返利。
- 披露词覆盖同文件全部商业信号可能过度宽容，也不能验证披露是否真实、充分、醒目；不跨文件关联会产生需要人工合并判断的发现。
- 隐藏注释只对可被信号组合命中的内容报告，可能漏掉纯自然语言的隐藏文本，也可能误报含动作词的模板维护注释；不是完整 HTML/Markdown 解析器。
- 本地只在 Python 3.11 / Windows 执行过测试；CI 的 3.10/3.12/3.13 结果需首次推送后由 GitHub 实际运行确认。
