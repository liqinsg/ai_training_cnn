# A1 实施方案 —— 两个 bot 拆分 OANDA demo 账户（结构性根治）

| 项 | 值 |
|---|---|
| 日期 | 2026-12-30 |
| 状态 | **方案待 Owner 批准；未改任何代码/参数/cron** |
| 目标仓库 | `/home/ubuntu/projects/gemini_ai`（runner v3，独立于本仓库 `ai_training_cnn`） |
| 关联文档 | [`2026-12-30_zero_entry_diagnosis.md`](./entry_arbitration/2026-12-30_zero_entry_diagnosis.md)、[`2026-12-30_A2_external_side_fallback_review.md`](./entry_arbitration/2026-12-30_A2_external_side_fallback_review.md) |
| 性质 | 运维/配置级方案；本文件只做核查清单与步骤定义，具体代码改动以批准后的实施记录为准 |

---

## 1. 目标与非目标

**目标**：让 `scheduled_runner_v3.py`（GEMINIAIBOT_V3）使用与 v685 profile1 **不同的 demo 子账户**，从源头消除：

1. 外部仓无 v685 clientExtensions → S3 守卫 `unknown` 误拒（A2 已在代码层兜底，见评审记录）；
2. 两个 bot 的仓位叠加推高 `MAX_PER_CURRENCY=3` 币种桶（USD/JPY 计数饱和）；
3. 反堆叠警告 `INSTRUMENT has aggregate position but NO owned trade` 与账户层面的仓位不可见。

**非目标**：

- 不改 v685 策略参数（`run.env`、`config_profile.json`、阈值权重）；
- 不关闭 `CCY_DIR_GUARD`、不提高 `MAX_PER_CURRENCY`（B 方案另议）；
- 不迁移历史成交、不改 v685 p2/p3/p4 的账户归属；
- 不做 live 账户切换（本方案仅限 demo 子账户之间）。

## 2. 现状拓扑（已核实事实）

### 2.1 当前 cron（`crontab -l` 两条相关项）

```cron
# v685 profile1 → demo 001
*/15 * * * 1-5 cd $HOME/projects/ai_training_cnn && ... fx_trade_bot_v685.py -p 1 \
  >> logs/bot_fcv2_p1.log 2>&1

# runner v3 → 同一 demo 001
*/15 * * * 1-5 cd /home/ubuntu/projects/gemini_ai && ... scheduled_runner_v3.py -p 1 \
  --expect-account 101-003-39389016-001 >> logs/runner_v3_practice.log 2>&1
```

### 2.2 账户映射（`config_oanda.py` L70–76 / `.env`）

| 变量 | demo 账户 | 当前使用者 |
|---|---|---|
| `OANDA_ACCOUNT_ID_DEMO_1` | `101-003-39389016-001` | v685 p1 **+** runner v3（共用） |
| `OANDA_ACCOUNT_ID_DEMO_2` | `101-003-39389016-002` | v685 p2（demo 腿） |
| `..._3 / _4 / _5` | `...003 / 004 / 005` | p3 / p4 / 预留 |

> 注意：002 已被 v685 p2 demo 腿使用；runner 迁移前必须确认目标子账户不与现有腿冲突，或指定空闲子账户（必要时在 OANDA practice 后台新建子账户）。

### 2.3 已观测的干扰证据（12-30）

- 外部仓 tradeID **6756** `USD_JPY long units=1000`，client_ext `GEMINIAIBOT_V3::JPY-STRENGTH_USD_JPY_BUY_20261229_OVERRIDE_...`，首次出现 12-29 22:15 SGT；
- v685 日志 25+3 次 `INSTRUMENT has aggregate position but NO owned trade`（USD_JPY）；
- S3 审计（SGT 12-30，54 条）：`CCY_DIR_CONFLICT 29`、`CCY_BUCKET 23`、`PERSIST_BARS_NOT_MET 2`；
- 币种计数（含外部仓）：USD=4、JPY=4，超过 `MAX_PER_CURRENCY=3`。

## 3. 目标拓扑

```
demo 001 (101-...-001)  → v685 profile1（6 笔自有仓 + 后续由其全权管理）
demo 002/指定子账户      → runner v3（新仓独立记账、独立审计、独立 token 作用域验证）
其余 p2/p3/p4           → 保持现状，不随本方案改动
```

收益：

- v685 账本只含自有仓，`unknown` 集合在无外部仓时自然为空；
- 币种桶只统计本 bot 仓位，相关性敞口控制回到设计原值；
- 两 bot 日志、审计 jsonl、持仓快照互不串扰；
- 6756 这类跨 bot 堆叠警告消失。

代价/前置条件：

- 新子账户起始虚拟资金与保证金结构独立，runner 的手数/权益假设需复核；
- 需确认 practice token 对目标子账户有读/写权限；
- 旧外部仓 6756 的处置需单独决策（见 §5.4）。

## 4. 前置核查清单（在服务器执行，全部只读）

```bash
# 1) runner 账户解析与命令行参数位置
cd ~/projects/gemini_ai
grep -rnE "expect.account|expect_account|ACCOUNT_ID|account_id|003-39389016|practice|practice" \
  --include="*.py" . | head -40
python scheduled_runner_v3.py --help 2>&1 | head -40   # 确认是否支持 -a / --account / dry-run

# 2) 目标子账户现状（用现有 token 只读查询 OpenPositions / Accounts）
#    需先确认 runner 使用的 token 变量名，例如 OANDA_API_TOKEN / OANDA_API_TOKEN_DEMO
python - <<'PY'
# 伪步骤：对候选账户逐个 GET /v3/accounts/<id>，打印 status/balance/openTradeCount
# 不发送任何订单请求；仅 GET
PY

# 3) 状态/日志文件是否与 v685 共享路径
ls -la logs/ 2>/dev/null | head
find . -maxdepth 2 -name "*.json" -o -name "*.db" -o -name "*.sqlite*" | head -20

# 4) 当前 cron 原文与 runner 最近成功运行证据
crontab -l | grep scheduled_runner
tail -40 logs/runner_v3_practice.log

# 5) v685 侧当前账本快照（合并前基线）
cd ~/projects/ai_training_cnn
grep "OWNED POSITION" logs/bot_fcv2_p1.log | tail -10
python - <<'PY'
# 汇总 entry_arbitration_pf-a_trend-focused.jsonl 最近一天 reason 分布作为基线
PY
```

核查通过标准：

- [ ] runner 存在明确的账户覆盖入口（参数或环境变量），无需硬编码改写；
- [ ] 目标子账户空闲（无他腿持仓/任务绑定）或 Owner 已指定可共用；
- [ ] token 对目标账户 `GET /accounts` 与必要 `trades` 读权限可用；
- [ ] runner 状态文件（persist/cooldown/持仓缓存）按账户隔离或可安全重置；
- [ ] runner 手数逻辑不依赖 001 特定权益规模（否则需同步调整 sizing 参数）。

## 5. 实施步骤（批准后执行；每步可回退）

### 5.1 准备

1. 备份：`crontab -l > ~/crontab.bak.$(date +%Y%m%d_%H%M)`；记录 runner 配置文件哈希 `sha256sum`；
2. 在 git 仓库（gemini_ai）切分支 `chore/runner-demo-account-002`（或指定账户）；
3. 冻结当天除本变更外的其他参数改动，便于归因。

### 5.2 账户切换（runner 侧）

1. 按 §4 核查结论修改账户来源：优先命令行 `--expect-account <目标>` / 环境变量；其次 runner 配置文件；避免在策略代码里散落账号常量；
2. 保留 `-p 1` 等 profile 参数语义；只换账户解析来源；
3. 运行一次**非发单验证**：若 runner 支持 dry/paper 模式则以该模式跑一轮；若不支持，先以只读方式启动到“取账户快照”阶段即退出，核对 `accountId` 已变为目标值；
4. 核对 runner 日志打印的 `Account ID`、API 环境（practice）、初始余额与持仓数。

### 5.3 cron 切换

1. 修改 runner cron 行的账户参数；`crontab` 安装前先 `crontab -l` 比对 diff；
2. 选择市场低活跃时段切换；切换后人工观察首个 15 分钟周期；
3. 不改动 v685 的 cron 行与环境变量。

### 5.4 旧外部仓 6756（USD_JPY long, units=1000）处置决策（二选一，Owner 拍板）

| 方案 | 做法 | 优点 | 代价 |
|---|---|---|---|
| **保留待退出（推荐）** | 001 账户上 6756 维持到其 TP/SL/被 runner 平掉；A2 补丁已让 v685 读到其 side | 不强制平仓、不实现浮亏；改动最小 | 退出前 USD/JPY 桶计数仍含该腿，新单短期仍可能被 `CCY_BUCKET` 拦 |
| 切换时人工平仓 | 在 OANDA 后台或 runner 受控平掉 6756 | 立刻释放桶位与净敞口 | 可能在不利价位实现盈亏；需人工执行与留痕 |

> 注意：runner 迁到新账户后，新交易不会再落到 001；6756 若不主动平，将留在 001 直到退出条件触发。

### 5.5 验证窗口（切换后 3–6 个周期）

- v685 侧：
  - `entry_arbitration_pf-a_*.jsonl` 不再出现因 unknown 产生的 `CCY_DIR_CONFLICT`；
  - 无新的 `INSTRUMENT has aggregate position ... NO owned trade` 警告；
  - `CCY_BUCKET` 计数仅由 v685 自有仓构成；
- runner 侧：
  - 日志账户 ID = 目标账户；新开仓 trade client_ext 仍为 `GEMINIAIBOT_V3::` 前缀；
  - 状态文件按新账户正确读写；
- 交叉核对：两个账户 OpenTrades 列表互不重叠。

## 6. 回滚方案

| 层级 | 动作 |
|---|---|
| runner 配置 | `git switch` 回原分支 / 恢复备份配置文件 |
| cron | 用 `~/crontab.bak.<ts>` 覆盖恢复原账户参数行 |
| 账户 | 旧账户 6756 未受影响；新账户若开出测试仓，按 runner 既有平仓流程清理（Owner 确认后执行） |
| v685 | 本方案不改动 v685 代码；A2 补丁按 `entry_arbitration/2026-12-30_A2_external_side_fallback_review.md` §5 独立回滚 |

## 7. 与 B 方案（放松参数）对比

| 维度 | A1 拆账户（本方案） | B：`CCY_DIR_GUARD=0` / 提高 `MAX_PER_CURRENCY` |
|---|---|---|
| 作用层 | 拓扑/记账隔离 | 风控阈值放松 |
| 对相关性风险 | 不增加敞口；桶恢复设计语义 | JPY/USD 同向扎堆，同跌同涨，回撤放大 |
| 与 `LOTS_SIZING_AUDIT_20261228` 设计 | 一致（敞口按 bot 独立计量） | 相悖（桶与守卫正是为此设的防线） |
| 见效速度 | 需一次配置切换 + 观察窗口 | 立即，但属“降低门槛”而非“信号质量提升” |
| 可逆性 | cron/配置级，易回退 | 参数易改回，但已开出的同向仓位需另行管理 |
| 建议优先级 | **首选** | 仅在 A1 不可行且 Owner 接受相关性代价时使用，先做仓位相关性测算 |

## 8. Owner 决策门（实施前需逐项确认）

1. 目标 demo 子账户编号（确认不和 p2/p3/p4 冲突）；
2. 6756 处置：保留待退出 / 切换时平仓；
3. runner 手数与新账户权益是否匹配（若不匹配，先调 sizing 再切换）；
4. 切换时间窗（建议低活跃时段 + 人工盯首个周期）；
5. 验证通过标准（§5.5 清单）与回滚责任人。

## 9. 关联证据

- 诊断报告：`docs/entry_arbitration/2026-12-30_zero_entry_diagnosis.md`（H2 证实、§6-A、§6.4 Q1/Q2）
- A2 评审：`docs/entry_arbitration/2026-12-30_A2_external_side_fallback_review.md`
- 代码：`utils/entry_arbitration.py` `arbitrate_exposure`（桶计数 L149–158、守卫 L178–187）
- 参数：`run.env` `MAX_PER_CURRENCY=3`、`CCY_DIR_GUARD=1`
- 账户定义：`config_oanda.py` L70–102；`.env` `OANDA_ACCOUNT_ID_*`
