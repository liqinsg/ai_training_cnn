# Scale-Out Stage C 运行方案（DEMO 单 profile 开闸观察）

> 状态：**已开闸（2026-12-18）**。开闸范围 = `-p 2` 的 **DEMO + LIVE 两行**（Owner 指定：不作 demo/live 区分）。
> 前置：Stage A / Stage B 已完成（分支 `v2026d18`，HEAD `f4a1b63`）。
> 依据：`docs/SCALE_OUT_DEV_PLAN_20261218.md` §5 Stage C / §7 验收 / §8 回滚。
> 设计：`docs/SCALE_OUT_REDESIGN_20261218.md`（未改动）。
> 开关：`run.env: SCALE_OUT_ENABLED=0`（全局仍关）；生效靠 `-p 2` cron 行**内联** `SCALE_OUT_ENABLED=1`
> （已验证内联优先于 `run.env`，见 §2 Step 4）。

---

## 0. 目标

在**单个 DEMO profile** 上打开 `SCALE_OUT_ENABLED`，实跑观察 N 天，核对：
档位公式、每轮一档、递进、永不归零、无全平。判据全绿后，**另行授权**再评估 LIVE 放行。

---

## 1. 必须先读的三条硬约束

1. **禁止全局改 `run.env` 打开开关。**
   LIVE 的 cron 与 DEMO 共用同一份 `run.env`（见 crontab：`--live -p 2/p3` 与 DEMO 行都在 `$HOME/projects/ai_training_cnn`）。
   若把 `run.env: SCALE_OUT_ENABLED` 置 1，**会同时作用于 LIVE 账户**（且 LIVE 地板=1u）。
   ✅ 安全做法：**仅在目标 DEMO profile 的 cron 命令行内联**注入 `SCALE_OUT_ENABLED=1`。
   依据：[config_oanda.py#L56-L57](file:///home/ubuntu/projects/ai_training_cnn/config_oanda.py#L56-L57) `load_dotenv(..., override=False)` → 已存在的环境变量优先于 `run.env`，故只对该次运行生效。

2. **dry-run 下观察不到 scale-out。**
   触发段被 `if _scale_out_on and not self.dry_run:` 门控（[fx_trade_bot_utils_v1.py#L1496](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils_v1.py#L1496)）——
   `DRY_RUN=true` 时整段跳过，**连 🪜 日志都不会打**。
   故"先 dry-run 观察"**不可行**；观察须 `DRY_RUN=false`（DEMO 上真发 `REDUCE_ONLY` 减仓单）。
   现状 `run.env: DRY_RUN=false`，DEMO 行不带 `--dry-run` → 已是真发单。

3. **地板随账户**：DEMO `MIN_LOT=1000` → `scale_out_min_lot=1000`（残仓恒 ≥1000）；LIVE `=1`。
   依据：[fx_trade_bot_v685.py#L1575-L1576](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1575-L1576)。

> 附带：保持 `OPT_PYRAMID_ENABLED` 关闭（默认即 False），避免把"补仓 × 梯形"组合变量带进来。

---

## 2. 开闸步骤

**Step 1 — 选目标 profile。**
建议 **`-p 2`（PF-B Balanced, DEMO）**：该行已有独立日志 `logs/bot_fcv2_p2.log`，便于观察。
**Step 2 — 只改目标 DEMO 那一行 cron**，在 `jitter-run.sh` 前内联注入开关（与既有 `FX_BOT_MODEL_STEM=...` 同款写法）：

```cron
*/15 * * * 1-5 cd $HOME/projects/ai_training_cnn && SCALE_OUT_ENABLED=1 FX_BOT_MODEL_STEM=models_fcv2/trade_model_xgb OPT_USE_FEATURE_CONTRACT_V2=1 OPT_USE_PROB_SIZING=1 /usr/local/bin/jitter-run.sh -m 2 -- /home/ubuntu/miniconda3/envs/ai-sprint/bin/python fx_trade_bot_v685.py -p 2 >> logs/bot_fcv2_p2.log 2>&1
```

（**其余行一律不动**；尤其 `--live` 行保持无此变量。）
**Step 3 — 确认闸门**：该 run 的启动日志应为 `🚦 EXECUTION GATE: DRY_RUN=False`。
**Step 4 — 等待信号**：一旦有自有持仓，`logs/scale_out_state_<DEMO账号>.json` 出现即证明梯子已 arm。

> 可选观测增强（非必需）：当前**无**"scale-out 已启用"启动横幅；如需要，可在构造 `DynamicPositionManager` 处加一行 ON/OFF 日志，便于确认内联变量生效。此为可选代码改动，未实施。

---

## 3. 观察口径与判据（对照 DEV_PLAN §7）

**取日志**
```bash
grep '🪜 SCALE-OUT' logs/bot_fcv2_p2.log
```

| # | 判据 | 核对方法 |
|---|---|---|
| 1 | 档位 = `entry ± k·tp0·pip`，恒在盈利侧 | `ladder armed entry=.. tp0=..` 与 `crosses band{k}=..` 对齐（多头 +、空头 −） |
| 2 | 单轮内不出现多档连触 | 同一 `tid` 在同一次运行（同一时间戳区段）内，`crosses band` 至多一条 |
| 3 | rung 递进 0→1→2 | `fired` 顺序单调；不出现跨级触发 |
| 4 | 残仓恒 ≥ MIN_LOT(1000)，绝不为 0 | `reduce ..u of ..u left` 的剩余恒 ≥1000；`at floor` 为正常收尾 |
| 5 | 减仓走 REDUCE_ONLY，残仓 SL/TP 不变 | scale-out 不改 SL/TP；日志无由此产生的 full close |
| 6 | state 可恢复、`fired` 单调、有文件锁 | `cat logs/scale_out_state_<DEMO账号>.json`；确认 `fired` 递增、`floor=1000` |
| 7 | 无"平完即重开"循环 | 无 scale-out 触发的 full close（F5 前提已由 D5 消除） |

**建议统计门槛（进入 LIVE 决策前）**：至少 **3 笔**自有持仓完整走完梯形（其中 ≥1 次到达地板），**或**累计 **≥10 次** `crosses band` 触发，且**零违规**。

---

## 4. 观察期

建议 **5 个交易日**（约一周，覆盖 cron 的周一~周五）。**具体 N 由 Owner 指定。**

---

## 5. 回滚

- 移除该 cron 行的 `SCALE_OUT_ENABLED=1`（下一轮 cron 即回到关闭态，无需重启）。
- `run.env` 本就保持 `SCALE_OUT_ENABLED=0`。
- 可选清理 `logs/scale_out_state_<DEMO账号>.json`（无副作用）。

---

## 6. 放行 LIVE（独立决策，需另行授权）

1. DEMO 判据全绿；
2. 走既有"**备份 → 对齐 → 等待授权 → 切换**"流程；
3. 才考虑在 LIVE 行注入 `SCALE_OUT_ENABLED=1`（LIVE 地板=1u）。

---

## 7. 待 Owner 确认

- **C-1**：目标 profile —— 建议 `-p 2`（DEMO）。
- **C-2**：观察期 N —— 建议 5 个交易日。
- **C-3**：是否现在就把 `SCALE_OUT_ENABLED=1` 内联进目标 DEMO cron 行（执行开闸）。
