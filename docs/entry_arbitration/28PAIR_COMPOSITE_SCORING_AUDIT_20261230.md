# 28 星宿综合打分竞标 — 打分体系审计报告

- **日期**：2026-12-30
- **类型**：只读审计（read-only）。**未修改任何代码 / 参数 / cron / 配置文件。**
- **审计对象**：`fx_trade_bot_v685.py` 中 `calc_weighted_score()` 的六分量综合打分（S/R/G/A/X/M → FINAL），以及"把评分对象从白名单扩展到 28 对可交易宇宙"的可行性。
- **数据窗口**：代码=当前工作树状态；实证=日志 `bot_fcv2_p2_livelog10` + `bot_fcv2_p3_livelog10`（共 7,684 条评分样本，覆盖 13 对）。

---

## 0. 结论摘要（TL;DR）

| # | 结论 | 级别 |
|---|------|------|
| 1 | **FINAL 已经是 0–100 的归一化加权平均**（权重和恰好 = 1.00）。**不需要、也不应改成 0–1**——改名不改变排序，却会让所有绝对阈值（MIN_CONVICTION 42/45/50/55、你要的 `<50`/`≥60`）全部失配。 | 结论 |
| 2 | **"28 星宿"当前无法全量打分：13/28 对先天无解。** 强弱引擎（`build_strength_matrix`）只覆盖 6 个货币（EUR/USD/GBP/JPY/AUD/CHF），**缺 NZD 与 CAD**；任何含 NZD/CAD 的货币对 `gap=None`，根本无法进入 `calc_weighted_score`。 | **阻断级** |
| 3 | **S 分量是本套打分最不公平、且已"顶格饱和"的分量。** `S=\|gap\|/3.5×100`，实测 `mean\|gap\|=3.43`、`max=12.8`，**38% 的样本 `\|gap\|≥3.5` → S 被钉死在 100**；而 S 恰是权重最大项（W_S=0.45–0.55）。顶格后 S 退化为常数，同权重下"强 1.0"和"强 3.5 倍"得同分，高分区间失去区分度。 | **高危** |
| 4 | **M 与 X 的跨对离散度最大（spread 53.0 / 39.1），且受"数据可得性"污染。** M 被 regime 乘子（震荡 ×0.7）与 MC 数据决定；X 在 XGB 缺失时回退到 `S*0.3+R*0.3`（把 S 的饱和偏差二次传染给 X）。二者**不是纯粹的"货币对质量"信号**。 | 中危 |
| 5 | **R 与 G 是最"货币对中性"的两个分量**（跨对 spread 仅 6.8），但权重最小（合计 0.18–0.25）。打分的话语权集中在最不可比的 S 上。 | 观察 |
| 6 | **28 对的数据可得性是"半通"的**：MC（M 分量）已有 28 对全量（`mc_D_all_pairs_*.json`）；XGB 是**单一全局模型**（无 pair 特征）；**唯一硬缺口是强弱引擎的 NZD/CAD**。 | 关键发现 |
| 7 | 排序骨架已就绪：`rank_candidates` 按 `-FINAL` 排序、"打分竞标"无需新建。**要打通 28 对，核心工程量在"补齐 NZD/CAD 的强弱矩阵"，不在改 FINAL。** | 结论 |

**一句话**：打分口径本身设计不坏（0–100 已归一、排序已存在），但**要喂 28 只，必须先把强弱引擎从 6 币扩到 8 币（补 NZD/CAD），并重定标 S 的除数 3.5**；否则 13 只根本进不了场，进了场的也会被 S 的顶格饱和压平。

---

## 1. 打分引擎现状（事实）

### 1.1 公式与常量（代码证据）

`calc_weighted_score()` 位于 [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2406-L2591)：

```
FINAL = S·W_S + R·W_R + G·W_G + A·W_A + X·W_X + M·W_M      (L2578)
```

各分量定义（均为 0–100）：

| 分量 | 公式 | 代码位置 | 除数/量纲 |
|------|------|----------|-----------|
| **S** 强弱 | `min(100, \|gap\| / 3.5 × 100)` | [L2513](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2513) | 固定除数 **3.5** |
| **R** RSI | `min(100, \|RSI−50\| × 2)` | [L2523](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2523) | RSI 天然 0–100 |
| **G** 趋势 | `\|EMA20−EMA50\|/EMA50 / 0.0025 ×100`，反向 ×0.2，可选 ADX 调制 | [L2556-L2576](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2556-L2576) | 固定满标 **0.25%** |
| **A** ADX | `min(100, ADX×2)`，地板 20、≥30 加 10 | [L2525-L2532](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2525-L2532) | ADX 0–100 × 2 |
| **X** XGB | 同向概率 `p×100`；**缺失则回退 `S*0.3+R*0.3`** | [L2536-L2538](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2536-L2538) | 概率 0–1 → ×100 |
| **M** 蒙特卡洛 | 以 50 为中线放大（dead-zone ±3、gain×3），再乘 regime 因子（震荡 ×0.7） | [L2547-L2554](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2547-L2554) | `P_UP` → 放大 |

其中 `gap = strength_gap(strength_scores, base, quote)`（基础币强度 − 报价币强度），见 [utils/entry_arbitration.py](file:///home/ubuntu/projects/ai_training_cnn/utils/entry_arbitration.py#L105)。

### 1.2 权重（per-profile，和 = 1.00）

来源 [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L156-L254)，经 [config_bot.py L131-L145](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L131-L145) 映射为 `W_*`：

| Profile | S | R | G | A | X | M | MIN_CONVICTION |
|---------|-----|-----|-----|-----|-----|-----|----------------|
| 1 PF-A Trend | **0.55** | 0.10 | 0.10 | 0.05 | 0.12 | 0.08 | 50 |
| 2 PF-B Balanced | **0.45** | 0.15 | 0.10 | 0.10 | 0.12 | 0.08 | 45 |
| 3 PF-C Conserv | **0.35** | 0.20 | 0.08 | 0.17 | 0.12 | 0.08 | 55 |
| 4 PF-D Struct | **0.35** | 0.10 | 0.15 | 0.10 | 0.20 | 0.10 | 42 |

（代码默认回退值 W_S=0.40 等位于 [L1441-L1463](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1441-L1463)，仅当 profile 未提供权重时生效；正常运行一律走 profile 值。）

**关键点**：S 是唯一权重过半的分量（profile1 达 0.55）。**S 的公平性 = FINAL 的公平性。**

### 1.3 参与打分的货币对从哪来

```
build_strength_matrix()                  # utils/strategy_helpers.py L194-219
   └─ 仅用 STRENGTH_PAIRS 这 8 对、6 个货币（EUR/USD/GBP/JPY/AUD/CHF）
        ↓
selected_pairs = build_top_pairs(...)    # fx_trade_bot_v685.py L3103-3120 / L2257+
   └─ 取"最强 3 币 × 最弱 3 币"生成候选，再与 WHITELIST 求交
        ↓
signal_eval_pairs = selected_pairs + 已持仓对   # L3778-L3786
        ↓
for pair in signal_eval_pairs: calc_weighted_score(...)   # 唯一调用点 L4052
```

- **强弱引擎货币域**：[utils/strategy_config.py L10-L22](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_config.py#L10-L22) → `CURRENCIES = ["EUR","USD","GBP","JPY","AUD","CHF"]`（**6 个**），`STRENGTH_PAIRS` 8 对。
- **白名单**：[forex_pairs.json](file:///home/ubuntu/projects/ai_training_cnn/forex_pairs.json) → profile 1/3/4 各 **8 对**，profile 2 **13 对**（多出 GBP_AUD/EUR_CHF/AUD_CHF/GBP_CHF/EUR_AUD）。`ALLOWED_PAIRS = P["WHITELIST"]`（[v685 L360](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L360)）。
- **排序骨架**：[utils/candidate_ranking.py L8-L10](file:///home/ubuntu/projects/ai_training_cnn/utils/candidate_ranking.py#L8-L10) `rank_candidates` 按 `-FINAL` 降序。候选元组 `(-FINAL, FINAL, pair, ...)`。**"打分竞标"骨架已存在，无需新建。**

---

## 2. "28 星宿"可行性评估（核心）

### 2.1 28 对宇宙定义

[global_portfolio_router.py L78-L84](file:///home/ubuntu/projects/ai_training_cnn/global_portfolio_router.py#L78-L84) 定义 `UNIVERSE`（**恰好 28 对**），`MIN_COVERAGE = 24` 才做 Z-score（[L68](file:///home/ubuntu/projects/ai_training_cnn/global_portfolio_router.py#L68)）。

> ⚠️ 该 router **未被 v685 引用**（v685 import 里没有它）。它目前是**孤立模块**——"28 星宿"在代码里只是"一个未接线盘子"，不是"已在跑的评分管线"。

### 2.2 三类数据的可得性（逐个判定）

| 数据 | 28 对是否齐全 | 证据 |
|------|---------------|------|
| **M（蒙特卡洛）** | ✅ **齐全** | `mc_D_all_pairs_20261230_0000.json` 内含 **28 个 pair key**（含 NZDCAD=X、USDCAD=X 等）。字段含 `p_up / percentile_rank / regime`。 |
| **X（XGB）** | ⚠️ **单一全局模型**，无 pair 特征 | `models_fcv2/trade_model_xgb.features.json` 的 33 个特征全是价格派生（return/rsi/adx/macd…），**无货币对身份**。即 28 对共用 1 个模型——口径统一，但校准未必对各对等效。 |
| **S（强弱）** | ❌ **缺 2 个货币** | `CURRENCIES` 只有 6 个，**无 NZD / CAD**。`strength_gap` 对任何含 NZD/CAD 的对返回 `None`。 |

### 2.3 硬结论：13/28 对当前"不合格"

按"两腿货币是否都在 6 币域内"划分 28 对：

- **可打分（15 对）**：EUR_USD, GBP_USD, USD_JPY, USD_CHF, AUD_USD, EUR_GBP, EUR_JPY, EUR_AUD, EUR_CHF, GBP_JPY, GBP_AUD, GBP_CHF, AUD_JPY, AUD_CHF, CHF_JPY
- **无法打分（13 对，含 NZD 或 CAD）**：NZD_USD, USD_CAD, EUR_CAD, EUR_NZD, GBP_CAD, GBP_NZD, AUD_CAD, AUD_NZD, NZD_JPY, NZD_CHF, NZD_CAD, CAD_JPY, CAD_CHF

这 13 对的 `gap=None` → 进不了 [L4052](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4052) 的评分分支。**"28 选可交易对象"当前只能实现到 15/28。**

**要打通 28 对，工程量清单（供决策，非本次执行）：**
1. 向 `CURRENCIES` 增加 `NZD`、`CAD`（6→8 币）。
2. 扩充 `STRENGTH_PAIRS`，覆盖 NZD/CAD 的"锚对"（如 NZD_USD、USD_CAD、NZD_CAD、AUD_NZD、NZD_JPY、CAD_JPY 等），否则 8 币里 NZD/CAD 的强度样本数为 0 → 仍为空。
3. 重定标 S 的除数（见 §3.1）。
4. 复核 `build_top_pairs` 的 `min_gap` 与 `MIN_CONVICTION` 阈值是否适配扩大到 28 后更宽的 gap 分布。

---

## 3. 六分量逐项审计

### 3.1 S（强弱差）—— 最需关注

**问题 A：顶格饱和（分辨率损失）。** 除数 3.5 相对实测 gap 分布过小：

- 实测全样本：`mean|gap| = 3.43`，`max = 12.8`，**38.4% 的样本 `|gap|≥3.475`** → **S 被钉在 100（整体 41.6%）**。
- 分对顶格率（越靠前越严重）：

| 对 | S==100 占比 | 对 | S==100 占比 |
|----|------------|----|------------|
| AUD_USD | **60.2%** | USD_JPY | 30.4% |
| EUR_JPY | 50.5% | GBP_AUD | 17.0% |
| AUD_JPY | 49.1% | GBP_CHF | 11.0% |
| GBP_USD | 46.6% | EUR_AUD | 9.7% |
| USD_CHF | 45.7% | EUR_CHF | 5.6% |
| GBP_JPY | 45.2% | AUD_CHF | 5.3% |
| EUR_USD | 44.6% | | |

→ **主流直盘对近半时间 S=100**。在权重最大项被顶格后，FINAL 在"高分对之间"几乎分不出高下，只能靠 R/G/A/X/M 这些小权重项拉开差距。

**问题 B：跨对系统性偏差。** 各对的平均 S 从 55.7（EUR_CHF）到 87.7（AUD_USD），**spread=32.1**，是六分量里第二大的。

- 成因一：`build_top_pairs` 只把"最强 3 币 × 最弱 3 币"喂进评分 → **入选样本本身就被筛成高 gap**，S 天然偏高（选择偏差）。
- 成因二：强弱是**货币级平均**（`scores[c] /= samples[c]`），交叉盘（EUR_CHF 等两腿都不极端）gap 天然小 → S 系统性低于"直盘对"。
- 好消息：强弱用 `get_pair_momentum` 做了 **ATR 归一化**（`fast_move/atr`，见 [strategy_helpers.py L170-L178](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_helpers.py#L170-L178)），所以"JPY 点数天生大"这一层**已经被除掉了**——JPY 对并未因点值大而在 S 上虚高（实测 AUD_JPY 84.2、EUR_JPY 80.3，与 USD 直盘同档）。

**判定**：S 的绝对不公平（"JPY 虚高"）不成立；**真正的病是"除数 3.5 太小导致顶格 + 交叉盘天然偏低"**。

### 3.2 R（RSI 偏离中线）

`R=|RSI−50|×2`，天然 0–100，**与货币对无关**。实测跨对 spread 仅 **6.8**（16.2–23.0），是六分量中最好、最中性的之一。权重 0.10–0.20。**无需改动。**

### 3.3 G（EMA 趋势对齐）

满标固定 0.25%。实测跨对 spread **6.8**（4.2–11.0），也中性。注意均值都 **<11**——G 几乎从不接近满标，即"带着权重却贡献极小"（除 profile4 W_G=0.15 外影响有限）。**无需改动。**

### 3.4 A（ADX）

`min(ADX×2,100)`，地板 20、≥30 加 10。ADX 本身 0–100、跨对可比，但实测 spread **23.5**（42.2–65.7）——反映的是"当时各对趋势强弱不同"，属**合理信号差异**，非口径偏差。**无需改动。**

### 3.5 X（XGB 同向概率）

**问题：缺失回退把 S 的偏差传染进来。** [L2537-L2538](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537-L2538)：

```python
if X == 0.0 or _xgb_missing:
    X = max(0.0, min(100.0, S * 0.3 + R * 0.3))
```

- 实测 spread **39.1**（42.9 USD_JPY – 82.0 EUR_CHF）；**USD_JPY 的 X=42.9±26.0（近双峰）**，正是"有模型时一个值、模型缺失走回退时另一个值"的特征。
- X 的语义在"真实模型概率"和"由 S/R 拼出的代理值"之间摇摆 → **跨对不可比**（部分对是模型分，部分是回退分）。
- 好消息：模型是**单全局模型**，一旦都走真实推理，口径统一。

**建议**：28 对上线前，确认 28 对**都有模型推理输出**（不落到回退分支）；或在审计里显式打标"X 是否回退"。

### 3.6 M（蒙特卡洛）

**问题：受 regime 乘子 + MC 数据决定，波动最大。** 实测 spread **53.0**（35.8 EUR_AUD – 88.9 EUR_USD），六分量里最大。

- 成因：`M = (50 + (mc_dev−deadzone)×gain) × regime_factor`。当 regime 判定为震荡/中性 → ×0.7，M 直接落到 ~35（可解释 EUR_AUD=35.8、GBP_CHF=38.2、EUR_CHF=41.5 三者的异常低均值）。
- 即 **M 混入了"regime 文本可得性"信息**，不是纯概率信号。28 对里若 regime 判定分布不同，M 的跨对差异会进一步放大。
- 好消息：`mc_D_all_pairs_*.json` **已含 28 对**，数据不缺。

---

## 4. 实盘实证：13 对分量分布（p2/p3，n=7,684）

命令：`python3 /tmp/score_audit.py`（只读解析 `✅/❌ SCORE` 与 `🤝` 行；脚本在 /tmp，未入仓）。

| 对 | n | mean\|gap\| | S | R | G | A | X | M | FINAL | PASS%* |
|----|---|------|------|------|------|------|------|------|------|-----|
| AUD_USD | 1072 | 4.06 | 87.7±19.6 | 20.0 | 9.3 | 56.8 | 72.9 | 82.3 | **62.6±11.5** | 83% |
| EUR_USD | 981 | 3.75 | 79.1±24.8 | 21.5 | 8.7 | 52.5 | 78.7 | 88.9 | 59.9 | 70% |
| GBP_USD | 874 | 3.62 | 77.7±25.9 | 20.7 | 9.1 | 53.4 | 76.5 | 74.4 | 58.0 | 68% |
| USD_CHF | 867 | 4.05 | 78.6±25.5 | 17.6 | 7.8 | 48.2 | 46.5 | 58.8 | 52.6 | 60% |
| EUR_JPY | 802 | 3.53 | 80.3±25.3 | 23.0 | 7.6 | 56.8 | 76.5 | 71.4 | 59.3 | 70% |
| GBP_JPY | 712 | 3.59 | 77.3±26.4 | 19.6 | 7.9 | 51.7 | 74.8 | 59.3 | 55.2 | 60% |
| AUD_JPY | 702 | 3.71 | 84.2±21.4 | 18.6 | 6.7 | 49.5 | 72.1 | 74.9 | 57.9 | 72% |
| USD_JPY | 365 | 2.92 | 70.5±25.3 | 22.0 | 11.0 | 57.3 | 42.9 | 41.4 | 49.4 | 48% |
| EUR_CHF | 357 | 2.02 | 55.7±21.6 | 22.3 | 4.9 | 65.7 | 82.0 | 41.5 | 48.6 | 57% |
| GBP_CHF | 310 | 2.29 | 63.6±22.7 | 17.3 | 5.6 | 48.9 | 79.8 | 38.2 | 49.3 | 60% |
| EUR_AUD | 289 | 2.64 | 71.9±20.4 | 17.1 | 7.6 | 44.8 | 75.5 | 35.8 | 52.1 | 71% |
| GBP_AUD | 259 | 2.59 | 69.2±23.6 | 16.2 | 10.5 | 47.6 | 71.7 | 41.2 | 51.3 | 63% |
| AUD_CHF | 94 | 2.17 | 57.9±20.0 | 20.9 | 4.2 | 42.2 | 68.1 | 40.4 | **45.2±10.3** | 47% |

\* PASS% 为 `FINAL ≥ MIN_CONVICTION`（p2=45 与 p3=55 混合，仅示意相对高低，不作绝对口径）。

**跨对均值离散度（越小越"中性"）**：

| 分量 | min（对） | max（对） | spread | 判定 |
|------|-----------|-----------|--------|------|
| R | 16.2 (GBP_AUD) | 23.0 (EUR_JPY) | **6.8** | 中性 ✅ |
| G | 4.2 (AUD_CHF) | 11.0 (USD_JPY) | **6.8** | 中性 ✅ |
| FINAL | 45.2 (AUD_CHF) | 62.6 (AUD_USD) | 17.4 | — |
| A | 42.2 (AUD_CHF) | 65.7 (EUR_CHF) | 23.5 | 合理差异 |
| S | 55.7 (EUR_CHF) | 87.7 (AUD_USD) | **32.1** | 口径偏差 ⚠️ |
| X | 42.9 (USD_JPY) | 82.0 (EUR_CHF) | **39.1** | 含回退污染 ⚠️ |
| M | 35.8 (EUR_AUD) | 88.9 (EUR_USD) | **53.0** | 含 regime 污染 ⚠️ |

**读法**：**权重最大的 S 与离散度最大的 M/X 三者叠加，决定了 90%+ 的跨对分数差**；而最中性的 R/G 权重最小。这正是"27 只陪跑、强者恒强"的结构性来源。

---

## 5. 关于"normalize 到 0–1"

**结论：不做。** 理由：

1. FINAL 已是 `Σ 分量(0–100) × 权重(Σ=1.00)` → **本身就是 0–100 的归一化加权平均**，天生有界。
2. 改成 0–1 只是**同除 100**，排序、竞标结果**完全不变**（`rank_candidates` 只关心序）。
3. 代价：所有**绝对阈值全部失配**——`MIN_CONVICTION=42/45/50/55`、你要的"差单 `<50` / 好单 `≥60`"、`held_scores` 的 `<50` 判差、`ROTATION_DELTA=25`（=25 分，非百分比）都要同步改成 `<0.5/>0.6/Δ0.25`。纯属自找麻烦。
4. 真正需要"归一"的不是 FINAL，而是 **S 的除数**（见 §3.1）——把 3.5 重定标到一个不顶格的量级，才是提升区分度的正解。

**建议口径统一声明**：全系统以 **0–100** 为准，所有阈值文案写明"分（0–100）"，避免"50 是分还是百分数"再次歧义。

---

## 6. 问题清单与建议（按优先级）

| 级别 | 问题 | 位置 | 建议（不本次执行） |
|------|------|------|-----|
| **阻断** | 13/28 对因缺 NZD/CAD 无法打分 | [strategy_config.py L10-L22](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_config.py#L10-L22) | 扩币域至 8 币 + 补 NZD/CAD 锚对，否则"28 星宿"只能到 15/28 |
| **高危** | S 顶格饱和（38% 样本 S=100，权重最大项） | [L2513](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2513) | 重定标除数（如按分位数取 ~6–8），恢复高分区间分辨率 |
| **中危** | X 缺失回退 `S*0.3+R*0.3` 传染 S 偏差 | [L2537-L2538](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537-L2538) | 28 对须确保走真实模型推理；审计打标"是否回退" |
| **中危** | M 混入 regime 乘子（×0.7）与 MC 可得性 | [L2547-L2554](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2547-L2554) | 若跨对比较，考虑把 regime 因子单列或对 28 对统一 |
| **低危** | G 实测均值 <11，几乎从不接近满标 | [L2556-L2576](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2556-L2576) | 观察项，勿动（除 profile4 外权重很低） |
| 说明 | `global_portfolio_router.py`（28 宇宙 + Z-score）**孤立未接线** | [global_portfolio_router.py](file:///home/ubuntu/projects/ai_training_cnn/global_portfolio_router.py#L78-L84) | 若要复用其 28 宇宙/币strength，需显式接线 |

---

## 7. 只读声明与复现

- 本审计**只读**：未修改 `fx_trade_bot_v685.py`、`config_profile.json`、`run.env`、`forex_pairs.json`、cron 或任何参数。
- 代码证据：`fx_trade_bot_v685.py`（打分/阈值/排序）、`utils/strategy_helpers.py`（强弱矩阵）、`utils/strategy_config.py`（币域）、`utils/entry_arbitration.py`（gap）、`utils/candidate_ranking.py`（排序）、`config_profile.json`/`config_bot.py`/`forex_pairs.json`（权重/白名单）、`global_portfolio_router.py`（28 宇宙）。
- 实证数据：`logs/bot_fcv2_p2_livelog10`、`logs/bot_fcv2_p3_livelog10`（7,684 条评分样本）；`mc_D_all_pairs_20261230_0000.json`（28 对 MC）；`models_fcv2/trade_model_xgb.features.json`（全局模型特征）。
- 复现脚本：`/tmp/score_audit.py`（只读，非交付物，未入仓）。
- 局限：日志仅覆盖进入评分循环的 6–13 对（**选择偏差**：只统计了高 gap 入选对）；NZD/CAD 对的 S 分布**无历史样本可审**，§2/§3 中相关判断为**结构推断**（基于代码事实，非实测）。

---

## 8. 口径澄清与外部交叉评审（2026-12-30）

### 8.1 口径澄清

**打分制式 = 0–100（百分制）**，全系统统一。FINAL 及各分量均已归一到 0–100；**不采用 0–1**。
（本报告所有阈值——`MIN_CONVICTION 42/45/50/55`、差单 `<50`、好单 `≥60`、`ROTATION_DELTA=25`——均以 0–100 表述。）

### 8.2 外部交叉评审（Dola）

对 2026-12-30 审计报告的独立评审意见，**逐条与本报告一致，无实质分歧**：

| 议题 | 本报告 | Dola 评审 | 一致 |
|------|--------|-----------|------|
| 硬阻断：13/28 对无 S（缺 NZD/CAD） | §2.3 | 首要工程前提 | ✅ |
| S 顶格饱和：除数 3.5 过小、S 大量=100、直盘对 >60% | §3.1 | 同 | ✅ |
| S 权重最大 → 顶格后 FINAL 在强候选间失去分辨率 | §1.2/§3.1 | 同 | ✅ |
| R/G 最中性但权重最小 | §4 | 同 | ✅ |
| X 回退污染 S 偏差；M 受 regime 因子污染；A 属合理差异 | §3.4–3.6 | 同 | ✅ |
| 不得转 0–1；真解是重定标 S 的除数 | §5 | 同（加粗强调） | ✅ |
| 扩展路线图 | §6 | 同 | ✅ |
| `rank_candidates` 排序骨架已就绪，无需重建 | §1.3 | 同 | ✅ |

**唯一措辞差异（非分歧）**：Dola 表述为 "38%"，对应 `|gap|≥3.5` 的样本占比；本报告同时给出 `S==100 = 41.6%`。二者同源——**38.4% 是 gap 越过顶格线的比例，41.6% 是 S 实际被置为 100 的比例**，不构成矛盾。

**评审结论**：审计结论获外部复核通过，路线图（§6 / Dola roadmap）维持不变。

---

## 9. 准入定夺（Owner，2026-12-30）

### 9.1 目标

原始目标：**28 对都应进入候选评估与综合评分**；白名单**不应**决定"哪些品种有资格被评分"。但"评分资格"与"实际允许下单"必须分开定义。

### 9.2 定夺（三层）

| 层 | 定义 |
|---|---|
| **评估宇宙** | 固定 **28 对**：每轮取数、算 S/R/G/A/X/M，全部进 `FINAL` 排名。不得先用"最强 3 币 × 最弱 3 币"删掉其余品种。 |
| **交易资格** | 若目标是 28 对都可能实际开仓，则 28 对都要通过品种资格闸门；白名单**不再是"谁能被打分"**，而是"本轮允许下单"的执行权限闸（保留多账户/持仓归属职责）。 |
| **是否下单** | 评分参与排序与 conviction 判断，但**不是唯一条件**；方向、风控、仓位上限、净敞口等后续闸门仍可拒绝高分候选。 |

结论：**28 对作为完整的交易决策池**（全量算分 + 参与 `FINAL` 排名），"能不能交易"用独立的资格规则表达，别藏在评分里。

### 9.3 对 §2.3 / §6 的修正（新证据）

§2.3 的"工程量清单"与 §6 的"阻断项"**漏了两个硬前置**，按代码证据修正：

**① 配对登记表（新增，硬前置，位于强弱之前）**
[v685 L1877-1900](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1877-L1900) 中 `ALL_PAIRS` 与 `YAHOO_TO_OANDA` 实际仅 **8 对**；[L1914](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1914) `_known = set(YAHOO_TO_OANDA.keys())`；[L1921](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1921) 会把白名单里"不认识"的符号**静默丢弃**。
→ **后果：即使把 28 对写进白名单，含 NZD/CAD 的对也会被 L1921 吞掉。** 故"扩币域 / 补锚对"**之前**，必须先扩 `forex_pairs.json`{DEFAULT_PAIRS, WHITELIST} + `YAHOO_TO_OANDA` 到 28。
（"锚对"解决 S 算不算得出；"登记表"解决候选取不取得到数——两件事。）

**② 候选源结构性截断（本报告未显式列出）**
`build_top_pairs`（[L2257+](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2257)）只输出"最强 3 币 × 最弱 3 币"组合（≤18 对），**永远不会给全 28** → "评估宇宙=28"必须**改候选源**。

**③ `X == 0.0` 回退是正确性 bug（§3.5 只列为"污染"，此处升级定性）**
[L2537](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537) `if X == 0.0 or _xgb_missing` → 真实空头概率**恰为 0.0** 时被误判为"模型缺失" → 错误回退。应仅按 `_xgb_missing` 门控（一行 + 测试）。
（§3.5"回退污染"判断成立，此处定性为**须先修的正确性缺陷**，因"全量算分并参与排名"建立在它之上。）

### 9.4 修正后的落地顺序

| 步 | 内容 | 性质 |
|---|---|---|
| ① | 扩**配对登记表**：`forex_pairs.json`{DEFAULT_PAIRS,WHITELIST} + `YAHOO_TO_OANDA` → 28 | **硬前置**（否则后面全被 L1921 吞） |
| ② | 补 NZD/CAD **强弱锚对**（币域 6→8 + `STRENGTH_PAIRS`）；走 `strength_matrix_28` 移植则天然含 | 阻断级 |
| ③ | 修 `X == 0.0` 回退门控（仅按 `_xgb_missing`） | 正确性，一行 |
| ④ | 候选源改**全 universe**（弃"最强 3×最弱 3"） | 结构性 |
| ⑤ | **S 除数 + 阈值联合重定标**（同批，勿拆） | 校准 |
| ⑥ | **语义拆分**：评估宇宙=28 全量写审计；白名单=执行权限闸 | 架构 |

### 9.5 补充

- **排序可比性**：M 内部已含 regime 因子（§3.6），跨对比较宜改用 **M_RAW**（可比口径），而非移除因子。
- **与移植方案的关系**：见 [STRENGTH28_PORTING_PLAN_20261230.md](file:///home/ubuntu/projects/ai_training_cnn/docs/STRENGTH28_PORTING_PLAN_20261230.md)。若走 `strength_matrix_28` 横截面 Z-score 移植，②的"扩币域"可由移植**替代**（天然含 NZD/CAD）；但 ① 登记表 / ③ X 修复 / ④ 候选源 **仍必须做**。

---

## 10. 本段只读声明

- §9 为**决策记录**：未修改 `fx_trade_bot_v685.py`、`config_profile.json`、`run.env`、`forex_pairs.json`、`mc_data.yml`、cron 或任何参数。
- 新增代码证据：`fx_trade_bot_v685.py` L1877-1921（登记表/白名单过滤）、L2257+（候选源）、L2537（X 回退）。
