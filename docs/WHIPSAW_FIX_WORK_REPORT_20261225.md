# WHIPSAW（低卖高买 / 高买低卖）修复完成报告

- 日期：2026-12-25
- 范围：LIVE（profile3 / ac3 `001-003-21515688-003`）与 DEMO 均受影响
- 目标程序：`fx_trade_bot_v685.py`
- 变更性质：缺陷修复（无配置/接口破坏性变更）

---

## 一、问题现象

用户反馈：最近一周机器人频繁出现「低卖高买 / 高买低卖」——即**短时间内先平仓、随后以更差的价格反向或同向重建仓位**，LIVE 与 DEMO 都出现。

截图证据（LIVE ac3）：

| 时间 | 动作 | 价格 | Ticket |
|---|---|---|---|
| 12-21 22:30:38 | EUR/JPY BUY 10 | 173.161 | 1977 |
| 12-21 22:30:53 | EUR/JPY SELL 10 | 173.141 | 1981 |

两笔间隔仅 **15 秒**，价格仅差 2 pips——典型的「刚买就卖、且卖在更低」。

---

## 二、根因分析

经排查，问题由**两条互相独立、但都会造成「同价往返」的路径**共同造成。

### 根因 A（本次核心）：TIME_EXPIRY 到期平仓后，同一轮 cron 立即重开同向仓

- `MAX_HOLD_BARS=384`（来源 `run.env`，覆盖了 config_profile 的 9999）。持仓到达 384 根 bar 会触发 **TIME_EXPIRY 强制全平**。
- 平仓后：`REMOVE_COOLDOWN=True`（全局关闭冷却），且 **TIME_EXPIRY 从设计上就不写任何冷却**。因此本轮内该 pair 立即可重新评分、重新开仓。
- 结果：释放持仓槽位的动作，只是把浮亏变成了实亏，又在几乎相同的价位上把同一方向重建了一遍——即用户看到的「低卖高买」。

**关键证据（LIVE，`logs/bot_fcv2_p3_livelog10`，单轮内）：**

```
2068  2026-12-16 17:31:04  📤 CLOSE EUR_JPY → TIME_EXPIRY | held 2170.0 bars >= max_hold=384
2188  2026-12-16 17:31:18  ✅ OPEN EUR_JPY SELL lots=10 ... FINAL=65.60        ← 14 秒后同向重开
...
62948 2026-12-21 22:30:38  ⏰ TIME EXIT EUR_JPY #1919: held 385.0 bars >= max_hold=384
62951 2026-12-21 22:30:39  📤 CLOSE EUR_JPY → TIME_EXPIRY | held 385.0 bars >= max_hold=384
63039 2026-12-21 22:30:53  ✅ OPEN EUR_JPY SELL lots=10 ... TradeID=1981 @173.141 ← 15 秒后同向重开
```

第 2 组（62948→63039）正是截图中的 Ticket 1977 / 1981 往返。

**环境参数佐证（日志头部）：**
```
⏰ MAX_HOLD_BARS: 384 (source: run.env [MAX_HOLD_BARS])
⏳ TP-COOLDOWN: hours=8 REMOVE_COOLDOWN=True scope=currency
🔄 DIRECTION-FLIP EXIT: enabled=True
⏳ Cooldown load: SKIPPED — REMOVE_COOLDOWN=True (state starts empty)
```

### 根因 B（上一阶段已修复，本报告一并归档）：DIRECTION-FLIP 平仓却无法反手

- 出场判定用「15m 共识（Strength + XGB）」触发 DIRECTION-FLIP 平仓；但**再入场**又被「MC 方向对齐（P_UP）」门控。
- 两者冲突时：旧仓被平掉，反手单却因 `mc_direction_conflict`（PROB-ZONE SKIP）被拦下 → **平仓却不反手** → 随后在更差价位追高/追低重建。

---

## 三、修复内容

### 修复 B：DIRECTION-FLIP / QUICK-FLIP 平仓延迟化 + 与反手单原子化

- 出场与反手的判定不再「先平后开」，而是把翻转平仓 **延迟到执行阶段**，用 `_pending_flips`（`oanda → 平仓明细`）暂存。
- 只有当反手候选**顺利通过全部下游门控**（PROB-ZONE / RISK-PARITY / lot 归一 / 跨对 CONFLICT / MAX_OPEN）后，才在**下反手单之前**真正平掉旧仓（原子化）。
- 若反手候选未通过任一门控 → **保留原仓不平**，并记 `🛑 FLIP-ABORTED`。杜绝「平仓却不反手」。

### 修复 A：POST-EXIT RE-ENTRY LOCK（强制出场后的重入冷却锁）

- 新增独立状态文件 `post_exit_lock_<profile>_<env>.json`，格式复用 `load_cooldown/save_cooldown` 的 `(Direction, until_ts)` 结构。
- **仅在 TRUE 的强制出场（`reason_code == "TIME_EXPIRY"`）成功平仓后布防**，锁住该 instrument 一段冷却窗口（默认 4 小时）。
- 该锁 **独立于 `REMOVE_COOLDOWN` / `COOLDOWN_HOURS_AFTER_TP`**（后者在配置中被关闭），因此即便全局冷却关闭，强制时间出场也一定能拿到冷却窗口。
- 入场门控（Step 7）在冷却检查之后增加该锁检查，命中则跳过并记
  `⏭️ <pair> IN POST-EXIT LOCK (forced time-exit cooling window) remaining=<n>min — SKIP`。
- **不锁**的情况：
  - `DIRECTION_FLIP` —— 反手单与之原子化，不应互斥；
  - `REBALANCE`（轮动）—— 信号驱动，被逐出的 pair 已从本轮候选中剔除。
- 时长可配：环境变量 `POST_EXIT_LOCK_HOURS`（默认 `4`，`0` 表示禁用）。

### 修复 D（本轮新增 · P0-2）：`closed_this_run` 同轮平仓护栏

采纳 Dola 补丁的 P0-2 项：**本轮任何一次成功平仓后，被平的品种在**当轮**不得再被开仓**，与平仓原因无关。

- 在 `main()` 入口建立进程内集合 `closed_this_run = set()`（不持久化、不跨轮残留）。
- `close_wrap` / `_early_close_wrap` 每次平仓成功即 `closed_this_run.add(instr)`（`instr` 已是 OANDA instrument）；DIRECTION_FLIP 原子平仓分支同样登记。
- 入场门控（Step 7 评分循环、`if not owned_trade:` 内）在 `is_in_cooldown` → `is_post_exit_locked` 之后追加一道：命中则记
  `⏭️ <oanda> closed_this_run — SKIP re-entry this cycle` 并跳过。
- **与 P0-1 的关系**：`post_exit_lock` 覆盖 `TIME_EXPIRY / TP / SL` 的**跨轮**冷却；`closed_this_run` 是**进程内、跨步骤**的兜底，额外覆盖不写锁的平仓原因（`SCORE_DROP / MC_SHIFT / MAX_DRAWDOWN / OTHER` 等）。两者互补。
- 回滚：进程内集合，无需配置开关；随程序退出即失效。

### 修复 C（本轮 enable）：SHORT-EXIT-COOLDOWN（TP/SL 平仓后的短期重入冷却）

用户在复核后确认：「冷却方案可行…先 enable 吧，短期冷却」。据此把**券商侧 TP/SL 平仓**也纳入重入冷却，与强制时间出场的 4h 锁分离，时长更短：

- **检测/写入点**：`record_cooldown_from_closed_trades`（`fx_trade_bot_utils_v1.py`）新增 `short_cooldown_state` / `short_cooldown_hours` 两个入参；对 **broker 侧 TP / SL** 平仓写一条「短期」锁。
- **写入目标**：复用 `post_exit_lock` 这个 **免疫 `REMOVE_COOLDOWN`** 的 dict（键 = instrument，值 = `(Direction.NONE, until_ts)`），因此即便全局冷却被关闭，TP/SL 也一定拿到冷却窗口。
- **计时基准**：以成交的 `closeTime` 起算（而非本轮运行时间），过期成交（`now - close_time > hours`）直接跳过，避免补写历史成交。
- **默认时长**：`SHORT_EXIT_COOLDOWN_HOURS=2`（小时，`0` 关闭）；与 TIME_EXPIRY 的 `POST_EXIT_LOCK_HOURS=4` 相互独立。
- **持久化**：写入后立即 `save_post_exit_lock()`，即使本轮提前退出也不丢失。
- **仅 TP / SL**：其它 `ACTIVE` 类型（含 TIME_EXPIRY 走既有 4h 锁、DIRECTION_FLIP/REBALANCE 不锁）不经过此路径。

启动日志会打印当前生效值：
```
❄️  EXIT COOLDOWN: forced-time-exit=4.0h | TP/SL short cooldown=2.0h (ON)
```

### 修改点位置（`fx_trade_bot_v685.py`）

| 位置 | 内容 |
|---|---|
| L307–322 | 新增锁定配置 `POST_EXIT_LOCK_HOURS`（默认 `4`）/ `POST_EXIT_LOCK_FILE`（含证据注释） |
| L1970–2020 | 锁定状态加载 + `is_post_exit_locked` / `set_post_exit_lock` / `save_post_exit_lock` 三个 helper |
| L2628–2655 | `_early_close_wrap`：TIME_EXPIRY 成功时布防；成功平仓即记 `closed_this_run`（P0-2） |
| L3078–3100 | `close_wrap`：TIME_EXPIRY 成功时布防；成功平仓即记 `closed_this_run`（P0-2） |
| L2428–2434（修复 D） | `main()` 入口建立进程内集合 `closed_this_run = set()` |
| L3403–3434 | 入场门控：`is_in_cooldown` → `is_post_exit_locked` → `closed_this_run` 三道 SKIP |
| L3338–3348 | `_pending_flips` 声明（翻转平仓延迟化） |
| L4032–4036 | 反手候选通过全部门控后才登记 `_pending_flips` |
| L4173–4189 | 执行阶段：原子化「先平旧仓（失败则放弃翻转、保留原仓）→ 下反手单」 |
| L4242–4245（修复 D） | FLIP 原子平仓成功后登记 `closed_this_run` |
| L2659 / L4352 | 两处运行出口持久化 `save_post_exit_lock()` |
| L329–330（修复 C） | 新增短期冷却配置 `SHORT_EXIT_COOLDOWN_HOURS`（默认 `2`） |
| L1782–1784（修复 C） | 启动日志打印两条冷却生效值 |
| L3183–3193（修复 C） | 调用 `record_cooldown_from_closed_trades(... short_cooldown_state=post_exit_lock, short_cooldown_hours=SHORT_EXIT_COOLDOWN_HOURS)` 并立即 `save_post_exit_lock()` |

### 新增测试

- `tests/test_post_exit_lock.py`：
  - 功能：锁定记录的持久化往返（`Direction.NONE` + `until_ts`）、过期条目在加载时被丢弃、缺失文件返回空；
  - 走线（AST）：两条 TIME_EXPIRY 平仓路径均布防、入场门控确实读取锁、运行结束时持久化、锁默认时长为正且可由环境变量覆盖；
  - 走线（AST · 修复 D）：两条平仓路径均登记 `closed_this_run`、`closed_this_run` 被初始化且入场门控确实读取。
- `tests/test_short_exit_cooldown.py`（修复 C）：
  - 功能：在 `REMOVE_COOLDOWN=True` 下，SL / TP 成交仍写入短期锁，`OTHER` 不写，过期成交跳过，过期时间以 `closeTime` 起算；
  - 走线（AST）：utils 暴露 `short_cooldown_state` / `short_cooldown_hours`、bot 调用点传参、`SHORT_EXIT_COOLDOWN_HOURS` 默认 > 0。

---

## 四、验收结果

| 项目 | 命令 | 结果 |
|---|---|---|
| 语法编译 | `python -m py_compile fx_trade_bot_v685.py fx_trade_bot_utils_v1.py` | `COMPILE_OK` |
| 定向测试 | `pytest tests/test_short_exit_cooldown.py tests/test_post_exit_lock.py tests/test_cooldown_tp.py -q` | **25 passed**（本轮，含修复 C + D） |

说明：仓库内的 `tests/e2e_tp_cooldown.py` 需要向 practice 账户真实下单，在运行时刻（2026-12-25 圣诞假）市场休市，于用例收集阶段以 `MARKET_HALTED` 报错。此为该 e2e 用例的环境依赖问题，与本次改动无关，未在本轮纳入验收。

---

## 五、影响范围 / 生效方式 / 回滚

- **生效方式**：无需改配置，随代码部署即生效（LIVE / DEMO 共用同一程序，按 profile/env 生成各自的锁文件）。
- **行为变化**：
  - 强制时间出场（TIME_EXPIRY）后，该货币对默认冷却 **4 小时** 才允许重开；设 `POST_EXIT_LOCK_HOURS=<小时>` 调整（`0` 关闭）。
  - 券商侧 TP / SL 平仓后，该货币对默认冷却 **2 小时**；设 `SHORT_EXIT_COOLDOWN_HOURS=<小时>` 调整（`0` 关闭）。
  - 本轮内被平仓的品种，**当轮不再开仓**（`closed_this_run`，无需配置）。
- **回滚**：设 `POST_EXIT_LOCK_HOURS=0` / `SHORT_EXIT_COOLDOWN_HOURS=0` 即可即时停用对应锁，无需回退代码；DIRECTION-FLIP 原子化为纯逻辑收敛，无开关。
- **不受影响**：TP / SL / DIRECTION-FLIP / REBALANCE 的平仓判定逻辑不变；仅新增平仓后的「重入等待窗口」。

---

## 六、后续建议

1. 观察一周：核对 LIVE/DEMO 日志中 `TIME_EXIT` 之后是否不再出现同对的立刻 `OPEN`，以及 `⏭️ ... IN POST-EXIT LOCK` 是否按预期出现。
2. 复核 `MAX_HOLD_BARS=384` 的合理性——它覆盖了 config_profile 的 9999，是本次强制出场的主要来源；若 384 过短会推高被强平频率。
3. （可选）为 `max_hold` 这类强制出场增加指标报表，跟踪「因到期被平仓后 4h 内未再入场」的占比，用于校准锁定时长。

---

## 七、分段平仓（Scale-Out）近端分析

> 用户：「我一直认为分段平仓应该是有问题的。只分析最近的。」
> 分析窗口：**近 5 日（2026-12-20 ~ 12-24）** + 现行 `scale_out_state` 快照。TOKEN/权限问题按指示忽略。

### 7.1 结论（先说结果）

**分段平仓在近端事实上已失效——所有账户、所有 ladder、所有 rung 的触发次数为 0。** 而且这不是偶发，而是**结构性**的：ladder 的第一档（×1 rung）恰好落在「建仓时的整段 TP 距离」上，因此 scale-out 从设计上就只能在「已经到达原 TP」的位置才开始减仓——它并不是「提前分批落袋」，而是与原 TP 完全重合的冗余动作。再叠加 2026-12-19 的取 TP 改动后，×1 档被推到实际不可达的距离，于是彻底静默。

### 7.2 关键证据

**(1) 现行 `scale_out_state` 快照：0 档触发。** 6 个账户的 state 文件里，每条 ladder 的 `fired` 均为 `[]`——布防了，但一档都没触发。

| 账户 | ladders | 有任一档触发 | 累计触发档数 | tp0 范围(p) |
|---|---|---|---|---|
| 001-003-21515688-002 (LIVE) | 9 | 0 | 0 | 140–323 |
| 001-003-21515688-003 (LIVE) | 7 | 0 | 0 | 135–294 |
| 101-003-39389016-001 | 7 | 0 | 0 | 136–282 |
| 101-003-39389016-002 | 9 | 0 | 0 | 141–323 |
| 101-003-39389016-003 | 7 | 0 | 0 | 134–295 |
| 101-003-39389016-004 | 6 | 0 | 0 | 137–291 |

**(2) 近 5 日出场原因：TIME_EXPIRY 占 85%，TP 仅 1 笔。**

| exit_reason | 笔数 | 占比 | mean_pips | sum_pl | 持仓时长 median |
|---|---|---|---|---|---|
| `ACTIVE`（TIME_EXPIRY 等主动平仓） | 53 | 85.5% | −14.3 | −323.36 | **96.2h** |
| `SL` | 8 | 12.9% | −64.5 | −123.43 | 77.6h |
| `TP` | 1 | 1.6% | +59.7 | +14.93 | 92.4h |

- `ACTIVE` 中 **30/53 条持仓 ≥ 88h**（≈ `MAX_HOLD_BARS=384` × M15 0.25h = 96h）→ 绝大多数仓位**一路扛到强制到期**，既没碰到 scale-out 档位、也没碰到券商 TP。
- 对比更早窗口（12-05~12-16）：`SL`=39、`TP`=145、`ACTIVE`=90 → TP 曾大量触发。**TP 触发率从「11 天 145 笔」塌缩到「5 天 1 笔」**。

**(3) 日志侧佐证：`SCALE-OUT` 只见「armed」，不见「crosses band」。** 12-17 之前大量出现 `crosses band0 → reduce 50%`（旧版 ladder / 旧 tp0，~30–60p，易达）；12-19 之后全部只有 `🪜 SCALE-OUT ...: ladder armed entry=... tp0=134~295p`，再无一次减仓。

### 7.3 根因：×1 档 = 整段 TP 距离（设计冗余）+ 12-19 TP 距离 ATR 化（推到不可达）

**代码事实：**

- ladder 锚在 **建仓价**，第 k 档 = `entry ± k·tp0·pip`（`SCALE_OUT_LADDER_K=(1,2,4)`，每档 1/3）——见 [trading_core.py](file:///home/ubuntu/projects/ai_training_cnn/utils/trading_core.py#L606-L627) 的 `scale_out_targets`。
- 触发逻辑见 [fx_trade_bot_utils_v1.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils_v1.py#L1551-L1591)：价格穿越档位价才减仓，且第 k>1 档需前档已触发。
- **`tp0` 即「建仓时的整段止盈距离」**，故 **×1 档价 = 原 TP 价**。也就是说 scale-out 的第一档与「到达原 TP」是同一个点——它不是提前减仓，而是「到了原止盈价才减 1/3」。
- 改动 `bd06065`（2026-12-19）把 `tp0` 从固定值改为 **ATR 定尺**：`tp0 = clamp(20×ATR, floor 80p)`（[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py) 的 `evaluate_trend_and_tp`），并把**券商 TP 移到 ×4 档**（`tp_price = entry ± 4·tp0·pip`）。

**由此产生的两个后果：**

1. **×1 档被推远**：tp0 由旧的 ~30–60p 抬到 ~130–320p，×1 档随之抬高到近乎不可达 → 一档不触发。
2. **券商 TP（×4）彻底不可达**：×4 ≈ 540–1290p，远超持仓窗口内的合理波动 → 近 5 日 TP 只触发 1 笔。

**综合表现**：TP 系统（scale-out 各档 + 券商 TP）全线静默，仓位只能一路持有到 `TIME_EXPIRY`（96h）被强平，落点多在盈亏平衡线附近（mean −14.3p）。这正是用户感觉「分段平仓有问题」的直接来源——它在近端**一次都没起作用**。

### 7.4 判定

- **用户直觉成立**：分段平仓近端确实有问题，且是**设计层面的冗余 + 参数层面的不可达**叠加，而非偶发。
- 即便回到 12-19 之前（tp0 较小、×1 档可达），scale-out 的 ×1 档也与原 TP 重合，收益贡献有限——它更像「在原止盈价顺便分批」，而非独立的风险管理手段。
- **本质**：这是 **TP 几何（tp0 过大 + 券商 TP=×4）** 的问题，scale-out 只是它的可见症状。冷却锁能压住「平仓后立即重开」的往返，但压不住「根本到不了止盈、全靠到期强平」这一更根本的现象。

### 7.5 建议（供决策，本轮不擅自改动）

| 方向 | 具体做法 | 说明 |
|---|---|---|
| A. 重定 ×1 档锚点 | 让第 1 档用 **小于 tp0 的比例**（如 `0.3~0.5×tp0`），使 scale-out 真正「提前分批」 | 需同时保证 ×1 档 > SL 距离，避免刚走一点就减仓 |
| B. 收回券商 TP 倍数 | 券商 TP 由 `×4` 回落到 `×2` 或 `×1`，与 ladder 末档对齐 | ×4 在当前波动下不可达，等于没有止盈 |
| C. 复核 `tp0` 定尺 | 评估 `TP_ATR_MULT=20` / `TP_MIN_PIPS=80` 是否偏大；与 `MAX_HOLD_BARS=384` 联立看「持仓窗口内可达性」 | 直接决定 TP 是否可达 |
| D. 观测指标 | 增加「scale-out 触发率 / TP 触发率 / TIME_EXPIRY 占比」周报 | 用于校准 A/B/C |

> 上述 A–D 均需用户确认后再动手；本轮仅完成「冷却 enable + scale-out 近端分析」。
