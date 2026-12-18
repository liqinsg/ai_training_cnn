# 工作报告 — 固定 SL / TP 重构

- **日期**：2026-12-18（夜）
- **范围**：仅 SL、TP（含分批止盈档位）与配置层；**入场条件零改动**
- **变更规模**：9 个文件，+164 / −63 行
- **状态**：已实现、已编译、已通过验证；未提交

---

## 1. 背景与问题

实盘（LIVE）反馈「TP/SL 好像没起作用」，实测为**数值失真**（SL/TP 确实已挂上，`stopLossOnFill` / `takeProfitOnFill` GTC，日志与 OANDA Change Trade 逐字吻合）。定位到三个结构缺陷：

1. **TP 全局常量**：`base_tp_pips=30` 固定，无视品种波动率；概率层又把 TP 缩到最低 **10p**。
2. **SL 结构分区自适应**：距离在 22.6p～114.6p 间乱跳，地板 `SL_MIN_DISTANCE_PIPS=20` 形同虚设。
3. **持仓期 SL/TP 全冻结**（此项保持，属正确行为）。

---

## 2. Owner 裁定（本次变更的依据）

- **ATR 的定位**：ATR 只做「波动小无行情 → 不入场」的**入场门槛**，并在**入场时**决定 SL/TP 的**距离量级**；**持仓期一律冻结**，不做任何动态缩放。
- **TP**：`TP0 = clamp(K_T × ATR_pips, 地板)`，入场时定死。三档 **×1（正常）/ ×2 / ×4（强动量）**，各减 1/3。K_T = **20**，绝对地板 = **80p**。
- **挂单 TP**：放**最远档 ×4**；×1、×2 由分批止盈各减 1/3，剩 1/3 骑到 ×4 由 broker TP 收尾。
- **SL**：固定宽地板 **150p（全品种统一）**。原话：*"SL 不是为了被打，是为了防止突然反转"*。
- **绝对不做**：跟踪止损 / 保本移动 / 持仓期动态改 SL/TP。
- **不管 R:R**；问题覆盖**全品种**，不只 JPY。
- **MC 网格**：SL 是否接入 MC 网格——Owner 指示**暂缓**（"MC 的问题我再想想"）。

---

## 3. 参数表（现状）

| 参数 | 旧值 | 新值 | 说明 |
|---|---|---|---|
| `TP_ATR_MULT` | —（固定 30p 基准） | **20** | TP0 = 20 × ATR_pips |
| `TP_MIN_PIPS` | — | **80** | TP0 绝对地板（p） |
| 梯形档位 K | (1, 2, 3) | **(1, 2, 4)** | 每档减 1/3，挂单 TP 落 ×4 |
| `SL_MIN_PIPS` | 25 | **150** | 非分区路径兜底最小 SL |
| `SL_MIN_PIPS_JPY` | 35 | **150** | 同上（JPY） |
| `SL_MIN_DISTANCE_PIPS` | 20 | **150** | SL 硬地板（全品种，每条出口都过） |
| `SL_FALLBACK_FIXED_PIPS` | 35 | **150** | 结构分区全取不到时的固定 SL |
| `SL_BUFFER_PIPS` | 25 | 25 | 结构分区各档缓冲（值未变，修正了读取回落 bug） |
| prob `MIN_TP_PIPS` | 10 | **80** | 概率层 TP 下限；且概率层现**只放大不缩小** |
| `TP_MAX_MULT` | 2.0 | 2.0 | 概率层 TP 放大上限 |

**取值优先级**：`run.env > config_profile.json > config_bot.py > config.py > 代码默认`（无 CLI 参数）。

---

## 4. 改动清单

### 4.1 配置层

- **[run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env)**：新增「第 9 段 固定 SL/TP 结构」，写入上表 7 个键；并在文件头「被实际读取的键」清单登记。
- **[config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json)**：`risk_trade` 段 SL/TP 值更新为 150/150/25/150/150 + 新增 `TP_ATR_MULT=20` / `TP_MIN_PIPS=80`；`prob_zone.MIN_TP_PIPS` 10→80。
- **[config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py)**：`PROB_ZONE_DEFAULTS["MIN_TP_PIPS"]=80`；`build_profile_cfg()` 新增导出 `SL_BUFFER_PIPS` / `SL_MIN_DISTANCE_PIPS` / `SL_FALLBACK_FIXED_PIPS`（此前未导出，导致 profile 值读不到）。

### 4.2 计算层

- **[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py)**
  - `evaluate_trend_and_tp()`：`base_pips` 由固定 30 改为 `clamp(TP_ATR_MULT × ATR_pips, TP_MIN_PIPS)`；删除「MC ≥ 62.5% → TP ×2」分支；返回冻结的 TP0。
  - 挂单 TP：由 ×1 改为落在 `max(SCALE_OUT_LADDER_K)` = **×4**；`SO_TP0`（clientExt）仍冻结为 tp0（×1 距离），保证梯形锚定入场价。
  - `cfg_bot()`：新增**白名单式 env 覆盖**（仅 7 个 SL/TP 键），让 run.env 真正生效。
  - 修正 Step 7 键名错配：`MIN_SL_PIPS_JPY/MIN_SL_PIPS`（读不到 → 回落 35/25）→ `SL_MIN_PIPS_JPY/SL_MIN_PIPS`。
- **[sl_zone_hierarchy.py](file:///home/ubuntu/projects/ai_training_cnn/sl_zone_hierarchy.py)**：新增 `_floor_guard`，H4/H8/Daily/ATR/Fixed **每条出口**都不得近于 `MIN_DIST_PIPS`（默认 150p）。
- **[utils/prob_zone_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/prob_zone_sizing.py)**：`_tp_pips` 下限恒为 `base_tp`，概率层只许向分位带边缘放大，不再回缩。
- **[utils/trading_core.py](file:///home/ubuntu/projects/ai_training_cnn/utils/trading_core.py)**：`SCALE_OUT_LADDER_K = (1, 2, 4)`。

### 4.3 测试

- **[tests/test_scale_out_ladder.py](file:///home/ubuntu/projects/ai_training_cnn/tests/test_scale_out_ladder.py)** / **[tests/test_scale_out_manager.py](file:///home/ubuntu/projects/ai_training_cnn/tests/test_scale_out_manager.py)**：断言与用例价格更新为 ×1/×2/×4。

---

## 5. 验证证据

| 项 | 结果 |
|---|---|
| `py_compile`（config_bot / v685 / sl_zone_hierarchy / trading_core / prob_zone_sizing） | ✅ 通过 |
| `json.load(config_profile.json)` | ✅ 通过 |
| scale-out 相关测试 | ✅ **45 passed** |
| `config_bot.py` 自检（4 个 profile） | ✅ ALL PASSED |
| profile / env 两层取值实测 | ✅ `150/150/25/150/150/20/80` 全部就位，env 优先于 profile |

---

## 6. 明确「未改」的部分

- **入场条件**：趋势过滤（EMA 斜率/价格）、D-Gate、MC 对齐门控、冷却、白名单、`MIN_GAP`/`MIN_CONVICTION` 打分阈值——**逐行确认零改动**。入场判定仍只看 `allow_entry`。
- **持仓期行为**：`REVISE_OWNED_POSITION=False`、`DYNAMIC_TP/TRAILING_TP/TRAILING_SL` 全 false——不变。

---

## 7. 搁置项 / 后续

- **MC 网格是否作为 SL/TP 基准**：Owner 明确「先维持现状，MC 的问题我再想想」。本次 SL 仍走结构分区 + 150p 硬地板，TP 仍走 `20×ATR`。
- **回滚方式**：
  - run.env：注释/删除「第 9 段」即回落到 `config_profile.json`；或直接 `git checkout` 相关文件。
  - 全部改动均为工作区未提交状态，`git diff` 可完整审阅。

---

## 8. 变更文件一览

```
config_bot.py                   | 11 ++++-
config_profile.json             | 12 +++---
fx_trade_bot_v685.py            | 91 +++++++++++++++++++++++++++--------------
run.env                         | 31 ++++++++++++++
sl_zone_hierarchy.py            | 32 +++++++++++----
tests/test_scale_out_ladder.py  | 12 +++---
tests/test_scale_out_manager.py |  8 ++--
utils/prob_zone_sizing.py       | 13 ++++--
utils/trading_core.py           | 17 ++++----
9 files changed, 164 insertions(+), 63 deletions(-)
```
