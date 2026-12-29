
一套完整的、可落地的架构与算法方案，把“全局快照对齐 -> 货币强弱计算 -> 横向打分择优 -> 相关性/敞口拦截 -> 最终开仓”串成一条标准流水线。

一、 总体架构：从“单对触发”改为“全局快照仲裁”

无论底层行情是轮询还是流式推送，决策层统一按固定决策周期（Decision Tick，例如每 1 分钟或每次目标周期 Bar 闭合）运行一次全局调度器（PortfolioRouter）：

1. 快照收集（Snapshot Barrier）：在当前决策点，拉取监控池内所有货币对的最新状态与单品种原始信号，存入内存快照池 MarketSnapshot（设置超时阈值，未及时更新的 Pair 跳过本轮，避免阻塞）。
2. 货币强弱建模（Currency Strength Matrix）：基于一篮子主要货币对（涵盖 USD, EUR, GBP, JPY, AUD, NZD, CAD, CHF），计算各单一货币的实时强弱得分 S_{ccy}（例如对标准化后的多周期动量/卡尔曼滤波斜率做跨货币最小二乘分解或交叉盘均值聚合）。
3. 横向综合打分（Cross-Sectional Scoring）：将所有触发原始信号的 Pair 放进同一把尺子里算分，淘汰逆强弱信号。
4. 敞口与相关性去重（Exposure & Correlation Guard）：结合当前持仓，剔除同币种同方向的重复下注，最终只挑出最优的 Top 1（或 Top K） 发送给执行引擎。

二、 核心算法模块设计

1. 单一货币强弱得分 S_{ccy}

用过去 N 根 K 线的波动率标准化收益率（或平滑斜率）构造货币强弱：

⚬ 对每个货币对 X/Y，定义其标准化动量 M_{X/Y} = \frac{\text{Slope}(X/Y)}{\text{ATR}(X/Y)}。
⚬ 货币 X 的综合强弱得分为所有含 X 的交叉盘动量均值（X 在分子取 +M，在分母取 -M）：

$$
$$S_X = \frac{1}{K} \sum_{i=1}^{K} \text{sign}_i \cdot M_i
$$

⚬ 效果：当 GBP/AUD 大涨时，S_{GBP} 为显著正值，S_{AUD} 为显著负值；系统能立刻识别出当前市场是“英镑走强、澳元走弱”的结构。

2. 候选 Pair 综合评分公式（FinalScore）

对每个产生了原始开仓信号的候选 Pair（方向 d \in \{+1 \text{ (LONG)}, -1 \text{ (SHORT)}\}）：

1. 强弱对齐度（Alignment）：

   $$
   \text{Align}(X/Y, d) = d \cdot (S_X - S_Y)
   $$

  ⚬ 硬性一票否决：若 \text{Align} < \tau_{\min}（例如 \tau_{\min} = 0），说明该开仓方向逆着整体货币强弱差（比如在 S_{GBP} 极强时做空 GBP/JPY），直接剔除该候选信号。
2. 波动率空间比（Room-to-ATR）：
   衡量现价到最近结构阻力的距离与止损幅度的匹配度，避免在刚暴涨完、紧贴强阻力位时追单。
3. 综合得分：

$$
$$\text{FinalScore} = w_1 \cdot \text{RawSignalScore} + w_2 \cdot \text{Align}(X/Y, d) + w_3 \cdot \text{SpaceScore}
$$

3. 持仓去重与择优规则（Arbitrator）

在把候选列表按 FinalScore 降序排列后，执行以下过滤：

⚬ 单币种净敞口上限（Currency Bucket Cap）：统计当前已持仓位对每个单一货币的净方向计数（例如做空 EUR/JPY 记为 EUR: -1, JPY: +1）。设定单一货币净敞口绝对值上限（如 MAX_CCY_EXPOSURE = 1 或 2），防止同时开出 EUR/JPY SHORT + GBP/JPY SHORT 这种变相重仓押注日元的单子。
⚬ 滚动相关性拦截：计算候选 Pair 与现有持仓过去 M 期的收益率相关系数 \rho。若与任一现有同向持仓 \rho > 0.70，直接跳过。
⚬ 本轮名额限制（Top-N Execution）：每次决策周期最多只取过滤后排第一的 1 个 Pair 下单（宁缺毋滥，把资金集中给结构最纯粹的品种）。

三、 完整调度代码模板（Python）

你可以直接将以下调度层嵌入到你现有的信号模块和下单模块之间：

```Python
from dataclasses import dataclass
from typing import Dict, List, Optional
import numpy as np

@dataclass
class SignalCandidate:
    pair: str               # 例如 "GBP/AUD"
    side: str               # "LONG" 或 "SHORT"
    raw_score: float        # 原策略模型输出的信号置信度 [0, 1]
    space_score: float      # 结构空间评分 [0, 1]
    returns_series: np.ndarray  # 近期收益率序列，用于算相关性

@dataclass
class Position:
    pair: str
    side: str               # "LONG" 或 "SHORT"
    returns_series: np.ndarray

class GlobalPortfolioRouter:
    def __init__(
        self,
        max_ccy_exposure: int = 1,
        max_corr: float = 0.70,
        min_alignment: float = 0.10,
        weights: tuple = (0.5, 0.35, 0.15)
    ):
        self.max_ccy_exposure = max_ccy_exposure
        self.max_corr = max_corr
        self.min_alignment = min_alignment
        self.w_raw, self.w_align, self.w_space = weights

    def compute_currency_strength(self, pair_momentums: Dict[str, float]) -> Dict[str, float]:
        """
        pair_momentums: { "GBP/AUD": +1.85, "GBP/JPY": +0.60, "EUR/USD": -0.45, ... }
                        值为经过 ATR 标准化后的趋势斜率/动量
        """
        buckets: Dict[str, List[float]] = {}
        for pair, mom in pair_momentums.items():
            base, quote = pair.split("/")
            buckets.setdefault(base, []).append(mom)
            buckets.setdefault(quote, []).append(-mom)
        return {ccy: float(np.mean(vals)) for ccy, vals in buckets.items()}

    def _get_net_currency_exposure(self, open_positions: List[Position]) -> Dict[str, int]:
        exposure: Dict[str, int] = {}
        for pos in open_positions:
            base, quote = pos.pair.split("/")
            direction = 1 if pos.side == "LONG" else -1
            exposure[base] = exposure.get(base, 0) + direction
            exposure[quote] = exposure.get(quote, 0) - direction
        return exposure

    def _is_highly_correlated(self, candidate: SignalCandidate, open_positions: List[Position]) -> bool:
        for pos in open_positions:
            if len(candidate.returns_series) != len(pos.returns_series):
                continue
            corr = np.corrcoef(candidate.returns_series, pos.returns_series)[0, 1]
            # 考虑持仓方向后的同向相关性
            dir_c = 1 if candidate.side == "LONG" else -1
            dir_p = 1 if pos.side == "LONG" else -1
            effective_corr = corr * dir_c * dir_p
            if effective_corr > self.max_corr:
                return True
        return False

    def select_best_trade(
        self,
        candidates: List[SignalCandidate],
        pair_momentums: Dict[str, float],
        open_positions: List[Position]
    ) -> Optional[dict]:
        # 1. 计算全局货币强弱
        ccy_strength = self.compute_currency_strength(pair_momentums)
        current_exposure = self._get_net_currency_exposure(open_positions)

        ranked = []
        for c in candidates:
            base, quote = c.pair.split("/")
            direction = 1 if c.side == "LONG" else -1

            # 2. 强弱对齐检查（一票否决逆势单）
            alignment = direction * (ccy_strength.get(base, 0.0) - ccy_strength.get(quote, 0.0))
            if alignment < self.min_alignment:
                continue

            # 3. 综合横向打分
            final_score = (
                self.w_raw * c.raw_score
                + self.w_align * np.tanh(alignment)  # 压缩到 (-1, 1) 防止极值主导
                + self.w_space * c.space_score
            )
            ranked.append((final_score, alignment, c))

        # 按综合分降序排列
        ranked.sort(key=lambda x: x[0], reverse=True)

        # 4. 敞口与相关性过滤，选出唯一最优解
        for final_score, alignment, c in ranked:
            base, quote = c.pair.split("/")
            direction = 1 if c.side == "LONG" else -1

            new_base_exp = abs(current_exposure.get(base, 0) + direction)
            new_quote_exp = abs(current_exposure.get(quote, 0) - direction)
            if new_base_exp > self.max_ccy_exposure or new_quote_exp > self.max_ccy_exposure:
                continue

            if self._is_highly_correlated(c, open_positions):
                continue

            return {
                "pair": c.pair,
                "side": c.side,
                "final_score": round(final_score, 4),
                "alignment": round(alignment, 4),
                "ccy_strength_snapshot": {
                    base: round(ccy_strength.get(base, 0.0), 3),
                    quote: round(ccy_strength.get(quote, 0.0), 3),
                }
            }

        return None
```


四、 接入与落地步骤

1. 统一采集入口：确保监控列表（如 28 个主要直盘与交叉盘，或你当前交易的币种篮子）在每次决策触发时，先全部更新完 pair_momentums 和 candidates，再统一调用一次 router.select_best_trade(...)。
2. 日志观测（Shadow 验证）：上线初期，在日志中同时打印出被淘汰的候选单及其淘汰原因（例如 GBP/JPY SHORT rejected: alignment=-0.42 或 rejected: JPY exposure limit），跑几个交易日就能直观验证系统是否成功避开了逆势单和重复仓位。
3. 参数微调：根据你策略的持仓周期，调整 max_ccy_exposure（资金小、品种集中时设为 1 最稳妥）和 min_alignment（提高该阈值可以让系统只做最强的趋势分化行情）。
