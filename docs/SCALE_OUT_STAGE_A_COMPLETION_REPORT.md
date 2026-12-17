# Scale-Out Stage A 完成报告（2026-12-18）

> 授权：**L3 Stage A 实现授权**（Owner 批准；A1 允许新建测试文件；A2 `min_lot` 默认 1、调用方覆盖）。
> 计划依据：`docs/SCALE_OUT_DEV_PLAN_20261218.md` §10。
> 设计依据：`docs/SCALE_OUT_REDESIGN_20261218.md`（**未改动**）。

---

## 1. 状态
Stage A **完成**。改动仅限 `utils/trading_core.py` 两个函数 + 新建 1 个测试文件。
`SCALE_OUT_ENABLED` 保持 **0**，运行期零行为变化。

---

## 2. 变更清单 / Change List

| 文件 | 变更 |
|---|---|
| `utils/trading_core.py` | `scale_out_targets` 重写为入场锚定签名 `(entry, tp0_pips, side, pip)`，返回 `[(entry ± k·tp0·pip, 1/3)]`（k=1,2,3）；非法输入返回 `[]`。新增常量 `SCALE_OUT_LADDER_K`/`SCALE_OUT_FRACTIONS`。 |
| `utils/trading_core.py` | `reduce_position` 新增 `min_lot: int = 1`；加入**地板 clamp**：`room = held − min_lot`，`room ≤ 0` 直接返回 `None`，`reduce_units > room` 时收敛到 `room`（**永不归零**）。 |
| `utils/trading_core.py` | MC 分位辅助（`SCALE_OUT_HALF_Q/REST_Q/HALF_FRAC`、`_interp_quantile`）**保留为 legacy**，不再参与定价（按计划 §4-C1）。 |
| `tests/test_scale_out_ladder.py` | **新建**，18 条用例。 |

---

## 3. 证据 / Evidence

**单元测试**
```
$ python -m pytest tests/test_scale_out_ladder.py -q
..................                                                       [100%]
18 passed in 2.15s
```

**改动范围**
```
$ git status --short
 M utils/trading_core.py
?? docs/SCALE_OUT_DEV_PLAN_20261218.md      (计划文档)
?? docs/SCALE_OUT_REDESIGN_20261218.md      (设计文档)
?? tests/test_scale_out_ladder.py           (本阶段新增测试)

$ git diff --stat
 utils/trading_core.py | 82 ++++++++++++++++++++++---------------------
 1 file changed, 48 insertions(+), 34 deletions(-)
```

---

## 4. 验收对照（计划 §10.4）

| 判据 | 结果 |
|---|---|
| 新测试全绿 | ✅ 18 passed |
| 档位公式 `entry ± k·tp0·pip` | ✅ `test_long_ladder_prices` / `test_short_ladder_mirrors_below_entry` |
| 单调性 + 盈利侧 | ✅ `test_ladder_is_monotonic_and_on_profit_side` |
| 地板 clamp：`orig=10000, min_lot=1 → 残仓 1u` | ✅ `test_full_close_clamped_to_floor`（trim 9999） |
| 地板 clamp：`held=1000, min_lot=1000 → 不动作` | ✅ `test_small_position_with_large_floor_is_noop` / `test_held_equals_floor_is_noop` |
| diff 仅含目标文件 | ✅ 见 §3 |

---

## 5. 未触碰确认（对照 §10.2）

- `fx_trade_bot_utils_v1.py` / `fx_trade_bot_v685.py` / `run.env`：**未改**。
- MC 生成、ROTATION、DIRECTION-FLIP、SL/TP：**未改**。
- `SCALE_OUT_ENABLED` = 0：**未改**。

---

## 6. 回滚
- `git checkout utils/trading_core.py`；删除 `tests/test_scale_out_ladder.py`。
- 因开关为 0，无运行期影响。

---

## 7. 遗留 / 下一步

- **过渡期硬约束**：Stage B 完成前，`SCALE_OUT_ENABLED` **必须保持 0**；
  否则 utils L1452/L1479 旧调用点会因签名不符在运行时报 TypeError。
- **Stage B（未授权）**：接线 `fx_trade_bot_utils_v1.py`（每轮最多一档、递进、文件锁、地板传参）+
  `fx_trade_bot_v685.py`（`tp0` 写 `SO_TP0` 标签）。须另获 L3 授权后开工。
