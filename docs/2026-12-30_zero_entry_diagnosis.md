# 2026-12-30 「FX bot profile1 零开仓」根因诊断报告

- 机器：host=arm，项目根：`/home/ubuntu/projects/ai_training_cnn`
- 对象：`fx_trade_bot_v685.py -p 1`，DEMO 账户 `101-003-39389016-001`
- 覆盖窗口：2026-12-30 00:00–13:15 SGT（cron 每 15 分钟，Mon–Fri）
- 数据源：
  - 审计主证据 `logs/entry_arbitration_pf-a_trend-focused.jsonl`（共 84 行）
  - 归档日志 `logs/bot_fcv2_p1.pre_stageF_20261230.log`（00:00–12:30，50 轮）
  - 实时日志 `logs/bot_fcv2_p1.log`（12:45–13:15，3 轮）
  - 代码 `fx_trade_bot_v685.py` / `utils/entry_arbitration.py` / `run.env` / `config_profile.json`
- **本报告为只读核验产物：未修改任何交易代码、参数或 cron。**

> ⚠️ 时区更正：审计 `.jsonl` 的 `ts` 为 UTC。若直接按 `ts[:10]` 分组会把 12-30 SGT 的前 8 小时算到 12-29，得出“16 条”的错误结论。本报告一律按 **SGT (UTC+8)** 分组，故 12-30 实为 **54 条**审计记录。

---

## 1. 结论摘要

**零开仓主因（一句话）**：12-30 全天唯一走到敞口仲裁（S3）的新候选只有 `EUR_USD SELL`，而它连续被 **S3 的双闸门**拒绝——上午（00:00–05:45 SGT）因 **币种桶 `CCY_BUCKET`**（USD 计数已达上限 3），06:30 起因外部进程开的 `USD_JPY long`（tradeID 6756，无 v685 的 clientExtensions）方向读为 `None` 被计入 `unknown` 集合，**方向守卫 `CCY_DIR_CONFLICT`** 接管拒绝。两条闸门都属**设计内行为**，但触发的原因是「**两个 bot 共用同一 demo 账户**」造成的外部仓方向登记缺失。

**是否符合设计预期**：**基本符合**。守卫/桶逻辑按设计正确拦截了一个“会与账户现有 USD 多头净敞口冲突、且 USD 桶已满”的空头候选。真正的**非预期**点是：(a) 外部仓方向缺失导致守卫用 `unknown` 无条件拒绝（过度保守）；(b) 账户 USD/JPY 敞口已被两套系统叠加推到桶上限。此外，12-29 17:01 的 `open_pos_count` `UnboundLocalError`（H5）**已在 12-30 06:19 的提交 `418c0cb` 中修复，且该提交已在当前 HEAD 祖先链上**，无需再打补丁。

---

## 2. 事实表

### 2.1 成交笔数对比（`✅ EXECUTED` 行，SGT）

| 日期 | 成交笔数 | TradeID / 方向 |
|---|---|---|
| 2026-12-28 | **4** | 6728 USD_CHF BUY；6732 AUD_USD SELL；6736 GBP_USD SELL；6740 AUD_JPY SELL |
| 2026-12-29 | **2** | 6745 EUR_JPY SELL；6749 GBP_JPY SELL |
| **2026-12-30** | **0** | 无（归档 50 轮 + 实时 3 轮均无 `✅ EXECUTED`/`✅ OPEN`） |

证据：`grep -E "✅ EXECUTED" logs/bot_fcv2_p1.pre_stageF_20261230.log`（按日计数：12-01…12-29 有值，12-30 无）；实时日志 `logs/bot_fcv2_p1.log` 12-30 段 0 条成交标记。

### 2.2 审计 jsonl 原因分布（SGT 2026-12-30，共 **54** 行）

| 分组 | 记录数 |
|---|---|
| 总行数 | 54（**全部为 `EUR_USD SELL`，rank=1**） |
| `REJECTED / CCY_DIR_CONFLICT` | **29** |
| `REJECTED / CCY_BUCKET` | **23** |
| `REJECTED / PERSIST_BARS_NOT_MET` | **2** |

**按小时 × reason（SGT）**：

```
00 {PERSIST:1, CCY_BUCKET:3}   06 {PERSIST:1, CCY_DIR_CONFLICT:2}
01–05 {CCY_BUCKET}（每小时 4）  07–13 {CCY_DIR_CONFLICT}（每小时 3–4）
```

> 转折点：**05:45 前 = `CCY_BUCKET`，06:30 起 = `CCY_DIR_CONFLICT`**。与下文 2.4 的外部仓出现时间吻合。

### 2.3 主日志漏斗计数（前缀 12-30）

| 标记 | 次数 | 性质 |
|---|---|---|
| `🏆 RANKED: 0 passed` | 53（归档 50 + 实时 3） | 结果（非拦截项） |
| `🧭 S3 EXPOSURE-ARB: 0/1 remain` | 51 | **真实拦截**（唯一候选被拒） |
| `⏭️ … owned position already open — SKIP DUPLICATE` | 见 2.4 逐对 | **真实拦截**（PYRAMID=OFF） |
| `⏭️ … NO CONSENSUS → SKIP` | 13（归档）+ 3（实时） | 真实拦截（票不足） |
| `🚫 D-GATE ENFORCED` | 3（全为 AUD_JPY SELL，00:15/00:30/00:45） | 真实拦截 |
| `⏳ S2 PERSIST: reject` | 2（00:01、06:15） | 真实拦截（age<2） |
| `⚠️ INSTRUMENT has aggregate position`（USD_JPY） | 25（归档）+ 3（实时） | 诊断输入（外部仓） |
| `📊 SLOPE DIAG … price_ok=False` | 7 | **仅诊断输出，不拦截**（`TREND_FILTER_ENABLED=false`） |

### 2.4 已持仓对（SKIP DUPLICATE 计数）+ 外部仓

| 对照 | 归属 | 12-30 出现次数 |
|---|---|---|
| EUR_JPY | v685 自有（6745） | 50 |
| GBP_USD | v685 自有（6736） | 49 |
| GBP_JPY | v685 自有（6749） | 46 |
| AUD_USD | v685 自有（6732） | 42 |
| AUD_JPY | v685 自有（6740） | 36 |
| USD_CHF | v685 自有（6728） | 31 |
| **USD_JPY** | **外部（6756，非 v685 所有）** | 明确记于 `⚠️ INSTRUMENT has aggregate` 25+3 次 |

`crontab -l` 确认两条 cron 命令与账户参数：

```
*/15 * * * 1-5 … fx_trade_bot_v685.py -p 1 >> logs/bot_fcv2_p1.log 2>&1
*/15 * * * 1-5 cd /home/ubuntu/projects/gemini_ai && … scheduled_runner_v3.py -p 1 --expect-account 101-003-39389016-001 >> logs/runner_v3_practice.log 2>&1
```

→ **v685 profile1 与 gemini runner v3 共用同一 demo 账户 `101-003-39389016-001`**（H2 的外部仓来源已证实）。

关键参数（`run.env` / `config_profile.json`）：

| 参数 | 值 | 来源 |
|---|---|---|
| `DRY_RUN` | false | run.env |
| `MAX_OPEN` | 10 | run.env（profile1 base=10） |
| `MAX_ENTRIES` | 1 | run.env（默认，未取消注释） |
| `MAX_PER_CURRENCY` | 3 | run.env L211 |
| `CCY_DIR_GUARD` | 1 | run.env L227 |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | run.env L96 |
| `ROTATION_ENABLED / DELTA` | 1 / 25 | run.env |
| `ROUTER_FLIP_EXEMPT` | 1 | run.env |
| `MIN_CONVICTION` | 50.0 | config_profile.json profile1 |
| `MIN_SLOPE` | 0.0010 | config_profile.json profile1 |
| `D_GATE_ENABLED` / `SHADOW` | true / false | config_profile.json profile1 |
| `TREND_FILTER_ENABLED` | false | config base |

---

## 3. 候选信号漏斗逐对表（SGT 12-30）

| 候选对 | 方向 | 最终去向 | 拦截关卡 | 证据（路径+行号/时间戳/条数） |
|---|---|---|---|---|
| EUR_JPY | SELL | 已持仓→跳过 | SKIP DUPLICATE（PYRAMID=OFF） | `fx_trade_bot_v685.py` L4224-4227、L1661-1664；归档 50 次 |
| GBP_JPY | SELL | 已持仓→跳过 | SKIP DUPLICATE | 同上；归档 46 次 |
| GBP_USD | SELL | 已持仓→跳过 | SKIP DUPLICATE | 同上；归档 49 次 |
| AUD_USD | SELL | 已持仓→跳过 | SKIP DUPLICATE | 同上；归档 42 次 |
| AUD_JPY | SELL | 前 3 轮 D-GATE 拦，其余已持仓跳过 | D-GATE ENFORCED → SKIP DUPLICATE | L4073；00:15/00:30/00:45 共 3 次；归档 SKIP 36 次 |
| USD_CHF | BUY | 已持仓 + 票无共识 | NO CONSENSUS / SKIP DUPLICATE | L2469；归档/实时 NO CONSENSUS 16 次，SKIP 31 次 |
| **EUR_USD** | **SELL** | **唯一走到 S3 的新候选** | **S2 PERSIST(2×) → S3：CCY_BUCKET / CCY_DIR_CONFLICT** | jsonl 54 行；00:01、06:15 PERSIST；见 §4 |
| USD_JPY | long（外部 6756） | 外部持仓，方向未登记 | 计入 `unknown` → 触发守卫 | L3549-3569；L4724-4728；`existing trade(s) on USD_JPY: 6756(units=1000, client_ext_id=GEMINIAIBOT_V3::…)` |

> 注：`SLOPE DIAG … price_ok=False` 是纯诊断日志，**不构成拦截**（`TREND_FILTER_ENABLED=false`，MIN_SLOPE 不参与硬门）。

---

## 4. H1–H5 核验表

| 假设 | 结论 | 代码行号 | 日志/数据证据 |
|---|---|---|---|
| **H1**：唯一最终候选 `EUR_USD SELL` 被 S3 敞口仲裁拒绝，reason=`CCY_DIR_CONFLICT` | **部分证实** | `utils/entry_arbitration.py` `arbitrate_exposure` L117-203；守卫 L178-187 | S3 确为拦截点（`S3 EXPOSURE-ARB: 0/1 remain` 51 次）。但 jsonl 里 **`CCY_DIR_CONFLICT` 仅 29 条**，另有 **`CCY_BUCKET` 23 条**。原诊断“16/16 全为 CCY_DIR_CONFLICT”**不成立**（且 16 条是 UTC 误分组产物，实为 54 条）。上午主因是桶，下午才是守卫。 |
| **H2**：外部 `USD_JPY` long（6756，前缀 `GEMINIAIBOT_V3::`）无 v685 clientExtensions → v685 记方向 None → 进 `unknown={USD,JPY}` → 守卫对触碰 USD/JPY 的新候选一律判 `CCY_DIR_CONFLICT` | **证实** | 外部仓分支 L3549-3569（`open_pos_by_oanda[oanda]=True` 但**不写** `direction_by_oanda`）；方向表构建 L4724-4728（`{…: owned_trade_by_oanda.get(_o)…}` → 外部仓取 None）；`unknown` 生产 L159-163 | 日志 `INSTRUMENT has aggregate position but NO owned trade`（USD_JPY）+ `existing trade(s) on USD_JPY: 6756(units=1000, client_ext_id=GEMINIAIBOT_V3::JPY-STRENGTH_USD_JPY_BUY_20261229_OVERRIDE…)`；外部仓 **首次出现在 06:30:37 SGT**，恰与审计 reason 从 `CCY_BUCKET` 翻转为 `CCY_DIR_CONFLICT` 的时刻一致。 |
| **H3**：次因是币种桶 `MAX_PER_CURRENCY=3`，JPY/USD 计数已 ≥3，即使守卫放行 EUR_USD 也会被 `CCY_BUCKET` 拒 | **证实**（计数推演见 §6.4） | 桶判定 L190-194；计数构建 L156-158 | 12-30 收 23 条 `CCY_BUCKET`（00:00–05:45）。币种计数：**USD=4、JPY=4**（EUR_JPY、GBP_JPY、AUD_JPY、USD_JPY 各占 1 JPY；GBP_USD、AUD_USD、USD_CHF、USD_JPY 各占 1 USD）。`EUR_USD SELL`：USD 计数 4+1=5 > 3 → 拒。**即使不计外部仓，USD 也已达 3，+1=4>3 仍拒**。 |
| **H4**：其余候选去向（6 对 PYRAMID=OFF 跳过；USD_CHF 无共识；AUD_JPY 3 次 D-GATE；凌晨 EUR_USD 2 次 S2 PERSIST；`price_ok=False` 非拦截项） | **证实** | SKIP L4224-4227 / PYRAMID L1661-1664；D-GATE L4073；S2 PERSIST L4643-4661；NO CONSENSUS L2469 | SKIP DUPLICATE 见 §2.4；D-GATE ENFORCED 3 次；S2 PERSIST reject 2 次（00:01、06:15，`age` 均为 1/2）；NO CONSENSUS 16 次；`price_ok=False` 出现 7 次但仅诊断。 |
| **H5**：12-29 17:01:05 `GBP_JPY ORDER FAILED — UnboundLocalError: cannot access local variable 'open_pos_count'`，需定位 nonlocal 作用域问题 | **已修复（非待办）** | 修复提交 `418c0cb`（`git merge-base --is-ancestor 418c0cb HEAD` = YES）；现代码 L4865 `nonlocal …open_pos_count` + L4877-4885 `_book_after_success()` 内 `nonlocal open_pos_count` | 日志原文：`2026-12-29 17:01:05 Singapore | ERROR | ❌ ORDER FAILED GBP_JPY: UnboundLocalError: cannot access local variable 'open_pos_count' where it is not associated with a value`（归档 L714651）。提交 `418c0cb bugfix: fix UnboundLocalError open_pos_count + classify post-fill errors`（2026-12-30 06:19:50 +0800）为 `_book_after_success()` 补上 `nonlocal open_pos_count`，并新增 POST-FILL 错误分类。**当前 HEAD 已含该修复**。 |

**根因链（H2 机制）细析**——`_direction_by_oanda` 构建（L4724-4728）：

```python
_direction_by_oanda = {
    _o: (owned_trade_by_oanda.get(_o) or {}).get("direction")
    for _o, _is_open in open_pos_by_oanda.items() if _is_open
}
```

外部仓（USD_JPY）在 L3569 只写了 `open_pos_by_oanda[oanda_inst]=True`，从未进入 `owned_trade_by_oanda`，故 `.get()` 返回 `None` → 在 `arbitrate_exposure` L160-163 中 `dir_sign(None)==0` → `unknown.add('USD'); unknown.add('JPY')` → 守卫 L181 对任何触碰 USD 或 JPY 的新候选立即 `CCY_DIR_CONFLICT`。

---

## 5. 当前持仓快照（据日志/审计重建；未执行在线查询）

| TradeID | 对 | 方向 | 归属 | 证据 |
|---|---|---|---|---|
| 6728 | USD_CHF | BUY | v685 profile1 | 12-28 12:01:13 `✅ EXECUTED` |
| 6732 | AUD_USD | SELL | v685 profile1 | 12-28 12:16:11 |
| 6736 | GBP_USD | SELL | v685 profile1 | 12-28 12:16:13 |
| 6740 | AUD_JPY | SELL | v685 profile1 | 12-28 21:16:37 |
| 6745 | EUR_JPY | SELL | v685 profile1 | 12-29 06:16:00 |
| 6749 | GBP_JPY | SELL | v685 profile1 | 12-29 17:01:04 |
| **6756** | **USD_JPY** | **long (units=1000)** | **外部 gemini runner v3** | `existing trade(s) on USD_JPY: 6756(units=1000, client_ext_id=GEMINIAIBOT_V3::…)` |

- 计数一致：`MAX_OPEN EARLY-GATE: 6/10 owned positions`、`RANKED … existing=6` → **6 笔自有 + 1 笔外部 = 账户总持仓 7**。
- 浮盈未纳入本报告：本阶段未执行 `check_positions.py` 在线查询（该脚本需联网读 OANDA `OpenPositions`，属只读但未运行）。

---

## 6. 建议分层

### A. 根治（推荐）
1. **两 bot 拆账户**：把 `gemini_ai/scheduled_runner_v3.py` 改用与 v685 profile1 **不同的 demo 账户**，从源头消除“外部仓无 v685 clientExtensions”的问题。
2. **为外部仓补方向**：在 L3549-3569 外部仓分支，除 `open_pos_by_oanda[oanda]=True` 外，用 OANDA 返回的 **aggregate `side`**（该分支已有 `pos['side']` 与 `pos['units']`）写入 `direction_by_oanda[oanda_inst]`，使 `_direction_by_oanda`（L4724-4728）不再返回 `None`。（仅描述位置，不改代码。）
   - 收益：`unknown` 清空 → 守卫按**真实净敞口**判定，而非“方向未知即拒”。

### B. 临时放松（有代价，谨慎）
- `CCY_DIR_GUARD=0`：关闭方向守卫 → `EUR_USD SELL` 不再被 `CCY_DIR_CONFLICT` 拒。
- 提高 `MAX_PER_CURRENCY`（如 4 或 5）：让 USD 桶通过。
- **代价**：JPY/USD 同向扎堆（当前 JPY=4、USD=4 已偏高），组合相关性上升、同向回撤放大；`CCY_BUCKET` 与 `CCY_DIR_GUARD` 正是为此设的第二道防线，放松后需重新评估组合风险。

### C. Bug 修复（H5）
- **结论：无需再打补丁。** 该 `UnboundLocalError` 已在提交 `418c0cb`（2026-12-30 06:19:50 +0800）修复，提交已在当前 HEAD 祖先链。现代码 L4865 / L4877-4885 已具备正确 `nonlocal` 链，覆盖 OK / DRY_RUN / REDUCED / FAILED / 异常五条路径。
- 授权项（C 项最小补丁）因此**判定为已满足**，不做冗余改动。

### 6.4 两个判断题的解答
- **Q1：若把 6756 的 side（long）补进 `direction_by_oanda`，`unknown` 是否立即消除？EUR_USD SELL 守卫是否放行？放行后桶是否仍拒？**
  - `unknown` **立即消除**：美元/日元由 `dir_sign(…)=0` 变为 `+1`，不再进 `unknown`。
  - 守卫**放行**：补入后净敞口 USD 由 +3 升到 +4、JPY 由 +3 降到 +2；`EUR_USD SELL`（want EUR=-1、USD=+1）与 USD(+4) 同向、与 EUR(-1) 同向，无符号冲突 → 无 `CCY_DIR_CONFLICT`。
  - 桶**仍会拒**：USD 计数=4（GBP_USD、AUD_USD、USD_CHF、USD_JPY），`4+1=5 > MAX_PER_CURRENCY=3` → `CCY_BUCKET`。**即便不计外部仓，v685 自有三笔 USD 也已把 USD 计数推到 3，`3+1=4>3` 仍拒**。⇒ 只补方向**治标**，EUR_USD 仍开不出来。
- **Q2：当前 6/10 仓位下，`MAX_OPEN` / `MAX_ENTRIES=1` 是否构成瓶颈？**
  - **不构成瓶颈**。`_rank_limit = min(MAX_OPEN − open_pos_count, MAX_ENTRIES, len(candidates))` = `min(10−6, 1, N)` = `min(4,1,N)`（L4761）。`10−6=4 ≥ 1`，`MAX_OPEN` 未触顶。零开仓的**唯一原因**是**候选在到达 `RANKED` 之前就被 S3 全部淘汰**（`RANKED: 0 passed`），而非名额/容量限制。

---

## 7. 声明

- **本报告未修改任何交易代码（`.py`）、运行参数（`run.env` / `config_profile.json`）或 cron；未向 OANDA 发送任何订单或调用任何下单函数。**
- 所有结论均以代码（文件路径 + 行号）与日志（文件路径 + 时间戳 + 记录条数）为据，可复现。
- H5（`open_pos_count` UnboundLocalError）经核验**已由提交 `418c0cb` 修复并在 HEAD 中生效**，故未执行授权范围内的 C 项代码改动。
