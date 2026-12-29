
多货币对全局仲裁与选单模块（Multi-Pair Portfolio Router）实施规范

1. 文档目的与交付范围

本文件面向具备代码修改、测试与部署权限的执行 Agent，用于将现有交易系统从“单货币对独立触发开仓”升级为“全局快照对齐 + 货币强弱评估 + 横向打分择优 + 敞口/相关性去重”的决策架构。

交付内容包括：

项目计划书（目标、架构形态决策、风险与边界）
分阶段开发步骤与验收标准
SDK 接口契约（数据结构、核心方法、错误码与日志字段）
影子运行与灰度切换方案
2. 项目计划书

2.1 背景与问题定义

在当前架构下，各货币对（如 GBP/AUD、GBP/JPY、EUR/JPY、EUR/USD、GBP/USD）各自独立评估信号并下单，导致：

方向冲突：在 GBP 强势、交叉盘出现单边上涨时，仍可能触发 GBP/JPY SHORT 等逆强弱信号。
隐性集中度：同轮或连续触发多个同向/同币种敞口（如同时空多个 JPY 交叉盘），放大组合相关性风险。
缺少横向择优：缺少统一打分与排序机制，无法在多候选信号中优先选择结构最纯粹的 Pair。
2.2 架构形态决策（内嵌优先，渐进演进）

Phase 1（默认推荐）：实现为无 I/O 的纯核心库/包，直接内嵌到现有交易主循环的 Decision Tick 末尾执行，保证快照一致性、低延迟与回测/实盘同口径。
Phase 2（按需演进）：仅在出现多 Bot 并发抢名额、跨语言调用或集中租约锁需求时，在核心库外增加薄封装的服务层（HTTP/RPC + 幂等键 + 快照过期校验）。
2.3 非目标与边界

不修改现有单品种特征提取模型的底层指标定义（仅消费其输出的 raw_score 与行情动量）。
不在首期引入外部数据库强依赖；状态快照与持仓视图由调用方传入或通过适配器注入。
严格保留审计日志（含被淘汰候选单及淘汰原因），支持离线回放。
2.4 里程碑与周期建议

阶段	内容	预计耗时	出口条件
M1	快照对齐与纯核心库开发	1~2 天	单元测试覆盖核心算分、去重与边界条件
M2	宿主内嵌与影子模式（Shadow Mode）	2~5 天	产出完整对比日志，无阻塞/超时异常
M3	灰度切流与参数校准	2~3 天	实盘/模拟盘验证逆势拦截与敞口上限生效
M4	（可选）多实例仲裁服务封装	按需	幂等、租约锁、过期快照拒单压测通过
3. 开发步骤（执行 Agent 清单）

Step 1：盘点宿主系统与接入点

定位现有信号生成循环、持仓查询接口与下单执行入口。
确认决策节拍（如目标周期 K 线收盘事件或固定轮询周期）及行情时间戳对齐方式。
确认监控货币对清单（建议覆盖主要直盘与交叉盘以计算货币强弱矩阵）。
Step 2：实现快照收集器（Snapshot Barrier）

在每个 decision_tick 开始时收集各 Pair 最新动量、信号与收益率序列。
为每个 Pair 记录 updated_at；超过 max_staleness_ms 的 Pair 标记为过期并剔除出本轮候选池，不得阻塞全局决策。
生成不可变的 MarketSnapshot，附带全局 snapshot_id 与 snapshot_ts。
Step 3：实现核心仲裁库（portfolio_router）

实现 compute_currency_strength(pair_momentums)：基于 ATR/波动率标准化动量聚合单一货币强弱得分。
实现对齐度计算与硬过滤：alignment = direction * (S_base - S_quote)，剔除 < min_alignment 的候选单。
实现综合打分与排序：融合 raw_score、tanh(alignment) 与 space_score。
实现持仓去重：
单币种净敞口上限检查（max_ccy_exposure）。
滚动收益率同向相关性检查（max_corr）——**Deferred，本迭代不实现**。
本轮放行名额上限（max_new_positions_per_tick，默认 1）。
Step 4：接入 SDK 与 Shadow Mode 验证

在下单前调用 router.decide(request)，但 Shadow 阶段不拦截实际下单，仅记录 selected 与 rejected_candidates。
核对日志：确认类似 GBP/JPY SHORT 在强 GBP 环境下能被正确识别并给出拒绝原因（如 ALIGNMENT_BELOW_THRESHOLD、CCY_EXPOSURE_LIMIT）。**影子日志契约：`rejected[].reason` 不得出现 `HIGH_CORRELATION`（本迭代 Deferred）。**
Step 5：灰度切换与回滚预案

开启 enforce_routing = True，先以微仓（如现有 2~4 units 级别）运行。
若出现数据源大面积超时导致 candidates 为空或 NO_ELIGIBLE_CANDIDATE，保留降级开关（回退到原有单对风控或暂停开仓，严禁无风控直连）。
保留一键开关 ROUTER_ENABLED 用于紧急回滚。
4. SDK 接口规范

以下给出语言无关的契约定义（以 Python 类型签名与 JSON Schema 等价表达，便于多语言适配）。

4.1 枚举与原因码

Side: "LONG" | "SHORT"

RejectReason:

- "STALE_SNAPSHOT"            # 行情/信号快照过期
- "ALIGNMENT_BELOW_THRESHOLD" # 方向与货币强弱差不匹配
- "CCY_EXPOSURE_LIMIT"        # 超过单币种净敞口上限
- "HIGH_CORRELATION"          # 与现有同向持仓相关性超阈值 —— Deferred：本迭代不实现，decide() 不得产生该 reason
- "QUOTA_EXCEEDED"            # 超过本轮允许新增仓位数
- "INVALID_INPUT"             # 缺少必要字段或序列长度不一致
  4.2 数据模型

from dataclasses import dataclass, field
from typing import Dict, List, Optional

@dataclass(frozen=True)
class RouterConfig:
    max_ccy_exposure: int = 1                 # 单币种净敞口绝对值上限
    max_corr: float = 0.70                    # 同向滚动相关系数上限（Deferred：本迭代不实现相关性检查，该项保留占位）
    min_alignment: float = 0.10               # 最小强弱对齐阈值
    max_new_positions_per_tick: int = 1       # 单轮最多放行开仓数
    max_staleness_ms: int = 5000              # 快照最大允许延迟（毫秒）
    weights: tuple[float, float, float] = (0.50, 0.35, 0.15)  # (raw, align, space)
    enforce_routing: bool = True              # False 时仅记录影子决策

@dataclass(frozen=True)
class CandidateSignal:
    pair: str                                 # 格式 "GBP/AUD"
    side: str                                 # "LONG" | "SHORT"
    raw_score: float                          # 归一化信号置信度 [0, 1]
    space_score: float                        # 结构空间评分 [0, 1]
    updated_at_ms: int                        # 信号时间戳
    returns_series: List[float] = field(default_factory=list)

@dataclass(frozen=True)
class OpenPositionView:
    pair: str
    side: str                                 # "LONG" | "SHORT"
    units: float
    returns_series: List[float] = field(default_factory=list)

@dataclass(frozen=True)
class DecisionRequest:
    request_id: str                           # 幂等键（建议用 snapshot_id 派生）
    snapshot_id: str
    snapshot_ts_ms: int
    pair_momentums: Dict[str, float]          # 标准化动量字典
    candidates: List[CandidateSignal]
    open_positions: List[OpenPositionView]

@dataclass(frozen=True)
class RejectedCandidate:
    pair: str
    side: str
    reason: str                               # RejectReason
    detail: str
    score: Optional[float] = None

@dataclass(frozen=True)
class ApprovedTrade:
    pair: str
    side: str
    final_score: float
    alignment: float
    recommended_weight: float                 # 建议仓位权重 (0, 1]

@dataclass(frozen=True)
class DecisionResponse:
    request_id: str
    snapshot_id: str
    approved: List[ApprovedTrade]
    rejected: List[RejectedCandidate]
    currency_strength: Dict[str, float]
    net_currency_exposure_after: Dict[str, float]
4.3 核心 SDK 接口

class PortfolioRouterSDK:
    def __init__(self, config: RouterConfig) -> None:
        """初始化路由器配置（无外部网络/IO 副作用）。"""

    def compute_currency_strength(self, pair_momentums: Dict[str, float]) -> Dict[str, float]:
        """计算各单一货币强弱得分。"""

    def decide(self, request: DecisionRequest) -> DecisionResponse:
        """执行全市场横向打分、敞口去重并返回放行与淘汰明细。

        注意：本迭代不实现相关性检查，本方法**不得**产生 HIGH_CORRELATION 原因码。
        """

    def explain_pair(self, request: DecisionRequest, pair: str) -> dict:
        """调试/回放接口：返回指定货币对在本轮快照下的得分拆解与拦截原因。"""
4.4 渐进式 API 契约（仅 Phase 2 需要时启用）

POST /v1/router/decide
Headers: Idempotency-Key: <request_id>, X-Snapshot-Ts: <snapshot_ts_ms>
Body: DecisionRequest JSON
Response: 200 OK -> DecisionResponse JSON；409 Conflict（同 request_id 冲突）；422 Unprocessable Entity（快照过期或参数非法）。
5. 单元测试与验收用例

执行 Agent 必须至少通过以下测试集方可进入 Shadow Mode：

逆强弱拦截测试：GBP 强、JPY 弱时，GBP/JPY SHORT 应进入 rejected 且 reason == "ALIGNMENT_BELOW_THRESHOLD"。
横向择优测试：同轮存在 GBP/AUD LONG（高分）与 GBP/USD LONG（低分），max_new_positions_per_tick=1 时只放行 GBP/AUD LONG。
同向敞口去重测试：已有 EUR/JPY SHORT 时，同轮 GBP/JPY SHORT 若触发 max_ccy_exposure 应被拦截。
相关性拦截测试（@pytest.mark.deferred，移出本迭代 M1 验收集）：候选单与现有同向持仓收益率相关系数 > max_corr 时返回 HIGH_CORRELATION。本迭代不实现，不作为 M1 准入门槛；未来实现时从相关性专题（窗口长度、最小样本、同向方向符号）单独立项。
快照过期测试：snapshot_ts_ms - candidate.updated_at_ms > max_staleness_ms 时返回 STALE_SNAPSHOT。
幂等与确定性测试：相同 DecisionRequest 重复调用 decide() 输出完全一致。
