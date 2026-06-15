# 🧠 Cloner Harness — 超级投资者克隆追踪系统

基于 **Mohnish Pabrai 克隆投资哲学**的量化评分与持仓追踪系统。持续监控 31 位全球顶级投资者的持仓变化，通过六维评分引擎识别"隐藏 PE=1"级别的投资机会。

## 核心理念

> "克隆是最好的策略——特别是当你克隆的是史上最伟大的投资者时。" — Mohnish Pabrai

追踪巴菲特、芒格、李录、Pabrai、Seth Klarman 等超级投资者的 13F/季报披露，系统化评估共识股票，挖掘被市场低估的优质标的。

## 架构设计

```
Planner → Generator → Validator → Reporter
   │           │            │           │
   ▼           ▼            ▼           ▼
 规划        数据获取      质量校验     周报+图表
              │                          │
              ▼                          ▼
         Repository (SQLite)        Notifier (飞书/邮件)
```

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置环境变量
cp .env.example .env
# 编辑 .env，填入 TUSHARE_TOKEN 等 API key

# 3. 运行周度评估
python run_cloner.py

# 4. 运行并推送通知
python run_cloner.py --notify

# 5. 新版统一入口（推荐）
python jobs/weekly.py --skip-fetch   # 跳过数据获取，仅评分/出报告
python jobs/weekly.py --notify       # 运行并推送
```

## 六维评分引擎

| 维度 | 权重 | 说明 |
|------|------|------|
| **D1 大师共识** | 25 | 仓位规模加权 × 投资者 Tier 分级 |
| **D2 持仓变动** | 25 | 新买/增持优先，持有时长加成 |
| **D3 组合集中度** | 20 | 在组合中的仓位占比评级 |
| **D4 时间衰减** | 15 | 13F 披露延迟惩罚 |
| **D5 估值安全边际** | 15 | 回本年数 + 清算价值硬底 + No-Brainer 检测 |
| **D6 食人族指数** | 5 | 回购率 × 盈利增长 → 百倍回报潜力 |

### 信号层级

- **Strong Clone** (≥80) — 强力克隆信号
- **Active Follow** (≥65) — 积极跟随
- **Watch & Wait** (≥50) — 观察等待
- **Defer** (<50) — 暂不关注

### 特色检测

- **Hidden PE=1** — 3 年 FCF 即可覆盖当前市值
- **Never Use Excel** — 回本年数 < 3 年的深度价值机会
- **食人族指数** — 回购驱动的复利机器识别
- **克隆链追踪** — A 大师买入 → B 大师跟随 (90 天内)
- **Barbell 分类** — 深度价值 vs 复利机器
- **A 股欺诈检测** — 现金流质量、商誉风险、应收账款异常
- **逆向机会** — 市场最厌恶处 = 最大安全边际

## 追踪的超级投资者

### 美股 (16 位)

| 投资者 | Tier | 风格 |
|--------|------|------|
| Warren Buffett | 1 | 护城河 + 逆向 |
| Charlie Munger | 1 | 优质企业长期持有 |
| Li Lu (李录) | 1 | 亚洲价值发现 |
| Mohnish Pabrai | 1 | 克隆 + 集中投资 |
| Guy Spier | 1 | 价值 + 品质 |
| Seth Klarman | 2 | 深度价值 + 安全边际 |
| Michael Burry | 2 | 深度逆向 |
| Bill Ackman | 2 | 主动激进 |
| Howard Marks | 2 | 周期逆向 |
| Joel Greenblatt | 2 | 特殊事件 + 神奇公式 |
| David Einhorn | 2 | 多空价值 |
| Terry Smith | 2 | 优质成长 |
| Chuck Akre | 2 | 复利机器 |
| Tom Gayner | 2 | 品质价值 |
| Francisco García Paramés | 2 | 全球价值 |
| Stanley Druckenmiller | 2 | 宏观 + 动量 |

### A 股 / 港股 (15 位)

| 投资者 | Tier | 风格 |
|--------|------|------|
| 高瓴资本 (Hillhouse) | 1 | 长期结构性 |
| 高毅-邓晓峰 | 1 | 逆向深度价值 |
| 高毅-冯柳 | 1 | 弱者体系 |
| 段永平 (Duan Yongping) | 1 | 优质企业集中 |
| 易方达-张坤 | 1 | 品质成长 |
| 淡水泉 (Springs Capital) | 2 | 逆向投资 |
| 景林资产 (Greenwoods) | 2 | 成长价值 |
| 睿远-傅鹏博/赵枫 | 2 | 长期价值 |
| 东方港湾 (Oriental Harbor) | 2 | 全球配置 |
| 中欧-葛兰 | 2 | 医疗健康 |
| 兴全-谢治宇 | 2 | 均衡价值 |
| 中央汇金 | 3 | 国家队 |
| 中国证金 | 3 | 国家队 |
| 社保基金 | 3 | 国家队 |
| 国新投资 | 3 | 国家队 |

## 数据源

| 市场 | 数据源 | 降级链 |
|------|--------|--------|
| 美股 13F | SEC EDGAR | EDGAR → Dataroma → WhaleWisdom → Fallback |
| A 股持仓 | tushare Pro | tushare → 东方财富 → Fallback |
| 美股价格 | yfinance | — |
| A 股价格 | tushare | — |
| 大师仓位 | Dataroma | 爬虫 |

## 项目结构

```
cloner_harness/
├── run_cloner.py              # 主入口 (旧版)
├── jobs/weekly.py             # 统一入口 (推荐)
├── investor_evaluator.py      # 核心六维评分引擎
├── config/
│   └── settings.py            # 全局配置
├── core/
│   ├── models.py              # 统一数据模型
│   ├── repository.py          # SQLite 持久化
│   └── normalizer.py          # 数据标准化
├── cloner_harness/
│   ├── planner.py             # Phase 1: 评估规划
│   ├── generator.py           # Phase 2: 数据获取
│   ├── validator.py           # Phase 3: 数据校验
│   ├── reporter.py            # Phase 4: 周报+图表
│   ├── investors.json         # 投资者定义
│   └── criteria.json          # 评分标准
├── engine/
│   ├── signal_detector.py     # 信号变化检测
│   └── notifier.py            # 多渠道通知
├── data_sources/
│   ├── us_13f_fetcher.py      # 美股 13F 数据
│   ├── cn_investor_fetcher.py # A 股机构持仓
│   └── dataroma_fetcher.py    # Dataroma 爬虫
├── bank_system/               # 银行股定投子系统
│   ├── run_bank.py
│   ├── bank_evaluator.py
│   └── bank_dca_strategy.py
└── data/                      # 数据目录 (gitignore)
```

## 定时运行

```bash
# 每周六上午 10:00 自动运行 (crontab)
0 10 * * 6 cd /path/to/cloner_harness && python jobs/weekly.py --notify
```

## License

MIT
