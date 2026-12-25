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

---

## 八、DIRECTION_FLIP / QUICK-FLIP「裸空」修复（2026-12-25 · 本轮新增）

> 背景：审查反馈指出——修复 B 里所谓「原子化」并不成立：**平旧仓**与**开反手单**是两个独立的 OANDA 请求，中间仍会经过 `MAX_ENTRIES` / `MAX_OPEN` 等本地门控，且下单本身可能失败。任一环节失败都会把账户留在**空仓**（裸空）。本轮专门收敛这一失败窗口。

### 8.1 修改文件

| 文件 | 变更 |
|---|---|
| `fx_trade_bot_v685.py` | 新增 3 个模块级 helper；重构 Step-7 执行循环（预门控 + 失败恢复接线）；去「atomic」误导注释 |
| `tests/test_flip_atomic.py` | 新增，18 用例（行为断言 + 走线断言） |

**未改动**：`MAX_HOLD_BARS`、同向重入策略、SL/TP 参数、`config_profile.json`、其它交易策略（已用 `git diff` 逐 hunk 核对，无无关改动）。

### 8.2 新增代码

- **`_flip_exec_plan(...)`**：**平仓之前**统一评估所有本地可判定门控，返回 `("SKIP"|"FLIP"|"OPEN", reason)`：
  - `already_executed`（本轮已选过）→ SKIP；
  - 无 flip 却已持自有仓（重复）→ SKIP；
  - `MAX_OPEN`：反手按「一进一出」算槽位（`_slots = open_pos_count - 1`），满仓也能反手，但**普通新开**会被拦；
  - `MAX_ENTRIES`：本轮额度用尽 → SKIP。
- **`_flip_recovery_plan(trade)`**：从原持仓快照生成恢复 spec `{direction, units, sl, tp, trade_id}`；side 映射 `LONG/BUY→BUY`、`SHORT/SELL→SELL`，units 取绝对值；快照不全 → `None`。
- **`_attempt_flip_recovery(spec, get_position_fn, open_fn)`**：反手失败后尝试恢复原仓；**永不抛异常**；返回 `("RESTORED"|"SKIPPED_STILL_OPEN"|"FAILED", detail)`；若仓位仍在（例如休市 no-op 平仓）则不动，避免重复开仓。

### 8.3 保护的失败路径（逐条）

| # | 失败路径 | 处理 |
|---|---|---|
| 1 | 本轮无开仓额度 / 已执行 / 重复 | `_flip_exec_plan` 返回 SKIP → **不 close**，打印 `🔁 FLIP-KEPT`，原仓保留 |
| 2 | 平旧仓失败 | `if not close_wrap(...): continue` → **不下反手单**，保留原仓 |
| 3 | 反手单 `REDUCED`（未真正建立） | 调 `_flip_recover` → 按原方向/units/SL/TP 恢复 |
| 4 | 反手单 `ORDER FAILED`（券商拒绝） | 同上恢复并校验结果 |
| 5 | 反手单抛异常 | 同上恢复并校验结果 |
| 6 | 恢复仍失败 | **高优先级** `🚨 FLIP-RECOVERY FAILED` 日志 + Telegram 告警，含品种 / 原 trade ID / 平仓结果 / 反手错误；提示「账号可能空仓，需人工核查」——不静默吞掉 |

### 8.4 是否能保证「真正的券商级原子反手」

**不能。** 经核实 OANDA 账户是**逐笔（per-trade）**模型，**不存在**「一次请求同时平旧仓 + 开反手仓」的原子接口。因此：

- 平仓与新开仓 = **两个独立 OANDA 请求**，两者之间永远存在**券商级失败窗口**（网络中断、进程被杀、两次请求之间账户状态变化等）。
- 本轮的修复只保证：**所有「本地可判定」的失败路径不再把账户留在空仓**（要求 1、2），并把**本地无法预先判定**的券商失败（要求 3）转为「恢复 + 响亮告警」，而不是静默裸空。
- 残余风险（无法用代码消除）：即「平仓成功、反手请求发出前进程终止」这一窄窗口。此窗口只能靠**监控/告警 + 人工**兜底，故在代码注释（`_flip_exec_plan` 上方）与本节明确说明，**不再宣称原子成交**。

### 8.5 `MAX_HOLD_BARS=384` 无条件到期平仓——评估提纲（本轮不改代码）

> 本轮按要求**未触碰** `MAX_HOLD_BARS`。以下是「到期平仓 / 续持 / 信号失效退出」三方案对比所需采集的日志指标与决策点，供后续单独评估。

**A. 需要补采/汇总的日志指标（按 pair × 平仓原因）**

| 指标 | 定义 | 用途 |
|---|---|---|
| `held_bars` 分布 | 每笔平仓时的持仓 bar 数 | 判断 384 是否为「绝大多数仓位的实际终点」 |
| `exit_reason` 占比 | `TIME_EXPIRY` / `SL` / `TP` / `DIRECTION_FLIP` / `SCORE_DROP` … | 当前 `TIME_EXPIRY≈85%`，证明到期是主出口 |
| `pl_at_exit` | 每笔平仓时的盈亏（pips / 金额） | 到期出场是否长期在盈亏平衡附近（当前 mean −14p） |
| `signal_at_expiry` | 到期那一刻的原方向信号是否仍成立（强度 / D 门控 / MC 对齐） | 区分「信号已失效该走」与「信号仍在却被强平」 |
| `post_exit_price_drift` | 平仓后 N 小时（如 4h / 24h）价格相对平仓价的漂移 | 量化「平了之后是继续涨还是回落」——直接检验强平是否吃亏 |
| `max_favorable / adverse excursion` | 持仓期内最大浮盈 / 浮亏 | 判断仓位是否本有机会触及 TP |
| `reentry_within_lock` | 平仓后被 4h 锁拦下的次数 | 校准 `POST_EXIT_LOCK_HOURS` |

**B. 策略决策点**

1. **到期时先判信号**：到期不等于离场——若 `signal_at_expiry` 仍成立且浮盈未恶化，应评估**续持**而非强平。
2. **续持上限**：若引入续持，需设「最多续 N 根 bar / 最多续 M 次」的硬上限，避免仓位无限期挂账。
3. **信号失效即离场**：以「原方向信号失效（强度反转 / D 门控翻转 / 与 MC 方向冲突）」作为主出场条件，替代纯时间触发。
4. **分段续持**：可考虑「到期时若信号仍在 → 半仓续持、半仓落袋」，与 scale-out 联合设计（见第七章 7.5）。
5. **与 4h 锁联动**：续持方案下 `POST_EXIT_LOCK_HOURS` 是否需要区分「主动续持」与「真正出场」两种语义。
6. **回测口径**：以近 5 日 / 近 2 周 `ACTIVE` 平仓样本做反事实回放，对比「到期即平」vs「到期看信号续持」的 pips 差。

**C. 本轮交付边界**：以上仅为**评估提纲**，不含任何代码改动；`MAX_HOLD_BARS` 与退出策略维持现状，待用户确认后再单独实施。

### 8.6 本轮验收

| 项目 | 命令 | 结果 |
|---|---|---|
| 语法编译 | `python -m py_compile fx_trade_bot_v685.py` | `COMPILE_OK` |
| 裸空定向 | `python -m pytest tests/test_flip_atomic.py -q` | **18 passed** |
| 冷锁定向 | `python -m pytest tests/test_flip_atomic.py tests/test_post_exit_lock.py tests/test_short_exit_cooldown.py -q` | **35 passed** |
| 全量对比 | `python -m pytest tests -q --ignore=tests/e2e --ignore=tests/integration --ignore=tests/test_risk_control.py` | **32 failed, 479 passed**（与改动前基线 32 failed / 463 passed 相比，失败数持平，通过 +16 = 新增用例） |

> 说明：全量中的 32 个失败为**仓库预存在**（config schema / data_guard / dry_run_gate 的 PricingInfo vs PositionDetails 等），与本次改动无关。实现过程中新增的 `open_oanda_order(..., dry_run=DRY_RUN_MODE)` 恢复调用一度使 `test_dry_run_gate.py::test_entry_call_wires_dry_run_mode` 失败（应传 `ast.Name`），已改回 `DRY_RUN_MODE` 修复。

---

## 九、`MAX_HOLD_BARS=384` 退出策略评估（数据版 · 不改代码）

> 数据源：`logs/exit_audit_*.jsonl`（券商 CLOSED 成交台账，含 `exit_reason / pips / realized_pl / open-close time`）。
> 窗口：近期 `12-20 ~ 12-24`（5 日，62 笔）对比基准 `12-05 ~ 12-16`（11 日，274 笔）。
> 口径说明：`exit_reason` 由券商平仓交易归类 —— `TP`（takeProfit 触发）/`SL`（stopLoss 触发）/ `ACTIVE`（其余一切主动平仓，**含 TIME_EXPIRY / DIRECTION_FLIP / SCORE_DROP / REBALANCE 等**，audit 本身不细分）。

### 9.1 关键事实：出场结构在 12-19 前后发生**反转**

| 窗口 | 笔数 | `TP` | `ACTIVE` | `SL` | `ACTIVE` 中位持仓 | `ACTIVE` 平均 pips |
|---|---|---|---|---|---|---|
| **近期 12-20~12-24** | 62 | **1 (1.6%)** | **53 (85.5%)** | 8 (12.9%) | **96.2h** | **−14.3** |
| 基准 12-05~12-16 | 274 | 145 (52.9%) | 90 (32.8%) | 39 (14.2%) | 1.5h | −2.3 |

- **TP 触发从「11 天 145 笔」塌到「5 天 1 笔」**；`ACTIVE`（到期主动平仓）成为**主出口（85.5%）**。
- 近期 `ACTIVE` **平均 −14.3 pips、中位持仓 96.2h** —— 恰为 `384 × 0.25h = 96h` 的墙。

### 9.2 证据：近期 `ACTIVE` 平仓的持仓时长**双峰**，主峰压在到期墙上

```
[  0,   6)h :  8   (快进快出：评分失效/反手等)
[  6,  24)h :  5
[ 24,  48)h :  3
[ 48,  72)h :  7
[ 72,  94)h :  0   ← 墙前“空档”，无人自然离场
[ 94, 100)h :  9   ┐
[100,1000)h : 21   ┘ 30/53 = 57% 顶到/越过 96h 墙
```

- **30/53（57%）** 的 `ACTIVE` 平仓发生在 ≥96h 处方 —— 即**绝大多数是「扛到强制到期」**，而非信号驱动。
- 墙前 `[72,94)h` 为**零**：说明仓位不是「接近目标后自然了结」，而是「一直不动、直到被时间打断」。
- `[100,∞)` 的 21 笔超 96h，主因是**周末休市**：384 根 M15 = 96 个**交易小时**，墙钟时间因闭市被拉长。→ 用墙钟评估 `MAX_HOLD_BARS` 会系统性高估持仓时长。

### 9.3 判定：问题不在 `384` 本身，而在「TP 不可达」

- `MAX_HOLD_BARS=384` 并未被改坏；它只是**在 TP 失效后被动成了唯一出口**。根因是 **12-19（`bd06065`）把 `tp0` 改为 `clamp(20×ATR, 80p)` 并把券商 TP 移到 ×4** 后，TP 距离被推到持仓窗口内**不可达**（详见第七章）。
- 量级佐证：M15 的 ATR 通常约 8–15 pips，384 根随机游走的期望绝对位移 ≈ `ATR·√384 ≈ 10×19.6 ≈ 196 pips`。而现行 `tp0` 中位约 186p、券商 TP（×4）≈ 540–1176p —— **`tp0` 已贴着「整段窗口可达性」的上沿，×4 更在其外**。→ 到期强平几乎是数学必然。
- **因此：先修 TP 几何（第十章 A/B/C），`TIME_EXPIRY` 占比应自然回落**；在此之前单独调 `MAX_HOLD_BARS` 只是治标。

### 9.4 三方案对比所需的**日志指标**（现状缺口）

| 指标 | 定义 | 现状 |
|---|---|---|
| `held_bars` 分布 | 平仓时的持仓 bar 数 | **可用**（由 open/close 推算） |
| `exit_reason` 占比 | 各出场原因 | **部分可用**：audit 只到 `ACTIVE`，需从日志细分 `TIME_EXPIRY / DIRECTION_FLIP / SCORE_DROP` |
| `pl_at_exit` | 平仓 pips / 金额 | **可用** |
| `signal_at_expiry` | 到期那一刻**原方向信号是否仍成立**（15m 共识 / D 门控 / MC 对齐） | **缺失，需补埋点** |
| `MFE / MAE` | 持仓期内最大有利 / 不利偏移 | **缺失，需补埋点**（决定「是否本可触及 TP」） |
| `post_exit_price_drift` | 平仓后 4h / 24h 价格相对平仓价的漂移 | **缺失，需补埋点**（量化「强平是否吃亏」） |
| `reentry_within_lock` | 平仓后被 4h 锁拦下次的计数 | 无（本轮新增锁可统计） |

### 9.5 策略决策点（供决策，本轮不改代码）

1. **到期前先判信号**：`TIME_EXPIRY` 应是**兜底**，不是主出口。到期时若 `signal_at_expiry` 仍成立，转入评估**续持**。
2. **续持需硬上限**：最多续 N 根 bar / M 次，避免无限挂账。
3. **信号失效退出优先**：以「原方向信号失效（强度反转 / D 门控翻转 / 与 MC 方向冲突）」作为**主出场条件**，替代纯时间触发。
4. **分段续持**：到期且信号仍在 → 半仓续持、半仓落袋（与 scale-out 联合设计）。
5. **以「交易小时」而非墙钟度量** `MAX_HOLD_BARS`，消除周末系统性偏差。
6. **反事实回放**：以近 5 日 `ACTIVE` 样本比「到期即平」vs「到期看信号续持」的 pips 差（需先补 `signal_at_expiry` 与 `post_exit_price_drift`）。

### 9.6 FAQ：为什么先补埋点再动 384？

当前 audit **没有** `signal_at_expiry` / `MFE-MAE` / `post_exit_drift` 三项，无法回答「到期时信号是否仍有效」「平仓是否吃亏」。在缺少这三项前调整 384，只能靠猜。**建议顺序：先修 TP 几何（十）→ 补三项埋点 → 用回放数据决定 384 与续持规则。**

---

## 十、Scale-Out A–D 处理建议（数据版 · 待确认）

> 复核第七章 7.5 的 A–D 四项，补充本轮实测数据。**均属 TP 几何 / 策略参数，需用户确认后再动手。**

### 10.1 实测复核

- **scale-out 触发率 = 0**：6 账户 45 条 ladder，`fired_rungs` 合计 **0**（第七章已述，本轮复测一致）。
- **`tp0`（来自 `scale_out_state`）：134–294 pips，中位约 186p**；券商 TP = ×4 → **536–1176 pips**。
- **×1 档 = `entry ± 1·tp0` = 原 TP 价** → scale-out 第 1 档与「到达原止盈」**重合**，不是提前分批（设计冗余）。
- 近 5 日 TP 仅 1 笔 → 与「×4 不可达」互相印证。

### 10.2 建议（含**具体取值**，供确认）

| 方向 | 具体做法 | 推荐取值 | 风险/约束 |
|---|---|---|---|
| **A. 重定 ×1 档锚点** | 第 1 档由 `1·tp0` 改为 **`k1·tp0`**（`SCALE_OUT_LADDER_K` 首位从 1 下调） | `k1 = 0.4`（≈ 75p 档） | 必须保证 **×1 档 > SL 距离**，否则刚走一点就减仓 |
| **B. 收回券商 TP 倍数** | 券商 TP 由 **×4 回落到 ×2**，与 ladder 末档（×2 或 ×3）对齐 | `tp_price = entry ± 2·tp0·pip` | 直接决定 TP 可达性；需与 `MAX_HOLD_BARS` 联立看 |
| **C. 复核 `tp0` 定尺** | 评估 `TP_ATR_MULT=20 / TP_MIN_PIPS=80` 是否偏大 | 建议试 `TP_ATR_MULT ∈ [8,12]` | 直接移动 TP/ladder 全部几何 |
| **D. 观测指标** | 周报：`scale-out 触发率 / TP 触发率 / TIME_EXPIRY 占比` | 复用 `exit_audit` + `scale_out_state` | 用于校准 A/B/C |

### 10.3 交付边界

本轮**未改任何策略代码/参数**。A/B/C 三项会直接改变建仓后的止盈几何与风险收益结构，需明确定向后再实施；D 为纯观测，可先行。

---

## 十一、TP 几何实施记录（A+B+C · 2026-12-25）

> **用户定向：「只改 TP（A+B+C，不动 SL）」。** 本节记录实际落地内容、验证结果与遗留风险。

### 11.1 改动清单（仅 TP 几何，SL 三项保持 150p 不动）

| 项 | 文件 | 改动 | 说明 |
|---|---|---|---|
| **C. tp0 定尺** | [run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env#L142-L143) | `TP_ATR_MULT 20→10`、`TP_MIN_PIPS 80→50` | 生效实参 |
| **C. tp0 定尺** | [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L61-L62) | 同两键 `20→10` / `80→50` | 仅 `global.risk_trade` 一处（非 profile_defaults/单 profile） |
| **C. 代码兜底** | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L759-L760) | `cfg_bot("TP_ATR_MULT", 10)` / `cfg_bot("TP_MIN_PIPS", 50)` | 最低优先级兜底值同步 |
| **A. ladder 锚点** | [utils/trading_core.py](file:///home/ubuntu/projects/ai_training_cnn/utils/trading_core.py#L606) | `SCALE_OUT_LADDER_K (1,2,4) → (0.5,1,2)` | 第 1 档由 `1·tp0` 提前到 `0.5·tp0` |
| **B. 券商 TP 倍数** | 同上（`max(SCALE_OUT_LADDER_K)`） | `×4 → ×2`（自动随 A 生效） | [fx_trade_bot_v685.py L4004](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4004) 无需改逻辑，仅注释 |
| 注释/日志同步 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py)、[config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L226)、[run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env#L139-L140) | `×1/×2/×4 → ×0.5/×1/×2`、`×4 → ×2` | 纯文案，不改行为 |
| 测试期望值 | [tests/test_scale_out_ladder.py](file:///home/ubuntu/projects/ai_training_cnn/tests/test_scale_out_ladder.py)、[tests/test_scale_out_manager.py](file:///home/ubuntu/projects/ai_training_cnn/tests/test_scale_out_manager.py) | 硬编码档位价随 K 更新 | 断言结构不变，仅参考价 |

`MAX_HOLD_BARS`、同向重入策略、`SCALE_OUT_FRACTIONS`（仍 1/3 各档）、SL 全部未动。

### 11.2 几何前后对比（tp0=30、entry=1.1000 为例）

| 档位 | 旧 K=(1,2,4) | 新 K=(0.5,1,2) |
|---|---|---|
| 第 1 档 | ×1 = +30.0p → 1.1030 | ×0.5 = +15.0p → 1.1015 |
| 第 2 档 | ×2 = +60.0p → 1.1060 | ×1 = +30.0p → 1.1030 |
| 第 3 档 | ×4 = +120.0p → 1.1120 | ×2 = +60.0p → 1.1060 |
| 券商 TP | ×4 = +120.0p | ×2 = +60.0p |

### 11.3 验证

```
$ python -m pytest tests/test_scale_out_ladder.py tests/test_scale_out_manager.py -q
45 passed in 2.32s

$ python -m pytest tests -q --ignore=tests/e2e --ignore=tests/integration --ignore=tests/test_risk_control.py
32 failed, 481 passed in 19.26s
```

- 全量 32 failed 与**改动前基线完全一致**（`git stash` 前后同为 32 failed / 481 passed），失败全部集中在 `test_unified_profiles / dry_run_gate / config_resolution` 等**既有**用例，与本次 TP 几何无关 → **无新增回归**。

### 11.4 遗留风险（须明确）

1. **×0.5 档可能 < SL 距离**：`tp0 = clamp(10×ATR, 50)`，ATR≈8–15p → `tp0≈80–150p` → **×0.5 档 ≈ 40–75p**，**显著小于 SL 地板 150p**。即第 1 批减仓的实际盈亏比 < 0.5（约 1:2 逆风）。**本轮按用户定向保留 SL 不动**，故该耦合尚未消除——若要封闭，需下调 SL 地板或抬高 `k1`。
2. **D 项（埋点/周报）未做**：`scale-out 触发率 / TP 触发率 / TIME_EXPIRY 占比` 观测尚未落地，A/B/C 的校准缺少数据闭环。
3. **券商级可达性待观察**：B 项把券商 TP 收回到 ×2（tp0≈80–150p → 160–300p），较旧 ×4 大幅接近持仓窗口可达区间，但**需实盘若干周验证 TP 触发率是否回升**。

