# P3 · 28 对离线回放 —— 工作总结（2027-01-02）

- 范围：C2 扩展 28 对（6→8 币，加 NZD/CAD）的 **P3 离线回放入口**及其口径收敛
- 分支：`feat/c2-28pairs`
- 基线：远端 `2e16918` ＋ 本地未提交改动（per-as-of `--signals`）
- 性质：只读回放，不连交易接口、不下单、不写状态

## 1. 交付时序

| 环节 | 状态 | 位置 |
|---|---|---|
| 主代码 `get_pair_momentum` 只吃**已收盘** bar（实盘/回放 gap 口径统一）| ✅ 提交 `2e16918` | `utils/strategy_helpers.py` |
| 回放 look-ahead 过滤：只保留 `开始时间 + 周期 ≤ as-of` 的已收盘 bar | ✅ 提交 `2e16918` | `utils/replay_28_pairs.py` |
| 回放休市跳过：最新已收盘参考 bar 未变则跳过该 as-of 点 | ✅ 提交 `2e16918` | 同上 |
| 回放 **per-as-of** `--signals`：按 as-of 注入 X/M（契约 `{pair: {as_of_iso: {xgb_prob, mc_pct_up}}}`）| 🟡 完成，**未提交** | 同上 |
| 健壮性：未知周期透传、坏时间戳跳过（不崩整轮）| ✅ 本树已具备 | 同上 |

## 2. 产物清单

- `docs/C2/P3_REPLAY_20270101.{json,md}` —— 本树产物，窗口 `12/31 → 01/01`，**196 条**。
- `docs/C2/P3_REPLAY_20270102_claude.{json,md}` —— Claude 广窗产物（见 §4），窗口 `12/07 → 01/01`，**3,024 条**。
- 代码：`utils/replay_28_pairs.py`（本树）／`utils/replay_28_pairs_claude.py`（Claude 版，对照用）。
- 测试：`tests/test_replay_28_pairs.py`（本树，25 例）／`tests/test_replay_28_pairs_claude.py`（Claude 版）。

## 3. 验证证据

- 本树全量：**658 passed / 1 skipped**（不含 Claude 上传的测试文件；含之则 671 passed + 4 failed，4 个失败系该文件 import 名指向本树模块、引用 Claude 专属 API，非真实缺陷）。
- Claude 广窗产物复算（独立用其 `.json`）——**逐格命中**其报告：

| S 除数 | 顶格率(全体) | 12/07–18 | 12/21–31 |
|---|---|---|---|
| 3.5（现行）| 20.0% | 23.1% | 16.1% |
| 5 | 8.1% | 10.8% | 4.8% |
| **6** | **4.6%** | **6.7%** | **2.0%** |
| 7 | 2.5% | 4.0% | 0.6% |

- 结构核对：3,024 条 = 108 as-of 点 × 28 对；18 个交易日；未跳过点 108 ＋ 跳过 48 = 156（26 天 × 6 点/天）。自洽。

## 4. 与 Claude 版对照

| 维度 | 结论 |
|---|---|
| **两边一致** | `gap_raw` 与 X/M 无关（纯 `build_strength_matrix` + `strength_gap`）→ **可**用于定 S 除数；`FINAL`/达标率在 PARTIAL（X 合成、M≡50）下**失真** → **不可**用于 `MIN_CONVICTION`；look-ahead 必须修（都修了）|
| **本树更优** | 报告警示更强；功能更全（per-as-of `--signals`）；健壮性更好（未知周期 / 坏时间戳）|
| **Claude 更优** | 广窗数据（3,024 vs 196）；取数 `count+1` 凑满；M15 新鲜度判休市（含窗口首点）；空结果不落盘；保留跳过时间戳清单 |
| **不可直接比** | 两窗口不同：本树 196（`12/31→01/01`，跨假期、清淡）；Claude 3,024（`12/07→01/01`）|
| **不在本树** | Claude 版代码有一处**实盘无开关**的改动诉求，见 §5-3 |

## 5. 待决策（Owner）

1. **S 除数 3.5 → 6？** Claude 建议 6（顶格压到 4.6%、中位 S 50→29）。**但那是 Claude 代码跑的数据**；若要落到本树，建议在本树按同窗口 `12/07→01/01` 用 `2e16918` 复跑核对（见 §6-A）。
2. **`MIN_CONVICTION` 必须与除数同批改**：PARTIAL 下无法定，需按 as-of 注入真实 X/M（即 §1 的 `--signals` + 一个 sidecar 生成器）。
3. **实盘"只吃已收盘 bar"无 feature switch**：`2e16918` 对 `get_pair_momentum` 的改动**无条件生效**，而 C2 其余改动（如 `C2_CCY8_ENABLED`）默认关。需确认维持现状，还是包开关（见 §6-C）。

## 6. 后续动作说明

- **A. 本树同窗口复跑核 S=6**：在 `2e16918` 上回放 `2026-12-07T00:00:00Z → 2027-01-01T23:19:12Z`（OANDA 只读），得本树的 `gap_raw`/S 分布，重算 §3 表，确认 6 是否成立。产出拟落 `docs/C2/P3_REPLAY_20270102.{json,md}`。零主代码改动、零下单。
- **B. 本文档**。
- **C. 实盘开关**：把 `get_pair_momentum` 的"丢未收盘 bar"放入开关后再上线（默认可讨论），或在 W5 校准完成前维持现状。

## 附录：关键命令

```
python -m pytest tests/test_replay_28_pairs.py -q          # 25 passed
python -m pytest -q                                        # 658 passed / 1 skipped（不含 Claude 测试文件）
python utils/replay_28_pairs.py --provider oanda           # 默认窗口 = now 起回溯
```
