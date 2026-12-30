# WORK SUMMARY — 2026-12-30

- 分支：`v2026d29`（当日节点 tag `v2026d30` → `c4fb643`）
- 性质：入场仲裁 / 打分相关的小步代码修复 + 文档收口与归档整理，全部可回滚
- 复审：当日另有一轮只读复审（范围 `aea2eb9..c4fb643`），已并入 §三

---

## 一、代码变更（coding）

| 提交 | 时间 | 内容 | 涉及文件 |
|---|---|---|---|
| `418c0cb` | 06:19 | 修复 `open_pos_count` 的 `UnboundLocalError`；分类 post-fill 错误 | `fx_trade_bot_v685.py` |
| `d9ef49d` | 06:22 | NO_EDGE 判定下屏蔽 strong-momentum ×2 bonus | `fx_trade_bot_v685.py`、`utils/prob_zone_sizing.py`、`tests/test_strong_momentum_bonus.py` |
| `3efe2ee` | 12:38 | 入场仲裁修复（S3 面） | `utils/entry_arbitration.py`、`fx_trade_bot_v685.py`、`tests/test_entry_arbitration.py` |
| `84392b3` | 13:39 | 登记外部聚合仓方向，消除 `CCY_DIR_GUARD` 对 `unknown` 方向的误拒 | `fx_trade_bot_v685.py`、`tests/test_entry_arbitration.py` |
| `7340b61` | 13:53 | **A2 补丁主体**（Dola review 落地）：方向合并优先级 + 测试 | `fx_trade_bot_v685.py`、`tests/test_entry_arbitration.py` |
| `5599a60` | 13:56 | A2 打磨：`_merge_direction_map` 优先级改用 `is not None`（对外部仓/空值更稳健） | `fx_trade_bot_v685.py` |

**要点**

- **A2（外部仓方向兜底）**：新增纯函数 `_merge_direction_map()`，遵循「自有仓方向优先，外部聚合仓方向兜底」，两侧皆缺则保留 `unknown`（旧路径）。用于解决共用 demo 账户下、非本 bot 仓位导致的方向未知被误判为 `CCY_DIR_CONFLICT`。已合并进 `v2026d29`，进入实盘观察期。
- 其余为当日早间的评分边界与稳定性收敛。

## 二、文档变更（docs）

### 2.1 入场仲裁文档收口（`773f1a8`、`aea2eb9`、`afda8b3`）
- `ENTRY_ARBITRATION_FINAL_DESIGN.md` / `_EN.md`：配置快照、语义边界、防误删注释。
- `ENTRY_ARBITRATION_MULTIPARTY_REVIEW_20261230.md`：Stage E 灰度门控统一（96 周期 / 24h）、Stage G 误杀率阈值定义。
- `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md`。

### 2.2 新增审计 / 评审（均只读，未改代码/参数）
| 文档 | 主题 |
|---|---|
| `entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md` | 28 对综合打分校准审计（六分量 S/R/G/A/X/M） |
| `entry_arbitration/2026-12-30_A2_external_side_fallback_review.md` | A2 外部仓方向兜底评审记录 |
| `entry_arbitration/2026-12-30_zero_entry_diagnosis.md` | 12-30 零开仓根因诊断 |
| `whipsaw_cooldown/2026-12-30_whipsaw_cooldown_gap_forensics.md` | whipsaw「平仓→重开」冷却缺口取证 |

### 2.3 文档归档整理（`1cea255`）
- 新建 `docs/whipsaw_cooldown/`，纳入 `WHIPSAW_FIX_WORK_REPORT_20261225.md` 与冷却缺口取证。
- `docs/entry_arbitration/` 纳入 28pair 审计、A2 评审、zero_entry 诊断。
- 同步修复交叉引用：`LOTS_SIZING_AUDIT_20261228.md`、`EXIT_MECHANISM_WORK_REPORT_20261228.md`、`A1_runner_account_separation_plan.md`、A2 评审。

## 三、当日复审（只读，`aea2eb9..c4fb643`）

- **结论：通过**。`python -m pytest tests/test_entry_arbitration.py -q` → **33 passed**；未改动任何代码 / 参数 / cron。
- **A2 正确性**：`_merge_direction_map()` 为纯函数，只收录 `is_open=True` 的品种；自有仓方向（`owned_trade_by_oanda`）优先、外部聚合仓按 `pos["side"]` 兜底、两侧皆缺保持 `None` → 走旧 unknown 路径。注册时机（≈L3594）早于 S3 建表（≈L4756）；`PositionStatus.ERROR`（dict 无 `side`）安全落回 None。`is not None` 显式写法更严谨。
- **风险面（小）**：外部腿现在**参与** `net_exposure_after` 审计与方向守卫判定（预期修正）——共用账户期间，若外部 bot（gemini runner v3）反手，本 bot 的 S3 守卫会立刻感知到反向敞口（正确行为），即两个 bot 通过 OANDA 聚合仓耦合了。可用 `grep "external aggregate side registered" logs/bot_fcv2_p1.log` 验证生效。
- **预期效果**：A2 修的是**错误拒绝**（`CCY_DIR_CONFLICT` 29 → ≈0），不直接提高开仓量；`CCY_BUCKET`（23 次）因 `MAX_PER_CURRENCY=3` 未动预计依旧存在。**真正的解法是 A1 拆账户**，不宜反复调 A2 打补丁。

## 四、关键结论与待决策（均未执行）

1. **`X == 0.0` 回退判定升级**（当日所有待办中最接近「正确性修复」，建议优先）：`if X == 0.0 or _xgb_missing` → 仅按 `_xgb_missing` 门控（X 合法值可能恰为 0.0）。改动一行 + 一个测试。
2. **28 对竞标落地顺序**：① 配对登记表（`forex_pairs.json` / `ALL_PAIRS` / `YAHOO_TO_OANDA`）→ ② 强弱引擎扩 8 币（补 NZD/CAD 锚对），并**同批**重定标 S 除数 3.5 → 按分位数 ~6–8（改 S 会改全部分数分布，`MIN_CONVICTION` 必须联动，勿分开上线）→ ③ 候选源从「最强×最弱」改为全 universe 迭代 → ④ 观察期后扩白名单。详见 §五。
3. **whipsaw 冷却**：取证窗口内 close→reopen(<240min) 实例 = 0（最小 gap 240.3min 恰卡 POST-EXIT LOCK 边界），无实质缺口；维持现状并挂每周审计清单，勿删冷却锁代码路径。（窗口仅 5 天，也可能样本期恰无信号翻转。）
4. **A2**：已合并，进入实盘观察期。

## 五、28 对宇宙准入决策记录（Owner 定夺，2026-12-30）

**问 1**：原目标是 28 对都有进入交易的资格，现在只有白名单对可入选。
**问 2**：28 对是否进入了策略打分系统？

### 5.1 现状（代码事实）

`fx_trade_bot_v685.py` 候选链路存在三层截断：

1. 候选源头即白名单：`build_top_pairs(..., ALL_PAIRS, whitelist=ALLOWED_PAIRS)`（L3104），而 `ALL_PAIRS = P["WHITELIST"]`（L360）——非白名单对从未进入候选。
2. Step 7 入口二次过滤：`pair not in ALLOWED_PAIRS — SKIP`（L3828）。
3. 结构性阻断：13/28 对含 NZD/CAD，`CURRENCIES` 只有 6 币（`utils/strategy_config.py` L10），`strength_gap` 返回 None，即使放进来也算不出 S。

`global_portfolio_router.py` 的 28 对 `UNIVERSE`（L78-84）未被 v685 import，属孤立模块。

**问 2 答案：28 对目前完全没有进入打分系统。**

### 5.2 定夺

**打分资格与下单权限拆为两层：**

- **打分宇宙 = 28 对全量**：全部 28 对进 `calc_weighted_score`，产出 FINAL 与排序，写审计日志——这是「判断依据」层。
- **下单白名单 = 保留但语义收窄**：不再是「谁能被打分」，而是「本轮允许实际下单的对」；竞标全宇宙参与，白名单作为执行端权限闸（保留 6 账户隔离职责，见 v685 L1152-1155 disjoint pools 注释）。

理由：目标本质是「不错过白名单外的机会」。全量打分 + shadow 日志可**先免费拿到 13 对（含 NZD/CAD）的分数分布数据**，用于验证 S 重定标与 gap 分布，而不立即承担其实盘风险；观察期确认分数可信后再逐 profile 扩容白名单。

### 5.3 落地顺序（每步独立可回滚）

| 步 | 内容 | 说明 |
|---|---|---|
| 1 | `X == 0.0` 回退判定改为仅按 `_xgb_missing` 门控 | 正确性修复，前置，一行 + 测试 |
| 2 | 强弱引擎 6→8 币 + 补 NZD/CAD 锚对；**同批**重定标 S 除数 3.5 → 按分位数 ~6–8 | 阻断级；改 S 改变全部分数分布，MIN_CONVICTION 必须联动，勿分开上线 |
| 3 | 接通 28 宇宙打分（shadow 模式）：`signal_eval_pairs` 扩为 28 宇宙；白名单外的走 shadow 路径——正常算分、写审计 JSONL（`shadow=true`），不进执行 | 零下单行为变更，零风险 |
| 4 | 观察期（建议 ≥1 周）后：审 shadow 分数分布 → 决定各 profile 白名单扩容与 MIN_CONVICTION / ROTATION_DELTA 重定标 | 依赖步骤 2/3 数据 |

### 5.4 代价提示

- 步骤 2/3 后每轮 fetch 从 ~13 对涨到 28 对（D-Gate 每对 500 bars），OANDA API 调用约翻倍。
- 步骤 4 扩白名单前需重估 `MAX_PER_CURRENCY=3` 桶结构（NZD/CAD 加入后货币桶变复杂）。

*本节为决策记录，当日未执行任何代码 / 参数改动。*

## 六、Git 状态

- 分支 `v2026d29`；当日代码提交见 §一，文档提交 `773f1a8` / `aea2eb9` / `afda8b3` / `1cea255` / `c4fb643` / `7743f76`。
- 本总结为独立提交，并在其上打标签 `v2026d30`。
- 说明：`7743f76`（`docs/2026-12-30_daily_review.md`）为同日只读复审，内容已并入本文 §三 / §五，原文件删除以避免重复。
