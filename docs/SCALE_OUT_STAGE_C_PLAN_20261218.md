# Scale-Out Stage C 运行方案（全 profile 全局开闸观察）

> 状态：**已开闸（2026-12-18）**。开闸方式 = `run.env: SCALE_OUT_ENABLED=1`（**全局**），
> 对**全部 profile 的所有运行**同时生效（DEMO：p1~p4；LIVE：p2、p3），
> Owner 指定：不作 demo/live、不作 profile 区分。
> 前置：Stage A / Stage B 已完成（分支 `v2026d18`）。
> 依据：`docs/SCALE_OUT_DEV_PLAN_20261218.md` §5 Stage C / §7 验收 / §8 回滚。
> 设计：`docs/SCALE_OUT_REDESIGN_20261218.md`（未改动）。
>
> **来源说明**：本文 §3/§6 的 profile 与 LIVE 范围以**线上 `crontab -l`（2026-12-18）**为准。
> 仓库内 `crontab` / `crontab.txt` / `crontab.20261022` / `crontab.20261125` 均为**历史快照**，不代表线上，勿作依据。
> 线上现状：LIVE 行仅 p2（`--lots 20`）与 p3（`--lots 20`）；p1、p4 无 LIVE 行。

---

## 0. 目标

一次性对**所有 profile 同时打开** `SCALE_OUT_ENABLED`（经 `run.env` 全局开关），实跑观察 N 天，核对：
档位公式、每轮一档、递进、永不归零、无全平。

---

## 1. 须知要点

1. **本开关经 `run.env` 全局生效。**
   `run.env` 为全部 profile 共用（所有 cron 行都在 `$HOME/projects/ai_training_cnn` 下运行），
   故置 1 后**同时作用于 p1~p4 的 DEMO 与 LIVE**。这是 Owner 2026-12-18 的明确决定（不再按 profile 区分）。
   回滚只需把 `run.env` 那一行改回 0，**无需改 crontab**。
   依据：[config_oanda.py#L56-L57](file:///home/ubuntu/projects/ai_training_cnn/config_oanda.py#L56-L57) `load_dotenv(..., override=False)`。

2. **dry-run 下观察不到 scale-out。**
   触发段被 `if _scale_out_on and not self.dry_run:` 门控（[fx_trade_bot_utils_v1.py#L1496](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils_v1.py#L1496)）——
   `DRY_RUN=true` 时整段跳过，**连 🪜 日志都不会打**。
   故"先 dry-run 观察"**不可行**；观察须 `DRY_RUN=false`（真发 `REDUCE_ONLY` 减仓单）。
   现状 `run.env: DRY_RUN=false`，各 cron 行不带 `--dry-run` → 已是真发单。

3. **地板随账户**：DEMO `MIN_LOT=1000` → `scale_out_min_lot=1000`（残仓恒 ≥1000）；LIVE `=1`。
   依据：[fx_trade_bot_v685.py#L1575-L1576](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1575-L1576)。

> 附带：保持 `PYRAMID_ENABLED` 关闭（默认即 False），避免把"补仓 × 梯形"组合变量带进来。

---

## 2. 开闸记录（已执行）

**方式**：在 `run.env` 全局置 `SCALE_OUT_ENABLED=1`（§8）。

```env
SCALE_OUT_ENABLED=1
```

- 该开关随 `config_oanda.py` 的 dotenv 载入，作用于**所有** profile 的每次运行。
- 原先为 `-p 2`（DEMO + LIVE）逐行内联的 `SCALE_OUT_ENABLED=1` 已**移除**（crontab 已还原为无内联），
  现以 `run.env` 为唯一来源，避免双份配置漂移。
- 实证：无任何内联时，`config_oanda` 载入后 `os.environ['SCALE_OUT_ENABLED'] == '1'`。

**确认闸门**：各 run 的启动日志应为 `🚦 EXECUTION GATE: DRY_RUN=False`。
**等待信号**：一旦有自有持仓，`logs/scale_out_state_<账号>.json` 出现即证明梯子已 arm。

> 可选观测增强（非必需）：当前**无**"scale-out 已启用"启动横幅；如需要，可在构造 `DynamicPositionManager` 处加一行 ON/OFF 日志。此为可选代码改动，未实施。

---

## 3. 观察口径与判据（对照 DEV_PLAN §7）

**取日志**（按 profile 的 DEMO / LIVE 日志分别 grep）
```bash
grep '🪜 SCALE-OUT' logs/bot_fcv2_p2.log      # p2 DEMO
grep '🪜 SCALE-OUT' logs/bot_fcv2_p2_livelog10  # p2 LIVE
# 其余：bot_fcv2_p1.log / bot_fcv2_p3.log / bot_fcv2_p3_livelog10 / bot_fcv2_p4.log
```

| # | 判据 | 核对方法 |
|---|---|---|
| 1 | 档位 = `entry ± k·tp0·pip`，恒在盈利侧 | `ladder armed entry=.. tp0=..` 与 `crosses band{k}=..` 对齐（多头 +、空头 −） |
| 2 | 单轮内不出现多档连触 | 同一 `tid` 在同一次运行（同一时间戳区段）内，`crosses band` 至多一条 |
| 3 | rung 递进 0→1→2 | `fired` 顺序单调；不出现跨级触发 |
| 4 | 残仓恒 ≥ MIN_LOT（DEMO 1000 / LIVE 1），绝不为 0 | `reduce ..u of ..u left` 的剩余恒 ≥ 地板；`at floor` 为正常收尾 |
| 5 | 减仓走 REDUCE_ONLY，残仓 SL/TP 不变 | scale-out 不改 SL/TP；日志无由此产生的 full close |
| 6 | state 可恢复、`fired` 单调、有文件锁 | `cat logs/scale_out_state_<账号>.json`；确认 `fired` 递增、`floor` 正确 |
| 7 | 无"平完即重开"循环 | 无 scale-out 触发的 full close（F5 前提已由 D5 消除） |

**建议统计门槛**：至少 **3 笔**自有持仓完整走完梯形（其中 ≥1 次到达地板），**或**累计 **≥10 次** `crosses band` 触发，且**零违规**。

---

## 4. 观察期

建议 **5 个交易日**（约一周，覆盖 cron 的周一~周五）。**具体 N 由 Owner 指定。**

---

## 5. 回滚

- 把 `run.env` 的 `SCALE_OUT_ENABLED=1` 改回 `0`（下一轮 cron 即回到关闭态，无需重启、无需改 crontab）。
- 可选清理 `logs/scale_out_state_<账号>.json`（无副作用）。

---

## 6. 全 profile 影响说明

因开关全局生效，**LIVE（p2/p3 的 `--live` 行）亦同步进入 scale-out 实盘生效**（LIVE 地板=1u）。
这是 Owner 2026-12-18 的决定。如需收窄范围（例如仅 DEMO），可改回"`run.env` 置 0 + 目标 cron 行内联"。

---

## 7. 已定案

- **C-1 / C-2**：目标与观察期按 Owner 决定执行（观察期见 §4，取 5 个交易日）。
- **C-3**：开闸方式 —— 已由 Owner 定为 **`run.env` 全局开启（全 profile）**，已执行（见 §2）。
