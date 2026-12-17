# Scale-Out Stage B 完成报告（2026-12-18）

> 授权：**Owner 全权授权**（"不用问 approval，全权授权，结束之后写报告即可"）。
> 分支：`v2026d18`（Owner 新建）。
> 计划依据：`docs/SCALE_OUT_DEV_PLAN_20261218.md` §4-C2/C3、§5 Stage B、§6 测试、§7 验收、§10 过渡期硬前提。
> 设计依据：`docs/SCALE_OUT_REDESIGN_20261218.md`（**未改动**）。
> 前置：`docs/SCALE_OUT_STAGE_A_COMPLETION_REPORT.md`（Stage A 已完成）。

---

## 1. 状态

Stage B（接线层）**完成**。实施 C2（`fx_trade_bot_utils_v1.py` 接线）+ C3（`fx_trade_bot_v685.py` 入场注入 `SO_TP0`），并新增集成测试。

`run.env: SCALE_OUT_ENABLED` 保持 **0**，运行期**零行为变化**（测试 `test_disabled_flag_is_noop` 验证）。

---

## 2. 变更清单 / Change List

### C2 `fx_trade_bot_utils_v1.py`（`+114 / −32`）

| 位置 | 变更 |
|---|---|
| 文件头 | 新增 `import fcntl`。 |
| SCALE-OUT 段注释 / 助手 | 重写模块顶部 SCALE-OUT 说明为"入场锚定梯形 + 每轮最多一档 + 永不归零"。新增 `_parse_so_tp0(blob) -> float | None`（从 `clientExtensions` 文本解析 `SO_TP0=<pips>`，缺失/非法返回 `None`）。 |
| `_save_scale_out_state` | 改为 **`flock` 独占锁 + `tmp` + `os.replace` 原子发布**（消除 F7 多进程覆盖）。 |
| 构造函数 | 新增参数 `scale_out_min_lot: int = 1`，赋 `self.scale_out_min_lot = max(0, int(scale_out_min_lot or 0))`。 |
| `update_all` 签名 | `(pair_data, close_position_fn=None, mc_quantiles_by_pair=None)` → **`(pair_data, close_position_fn=None)`**；scale-out 初始化不再依赖 MC 快照，仅 `if _SCALE_OUT_ENABLED:` 时 `import reduce_position / scale_out_targets`。 |
| 执行循环 | 首见 trade 时冻结 `{orig, side, tp0_pips, entry, fired, floor}`：`tp0` 取自 `clientExtensions.comment` 的 `SO_TP0` → `tag` → 兜底 `abs(current_tp − entry)/pip`。逐档判定：**递进校验**（`_idx>0` 需 `_idx−1 ∈ fired`）、未穿越即 `break`、`_want = round(_orig·frac)` 经 `_room = _held − _floor` 收敛、`_want<=0` 记 "at floor" 并 `break`；命中后 `fired.add` + 落 state，**循环末尾无条件 `break`（每轮最多一档，D3）**。 |
| 删除 | `_full_closed → continue` 全平分支语义、`mc_quantiles_by_pair` / `_qs` 全部引用（grep 0 匹配）。 |
| 收尾 | 循环后 `if _scale_out_on and scale_out_dirty: _save_scale_out_state(..., {k:v for k,v in state.items() if k in scale_out_seen})`（自动清理已平仓 key）。 |

### C3 `fx_trade_bot_v685.py`（`+8 / −8`）

| 位置 | 变更 |
|---|---|
| 候选开仓循环解包 | `_` → `tp0_pips`（该位置本就是 `tp_pips_eff`，见 L3883-3894 构造）。 |
| `open_oanda_order(...)` 的 `clientExt` | 新增 `"comment": f"SO_TP0={tp0_pips:.0f}"`，随 OANDA 服务端持久化（server-first；`id`/`tag` 不变，不影响既有 ownership 匹配）。 |
| 主 `DynamicPositionManager` 构造 | 新增 `scale_out_min_lot=PROB_ZONE_CFG.get("MIN_LOT", 1)`；删除 `mc_quantiles_by_pair`；`dyn_mgr.update_all(pair_data, close_wrap)`（去掉第三参）。 |
| 早退门 `DynamicPositionManager` 构造 | 新增 `scale_out_min_lot=PROB_ZONE_CFG.get("MIN_LOT", 1)`（其 `update_all` 原本只传两参）。 |

### 新增测试 `tests/test_scale_out_manager.py`（新建，**19 用例**）

通过 monkeypatch `U._SCALE_OUT_ENABLED=True` / `U._SCALE_OUT_STATE_DIR=tmp_path` / 数据与价格助手，替换 `tc.reduce_position` 为 spy，驱动 `DynamicPositionManager.update_all`。覆盖：单轮仅最低已穿越档触发、多轮递进（残仓收敛到 1）、永不归零、floor 阻断、tp0 从 TP 订单兜底、无 tp0 不建梯、空单镜像、state schema 六键 + floor 传递、dry_run 不减、flag 关闭零行为、`_parse_so_tp0` 参数化 9 例。

### C4 `run.env`
- `SCALE_OUT_ENABLED=0` **保持未改**。

---

## 3. 证据 / Evidence

**定向单元 + 集成测试**
```
$ python -m pytest tests/test_scale_out_manager.py tests/test_scale_out_ladder.py -q
.....................................                                    [100%]
37 passed in 2.06s
```
（`test_scale_out_ladder.py` 18 + `test_scale_out_manager.py` 19 = 37）

**编译**
```
$ python -m py_compile fx_trade_bot_utils_v1.py fx_trade_bot_v685.py utils/trading_core.py   # OK
$ python -c "import fx_trade_bot_utils_v1 as u; print(u._SCALE_OUT_ENABLED, u._parse_so_tp0('SO_TP0=30'))"
False 30.0
```

**改动范围**（Stage A + B 同处 `30e3401 "new branch"`，Stage B 增量见下）
```
$ git show --numstat 30e3401
114  32  fx_trade_bot_utils_v1.py      # C2（Stage B）
8    8   fx_trade_bot_v685.py          # C3（Stage B）
155  0   tests/test_scale_out_ladder.py # Stage A
48   34  utils/trading_core.py          # Stage A

$ git status --short
?? tests/test_scale_out_manager.py      # 本次新建，尚未 commit
```

---

## 4. 验收对照（计划 §7）

| # | 判据 | 结果 |
|---|---|---|
| 1 | 档位 = `entry ± k·tp0·pip`，恒在盈利侧 | ✅ `test_scale_out_ladder.py::test_long_ladder_prices` 等（Stage A） |
| 2 | 单轮内不出现多档连触；rung 分属不同轮次 | ✅ `test_scale_out_manager.py`（price 跨 rung0+rung1 仅发 rung0；多轮 [0]→[0,1]→[0,1,2]） |
| 3 | 减仓后残仓恒 ≥ MIN_LOT，绝不为 0 | ✅ 永不归零用例（10000 五轮后残仓 1）+ `reduce_position` 地板 clamp |
| 4 | `fired` 单调递增、跨进程可恢复、有文件锁 | ✅ `fired` 以 `sorted(set)` 落盘；`_save_scale_out_state` flock；跨 cron 靠 `scale_out_state_{account}.json` 恢复 |
| 5 | 减仓走 REDUCE_ONLY，残仓 SL/TP 不变 | ✅ 走 `tc.reduce_position`（REDUCE_ONLY MARKET），不改 SL/TP |
| 6 | 日志含 `🪜 SCALE-OUT ...` 与来源标记 | ✅ 循环内 `ladder armed` / `crosses band{k}` / `at floor` 三态日志，带 `src=tp0=..p` |
| 7 | `SCALE_OUT_ENABLED=0` 行为与现状一致 | ✅ `test_disabled_flag_is_noop`；签名同步后旧调用点 TypeError 风险已消除 |

---

## 5. 缺陷消除对照（设计 F1–F8）

| 缺陷 | 消除方式 |
|---|---|
| F1 缺盈利方向闸门 | 档位由 `entry ± k·tp0` 生成，恒在盈利侧 |
| F2 绝对锚点漂移 | tp0 入场冻结（server-first `SO_TP0` + 本地 state 兜底） |
| F3 同轮多档 | 每轮最多一档（末尾 `break`）+ 递进校验 |
| F4 缺最小距离 | 档距 = `k·tp0`，`tp0>0` 才建梯 |
| F7 多进程覆盖 | `_save_scale_out_state` flock + 原子写 |
| F6 首见仓位失真 | 每轮以实时持仓 `abs(units)` 重算减仓量 |
| F5 循环 | D5 不归零 → 无"平完即重开"，前提消失 |
| F8 无单调性 | `scale_out_targets` 内部单调/盈利侧断言（Stage A） |

---

## 6. 过渡期约束与回滚

- **过渡期硬前提**：Stage B 已把 `update_all` 签名与两处构造同步完毕，调用点与定义一致；`SCALE_OUT_ENABLED` 在 Stage C 放行前**继续保持 0**。
- **回滚**：`run.env` 置 `SCALE_OUT_ENABLED=0`（下一 cron 生效，无需重启）；必要时删 `logs/scale_out_state_*.json`（无副作用）。
- 代码回滚：还原 `fx_trade_bot_utils_v1.py` / `fx_trade_bot_v685.py` 两文件；删除新增测试。

---

## 7. 遗留 / 下一步

1. **PYRAMID 补仓单的 `SO_TP0` / 梯形锚点 —— 已评估：非缺陷，保留兜底、不改代码。**
   - 补仓分支复用旧仓 TP（`_p_tp = owned_trade["tp"]`，`fx_trade_bot_v685.py:3591-3592`），故补仓单的"入场 TP 距离" = `|旧TP − 补仓成交价| / pip`。
   - `DynamicPositionManager` 的兜底 `tp0 = |current_tp − entry| / pip`（`fx_trade_bot_utils_v1.py:1504-1505`）**恰好等于** DEV_PLAN §3 的定义式对该补仓单的求值 → 得到补仓单**自己**的正确 tp0；其 rung1 与旧仓共享的 TP 价位重合，行为自洽。
   - 若把**旧仓**的 `SO_TP0`（如 30p）注入补仓单，反而使 rung1 ≠ 共享 TP —— 是错误的。故 C3 只覆盖入场单、补仓单走兜底是正确取舍。
   - 当前 `OPT_PYRAMID_ENABLED` 未设置（默认 False）+ `SCALE_OUT_ENABLED=0`，二者交互不会发生；即便都打开，兜底首见即算出 tp0 并写入本地 `scale_out_state`，效果与 server-first 一致，state 丢失亦可从 `entry`+`TP` 重新推导。
   - Stage B **未改动**补仓路径（`client_ext`/`list_open_trades`/`next_prob_rung_up` 原样），补仓功能本身不受影响。
   - 唯一可议的是**设计取舍**（补仓单是否应与旧仓合并为同一条梯形）——属另一议题，非本次缺陷。
2. **全量 `pytest` 的既有收集问题（均与本次改动无关，改动前即存在）**：
   - 仓库根目录 `test_account_resolution.py` 在**模块级**调用 `sys.exit(1 if failed else 0)`，pytest 收集期触发 `INTERNALERROR ... SystemExit`。
   - `tests/test_risk_control.py:6` `from risk_control_v1_1 import ...`，而该模块在仓库中不存在（`ModuleNotFoundError`）。
   - 已验证可用的收集/回归命令：
     ```
     python -m pytest tests --ignore=tests/test_risk_control.py -q   # 470 tests collected，无收集错误
     ```
     本次 Stage B 的验收证据以**定向测试**为准（§3：37 passed），未把全量套件结果计入本阶段证据。
3. **Stage C（未开始）**：DEMO 单 profile 打开开关实跑 N 天 → 指标通过 → LIVE 放行（恢复 LIVE 前走"备份→对齐→等待授权→切换"）。
