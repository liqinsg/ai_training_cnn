# 今日工作总结 — 2026-12-16

> 范围：`ai_training_cnn`（FX 交易机器人）+ `DeepLogTrace`（离线复盘工程）
> 性质：当日工作留痕；含变更清单、证据与后续观察点。

---

## 0. 概览

今日两条主线：

1. **交易机器人参数治理与实盘接线**：把并发持仓上限 `MAX_OPEN` 接入 `run.env` 覆盖链并加注释；确认 `MAX_OPEN=10` 生效；定稿"保持 384 天持仓 + 靠 C1 换仓"；为账户 **-003** 挂上 live cron（此前无任何 cron，故长期不开新仓）。
2. **DeepLogTrace 评审规划**：产出「审核 · 设计 · 进阶迭代」提案文档。

---

## 1. 交易机器人 `ai_training_cnn`

### 1.1 `MAX_OPEN` 接入参数覆盖链（代码 + 配置）

- **问题**：原 `MAX_OPEN = P["MAX_OPEN"]` 直接取 profile 字典，**既不过 `cfg_bot()` 也无 `os.getenv`** → 写在 `run.env` 会被静默忽略。
- **变更**：接入解析链，优先级 **CLI > run.env `MAX_OPEN` > config profile > 代码默认**，并打印来源。
  - 落点：`fx_trade_bot_v685.py`（仿 `MIN_GAP` 写法）。
- **配置**：`run.env`
  - 头部键清单新增 `MAX_OPEN` 条目；
  - 新增 `3b)` 注释块，写明优先级、语义区分（≠ 单轮 `MAX_ENTRIES`）、现状与动态微调；
  - 值由用户手工设为 **`MAX_OPEN=10`**。

### 1.2 `MAX_OPEN=10` 生效验证（实证）

- 日志 `logs/bot_fcv2_p2_livelog10`：
  - 14:30 / 14:45 仍为 `MAX_OPEN=6`；
  - **15:00 起**变为 `📐 MAX_OPEN: 10 (source: run.env [MAX_OPEN])`。

### 1.3 C1 / C2 机制（已完成并验证）

- **C1 跨对轮换（Evict-Weakest）**：`MAX_OPEN` 占满时，未持仓候选 `FINAL ≥ 最弱持仓 FINAL + Δ(25)` 且持有 ≥8 bars 且非深亏 → `close_wrap(reason_code="REBALANCE")` 释放 1 槽位，每轮最多 1 次。
- **C2 持仓老化**：`MAX_HOLD_BARS=384`（15m×384≈96h≈4 天）→ `TIME_EXPIRY` 全平。
- 相关配置（`run.env`）：`ROTATION_ENABLED=1` / `ROTATION_DELTA=25` / `ROTATION_MIN_HOLD_BARS=8` / `ROTATION_DEEP_LOSS_ATR=1.5` / `MAX_HOLD_BARS=384`。
- 验证：`py_compile fx_trade_bot_v685.py fx_trade_bot_utils_v1.py` → **PY_COMPILE_OK**；`run.env` 5 个键均正确载入。

### 1.4 决策：保持 384，靠 C1 换仓（不开刀 C2）

- 论证：除旧换新是 **C1 的职责**（有候选配对）；C2 无候选、会误伤慢趋势仓、增加点差损耗；`MAX_OPEN` 6→10 是**增加**缓冲，强制腾位紧迫性下降。
- 结论：**保持 `MAX_HOLD_BARS=384`，由 C1 负责换仓。**

### 1.5 账户 **-003** 接入 live cron（此前无 cron）

- **根因**：本机 crontab 只有 **LIVE -002** 挂了 cron，**LIVE -001/-003/-004 无任何 cron** → -003 从不主动开仓，仅遗留 2 笔无主仓（EUR_JPY SHORT #1693、AUD_USD SHORT #1721）被券商 SL/TP 管着。
- **决策 p3 还是 p4**：用 **`-p 3 --live`**。因为账户映射写死在 profile：
  - `-p 3 --live` → `001-003-21515688-003` ✅
  - `-p 4 --live` → `001-003-21515688-004` ❌（接错账户）
- **新增 crontab 行（第 10 行）**：

```
*/15 * * * 1-5 cd $HOME/projects/ai_training_cnn && FX_BOT_MODEL_STEM=models_fcv2/trade_model_xgb OPT_USE_FEATURE_CONTRACT_V2=1 OPT_USE_PROB_SIZING=1 /usr/local/bin/jitter-run.sh -m 3 -- /home/ubuntu/miniconda3/envs/ai-sprint/bin/python fx_trade_bot_v685.py --live -p 3 --lots 20 >> logs/bot_fcv2_p3_livelog10 2>&1
```

- 说明：复刻既有 live `-p 2` 格式，`--lots 20` 与 `run.env` `LIVE_LOT_SIZE=20` 一致；未做额外处理，让机器人自然接管。
- 备份：`/tmp/cron_backup_20261216_151016.txt`（回滚：`crontab <该文件>`）。
- 生效验证：`resolve_account_id(3, True)` → `001-003-21515688-003`；`resolve_account_id(4, True)` → `...-004`。

### 1.6 p3 vs p4 参数对比结论

- **结构/开关层面几乎相同**：`MAX_OPEN`、`TOP_N`、`MIN_GAP`、`MIN_SLOPE`、`D_GATE_*`、`TREND_G_*`、`TP_MULTIPLIER` 全一致。
- **实质差异仅两处**：
  1. **`MIN_CONVICTION`：p3=55.0 vs p4=42.0**（p3 更挑剔、开仓更少）；
  2. **打分口径**：p3 偏技术面 **RSI+ADX**（0.20+0.17）；p4 偏 **ML+趋势+MC**（0.20+0.15+0.10）。
- 结论：`-003` 维持 `-p 3`；若强行在 `-003` 上跑 p4 口径需 `-a 3` 账户覆盖，属额外处理，与"让它自然跑"冲突，故不做。

---

## 2. `DeepLogTrace` 评审规划

- 产出提案文档：`DeepLogTrace/docs/audit_design_iteration_plan_20261216.md`。
- 内容三层：
  - **审核**：以 HEAD `6398030` 为准，发现 A-1 文档与 HEAD 脱节、A-2 基线数字漂移（711/712）、A-3 口径错位（行级累加 vs 唯一交易）、A-4 `architecture.md`/`usage.md` 空白且 A 主线架构无文档等；
  - **设计**：补 A 线架构草案 + 新增基线/口径注册表 `config/baseline.json`，文档数字改为引用、由 `--check` 断言"文档==产物"；
  - **进阶迭代**：I0 收口 → I1 流水线常态化 ∥ I2 深化归因（因子 S/R/G/A/X/M、执行质量、含 -003 live 的全 profile 对比）→ I3 服务化加固 → I4 智能化（维持冻结门槛）。
- 状态：**仅提案，待讨论**（含 5 个待 Owner 拍板的决策点 DB1–DB5）。

---

## 3. 今日变更清单

| 文件 / 对象 | 变更 |
| --- | --- |
| `fx_trade_bot_v685.py` | `MAX_OPEN` 接入参数覆盖链（CLI > run.env > profile > 默认）+ 来源日志 |
| `run.env` | 头部键清单补 `MAX_OPEN`；新增 `3b)` 注释块；`MAX_OPEN=10`；`MAX_HOLD_BARS=384`、4×`ROTATION_*` |
| `fx_trade_bot_utils_v1.py` | （C1 支撑）`has_open_trade_with_tags` 返回体新增 `open_time` |
| 系统 crontab | 新增第 10 行：`--live -p 3`（账户 -003），日志 `logs/bot_fcv2_p3_livelog10` |
| `DeepLogTrace/docs/` | 新增 `audit_design_iteration_plan_20261216.md` |

---

## 4. 验证与证据

- `py_compile`：`fx_trade_bot_v685.py`、`fx_trade_bot_utils_v1.py` → OK。
- `run.env` 5 键载入正确；`MAX_OPEN` 来源日志 15:00 起确认为 `run.env [MAX_OPEN]`。
- crontab 变更前后 `diff` 仅新增 1 行；已备份。
- 账户解析：`-p 3 --live` → `-003`，`-p 4 --live` → `-004`。

---

## 5. 后续观察点 / 待办

- **观察 -003**：`logs/bot_fcv2_p3_livelog10` 应出现 `🔑 Account: Profile内置 → 001-003-21515688-003 [LIVE]`、`📐 MAX_OPEN: 10 (source: run.env [MAX_OPEN])`、`⏰ MAX_HOLD_BARS: 384`；确认遗留 2 笔仓被纳入管理。
- **观察 MAX_OPEN 6→10**：槽位占用、C1 实际换仓次数与被换出仓盈亏。
- **注意**：-003 为**真实资金**账户，接入后即实盘开/平仓；如需先观察可回滚备份 crontab。
- **DeepLogTrace**：待 Owner 就 DB1–DB5 决策后再启动 I0。

> 后续另有"**离线分析项目（成交与信号归因）**"方向已确认（数据源：OANDA transactions / bot 日志 / 本地产物 / 历史 K 线；产出：周期性流水线），待另行讨论。
