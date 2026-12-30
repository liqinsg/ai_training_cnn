# 28 对强弱层 Porting 方案（gemini_ai → ai_training_cnn）

- **日期**：2026-12-30
- **类型**：**方案（proposal，只读产出）**。本文不改任何代码 / 参数 / cron。
- **方向**：把 `gemini_ai` 中**已在运行、已有测试**的 28 对横截面强弱层，移植进 `ai_training_cnn`（当前 live 主链路）。
- **关联**：`docs/entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md`（本项目侧审计，结论"13/28 对无法打分"）。

---

## 0. TL;DR

- **事实校正**：本项目 `ai_training_cnn` **并未接入 28 对**。现状 = 6 币 `build_strength_matrix` + 一个**未被任何文件 import** 的孤儿 `global_portfolio_router.py` + 一批审计文档。**真正的 28 对实装在 `gemini_ai`。**
- **本方案**：不重写算法，**移植 gemini_ai 的成熟实现**，按 ai_training_cnn 的架构做适配（它没有 gemini_ai 的 `STRATEGY_GROUPS` / `_pick_global_basket` 体系）。
- **落地策略**：先做**观察层（shadow，零下单变更、fail-safe）**，观察期后再决定是否进执行层。移植后 NZD/CAD 阻断自然消失——因为新引擎用**横截面 Z-score**，不依赖固定 6 币域。
- **范围说明**：本方案是"把引擎搬进来"的**移植**步骤；**完整的 28 对启用顺序**（①配对登记表 → ②锚对 → ③X 修复 → ④候选源 → ⑤S 重定标 → ⑥语义拆分）见 [28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md](file:///home/ubuntu/projects/ai_training_cnn/docs/entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) §9.4。

---

## 1. 现状对照（代码事实）

| 维度 | ai_training_cnn（目标） | gemini_ai（来源） |
|---|---|---|
| 强弱引擎 | [utils/strategy_helpers.py](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_helpers.py#L194-L219) `build_strength_matrix()`：6 币、8 锚对、动量/ATR 加权均值 | [utils/strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py)：28 对、OLS slope/ATR → 横截面 Z-score → EMA 衰减 + 方向一致性 |
| 币域 | `CURRENCIES` 6 币（无 NZD/CAD） | 由 universe 派生，**天然含 NZD/CAD** |
| 接线点 | [fx_trade_bot_v685.py L3100](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3100) → `build_top_pairs` L2257 | [scheduled_runner_v3.py L107 / L3343](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L3343)（`UNIFIED_28_ENABLED` 默认 **False**） |
| 28 对 universe | `mc_data.yml` 仅 **27 对**（缺 `CHFJPY`）；[global_portfolio_router.py](file:///home/ubuntu/projects/ai_training_cnn/global_portfolio_router.py) **孤儿未接线** | `mc_data.yml` **28 对**；`global_portfolio_router_v1_1_5.py` 提供 `load_universe()`/`get_pair_config()` |
| 分组体系 | **无** `STRATEGY_GROUPS` / `PIP_SIZE_BY_QUOTE` / `_pick_global_basket` | 有（`unified_universe.expand_universe` 依赖它回写） |
| 影子日志 | 无 `strength_28_*.jsonl` | `logs/strength_28_*.jsonl`（2026-11-30 起） |
| 测试 | 无对应 | [tests/test_strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/tests/test_strength_matrix_28.py)、`test_unified_universe.py` |

**取数依赖已对齐（关键利好）**：两边都是 `utils.trading_core.get_candles(instrument, granularity, count)`，签名一致 → **provider 适配零改动**。

---

## 2. 移植物清单

| # | 文件（源：gemini_ai） | 去向（目标：ai_training_cnn） | 处理 |
|---|---|---|---|
| 1 | `utils/strength_matrix_28.py` | `utils/strength_matrix_28.py` | **直接移植**（已用 `CandleProvider` 回调解耦，无项目耦合） |
| 2 | `tests/test_strength_matrix_28.py` | `tests/test_strength_matrix_28.py` | 直接移植（离线，合成蜡烛注入） |
| 3 | `global_portfolio_router_v1_1_5.py` 的 `load_universe()`/`get_pair_config()` | 见 §3-① | **二选一**：整库移植，或依赖 `strength_matrix_28` 内置 yml 兜底 |
| 4 | `mc_data.yml`（28 对 `pairs:` 段） | 对齐本项目 `mc_data.yml` | **补齐 `CHFJPY`**（27→28） |
| 5 | `utils/unified_universe.py` | 见 §3-② | **需改写**（目标侧无 `STRATEGY_GROUPS`） |

---

## 3. 适配点（ai_training_cnn 缺什么）

**① universe 加载**
`strength_matrix_28.load_universe()` 优先调 `global_portfolio_router_v1_1_5.load_universe()`，失败则回退直读 `mc_data.yml` 的 `pairs:`。
→ 最小改动：**不移植 router**，直接用回退路径（读本项目 `mc_data.yml`），但须先把 `CHFJPY` 补进 `mc_data.yml` 使 28 对齐。

**② 分组扩展（最大差异）**
gemini_ai 的 `unified_universe.expand_universe()` 会把新增对回写进 `config.STRENGTH_PAIRS` **并**为缺报价货币补建 `STRATEGY_GROUPS`。ai_training_cnn **没有这套体系**，它用的是 `forex_pairs.json` 的 `WHITELIST`/`DEFAULT_PAIRS`（见 [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L195-L196)）。
→ 适配：把"扩 universe"改写为**扩 `utils/strategy_config.STRENGTH_PAIRS`（唯一真实来源）+ 必要时扩 `forex_pairs.json`**；`who-can-trade` 闸门仍走 `ALLOWED_PAIRS`（白名单语义收窄，见 28pair 审计 §6）。**不要照搬 grouped 逻辑。**

**③ 排序挂载点**
gemini_ai 通过 `strength_matrix_28.basket_multiplier()` 影响 `_pick_global_basket` 的排序。ai_training_cnn 无该函数，等价挂载点是 [candidate_ranking.rank_candidates()](file:///home/ubuntu/projects/ai_training_cnn/utils/candidate_ranking.py#L8-L10)（按 `-FINAL` 排序）。
→ 观察层阶段**先不挂**，只落影子；执行层阶段再评估是否作为 `FINAL` 的乘子/加成。

**④ 固定币域**
`strength_matrix_28` 的 `REQUIRED_CCY`/`CONSISTENCY_CCY` 写死 6 币（无 NZD/CAD），但**强度值是横截面算出来的**，NZD/CAD 照样有分 → 6 币限制被绕过，**无需改 `CURRENCIES`**（这也是它比现有 `build_strength_matrix` 先进之处）。

---

## 4. 集成路径（二选一，建议先 A）

### 路径 A — 观察层（shadow，推荐先做）
在 v685 的 **Step 1 之后**（[L3100 附近](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3100)）追加：
```
report = strength_matrix_28.safe_compute()      # 异常/零数据 → None，主链路行为不变
# 仅 append_record 写 logs/strength_28_YYYYMMDD.jsonl，不参与任何决策
```
- 开关：`STRENGTH_28_ENABLED`（默认 **off**）。
- 风险：**0**（fail-safe，异常吞掉、返回 None，不进入候选/下单）。
- 收益：免费拿到 28 对（含 NZD/CAD）的分数分布，用于验证 S 重定标（呼应 audit §6）。

### 路径 B — 执行层（后续，需与 S 重定标同批）
把 `signal_eval_pairs` 从当前候选扩到 28 对（`STRENGTH_PAIRS` 扩域 + `mc_data.yml` 对齐），让 28 对真正进 `build_top_pairs`/`calc_weighted_score`。
- 风险：高（改候选集/分数分布）。
- 约束：**必须与 S 除数重定标同批上线**（audit §3.1/§6），且 `MIN_CONVICTION`/`ROTATION_DELTA` 联动复核。
- 前置：路径 A 观察期 ≥1 周 + shadow 分数分布审阅。

---

## 5. 分步落地（每步独立可回滚）

| 步 | 内容 | 验收 |
|---|---|---|
| 1 | 移植 `strength_matrix_28.py` + `test_strength_matrix_28.py`；补齐 `mc_data.yml` 的 `CHFJPY`；**不改任何调用点** | `pytest tests/test_strength_matrix_28.py -q` 全绿；`load_universe()` 返回 28 |
| 2 | 在 v685 加 shadow 调用（`STRENGTH_28_ENABLED` 默认 off） | 开开关后生成 `logs/strength_28_*.jsonl`；关开关行为与今一致（diff 仅新增） |
| 3 | 观察期（≥1 周）：审 28 对分数分布 / coverage / `missing_ccy` | 分布报告；决定路径 B 与否 |
| 4 | （可选）路径 B：扩 `STRENGTH_PAIRS` + 白名单收窄语义 + **S 重定标同批** | 回归：既有测试无新增失败；分数分布符合预期 |

**回滚**：步 1/2 均为加文件 + 开关，删文件/关开关即回原状；步 4 一次性回滚需保留 `git tag`。

---

## 6. 风险与待确认

- **口径分叉风险**：gemini_ai 是 **5 分量**打分、ai_training_cnn 是 **6 分量**（多 G）。本方案**只移植强弱层（B 层）**，不动打分（A 层），避免引入口径分歧；两者的统一是下一步"抽共享包"的事（见 `docs/` 后续）。
- **`mc_data.yml` 需对齐**：本项目缺 `CHFJPY`（27 对），移植前必须补到 28，否则 `load_universe()` 返回 27 会触发一致性断言告警。
- **`strength_28_state.json`**：EMA 状态文件需 `logs/` 可写；fail-safe 已处理写失败。
- **待确认**：
  1. 是否接受"不移植 router、走 yml 兜底"的最小方案？（否则需整库移植 `global_portfolio_router_v1_1_5.py`）
  2. 路径 A 开关默认值：`off`（保守）还是 `on`（立即拿数据）？
  3. 是否同时把本项目孤儿 `global_portfolio_router.py` 删除/收敛，避免第二份 28 对定义漂移？

---

## 7. 只读声明

- 本文为方案产出：**未修改** `fx_trade_bot_v685.py`、`config*`、`run.env`、`forex_pairs.json`、`mc_data.yml`、cron 或任何参数。
- 证据：`utils/strength_matrix_28.py`、`utils/unified_universe.py`、`global_portfolio_router_v1_1_5.py`、`scheduled_runner_v3.py`（L107/L3343）、`tests/test_strength_matrix_28.py`（以上 gemini_ai）；`utils/strategy_helpers.py`、`utils/strategy_config.py`、`fx_trade_bot_v685.py`、`config_bot.py`、`mc_data.yml`（以上 ai_training_cnn）。
