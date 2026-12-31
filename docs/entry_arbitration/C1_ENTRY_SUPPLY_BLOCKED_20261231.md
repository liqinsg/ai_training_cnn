# C1 实施报告 · `entry_supply_blocked` 指标（实盘 / demo / 影子 三线同口径）

- 报告日期：2026-12-31
- 范围：**纯只读观测**。新增一个「每决策周期一行」的供给归因指标，用于回答
  **「行情好、却开不出仓——被哪个闸门吃掉了高分供给」**。
- 不改变任何下单决策；不设 `shadow` 开关；`live` / `demo` / 影子回放 **三线同时产出**同一指标。
- 状态：**代码完成并三线验证**。影子线已实跑出数；**实盘/demo 线已由 crontab
  （每 15 min，`-p1..4` + `--live -p2/-p3`）在 `2026-12-31 05:30 UTC` 周期自动落盘**
  （见 §9，PF-B/PF-C 同时写出 `demo` + `live` 行）。

---

## 0. TL;DR

1. 新增指标 **`entry_supply_blocked`**：每个决策周期，统计 `FINAL ≥ 60` 的高分候选
   「在各闸门的去留」——即有多少高分供给被 `CCY_BUCKET` / `CCY_DIR_CONFLICT` / `PERSIST`
   / `DUP_OWNED` / `QUOTA` 拦下、多少真正成单。
2. **三线同一口径**：`live` 与 `demo` 共用 bot 内同一段代码（无 `shadow` 开关），
   影子回放 [analyze_bucket_gray.py](file:///home/ubuntu/projects/ai_training_cnn/utils/analyze_bucket_gray.py) 产出同一指标 → 三方对账。
3. 窗口内（12-29 01:30 → 12-31 00:47 UTC，四档合计）**高分候选 1255 条，
   实际成单仅 3 条**；最大消耗点 **`CCY_BUCKET` = 992（79%）**，其次 `CCY_DIR_CONFLICT` 102。
4. 结论与归因报告一致：**瓶颈是「币种桶上限 × 宇宙窄 × 方向单一」，不是没有信号**。
   这是 **C2（扩宇宙 8→28 + NZD/CAD）** 的直接依据。

---

## 1. 背景与目标

- 用户在「问题定位」中提出：行情不错却几乎不开仓，需把 **高分供给的去向** 钉死。
- 归因报告 [ENTRY_SUPPLY_ATTRIBUTION_20261231.md](file:///home/ubuntu/projects/ai_training_cnn/docs/entry_arbitration/ENTRY_SUPPLY_ATTRIBUTION_20261231.md) §5 已给出可执行建议，其
  §4「观测指标」提出：**新增 `entry_supply_blocked`（每周期被桶/方向守卫拦下的 final≥60 候选数），纳入每日审计**。
- 本报告即该指标的**落地实施 + 三线部署 + 首批数据**。
- 用户明确要求：**不要 shadow-only**；`live` / `demo` / 影子 **三样同时进行**。

---

## 2. 指标定义与口径

| 项 | 定义 |
|---|---|
| 计数单位 | **每个决策周期一行**（`snapshot_run_id`） |
| 纳入门槛 | 候选 `FINAL ≥ SUPPLY_BLOCK_MIN_FINAL`（**= 60**） |
| 分组维度 | 按 `reject_reason` 归档：`CCY_BUCKET` / `CCY_DIR_CONFLICT` / `PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `ORDER_FAILED` / `QUOTA_EXCEEDED` / `STRENGTH_MISSING` / `APPROVED`(成单) |
| 附加快照 | 当周期**币种桶占用** `bucket_occupancy`、每桶上限 `max_per_currency`、**已触顶桶** `buckets_at_cap`、`open_pos_count` / `max_open` |
| 数据来源 | bot 内：本周期 `_audit_records`（§8 入场仲裁审计，**权威**）；影子：同一批 §8 JSONL |

**拒因归一（数据卫生）**：§8 审计的 `reject_reason` 绝大多数是稳定 token，但
`_flip_exec_plan` 的 SKIP 原因透传了**自由文本** `'owned position already open — duplicate'`。
C1 指标在**聚合时**把它归一到稳定 token **`DUP_OWNED`**（与归因报告 §1 分类一致）；
**不改写审计 JSONL 本身**（日志里仍保留可读的自由文本）。bot 与影子两条线使用同一张映射表。

---

## 3. 三线落地（live / demo / 影子）

### 3.1 bot 侧（`live` + `demo` 同一代码路径）

- 常量：`SUPPLY_BLOCK_MIN_FINAL = 60`（[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L420-L424)）
- 落盘：`logs/entry_supply_blocked_{profile}.jsonl`（**无环境后缀** → demo/live 写同一文件，
  用行内 `env` 字段区分，与 §8 审计文件命名规则一致）
- 发射点：紧接 §8 审计写盘之后（[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L5583-L5633)），
  同时打一条 `📊 SUPPLY-BLOCKED ...` 日志。
- **无 `shadow` 开关**：`--live` 与 demo 走完全相同的这段代码 → 两条线**必然**同时产出。

### 3.2 影子侧（只读回放）

- [utils/analyze_bucket_gray.py](file:///home/ubuntu/projects/ai_training_cnn/utils/analyze_bucket_gray.py) 末尾新增 `[C1]` 段，读取同一批 §8 JSONL，
  产出与 bot **同口径**的高分去留分布，供三线对账。
- 只读，不写交易系统。

### 3.3 落盘文件命名（示例）

| 线 | 文件 | 区分键 |
|---|---|---|
| PF-A demo | `logs/entry_supply_blocked_pf-a_trend-focused.jsonl` | `env=demo` |
| PF-B demo/live | `logs/entry_supply_blocked_pf-b_balanced.jsonl` | `env=demo` / `env=live` |
| PF-C demo/live | `logs/entry_supply_blocked_pf-c_conservative.jsonl` | `env=demo` / `env=live` |
| PF-D demo | `logs/entry_supply_blocked_pf-d_structure_d-gate_g-a.jsonl` | `env=demo` |
| 影子 | stdout `[C1]` 段 | — |

---

## 4. 指标 schema（每行一个字段集）

```json
{
  "ts": "2026-12-31T00:47:00+00:00",
  "snapshot_run_id": "<run>",
  "env": "live|demo",
  "account_id": "001-003-21515688-002",
  "profile": "PF-B",
  "min_final": 60,
  "candidates_ge_min": 12,
  "by_reason": {"CCY_BUCKET": 9, "CCY_DIR_CONFLICT": 2, "APPROVED": 1},
  "blocked_bucket": 9,
  "blocked_dir_conflict": 2,
  "entered": 1,
  "bucket_occupancy": {"USD": 5, "JPY": 4, "EUR": 3},
  "max_per_currency": 5,
  "buckets_at_cap": {"USD": 5},
  "open_pos_count": 6,
  "max_open": 10
}
```

---

## 5. 首批数据（窗口 12-29 01:30 → 12-31 00:47 UTC）

> 口径：`FINAL ≥ 60`，`reject_reason` 已归一（`DUP_OWNED`）。四档合并。

| 档位 | 窗口候选 | 高分≥60 | `CCY_BUCKET` | `CCY_DIR_CONFLICT` | `PERSIST` | `DUP_OWNED` | `ORDER_FAILED` | `QUOTA` | 成单 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| PF-A | 155 | 142 | 34 | 31 | 10 | **66** | 1 | 0 | 0 |
| PF-B | 893 | 653 | **527** | 71 | 47 | 0 | 2 | 3 | 3 |
| PF-C | 171 | 130 | 117 | 0 | 10 | 0 | 3 | 0 | 0 |
| PF-D | 392 | 330 | 314 | 0 | 16 | 0 | 0 | 0 | 0 |
| **合计** | **1611** | **1255** | **992** | **102** | **83** | **66** | **6** | **3** | **3** |

- 环境分布：`demo 1141 / live 437 / n/a 33`（早期记录无 `env` 字段）。
- **影子线独立复核**：`高分候选总数 1255`，分布与上表**逐项一致** → 三线对账通过。

### 高分去留（四档合计）

```
CCY_BUCKET=992  CCY_DIR_CONFLICT=102  PERSIST_BARS_NOT_MET=83
DUP_OWNED=66    ORDER_FAILED=6        QUOTA_EXCEEDED=3     APPROVED=3
```

---

## 6. 关键结论

1. **主瓶颈 = `CCY_BUCKET`（单币种桶上限 `MAX_PER_CURRENCY`）= 992 条（79%）**。
   高分供给被「同一个币种腿」反复顶到桶上限。
2. **`DUP_OWNED=66` 全部在 PF-A**：属外部聚合仓（GEMINIAIBOT 同账户）已占该 pair，
   本机视为「已持有」。**扩宇宙解决不了它**——它需要「外部仓 vs 自有仓」的持续分离。
3. **方向单一**：窗口内高分供给高度集中在同向 SELL（**做多 USD 和 JPY 腿**，即做空 EUR/GBP/AUD），
   单币种桶瞬间占满，是「宇宙窄 + 方向单一」叠加的结果。
4. **宇宙口径（重要澄清）**：
   - whitelist 并非全体 8 对：**PF-B = 13 对**（[forex_pairs.json](file:///home/ubuntu/projects/ai_training_cnn/forex_pairs.json) WHITELIST["2"]），
     PF-A/C/D = 8 对；
   - 但窗口内**实际产出候选只覆盖 8 个 distinct pair**（`EUR_USD / GBP_USD / AUD_JPY /
     EUR_CHF / AUD_CHF / USD_JPY / USD_CHF / GBP_JPY`）；PF-B whitelist 里的
     `GBP_AUD / EUR_AUD` **0 候选**；`AUD_USD / EUR_JPY` 虽在 8 对里也 0 候选。
   - **NZD / CAD 在任何档位 whitelist 中都不存在** → C2 扩宇宙的净新增锚对。
   - 影子脚本的 `UNIVERSE=13` **只用于解释「外部聚合仓」残差**（`_explain_residual`），
     **不扩候选集**；其结果与观测候选完全一致，故三线口径可比。

---

## 7. 与 Dola 提议 / 归因报告的对应

| 来源 | 内容 | C1 落地情况 |
|---|---|---|
| 归因报告 §5.4 | 新增 `entry_supply_blocked`，纳入每日审计 | **已产出指标**；「接入每日审计」仍为待定项（见 §9） |
| Dola 路线 | 短期观测 → 中期扩宇宙 → 长期跟踪 | 本报告 = 短期观测的**度量工具**；C2 = 中期扩宇宙 |
| 用户诉求 | 不要 shadow-only | **已落实**：live/demo 同一代码路径 + 影子同口径 |

---

## 8. 变更文件

| 文件 | 变更 |
|---|---|
| [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L420-L424) | 常量 `SUPPLY_BLOCK_MIN_FINAL`；`_entry_supply_path` / `_write_entry_supply` / `_canon_supply_reason`；审计写盘后发射指标 + `📊 SUPPLY-BLOCKED` 日志 |
| [utils/analyze_bucket_gray.py](file:///home/ubuntu/projects/ai_training_cnn/utils/analyze_bucket_gray.py) | `SUPPLY_MIN_FINAL` / `REASON_ALIAS`；尾部分布 tally；`[C1]` 报告段 |

---

## 9. 验证证据

- `python3 -m py_compile fx_trade_bot_v685.py utils/analyze_bucket_gray.py` → **OK**
- `python3 utils/analyze_bucket_gray.py` → exit 0，`[C1]` 段输出
  `高分候选总数 1255 | {'CCY_BUCKET': 992, 'CCY_DIR_CONFLICT': 102, 'PERSIST_BARS_NOT_MET': 83, 'DUP_OWNED': 66, 'ORDER_FAILED': 6, 'APPROVED': 3, 'QUOTA_EXCEEDED': 3}`
- **bot 侧 live/demo（已确认落盘，2026-12-31 05:30 UTC 周期）**：
  `logs/entry_supply_blocked_*.jsonl` 四档全部生成；**PF-B / PF-C 同一文件内含 `demo` + `live` 两行**：

  | profile | env | account_id | candidates_ge_min | by_reason |
  |---|---|---|---:|---|
  | PF-A | demo | `101-003-39389016-001` | 1 | `{"DUP_OWNED": 1}` |
  | PF-B | demo | `101-003-39389016-002` | 0 | `{}` |
  | PF-B | **live** | `001-003-21515688-002` | 1 | `{"CCY_DIR_CONFLICT": 1}` |
  | PF-C | demo | `101-003-39389016-003` | 0 | `{}` |
  | PF-C | **live** | `001-003-21515688-003` | 0 | `{}` |
  | PF-D | demo | `101-003-39389016-004` | 0 | `{}` |

  → **实盘 + demo 同源产出（无 shadow 开关）已用生产数据验证**；
    其中 PF-A 行的 `DUP_OWNED` 亦证明**自由文本归一在生产中生效**。
- **未手动触发任何 bot 运行**（避免扰动 S2 信号持续期状态）；上述数据全部来自既定 crontab 周期。

---

## 10. 已知边界 / 待定项（交由用户决定）

1. **是否接入每日审计**：把 `entry_supply_blocked` 摘要挂到
   [scripts/daily_exit_audit.sh](file:///home/ubuntu/projects/ai_training_cnn/scripts/daily_exit_audit.sh) / 每日报告（归因报告 §5.4 的建议）。**暂未做**。
2. **拒因归一范围**：目前只归一了已观测到的 1 条自由文本（→ `DUP_OWNED`）。
   若未来 `_flip_exec_plan` 的其它 SKIP 文本（如 `MAX_OPEN reached`）混入高分候选，
   需同步扩充映射表。
3. **宇宙口径**：如需影子精确对齐某一档，应让 `UNIVERSE` 跟随该档 whitelist（当前固定 13）。
4. **窗口**：本报告窗口止于 `2026-12-31 00:47 UTC`；更晚数据待刷新。

---

## 11. 下一步

- **C2（挂起，等用户复核本报告后启动）**：宇宙 8→28（纳入 NZD/CAD 锚对）+ 模型 / 数据 / MC bundle 工程。
- 用户明确：**C1 完成 → 出报告 → 复核 → 再启动 C2**，不着急。

---

## 附：本报告未做的事

- 未向 OANDA 发送任何订单；未改动任何下单决策 / 配置（`MAX_PER_CURRENCY`、`MAX_OPEN` 等均未动）。
- 未 commit 任何文件。
