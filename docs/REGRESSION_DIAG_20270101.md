# 既存回归诊断报告 — 32 failed + 1 collection error

- 日期：2027-01-01
- 分支：`feat/c2-28pairs`
- 复现命令：`python -m pytest tests/ -q --continue-on-collection-errors`
- 结果：**582 passed / 32 failed / 1 error**（耗时 ~31s）
- 基线对照：在 `4e4f122` 的干净 worktree 上结果一致（`14 failed, 4 passed` 的旧口径无法直接比对，
  但逐簇复核后确认**全部为既存失败**，与本次 W7 的三个提交 `6341ad4` / `0acb22b` / `636a9b8` 无关）
- 本报告**只做诊断，不改任何代码**。

> 说明（复现姿势）：直接 `python -m pytest -q` 会因仓库根目录的 `test_account_resolution.py`
> 在 import 期调用 `sys.exit(0)` 触发 `INTERNALERROR`；`tests/test_risk_control.py` 存在一个收集期
> `ModuleNotFoundError`，需 `--continue-on-collection-errors` 才能跑完其余用例。两者单列见 §J。

---

## 汇总：8 簇 + 2 项收集/卫生问题

| # | 簇 | 失败数 | 根因定性 | 建议修哪边 |
|---|----|-------|---------|-----------|
| A | `tests/test_unified_profiles.py` | 13 | 测试落后于 `config_bot`/`config_profile.json` 的 schema 迁移 | **修测试** |
| B | `tests/test_config_resolution.py` | 5 | 同上（权重键含 `G`、无 `WEIGHTS_BASE`/`WEIGHT_XGB`、P2 的 D-GATE 语义变了） | **修测试** |
| C | `tests/test_dry_run_gate.py` | 5 | `close_position`/`update_order_tp` 新增前置 `can_trade()` 守卫，测试 fixture 未跟进 | **修测试** |
| D | `tests/test_data_guard.py` | 3 | `data_guard` 加固只进了 `v683`，`v683→v685` 改名时**丢失** | **修代码**（疑似回归） |
| E | `tests/monte_carlo_yahoo_symbol_test.py` | 3 | `fetch_data` 已改名 `fetch_h4_data`，且 Yahoo 符号翻译在该路径**缺失** | **修代码**（renamed + translation 丢失） |
| F | `tests/test_range_detector.py` | 1 | 测试数据隐含 `lookback_days=5`，配置已改为 3 | **修测试** |
| G | `tests/test_analyze_slope_diag.py` | 1 | 分析器「首个 outcome 命中即锁定」与同一候选 `QUALIFIED→EXECUTED` 的终态语义冲突 | **修代码**（离线脚本，低风险） |
| H | `tests/test_phase3_runtime_containment.py` | 1 | WHIPSAW-FIX 把 `close_wrap` 从 QUICK-FLIP 块里移走，结构断言失效 | **修测试** |
| J1 | `tests/test_risk_control.py` | 1 error | 依赖模块 `risk_control_v1_1` 在仓库中根本不存在 | **判定/补模块或移除测试** |
| J2 | 根目录 `test_account_resolution.py` | INTERNALERROR | 脚本冒充 pytest 用例并在 import 期 `sys.exit` | 卫生项：移出/改名 |

---

## A. `tests/test_unified_profiles.py` — 13 failed

**根因**：该测试写于「合并 `config_bot_profile2/3.py` → `config_bot.py`（v6.8.4，仅 2/3 两个 profile）」时期。
当前 schema 已再迁一版：

| 断言假设 | 现状（证据） |
|---|---|
| `sorted(cb.PROFILES) == [2, 3]`（int 键） | 键为字符串 `"1".."4"`，共 4 个 profile —— [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L156-L254)、[config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L59-L60) |
| `WEIGHTS == {S,R,A,X,M}` 且两 profile 同值 | 权重含 `G`；P2 `{S0.45,R0.15,G0.10,A0.10,X0.12,M0.08}`、P3 `{S0.35,R0.20,G0.08,A0.17,X0.12,M0.08}` —— [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L180-L228) |
| `build_profile_cfg()` 返回可属性访问对象（`cfg.MAX_OPEN_POSITIONS` 等） | 返回**扁平 dict** —— [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L128-L269) |
| 模块级 `cb.WEIGHTS_BASE` | **不存在**（自检里只有内联的 `global_weights`） —— [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L331-L342) |
| `get_profile(x)["NAME"]` | 键名为 `PROFILE_LABEL` —— [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L139) |
| P2 `D_GATE_ENABLED=False`、`D_GATE_SHADOW=True` | 两者 profile 都为 `D_GATE_ENABLED=true`；`D_GATE_SHADOW` 无 per-profile 值，回落 global `false` —— [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L123-L129)、[config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L180-L203) |
| 源码含字面量 `config_bot.build_profile_cfg(profile_id)` | bot 实际调用 `C.get_profile(PROFILE_ID)` / `config_bot.get_profile(profile_id)` —— [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L265)、[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L369) |

**逐条失败对照**（13）：
`test_profiles_keys`（键为 `['1','2','3','4']`）、`test_d_gate_policy_per_profile`（KeyError 2）、
`test_weights_and_limits`（KeyError 2）、`test_get_profile_validation`（KeyError `'NAME'`）、
`test_weights_base_is_the_banner_basis_not_the_scoring_weights`（无 `WEIGHTS_BASE`）、
`test_shared_profile_values_preserved[2]/[3]`（dict 无 `.MAX_OPEN_POSITIONS`）、
`test_whitelists_stay_disjoint_and_cover_all_eight[2]/[3]`（KeyError 2/3）、
`test_profile_specific_behaviour_switches`（dict 无 `.SL_PAIR_FLOOR_OVERRIDES`）、
`test_d_gate_confirm_bars_parses_to_two_not_twenty_one[2]/[3]`（dict 无 `.D_GATE_CONFIRM_BARS`）、
`test_bot_uses_unified_loader_and_disabled_gate`（源码无 `build_profile_cfg` 字面量）。

**判定**：**修测试**。`config_profile.json` + `config_bot.py` 是配置唯一事实来源，schema 迁移（4 profile、
字符串键、`G` 分量、dict cfg）是刻意变更，测试是滞后方。

**最小改法**：按新 schema 重写断言 —— 键改 `"1".."4"`；`build_profile_cfg` 结果改用下标访问
（`cfg["MAX_OPEN_POSITIONS"]`）；`PROFILE_LABEL` 取代 `NAME`；删除 `WEIGHTS_BASE` 断言；
D-GATE 断言改为读 `D_GATE_ENABLED/BUFFER_PCT/SHADOW/CONFIRM` 的**现状真值**；bot wiring 断言
改用 `config_bot.get_profile(` 字面量。
（`test_d_gate_confirm_bars...` 期望 `D_GATE_CONFIRM_BARS==2`，但 `build_profile_cfg` 目前根本不产出该键 ——
若该「`2H1`→2」的解析契约仍要保留，需先在 `config_bot` 里补出 `D_GATE_CONFIRM_BARS`，属**代码侧待办**，
建议单独确认。）

> **状态：已闭环（hotfix 第 5/6 刀）** —— 复核确认这不是代码缺口：`D_GATE_CONFIRM_BARS` **由 bot 派生**而非由
> `config_bot.build_profile_cfg` 产出，见 [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1556-L1561)
> 的 `int(str(D_GATE_CONFIRM).strip().lower().split("h")[0])`（`2H1` → 2，缺失时回落 legacy 数值键）。测试侧已按现状
> 重写，并补上必须的契约断言：`test_d_gate_confirm_bars_parses_to_two_not_twenty_one`（配置侧 `2H1`）+ 
> `test_bot_derives_confirm_bars_from_the_label_not_from_all_digits`（守住 bot 源码必须用 `split("h")[0]`，
> 防止「取全部数字」把 2 变成 21）。无需在 `config_bot` 补键。

---

## B. `tests/test_config_resolution.py` — 5 failed

**根因**：同 A 的 schema 漂移，外加一处「主诊断键」历史遗留。

- `test_canonical_weight_key_sums_to_one[2]/[3]`：期望 `set(weights)=={"S","R","A","X","M"}`，
  实际含 `"G"`（[config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L182-L188)）。
- `test_validate_config_reads_canonical_key`：`config_bot.WEIGHT_XGB` 为**模块级属性不存在**
  （`WEIGHT_XGB` 只作为 `build_profile_cfg` 内的 dict 键存在，非模块常量）
  —— [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L152-L153)。
- `test_profile_d_gate_settings[2]/[3]`：`p = get_profile(...)` 是扁平 dict，
  `p["D_GATE_SHADOW"]` 因无 per-profile 值回落 global `false` → `assert False is True`
  —— [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L193)、
  [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L125)。

**判定**：**修测试**（理由同 A）。

**最小改法**：权重集合加入 `"G"` 并改用现状权重值；`WEIGHT_XGB` 断言改为经 `get_profile(...)["WEIGHT_XGB"]`
读取；D-GATE 断言对齐现状（P2 `D_GATE_ENABLED=True`）。

---

## C. `tests/test_dry_run_gate.py` — 5 failed

**根因**：`close_position` 与 `update_order_tp` 现在**开头先调 `can_trade()`**：

- [fx_trade_bot_utils.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils.py#L323) `if not can_trade(...): return True`（SKIP CLOSE）
- [fx_trade_bot_utils.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils.py#L752) `if not can_trade(...): return {"ok": False, "status": "SKIPPED", ...}`

`can_trade` → `forex_market_closed`，其**首个动作就是发一次 `PricingInfo` 请求**，且**异常一律 fail-closed
（返回「已休市」）** —— [fx_trade_bot_utils.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils.py#L121-L145)。

测试的 `FakeAPI` 只桩了 `PositionDetails/OrderCreate/TradeCRCDO`，遇到 `PricingInfo` 抛
`AssertionError` → 被 `except Exception` 吞掉 → 判定「休市」。于是：
- `close_position` 记到 `["PricingInfo"]` 并返回 `True`（SKIP），期望 `["PositionDetails"]`/`"OrderCreate"` → 失败 3 例。
- `update_order_tp` 返回 `"SKIPPED"`，期望 `"DRY_RUN"` / `ok=True` → 失败 2 例。

**判定**：**修测试**。`can_trade` 前置守卫是**有意加入**的「MARKET_HALTED 跳过」语义，不是 bug。

**最小改法**：给 `FakeAPI.request` 增加 `"PricingInfo"` 分支，返回
`{"prices":[{"tradeable": True}]}`（= 市场开放），即可让 5 例恢复原断言。
（不要改 `can_trade`；`test_sl_update_*`、`test_dynamic_manager_defaults_to_live_behaviour` 三例目前已通过，
不受影响。）

---

## D. `tests/test_data_guard.py` — 3 failed（疑似**代码回归**）

**根因**：`data_guard` 的加固**只在 `fx_trade_bot_v683.py` 里落过地**，`v683→v685` 改名/换代时**丢掉了**。
证据链：

- `git log -S "from data_guard import" -- fx_trade_bot_v685.py` → **空**（v685 从未 import）。
- 加固来自提交 `6b8ad6f`（"minobugfix"），它只改了 `data_guard.py`、`fx_trade_bot_utils.py`、
  **`fx_trade_bot_v683.py`**、`strategy_decision.py`、`utils/indicator_provider.py`。
- 提交 `0ce2c19` 把测试目标路径从 `v683` 改到 `v685`（`fx_trade_bot_v683.py` 现已不存在），
  但没把那段 wiring 一起搬过来。

缺失的三块（v683 版本，见 `git show 6b8ad6f -- fx_trade_bot_v683.py`）：
1. `calculate_ema_slope` 的边界保护（空序列/短序列 `return None, None`，`lookback` 夹到实长）——
   v685 仍是裸实现 `ema_series.iloc[-1]` / `iloc[-lookback_bars]`：
   [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L628-L632)。
2. `evaluate_trend_and_tp` 的「数据不足」优雅返回（`get_safe_series` + `min_bars` 校验）——
   v685 无此守卫：[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L885-L911)。
3. 模块级 `from data_guard import ...` / `MIN_REQUIRED_BARS` 引用。

对应失败：
- `test_calculate_ema_slope_survives_empty_and_short_series` → `IndexError`（空序列 `iloc[-1]`）。
- `test_evaluate_trend_and_tp_returns_gracefully_on_thin_data` → `TypeError: missing 1 required positional
  argument: 'atr_pips'`（**双重问题**：v685 签名新增 `atr_pips` —— [L885-L895](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L885-L895)；
  且即便补上该参数，守卫也不存在）。
- `test_bot_wires_data_guard` → 源码无 `from data_guard import` / `MIN_REQUIRED_BARS`。

**判定**：**代码回归**（`v683→v685` 丢失加固）。注意 `v685` 通过 `fx_trade_bot_utils_v1`/`fx_trade_bot_utils`
**间接受** `data_guard` 保护（那两个模块 import 了 `get_safe_series/safe_last/trim_to_closed_candles`，
见 [fx_trade_bot_utils.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_utils.py#L10)），
但 bot 主文件自身的两处边界保护确实缺失。

**最小改法（二选一，需 Owner 裁定）**：
- **(a) 补回代码**：把 v683 的三块加固 port 进 v685（`calculate_ema_slope` 保护、`evaluate_trend_and_tp`
  的 `get_safe_series` 守卫、模块 import）。同时把测试调用补上 `atr_pips` 实参。**风险**：触碰主 bot 热路径。
- **(b) 认账为过时**：明确 v685 不再承担该加固（改由 utils 层兜底），把 3 个「业务接入点」测试标
  `xfail`/删除，并把目标改回「utils 层」。

---

## E. `tests/monte_carlo_yahoo_symbol_test.py` — 3 failed

**根因（表层）**：测试用 AST 在 `fx_h4_monte_carlo.py` 顶层找名为 `fetch_data` 的 `FunctionDef`，
`next(...)` 直接 `StopIteration`。该函数已改名为 **`fetch_h4_data`**
—— [fx_h4_monte_carlo.py](file:///home/ubuntu/projects/ai_training_cnn/fx_h4_monte_carlo.py#L82-L101)。

**根因（实质，需关注）**：`fetch_h4_data(pair)` 把 `pair` **原样**交给 `yf.download`，
**没有** `EUR_USD → EURUSD=X` 的翻译；而 `main()` 遍历的 `PAIRS` 取自 `config.DEFAULT_PAIRS`，
其值恰是 **OANDA 原生名**（`EUR_USD`…）—— [config.py](file:///home/ubuntu/projects/ai_training_cnn/config.py#L182-L189)、
[fx_h4_monte_carlo.py](file:///home/ubuntu/projects/ai_training_cnn/fx_h4_monte_carlo.py#L204-L210)。
即：H4 MC 实际会以 `EUR_USD` 去问 yfinance → 取数失败。
仓库中翻译能力其实已存在：
- [utils/prob_zone_sizing.py::to_mc_key](file:///home/ubuntu/projects/ai_training_cnn/utils/prob_zone_sizing.py#L178-L190)
- [utils/yahoo_finance.py::_to_yahoo_symbol](file:///home/ubuntu/projects/ai_training_cnn/utils/yahoo_finance.py#L50-L52)
- [utils/indicator_provider.py::translate_pair_to_yahoo](file:///home/ubuntu/projects/ai_training_cnn/utils/indicator_provider.py#L35)
（测试自身就以 `to_mc_key` 为翻译实现 —— [tests/monte_carlo_yahoo_symbol_test.py](file:///home/ubuntu/projects/ai_training_cnn/tests/monte_carlo_yahoo_symbol_test.py#L25-L46)。

**判定**：**代码侧**（改名时把翻译一起丢了；测试名/路径需同步）。

**最小改法**：在 `fetch_h4_data` 内先 `pair = to_mc_key(pair)` 再下载（两次 download 都用翻译后的符号）；
把测试的 `SCRIPT` 目标函数名改为 `fetch_h4_data`（或保留 `fetch_data` 别名）。
若确认「`config.DEFAULT_PAIRS` 传给 H4 MC 的路径」已废弃，则可判定 H4 MC 脚本整体弃用、测试删除 ——
**需 Owner 确认 H4 MC 是否仍在跑**。

---

## F. `tests/test_range_detector.py` — 1 failed

**根因**：`test_returns_false_for_trending` 的合成数据注释写明「last 5 days ≈0.8% range」，
隐含 `lookback_days=5`；但默认值取自 `config.RANGE_DETECT_LOOKBACK_DAYS`，现为 **3**
—— [config.py](file:///home/ubuntu/projects/ai_training_cnn/config.py#L155-L158)、
[utils/range_detector.py](file:///home/ubuntu/projects/ai_training_cnn/utils/range_detector.py#L17-L23)、
[utils/range_detector.py](file:///home/ubuntu/projects/ai_training_cnn/utils/range_detector.py#L36-L51)。
按 `lookback=3` 只取末 3 根，`range_pct ≈ 0.41% < 0.5%` → 被误判 `sideways=True`。
（该特性总开关 `ENABLE_RANGE_DETECTOR=False`，实际未启用。）

**判定**：**修测试**。

**最小改法**：测试显式传 `lookback_days=5`（与其自身注释一致），或按 `lookback=3` 重算合成数据。

---

## G. `tests/test_analyze_slope_diag.py` — 1 failed

**根因**：`analyze_slope_diag.py` 的 outcome 归属是「**首个命中的 outcome 模式即锁定**」
—— [analyze_slope_diag.py](file:///home/ubuntu/projects/ai_training_cnn/analyze_slope_diag.py#L140-L148)、
[analyze_slope_diag.py](file:///home/ubuntu/projects/ai_training_cnn/analyze_slope_diag.py#L51-L58)。
测试 fixture 对**同一候选**先记 `QUALIFIED` 再记 `EXECUTED`：
`rows[0].outcome` 在 `QUALIFIED` 处就被冻结为 `"qualified"`，而测试期望 `"executed"`
—— [tests/test_analyze_slope_diag.py](file:///home/ubuntu/projects/ai_training_cnn/tests/test_analyze_slope_diag.py#L121-L133)。
真实 bot 日志顺序亦是 `QUALIFIED`(L4378) → 可能 `REASON: FINAL`(L4460) → `EXECUTED`(L5384)
—— [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4378)、
[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4460)、
[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L5384)。

**判定**：**修代码**（测试更符合意图：同一候选应取**终态**）。纯离线分析脚本，风险低。

**最小改法**：在同一候选块（直到下一个 DIAG 行）内**继续扫描**并按优先级取终态
（`executed` > `qualified` > `rejected_score`/skip…），而不是首个命中即 break。
注意需先定义好优先级，避免「先 REASON 后 EXECUTED」之类的错配。

---

## H. `tests/test_phase3_runtime_containment.py` — 1 failed

**根因**：`test_p3t13_quick_flip_is_ml_independent` 以两个注释标记切片源码：
`# ─── QUICK-FLIP + REVISE SL/TP for OWNED positions ───`（[L4290](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4290)）
到 `# ─── MIN_STRENGTH_GAP gate ───`（[L4374](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4374)），
断言区间内同时含 `close_wrap` 与 `_revise_owned_position`
—— [tests/test_phase3_runtime_containment.py](file:///home/ubuntu/projects/ai_training_cnn/tests/test_phase3_runtime_containment.py#L593-L603)。
但 `[WHIPSAW-FIX 2026-12-25]` 之后，反手平仓被**推迟到执行时**才做，`close_wrap`（定义在
[L3828](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3828)）已不在该块内出现；
块内现仅剩 `_revise_owned_position`（[L4342](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4342)）。
**关键**：该测试的 ML 独立性循环（禁止 `strat_engine/model_wrapper/ml_init/generate_signal/model_p_up`）
**已通过**，失败仅发生在结构存在性断言。

**判定**：**修测试**。

**最小改法**：去掉 `"close_wrap" in region`，保留 `_revise_owned_position` 与「无 ML 符号」保证。

---

## J. 收集期 / 卫生问题

### J1. `tests/test_risk_control.py` → `ModuleNotFoundError: No module named 'risk_control_v1_1'`
该模块在本仓库**从未被 git 跟踪**（`git ls-files | grep risk_control` 仅命中测试本身；
`git log -- risk_control_v1_1.py` 为空）。属**孤儿测试**。
**判定/改法**：要么补回 `risk_control_v1_1.py`（若业务仍需要），要么把该测试文件删除或加 `pytest.importorskip`。

### J2. 根目录 `test_account_resolution.py` 冒充用例
它在 import 期执行逻辑并 `sys.exit(1 if failed else 0)`，导致 `python -m pytest -q` 直接
`INTERNALERROR ... SystemExit: 0`。建议移出 `tests/` 采集范围或改名为非 `test_*.py` 脚本。

---

## 附：按文件的完整失败清单（可直接对照）

```
A tests/test_unified_profiles.py ................ 13
B tests/test_config_resolution.py ............... 5
C tests/test_dry_run_gate.py .................... 5
D tests/test_data_guard.py ...................... 3
E tests/monte_carlo_yahoo_symbol_test.py ........ 3
F tests/test_range_detector.py .................. 1
G tests/test_analyze_slope_diag.py .............. 1
H tests/test_phase3_runtime_containment.py ...... 1
                                              = 32 failed
J1 tests/test_risk_control.py (collection) ...... 1 error
```

**总计**：**修测试 25 例**（A 13 / B 5 / C 5 / F 1 / H 1），**修代码 7 例**（D 3 / E 3 / G 1），
**待裁定 1 例 + 2 项卫生**（J1/J2）。
