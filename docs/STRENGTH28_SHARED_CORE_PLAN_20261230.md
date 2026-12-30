# 28 对强弱 + 综合打分「共享实现核」方案（两 bot 统一）

- **日期**：2026-12-30
- **类型**：**方案（proposal，只读产出）**。本文不改任何代码 / 参数 / cron / 配置文件。
- **状态**：🚧 **实施中（2026-12-30）**——Owner 已批准，进入实施。Owner 增补目标见 §10「避免冲突开仓」。
  - ✅ §7-1 建 `currency_strength.strength` 子包（注入式、零耦合移植）——已落地。
  - ✅ §7-2 parity golden（共享核 == 冻结 legacy，逐字段一致）——3 用例全绿。
  - ✅ §7-3 `gemini_ai/utils/strength_matrix_28.py` 改 shim（保留旧 API，调用点零改动）——`tests/test_strength_matrix_28.py` + `tests/test_unified_universe.py` 共 25 用例全绿；shim 输出 == 冻结 legacy 亦经 parity 验证。
  - ⏳ §7-4 抽 `scoring/composite.py`（G 可选）——待办。
  - ✅ §7-5 `ai_training_cnn` 观察层接线（开关默认 off）——已落地：`utils/strength_matrix_28.py` 薄适配层 + `mc_data.yml` 补 CHFJPY（27→28）+ `fx_trade_bot_v685.py` Step 1 后 fail-safe 影子调用；离线 `tests/test_strength_matrix_28.py` 4 用例全绿。
  - ✅ §10 冲突闸（入场硬闸 + 持仓软闸，开关默认 off）——已落地：`scheduled_runner_v3.py` 入场硬闸（`_pick_global_basket` 内 `alignment(pair, action) < 0` → 拒绝）+ 持仓软闸（`_conflict_gate_exit_scan_v31` 走既有 exit 通道）；离线 `tests/test_conflict_gate.py` 9 用例全绿（含 JPY 冲突场景复现）。
  - 分发：已按 §6.3-A 在 `ai-sprint` env 执行 `pip install -e currency_strength`；零耦合静态检查（§8-3）通过。
- **目标**：把 28 对横截面强弱（B 层）与六分量综合打分（A 层）抽成**一个零依赖共享包**，让 `ai_training_cnn` 与 `gemini_ai` **共用同一份实现**，从根上消除"两份代码各自漂移"的分叉。
- **前置事实**：`gemini_ai` **已具备并已启用** 28 对强弱（[run.env L157](file:///home/ubuntu/projects/gemini_ai/run.env#L157) `UNIFIED_28_ENABLED=true`；[strength_matrix_28.py L88](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L88) `enabled()` 默认开）。因此本方案**不是"给 gemini_ai 装新功能"**，而是**把已经跑起来的实现收敛为共享核**。
- **关联**：
  - [STRENGTH28_PORTING_PLAN_20261230.md](file:///home/ubuntu/projects/ai_training_cnn/docs/STRENGTH28_PORTING_PLAN_20261230.md)（移植方案；其 §6 已预告"下一步抽共享包"）
  - [28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md](file:///home/ubuntu/projects/ai_training_cnn/docs/entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md)（打分审计；§9.4 落地顺序）

---

## 0. TL;DR

- **分叉现状**：强弱引擎的**成熟实装在 `gemini_ai`**（28 对）；打分口径的**成熟实装在 `ai_training_cnn`**（六分量 + profile 权重 + G/ADX 调制）。两边**各有一半**，互为上游下游。
- **本方案**：把两层抽成一个零依赖包 `currency_strength`（沿用 [gemini_ai/currency_strength/](file:///home/ubuntu/projects/gemini_ai/currency_strength) 现有包名与 src-layout），两 bot 改为 `import` 同一份实现。
- **关键约束**：共享核**只做纯计算**——所有"项目相关"的东西（取数、universe、日志/状态路径、权重表、开关）一律**由调用方注入**，包内**禁止** `import utils.*` / `import config*` / 读项目路径。
- **零风险迁移**：`gemini_ai` 侧先加一层**兼容 shim**（`utils/strength_matrix_28.py` re-export 共享包），**调用点一行不改**；用 **parity golden 测试**证明"新旧输出逐字节一致"后再切换。
- **打分层收敛**：以 `ai_training_cnn` 的六分量实现为蓝本参数化抽取，**G 设计为可选分量**（`W_G=0` 即退化为 `gemini_ai` 的五分量口径），从而**一个实现同时覆盖 6 分量与 5 分量**。

---

## 1. 现状：分叉事实（代码证据）

| 维度 | `ai_training_cnn` | `gemini_ai` |
|---|---|---|
| **B 层 强弱引擎** | [strategy_helpers.py L194](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_helpers.py#L194) `build_strength_matrix()`：**6 币**、8 锚对、动量/ATR 加权均值 | [strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py)：**28 对**、OLS slope/ATR → 横截面 Z-score → EMA 衰减 + 方向一致性 |
| **A 层 综合打分** | [fx_trade_bot_v685.py L2406](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2406) `calc_weighted_score()`：**6 分量 S/R/G/A/X/M**，profile 权重、G 含 ADX 调制、MC 放大、X 回退 | [calc_weighted_score.py](file:///home/ubuntu/projects/gemini_ai/utils/calc_weighted_score.py)：**5 分量 S/R/A/X/M**，依赖模块级 globals（`W_S`/`min_conv`），**未发现任何 import（疑似孤儿/未接线）** |
| **强弱→打分用法** | `gap = strength_gap(matrix, base, quote)` → **进入 S 分量** | `basket_multiplier(report, ...)` → **仅排序乘子** + `s_idx["s28_alignment"]` 标注，未进打分 S |
| **取数** | `utils.trading_core.get_candles(inst, tf, n)` | 同左（[default_provider L452](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L452)）**签名一致，适配零改动** |
| **现成零依赖包** | 无 | [gemini_ai/currency_strength/](file:///home/ubuntu/projects/gemini_ai/currency_strength)：`pyproject.toml` `dependencies = []`，src-layout + 单元/回归测试。**但内含另一套设计**（`CompositeStrengthCalculator`：breadth/rank/normalization），**非**生产用的 `strength_matrix_28`；README 为空 |
| **测试** | `tests/test_currency_strength.py`（6 币） | `tests/test_strength_matrix_28.py`（28 对，离线 `FakeProvider`） |

**一句话**：`gemini_ai` 赢在 B 层，`ai_training_cnn` 赢在 A 层；两边都在各自 `utils/` 里私藏一份"不能给对面直接用"的实现。共享核就是把这两块拼成一份、各自去依赖。

---

## 2. 目标与非目标

**目标**
1. 单一事实来源：强弱引擎与打分公式**只有一份代码**，两 bot `import` 同一包。
2. 零项目耦合：包内不出现 `utils.*`、`config*`、项目路径、环境开关读取。
3. 可回滚：迁移期用 shim + parity 测试，任一步失败可瞬时退回旧实现。

**非目标**
- 不改任何**打分口径数值**（权重、除数、阈值）——那是 [28pair 审计 §9.4](file:///home/ubuntu/projects/ai_training_cnn/docs/entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) 的事，**与本次抽包解耦**。
- 不新增交易语义、不接候选源、不动白名单。
- 不做发布到私有 PyPI 的工程（可作后续，见 §9）。

---

## 3. 共享核边界（进包 / 留项目）

| 归属 | 内容 |
|---|---|
| **进包（纯计算，无 I/O）** | `tf_momentum` / `_true_range_atr`、`compute_pair_momentum`、`zscore`、`_bucketize`、`consistency_pairs` / `compute_ccy_consistency`、`TimeEma`（**注入 state_path**）、`StrengthReport` / `alignment` / `to_record`、`basket_multiplier`（**注入 weight**）、六分量 `composite_score`（**注入 weights/thresholds**） |
| **留项目（适配器）** | `CandleProvider`（包住各自的 `get_candles`）、`PairConfigProvider`（时间框架权重来源）、`UniverseProvider`（各自读 `mc_data.yml`）、`log_dir` / `state_path`、开关读取（`enabled()` / `basket_weight()`）、`append_record` 的目标目录 |
| **不进包亦不进项目** | 项目内既有的 `global_portfolio_router*.py`（包**不依赖**；universe 由调用方传入） |

> 设计原则：包暴露的每个函数，**凡是"值随项目而变"的参数一律显式入参**，不读全局、不读 env、不拼路径。

---

## 4. 包结构设计

以 [gemini_ai/currency_strength/](file:///home/ubuntu/projects/gemini_ai/currency_strength) 为宿主（已满足零依赖 + src-layout + 测试骨架），**新增生产子包**，与既有 proposal 代码并存互不干扰：

```
currency_strength/
├── pyproject.toml              # dependencies = []（已具备）
├── src/currency_strength/
│   ├── strength/               # B 层：从 strength_matrix_28.py 抽取
│   │   ├── __init__.py
│   │   ├── momentum.py         # tf_momentum / compute_pair_momentum / PairMomentum
│   │   ├── aggregate.py        # zscore / _bucketize / TimeEma
│   │   ├── consistency.py      # consistency_pairs / compute_ccy_consistency
│   │   ├── report.py           # StrengthReport / build_report / alignment / to_record
│   │   └── api.py              # compute_report() / basket_multiplier()（注入式总入口）
│   └── scoring/                # A 层：从 fx_trade_bot_v685.calc_weighted_score 抽取
│       ├── __init__.py
│       └── composite.py        # composite_score(..., weights, thresholds)（G 可选）
└── tests/
    └── parity/                 # 新增：golden parity（§8）
```

**关键签名（示意）**

```python
# strength/api.py
CandleProvider = Callable[[str, str], Optional[Dict[str, np.ndarray]]]
PairConfigProvider = Callable[[str], Dict[str, Any]]     # {"weights": {...}, ...}

def compute_report(
    provider: CandleProvider,
    universe: List[str],
    pair_config: PairConfigProvider,
    *,
    state_path: Optional[Path] = None,
    now: Optional[float] = None,
    half_life_sec: float = 6 * 3600,
    min_pairs: int = 24,
    required_ccy: Sequence[str] = (...),
) -> StrengthReport: ...

def basket_multiplier(report, inst, side, *, weight: float) -> float: ...

# scoring/composite.py
def composite_score(
    *, direction: str, gap: float, rsi: float, adx: float,
    xgb_prob: Optional[float], mc_pct_up: Optional[float],
    closes=None, regime_str: str = "",
    weights: Mapping[str, float],       # W_S/W_R/W_G/W_A/W_X/W_M（G 可缺省=0）
    thresholds: Mapping[str, float],    # MIN_CONVICTION 等
    options: Mapping[str, Any] = {},
) -> dict: ...
```

> **G 可选性**：`weights` 未提供 `W_G` 或为 0 时，`composite_score` 跳过 G 计算 → 输出即为 `gemini_ai` 的 5 分量口径；提供 `W_G` 与 `TREND_G_*` 参数即得 `ai_training_cnn` 的 6 分量口径。**一个实现，两套口径。**

---

## 5. 解耦点清单（必须从"硬编码"改为"注入"）

从 [strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py) 现状逐条列出必须改造处：

| # | 现状（硬耦合） | 位置 | 改造为 |
|---|---|---|---|
| 1 | `from global_portfolio_router_v1_1_5 import get_pair_config` | [L39-50](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L39-L50) | `pair_config: PairConfigProvider` 入参；默认实现留各项目侧 |
| 2 | `load_universe()` 内部 `__import__` router / 读 `mc_data.yml` | [L125](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L125) | `universe` 由调用方传入（保留一个"读 yml"的纯函数作 `backends/` 便利实现，但不进核心路径） |
| 3 | `ROOT` / `LOG_DIR` / `STATE_PATH` / `UNIVERSE_PATH` 由 `__file__` 推导 | [L52-55](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L52-L55) | `state_path` / `log_dir` 入参；两 bot 各写**自己**的 `logs/` |
| 4 | `default_provider` 内 `from utils.trading_core import get_candles` | [L452](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L452) | `provider` 入参（已有）；`default_provider` 移到各项目侧 |
| 5 | `enabled()` / `basket_weight()` 读 `os.environ` | [L86-98](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L86-L98) | 开关读取移出包；`basket_multiplier(..., weight=)` 入参 |
| 6 | `append_record` 拼 `LOG_DIR` 写 JSONL | [L533](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L533) | 包只产出 `to_record()` 字典；落盘由各项目侧决定 |
| 7 | 打分用模块级 `W_S`…/`min_conv` | [calc_weighted_score.py L69](file:///home/ubuntu/projects/gemini_ai/utils/calc_weighted_score.py#L69) | `weights()` / `thresholds()` 入参 |
| 8 | 常量 `REQUIRED_CCY` / `MIN_PAIRS` / `HALF_LIFE_SEC` | [L58-74](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L58-L74) | 保留为**默认值**，允许入参覆盖 |

> ✅ 已就绪：`CandleProvider`（[L77](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L77)）与 `safe_compute`（[L547](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py#L547)）的 fail-safe 设计**原样保留**，这正是能零耦合的前提。

---

## 6. 两 bot 接线方式

### 6.1 `gemini_ai`（先做，风险最低）
- 保留 `utils/strength_matrix_28.py` 文件名与函数名，**内部改为 re-export 共享包**（shim）：

```python
# utils/strength_matrix_28.py  ← 薄适配层（保留旧 API，调用点零改动）
from currency_strength.strength.api import compute_report, basket_multiplier as _bm
from currency_strength.strength.report import StrengthReport
from currency_strength.strength.momentum import PairMomentum

# 项目专属注入：provider / universe / pair_config / state_path / log_dir / enabled / weight
def safe_compute(provider=None, write_log=True): ...
def basket_multiplier(report, inst, side): ...   # 内部读 STRENGTH_28_BASKET_WEIGHT 后转调 _bm
```

- 现有调用点 **不动**：`scheduled_runner_v3.py` 的 [L107](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L107) / [L7688](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L7688) / [L5184](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L5184) / [L8031](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L8031) 保持 `_s28.safe_compute()` / `_s28.basket_multiplier(...)`。

### 6.2 `ai_training_cnn`（后做，依赖 6.1 通过 parity）
- 按 [移植方案 §4 路径 A](file:///home/ubuntu/projects/ai_training_cnn/docs/STRENGTH28_PORTING_PLAN_20261230.md) 接**观察层**：新增薄适配 `utils/strength_matrix_28.py`（provider 包住 `utils.trading_core.get_candles`；universe 读本项目 `mc_data.yml`；`state_path` 指本项目 `logs/`），开关 `STRENGTH_28_ENABLED` 默认 **off**。
- **打分层**暂不接（保持现 6 分量不动）；待 B 层观察期结束后，再让 `composite_score(weights=profile权重表)` 与现有 `calc_weighted_score` 做一次口径比对（§9 待确认②）。

### 6.3 分发（两项目如何"共用一份"）
两个项目是同机同级目录，最小可行路径：

| 方案 | 做法 | 适用 |
|---|---|---|
| **A. 本地可编辑安装（推荐起步）** | 在**两个项目的 venv** 各 `pip install -e /path/to/currency_strength` | 同机开发，改动即时生效 |
| B. Git submodule / subtree | 把包作为子模块挂进两仓库 | 需要版本化、可追溯 |
| C. 私有索引发布 | 打包发私有 PyPI | 多机/多人、正式发布 |

> 若两 bot 运行在**不同 venv**，A 需要在各自 venv 各装一次（同一份源码目录）；此为本方案默认假设，需在 §9 确认。

---

## 7. 分步落地（每步独立可回滚）

| 步 | 内容 | 验收 | 回滚 |
|---|---|---|---|
| **1** | 在 `currency_strength` 新增 `strength/` 子包：把 [strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py) 逻辑**原样**搬入，按 §5 改注入式；`pyproject.toml` 补 `[tool.setuptools.packages.find] where=["src"]` | `pytest currency_strength/tests -q` 全绿（含原 28 对用例改造后的版本） | 删子包 |
| **2** | 新增 **parity golden 测试**：对同一组合成蜡烛，共享包输出 == 旧 `strength_matrix_28` 输出（逐字段相等） | parity 全绿 | — |
| **3** | `gemini_ai/utils/strength_matrix_28.py` 改 shim（保留 API） | 现有 `tests/test_strength_matrix_28.py` 全绿；`scheduled_runner_v3` 冒烟跑一轮，`logs/strength_28_*.jsonl` 与改造前**逐字节一致** | 恢复原文件 |
| **4** | 抽 `scoring/composite.py`（G 可选），以 `ai_training_cnn` 六分量为蓝本；补单测 | 对 v685 现有样本，`composite_score(W_G=v)` == 现 `calc_weighted_score` | 删子包 |
| **5** | `ai_training_cnn` 接观察层（§6.2，开关默认 off） | 开开关生成 `logs/strength_28_*.jsonl`；关开关行为 diff 仅"新增" | 关开关 / 删适配 |
| **6** | （可选）两 bot 打分统一切到 `composite_score` | 分数分布比对报告；回归无新增失败 | 逐点切回 |

**顺序要点**：**先 3（gemini_ai shim，零外部改动）→ 再 5（ai_training_cnn 观察层）**；打分层（4/6）与 B 层解耦，可独立推进。

---

## 8. 验收与测试

1. **parity golden（核心验收）**：同一 `(universe, provider, now, state)` 下，新共享核输出与旧实现**逐字段相等**（含 `ccy_blended` 浮点、`alignment`、`basket_multiplier`）。这是"零行为变化"的硬证据。
2. **离线可测**：沿用 [test_strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/tests/test_strength_matrix_28.py) 的 `FakeProvider` 模式；`safe_compute(provider=boom) is None`。
3. **零耦合静态检查**：对共享包源码 `grep -E "import (utils|config)|from (utils|config)|os.environ"` 应为**空**（防回归）。
4. **双 bot 冒烟**：各自跑一轮，日志 JSONL 与迁移前一致（gemini_ai）/ 仅新增（ai_training_cnn）。

---

## 9. 风险与待确认

**风险**
- **隐式行为差异**：`gemini_ai` 的 `pair_config` 路由默认（内置 `H1:0.4/H4:0.6`）与 router 实际返回值可能有别；parity 测试须覆盖"router 路径"与"内置兜底路径"两种。
- **浮点一致性**：搬移代码时若顺手动 `np.polyfit`/`np.mean` 顺序，可能引入末位差异 → 违反 parity。**搬移阶段严格"复制不改"**。
- **state 文件冲突**：若两 bot 共用同一 `strength_28_state.json` 会互相污染 EMA → §5-③ 强制 `state_path` 注入，各写各的。
- **venv 差异**：见 §6.3 假设。

**待确认**
1. 分发方式：先用 **A（本地 editable 安装）** 是否可接受？（否则转 submodule / 私有索引）
2. 打分层是否**本次一并**收敛，还是**仅做 B 层**、A 层留到观察期后？（建议：本次只做 B 层 + 抽出 A 层代码但不切换）
3. `gemini_ai` 侧 shim 期间，是否**冻结** `strength_matrix_28.py` 的独立改动（避免 parity 失效）？
4. 现有 [currency_strength](file:///home/ubuntu/projects/gemini_ai/currency_strength) 内的 **proposal 代码**（`CompositeStrengthCalculator`）与 `ai-sprint/` 目录：保留并存，还是随本次整理归并/清理？
5. 包名沿用 `currency-strength` 还是另起（如 `fx-strength-core`）以避免与 proposal 设计混淆？

---

## 10. 避免冲突开仓（Owner 增补，2026-12-30）

- **触发**：Owner 报告 `gemini_ai` 在「JPY 全面走强」时仍持 **USD/JPY LONG**（1 Unit）——与同账户其余 JPY 交叉盘（EUR/JPY、GBP/JPY、AUD/JPY 均 SHORT）方向相悖。
- **重要区分（务必先读）**：本方案 §1–§9 是**零行为变化的收敛重构**（parity **逐字节一致**）。**它不会修复该冲突**——重构只会原样保留现状。要"避免冲突开仓"，须**另叠一项行为变更**（§10.2），两者**分开发布、独立回滚**。
- **§10.1 现状根因（只读核查）**：
  1. `gemini_ai` 已算 `ccy_consistency`，但**仅作软权重**并入 `adjusted_score`（[scheduled_runner_v3.py L5048-L5058](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L5048-L5058)，`w_cons=0.30`）→ 方向冲突**只减分、不拦截**。
  2. 已存在 `JPY RANK GATE`（[custom_strategy_v31.py L1278](file:///home/ubuntu/projects/gemini_ai/custom_strategy_v31.py#L1278)）：JPY 排名居中 → 禁开新 JPY 单。但它是**策略局部**（`BaseCurrencyTrendStrategy(quote_ccy="JPY")`）、**仅 JPY**、**只管新开仓**，且依赖 `JPY_REQUIRE_EXTREME_RANK`。
  3. 对**已存在**的反向仓位，缺"主题翻转 → 平/减仓"回收规则 → 故"仓位还在"。
- **§10.2 拟增行为闸（口径待 Owner 确认）**：
  - **入场闸（硬）**：`sign(strength_gap(pair))` 须与 `ccy_blended` 横截面共识同向；反向 → **拒绝开仓**。复用共享核 `alignment()` / `ccy_consistency`，天然对 **28 对通用**（不限于 JPY），从而替代/泛化现有 JPY 专用闸。
  - **持仓闸（软，可配）**：当长期一致性 ≥ 阈值（"主题确立"）且**已持反向仓** → 触发减仓/平仓复审（**沿用既有 exit 通道**，不新增下单路径）。
  - **开关**：`CONFLICT_GATE_ENABLED`（默认 **off**，观察期后开）；与 `STRENGTH_28_*` 开关**解耦**。
- **§10.3 落地顺序**：共享核（§7 步 1–3）→ `ai_training_cnn` 观察层（步 5）→ **冲突闸（本节）**。冲突闸必须在共享核 parity 通过、`alignment()` 输出稳定后再接，避免口径漂移。
- **§10.4 与"共享核"的关系**：共享核解决的问题是"两 bot 用**同一套**强弱数字"；冲突闸解决的是"**拿这套数字去拦截自相矛盾的下单**"。二者互补：**没有共享核，冲突闸在各 bot 里会各写一份、再次分叉**。

---

## 11. 只读声明

- 本文为方案产出：**未修改**任何代码 / 参数 / cron / 配置文件；未在两个项目内新增/删除文件（本文档除外）。
- 证据（已核验）：
  - `gemini_ai`：[utils/strength_matrix_28.py](file:///home/ubuntu/projects/gemini_ai/utils/strength_matrix_28.py)（L39-98 / L125 / L452 / L533 / L547 / L565）、[utils/calc_weighted_score.py](file:///home/ubuntu/projects/gemini_ai/utils/calc_weighted_score.py)、[currency_strength/pyproject.toml](file:///home/ubuntu/projects/gemini_ai/currency_strength/pyproject.toml)、[currency_strength/src/currency_strength/__init__.py](file:///home/ubuntu/projects/gemini_ai/currency_strength/src/currency_strength/__init__.py)、[run.env L157](file:///home/ubuntu/projects/gemini_ai/run.env#L157)、[scheduled_runner_v3.py](file:///home/ubuntu/projects/gemini_ai/scheduled_runner_v3.py#L107)
  - `ai_training_cnn`：[fx_trade_bot_v685.py L2406-L2591](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2406-L2591)、[utils/strategy_helpers.py L194-L219](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_helpers.py#L194-L219)
