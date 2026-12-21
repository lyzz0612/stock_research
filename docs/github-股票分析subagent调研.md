# GitHub 股票分析类 subagent / skill 调研

日期：2026-12-21。目标：为「主 agent 开子 agent，从不同角度分析」找可复用的角色描述、编排方式和输出结构。
Stars 为检索当日数值，仅作热度参考。

## 一句话结论

最值得借鉴的三段：

1. **TradingAgents 的「学科专家 + 编排」**：4 个 specialist subagent（基本面 / 宏观 / 量化 / 风险）+ `full-analysis`、`scenario-analysis`、`thesis-review` 三个 skill，写清了怎么并行派发、怎么让反方复核、怎么把不同视角合成一个结论。
2. **ai-hedge-fund 的「股神人格」**：巴菲特 / 芒格 / 格雷厄姆 / 德鲁肯米勒 / 彼得·林奇，每人一个 system prompt，其余取数、结构化输出、评分机器完全共用。人格只负责 checklist 和口吻，不负责重新造数。
3. **claude-trading-skills 的「Claude 子代理文件」**：`agents/*.md` 带 frontmatter 的 scenario-analyst / strategy-reviewer，以及 87 个垂直 skill（含 Druckenmiller 多技能合成）。适合参考文件格式和「一技能一数据/方法」的切分。

---

## A. 股神人格化 analyst（persona 即 system prompt）

仓库：[virattt/ai-hedge-fund](https://github.com/virattt/ai-hedge-fund)（⭐ 约 65k）

| 人格 | 文件 | 视角 |
|---|---|---|
| 巴菲特 | [buffett.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/buffett.py) | 能力圈、护城河、管理层、财务稳健、合理价格 |
| 芒格 | [munger.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/munger.py) | — |
| 格雷厄姆 | [graham.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/graham.py) | 深度价值（配置里用于 Graham-led 的 deep-value 组合） |
| 德鲁肯米勒 | [druckenmiller.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/druckenmiller.py) | 宏观 + 趋势 |
| 彼得·林奇 | [lynch.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/lynch.py) | 六类股票分类、PEG、故事是否兑现 |
| 共同基类 | [base.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/base.py)、[llm_agent.py](https://github.com/virattt/ai-hedge-fund/blob/main/hedge_fund/signals/llm_agent.py) | 观点与仓位分离，统一 Signal |

可借鉴的写法：

- 人格只写在 `get_system_prompt()` 里，类上另有两个元数据：`investment_approach`（long_only / long_short）和 `horizon_days`（巴菲特、林奇都是 252 个交易日，量化 PEAD 不同）。观点要跟持有期一起看。
- 统一输出 JSON：`{"signal": "bullish" | "bearish" | "neutral", "confidence": 0-100, "reasoning": "..."}`。**口吻可以不同，结构必须一致**，否则主 agent 没法汇总。
- Prompt 里的硬规则值得照抄：
  - 只用提供的数据；把最新财报日期当作「今天」，不得使用之后发生的事（防未来函数）。
  - 不得编造数字；数据不足以判断就说 insufficient 并给 neutral。
  - 每套 checklist 给出明确的 bullish / bearish / neutral 判定条件和置信度区间。
- 仓库 `VISION.md` 说明这些是对公开投资哲学的 stylized 近似，不是本人、也不是背书。

## B. 按学科分工的 specialist subagent（不是人格，是视角）

仓库：[TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)（⭐ 约 127k，已改写为 TypeScript 版）

角色定义（frontmatter 带 `name / label / description / tier / tools / steps`）：

| Subagent | 文件 | 负责 |
|---|---|---|
| Equity Research | [equity.md](https://github.com/TauricResearch/TradingAgents/blob/main/specs/agents/equity.md) | 财报三表、公告、预期、估值倍数与可比公司、股东与公司事件、公司新闻 |
| Macro Strategy | [macro.md](https://github.com/TauricResearch/TradingAgents/blob/main/specs/agents/macro.md) | 增长、就业、通胀、央行动作与利率、收益率曲线、信用、波动率、板块与跨资产 |
| Quant Research | [quant.md](https://github.com/TauricResearch/TradingAgents/blob/main/specs/agents/quant.md) | 多窗口收益、波动、回撤、相关性/β、技术指标、板块筛选、市场语气与持仓 |
| Risk Analysis | [risk.md](https://github.com/TauricResearch/TradingAgents/blob/main/specs/agents/risk.md) | 什么会让仓位亏钱、亏多少、资产负债表、事件风险、什么信号会提前暴露 |

编排类 skill：

- [full-analysis](https://github.com/TauricResearch/TradingAgents/blob/main/specs/skills/full-analysis/SKILL.md)：主 agent 一次 brief 四个 specialist 并行工作，每人只碰自己的学科；Risk 可以在其他三人跑完后，带他们的报告 id 作 `evidence` 再跑；证据混合或结论很强时用 `thesis-review` 测一次再交。
- [scenario-analysis](https://github.com/TauricResearch/TradingAgents/blob/main/specs/skills/scenario-analysis/SKILL.md)：Bull / Base / Bear 三情景，每个情景必须由**真正不同的 drivers**（增速、利润率、倍数、利率、事件结果）驱动，而不是简单加减幅度；写清 drivers 取值来源和「什么信号说明这个情景正在发生」。
- [thesis-review](https://github.com/TauricResearch/TradingAgents/blob/main/specs/skills/thesis-review/SKILL.md)：devil's advocate 由「论点最依赖的那个学科」的 specialist 兼任，拿同一份证据 id 独立推反方；再做 pre-mortem 和「与一致预期的差异（variant perception）」；最后列 thesis-breaking risks。
- 全文贯穿证据纪律：每个数字带期间、来源、id；自己算的比率要标 computed；推断要标成推断。

这套角色是**学科分工**，比人格化更适合当默认编队；人格化可以叠在上面，每轮只挑 2～3 个。

## C. 「先 discovery、再并行 5 个子 agent」的编排 skill

仓库：[zubair-trabzada/ai-trading-hermes](https://github.com/zubair-trabzada/ai-trading-hermes)（⭐ 约 44）

[skills/trade-analyze/SKILL.md](https://github.com/zubair-trabzada/ai-trading-hermes/blob/main/skills/trade-analyze/SKILL.md) 是一个把整个流程写成 skill 的样例：

1. **Phase 1** 主 agent 先自己做 discovery（价格与市场背景、公司概况、近 30 天新闻/催化剂、关键财务指标快照），汇总成 `DISCOVERY_BRIEF`，避免 5 个子 agent 重复取同一份基础数据。
2. **Phase 2** 一次并行派发 5 个子 agent：技术面、基本面、情绪面、风险、投资论点。每个有明确的子维度清单（每个 0-20 分）和固定返回格式。
3. **Phase 3** 主 agent 按权重合成总分（25/25/20/15/15）和等级，写统一报告。

可借鉴的是**流程骨架和子 agent 的逐项清单**；硬编码权重、0-100 分数、「Strong Buy」这类标签不要照搬——它们看起来精确，其实没有经过检验。该仓库的 skill 面向 Hermes 的 `delegate_task` + `web_search`，不是 Claude Code。

同类：[tellmefrankie/ai-investment-skills](https://github.com/tellmefrankie/ai-investment-skills)（⭐ 约 34）的 `multi-agent-orchestrator` 更偏通用，其中几条 anti-narrative 规则可参考：数字必须具体（不是「看多」，而是 P/E 15.2、+8.3% QoQ）、必须引用来源、分歧要显式暴露而不是抹平。

## D. Claude Code 子代理定义文件 + 垂直 skill 集

仓库：[tradermonty/claude-trading-skills](https://github.com/tradermonty/claude-trading-skills)（⭐ 约 11k），87 个 skill + 2 个 agent 定义。

- [agents/scenario-analyst.md](https://github.com/tradermonty/claude-trading-skills/blob/main/agents/scenario-analyst.md)：frontmatter 带 `name / description / model / color`。从一条新闻出发，搜集近两周相关新闻，构建 18 个月 Base/Bull/Bear（概率通常 50-60 / 15-25 / 20-30），做一阶/二阶/三阶板块影响传导，再选 3-5 只受益和 3-5 只受损的美股代码。
- [agents/strategy-reviewer.md](https://github.com/tradermonty/claude-trading-skills/blob/main/agents/strategy-reviewer.md)：以另一位基金经理身份做 second opinion，固定 6 个审查角度：盲点（板块、跨市场、跨资产、监管、尾部风险）、情景概率是否合理、影响传导逻辑、乐观/悲观/确认偏差、替代情景、时间线现实性。
- 垂直 skill 里有两个特别贴题：
  - [stanley-druckenmiller-investment SKILL.md](https://github.com/tradermonty/claude-trading-skills/blob/main/skills/stanley-druckenmiller-investment/SKILL.md)：meta-skill，不直接取数，而是消费 8 个上游 skill 的 JSON 报告（市场宽度、上升趋势、市场顶部、宏观 regime、FTD、VCP、主题、CANSLIM），合成确信度分数、市场模式和仓位建议。这示范了「子 skill 产出结构化 JSON → 汇总 skill 消费」的接法。
  - 其余：`us-stock-analysis`、`technical-analyst`、`scenario-analyzer`、`backtest-expert`、`position-sizer`、`vcp-screener` 等，均面向美股数据源。

通用模板参考：[VoltAgent/awesome-claude-code-subagents](https://github.com/VoltAgent/awesome-claude-code-subagents)（⭐ 约 27k）里的 [quant-analyst.md](https://github.com/VoltAgent/awesome-claude-code-subagents/blob/main/categories/07-specialized-domains/quant-analyst.md)、[risk-manager.md](https://github.com/VoltAgent/awesome-claude-code-subagents/blob/main/categories/07-specialized-domains/risk-manager.md)，是标准 Claude Code 子代理格式（`tools: Read, Write, Edit, Bash, Glob, Grep`、`model: inherit`），内容偏通用，主要参考格式。

## E. A 股特化角色

- [simonlin1212/TradingAgents-astock](https://github.com/simonlin1212/TradingAgents-astock)（⭐ 约 4.2k）：在上游 4 个 analyst 之外加了 3 个 A 股角色 —— **政策分析师**（监管/产业政策/窗口指导）、**游资追踪师**（龙虎榜、大单流向、主力资金）、**解禁监控师**（限售解禁、大股东减持、质押）。后面接 Bull/Bear 辩论、Research Manager、Trader（A 股 T+1、涨跌停、手数）、激进/保守/中性三方风险辩论、Portfolio Manager。数据走 mootdx、东财、新浪、同花顺等免费源。适合参考 A 股角色清单。
- [KylinMountain/TradingAgents-AShare](https://github.com/KylinMountain/TradingAgents-AShare)（⭐ 约 925）：14 个 agent，6 个分析维度（基本面、情绪、新闻、技术、宏观、主力资金）+ 多空研究辩论 + 三方风控辩论，另有「Claim 驱动」「短线/中线双周期」等设定。
- [hsliuping/TradingAgents-CN](https://github.com/hsliuping/TradingAgents-CN)（⭐ 约 33k）：中文框架，角色包括大盘/板块/市场/基本面/新闻分析师与乐观/审慎研究员；v3 加了自然语言选股、Agent 自主规划、Skill 扩展。体量大，适合作为中文术语和角色命名的参考。

## F. 单个「分析助手」skill（主要参考工具层）

- [anbeime/skill 的 stock-analysis](https://github.com/anbeime/skill/blob/main/skills/stock-analysis/stock-analysis/SKILL.md)（仓库 ⭐ 约 10.6k）：中文个股技术分析 skill，带 `scripts/fetch_stock_data.py` 和 `scripts/analyze_stock.py`，算 MA5/10/20/60、MACD、RSI、支撑压力位、上下跳空缺口，并给出未来 3 天涨跌横概率与买卖位。**只建议参考它「指标 + 脚本」的组织方式**；它的 3 天概率预测没有回测支撑，不建议当作结论来源。它也自带风险提示与代码格式参考。
- [charliedream1/ai_quant_trade](https://github.com/charliedream1/ai_quant_trade)（⭐ 约 6.8k）里的 `quant-stock-analysis` skill，仅凭检索描述列入候选，未逐文件核读。
- 本项目已有 [stock-data skill](../.agents/skills/stock-data/SKILL.md) 和免登录数据栈，取数应继续用本项目脚本，而不是上述仓库的联网脚本。

---

## 给本仓库的建议：两层编队

### 第一层：角度专家（按需并行）

| 角色 | 必答清单 | 输出 |
|---|---|---|
| 基本面/估值 | 三表、质量、护城河、估值倍数与区间、关键预期 | 看多/中性/看空 + 置信度 + 证据 + 反证 |
| 技术面/量化 | 趋势、动量、波动、回撤、支撑压力、成交量、相对强弱 | 同上；附指标窗口与日期 |
| 宏观/政策 | 利率流动性、总量与行业政策、跨资产（A 股可加板块轮动） | 同上；注明数据发布日 |
| 资金/情绪 | 龙虎榜、主力/大单、减持解禁、新闻语气、舆情 | 同上；样本量注明 |
| 风险/反方 | 尾部风险、前值、预演最坏情况、什么会证伪论点、仓位上限 | 风险清单 + 证伪条件 |
| 大师视角（可选） | 从巴菲特/林奇/德鲁肯米勒里每轮挑 2～3 个，只当 checklist | 同统一 schema，避免多套口径 |

### 第二层：主 agent

- 先自己取一次数并固化快照（日期、来源、复权口径、区间），把同一份 `DISCOVERY_BRIEF` 交给所有子 agent；禁止各自另取一份。
- 每个子 agent 的 brief 固定五段：标的与日期 + 数据快照 + 你的角色与边界 + 必答问题 + 输出 schema。
- 汇总时不做简单平均：列出共识、分歧点、各自最关键的证据、哪些分歧是因为数据缺失；必要时再起 risk / devil's advocate 一轮，带对方证据复核。
- 证据纪律照抄 TradingAgents：数字必须带来源与日期；区分事实、计算值、推断；缺数据直接写缺；不给「买入/卖出」话术，只给条件化结论。

### 子 agent brief 模板

```text
你是本次分析的 <角色>。只负责 <职责范围>，不重复别人学科的内容。
标的：<代码/名称>；市场：<A股/港股/美股>；截止日期：<YYYY-MM-DD>。
数据快照：<本地 data/ 路径、区间、复权口径>。
规则：
- 只能使用快照内、且日期不晚于截止日的数据；不得引入之后的信息。
- 不得编造数字；每个关键数字注明来源与日期；推断请标注为推断。
- 数据不足以判断时明确说明，不要硬凑结论。
必答：
1. ...
2. ...
输出（Markdown 或 JSON 均可，但字段齐全）：
- view: bullish / neutral / bearish
- confidence: 0-100
- key_evidence: [{claim, value, source, date}]
- counter_evidence: [...]
- what_would_change_view: [...]
- unknowns: [...]
```

## 不要照搬的部分

- 硬编码的加权总分、A+/Strong Buy 评级、目标价和「未来 3 天」预测——这些是展示用的确定性，不是经过验证的边际。
- 人格语气本身。人格的价值在 checklist 和问题顺序；写成「像巴菲特一样说话」而不改变分析流程，只是换了措辞。
- 多智能体框架的那一整套部署（FastAPI/Vue/Mongo/Redis/联网 API key）。本项目需要的是角色描述和编排约定，取数仍走 `.venv` 和 `scripts/fetch.py`。
- 各家 skill 里的实时联网接口与 key。优先本地缓存和 `stock-data`。

## 落地到 DSH 的方式

DSH 里「开子 agent」是主 agent 调 `subagent`（全新上下文）或 `subagent_fork`（继承上下文），或在 `workflow` 脚本里并发编排。上述角色描述可直接作为子 agent 的 prompt 文本，不需要 Claude Code 的 `.claude/agents` 目录。若要长期复用，可把「角色清单 + brief 模板 + 输出 schema」固化成项目 `.agents/skills/` 下的一个新 skill（如 `stock-panel`），由它约束怎么开子 agent；可作为下一步。
