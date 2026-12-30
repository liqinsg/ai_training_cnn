# LOTS 管理审核报告 + 修改方案

- 日期: 2026-12-28
- 范围: 只审「手数 (lots/size)」轴 + 与「MAX_OPEN 仓位管理」的联动; **只出报告与方案, 不改任何代码**.
- 关联文档: [EXIT_MECHANISM_WORK_REPORT_20261228.md](./EXIT_MECHANISM_WORK_REPORT_20261228.md)(到期强平排查), [WHIPSAW_FIX_WORK_REPORT_20261225.md](./whipsaw_cooldown/WHIPSAW_FIX_WORK_REPORT_20261225.md)(TP 几何).
- 代码基线: `fx_trade_bot_v685.py` (import 的是 `fx_trade_bot_utils_v1`), commit `601213d`.

---

## 0. 口径对齐 (对应 Owner 2026-12-28 三点)

| # | Owner 口径 | 本轮审核的处理 |
|---|---|---|
| 2.1 | 已 disable 过期 close | 已确认 `MAX_HOLD_BARS=0` 生效，TIME_EXPIRY 守卫 `max_hold > 0` 短路。**不在本报告改动范围**，仅作为「槽位释放只剩 ROTATION + DIRECTION_FLIP」的前提。 |
| 2.2 | MAX_OPEN 按「去芜存菁」管理，属仓位管理；「芜/菁」只是与**当前方向**的偏差，非绝对优劣；lots 管理另议 | 本报告**把两轴分开**：§2 讲 lots(单笔手数)，§3 讲 MAX_OPEN(并发仓位管理)，§4 讲联动。 |
| 2.3 | 主动平反向仓也是仓位管理，趋势反转时最易亏；此刻 lots 与 MAX_OPEN 过大易放大巨亏 | 单列 §4「反转期敞口分析」，并把方案 C 组专门对准反转期降敞口。 |

> 命名提醒(贯穿全文): 本工程里的 `LOT_SIZE` / `DEFAULT_LOT_SIZE` / `LIVE_LOT_SIZE` **单位是 OANDA `units`, 不是标准手(lot=100k)。** LIVE 现值 `LIVE_LOT_SIZE=20` → base_lot = **20 units**。文中「手数」一律指 units。

---

## 1. 端到端 sizing 链路 (现状)

单笔候选从「基准手数」到「下单 units」的完整链路(文件:行)：

| 步 | 环节 | 位置 | 作用 |
|---|---|---|---|
| 1 | base_lot 决议 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1611-L1624) | `config(10000)` → `run.env LIVE_LOT_SIZE=20` → `CLI --lots` 三级覆盖 |
| 2 | MIN_LOT 决议 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1630-L1632) | LIVE=1 / DEMO=1000 (来自 `prob_zone.MIN_LOT_LIVE/DEMO`) |
| 3 | 概率因子仓位 (prob sizing) | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3926-L3962) → [prob_zone_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/prob_zone_sizing.py#L571) `compute_prob_plan` | `size_scale = clamp(min(conv, risk_cap, regime_mult), F_LO, 1.0)`, `units = base_lot × size_scale` |
| 3a | 开仓门控 | [prob_zone_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/prob_zone_sizing.py#L627-L653) | `aligned < MC_MIN_ALIGNED_PCT(50)` → `skip`(不下单) |
| 4 | W+D 融合乘子 (仅 PF2) | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3970-L3988) | `×blend_position_scale ∈[0.5,1.0]`, 只缩; 地板 MIN_LOT |
| 5 | SL/TP 定价 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3990-L4015) | SL = `compute_sl_zone`(结构分区, 地板 `SL_MIN_DISTANCE_PIPS=150`); TP=最远档×2 |
| 6 | 风险定额 risk-parity (**影子**) | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4026-L4073) → [risk_parity_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/risk_parity_sizing.py#L50) | `rp_mult=clamp(ATR应然SL/实际SL, RP_F_LO=0.25, 1.0)`, 只缩; `RISK_PARITY_SIZING=False` → 仅落盘 |
| 7 | below-min skip | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4076-L4090) | `units < 0.125×base(=3) → skip` |
| 8 | 档位归一化 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4094-L4104) → `normalize_to_prob_factor` | 向下吸附到 rungs |
| 9 | 强动量加成 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4117-L4130) → `apply_strong_momentum_bonus` | **唯一**能超过 base 的机制: ×2 (={+1 档}) |
| 10 | MIN_LOT 终端兜底 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4136) | `max(int(units+0.5), MIN_LOT)` |
| 11 | 宽幅震荡影子 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4141-L4164) | `WIDE_RANGE_SHADOW=True` → 只落盘, 不改决策 |
| 12 | 同 quote 冲突检测 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4210-L4242) | 本轮候选内同 quote 反向 → 全跳过 |
| 13 | ROTATION 腾位 + 排名开仓 | [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4250-L4317) | 满仓 → 平最弱一仓释放 1 槽位; `_rank_limit=min(MAX_OPEN−open, MAX_ENTRIES, |候选|)` |

---

## 2. Lots 轴 (单笔手数) — 现状与发现

### 2.1 参数表

| 参数 | 现值 (LIVE profile3) | 来源 | 含义 |
|---|---|---|---|
| `DEFAULT_LOT_SIZE` (base_lot) | **20** units | `run.env LIVE_LOT_SIZE=20` (L25) 覆盖 config `risk_trade.DEFAULT_LOT_SIZE=10000` | 满信仓上限 |
| `MIN_LOT` | **1** | `prob_zone.MIN_LOT_LIVE=1` | 单笔绝对地板(units) |
| `PROB_FACTORS` | `(1.0, 0.5, 0.25, 0.125)` | [prob_zone_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/prob_zone_sizing.py#L50) | 概率档位因子 |
| `rungs(base=20, min=1)` | **[20, 10, 5, 3]** | `_prob_rungs(20,1)` | 实际可选档位 (20×0.125=2.5→3) |
| `S0 / S1 / F_LO` | `0.1 / 0.4 / 0.25` | `prob_zone` | 确信度死区/斜坡/缩量下限 |
| `R_REF / C_LO` | `2.0 / 0.25` | `prob_zone` | 风险封顶(倒数)与下限 |
| `REGIME_MIN_MULT` | `0.25` | `prob_zone` | regime 缩量下限 |
| `MC_MIN_ALIGNED_PCT` | `50.0` | `prob_zone` | 对齐不足则 skip |
| `SL_MIN_DISTANCE_PIPS` | `150` | `run.env`(L150) | 全品种 SL 硬地板 |
| `ATR_SL_MULT` | `2.0` | `risk_trade` | ATR 应然 SL 系数(仅影子/兜底) |
| `RISK_PARITY_SIZING` | **False (影子)** | `_opt("RISK_PARITY_SIZING", False)` L1466 | risk-parity 未转正 |
| `RP_F_LO` | `0.25` | `cfg_bot` | risk-parity 单笔缩量下限 |

### 2.2 发现

**F1 — 命名误导。** `LOT_SIZE` 语义是 OANDA `units`。LIVE base=20 units, 被日志/文档称作 "lot" 极易被误读为「20 手=200 万单位」。建议文档/日志层面统一为 `units`(不改算法)。

**F2 — 手数被强量化, 常态偏小。** `size_scale ∈ [F_LO=0.25, 1.0]` 且向下吸附到 `rungs=[20,10,5,3]`。实证:
- 日志 [bot_fcv2_p3_live.log L144-195](file:///home/ubuntu/projects/ai_training_cnn/logs/bot_fcv2_p3_live.log) 显示 `size_scale` 常见 0.25~0.64 → 归一化后 units 多为 **5**。
- 持仓快照 [L373-375](file:///home/ubuntu/projects/ai_training_cnn/logs/bot_fcv2_p3_live.log) 实见 `units = -20 / -10 / -5 / -2`。

**F3 — 有效下限其实是 3。** below-min 门(步 7)用 `0.125×base = 3` 闸门, 先于归一化/兜底; 故 1~2 units 实际**永不下单**。`MIN_LOT=1` 仅是链路末端守卫(常规路径 no-op)。

**F4 — 唯一超 base 的机制是「强动量 ×2」。** [L4117-4130](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4117-L4130) `apply_strong_momentum_bonus`(上限 `2×base=40`), 需 D-regime=strong momentum。即单笔最大 40 units。其余所有乘子(blend/risk-parity/regime)**只缩不放**。

**F5 — risk-parity 影子已具「削尾」价值, 但未转正。** 证据 [sizing_shadow_20261207.jsonl](file:///home/ubuntu/projects/ai_training_cnn/logs/sizing_shadow_20261207.jsonl) L4/L6/L7/L32: 结构 SL 宽于 ATR 应然值时 `rp_mult` 实见 **0.57~0.87**(即缩量 13%~43%)。当前 `RISK_PARITY_SIZING=False`, 这些缩量**只落盘未生效**。
> 注: 12-28 当日 3 条 [sizing_shadow_20261228.jsonl](file:///home/ubuntu/projects/ai_training_cnn/logs/sizing_shadow_20261228.jsonl) 的 `rp_mult` 均为 1.0(该日结构 SL 恰等于 150 地板)。转正收益集中在「结构 SL 明显宽于 150」的笔。

**F6 — 单笔风险未做账户/波动归一。** SL 地板恒 150 pips, base_lot 恒定 → 每笔「单位-点」风险 `units×150` 几乎只随档位变化, 与波动率、账户权益无关。宽幅档仅作影子(步 11)。

**F7 — 美元风险不可见。** 影子日志中 `pip_value_usd` / `jpy_net_units` **恒为 null**(见 [risk_parity_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/risk_parity_sizing.py) 计算路径未被填充)。**全链路无任何 $ 风险量** → 无法量化「巨亏」。

---

## 3. MAX_OPEN 轴 (仓位管理 / 去芜存菁) — 现状与发现

### 3.1 参数表

| 参数 | 现值 | 来源 | 含义 |
|---|---|---|---|
| `MAX_OPEN` | **10** | `run.env MAX_OPEN=10`(L49) 覆盖 profile=6 | 并发持仓上限 |
| `MAX_ENTRIES` | **10** | `run.env`(L54) | 单轮开仓上限 |
| `MAX_HOLD_BARS` | **0 (禁用)** | `run.env`(L65) | 到期强平已关(2.1) |
| `ROTATION_ENABLED / DELTA` | `1 / 25` | `run.env`(L75-76) | 满仓且候选 FINAL ≥ 最弱+25 → 换 1 仓 |
| `ROTATION_MIN_HOLD_BARS` | `8` | `run.env`(L77) | 最小持有(2h)保护 |
| `ROTATION_DEEP_LOSS_ATR` | `1.5` | `run.env`(L78) | 浮亏>1.5×ATR 豁免(不割地板) |
| `DIRECTION_FLIP_EXIT_ENABLED` | `true` | `ranking_cooldown` | 反向信号 → 平旧仓+反手(一进一出) |
| `POST_EXIT_LOCK_HOURS` | `4` | env L322 | 平仓后锁 4h; **DIRECTION_FLIP 不写锁** |
| `MAX_OPEN_DYNAMIC` | **仅 PF2** | [L1512](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1512) `PROFILE_ID==2` | 波动率档动态收放; **p3 不覆盖** |

### 3.2 发现

**F8 — 并发上限 10 与单笔上限 20 相叠。** 反面(最大)组合: `10 仓 × 40 units (强动量) × 150 pips` = **60,000 单位·点**; 常态 `10 仓 × 5 units × 150 pips` = **7,500 单位·点**。这是「总量」而非单笔的量级 —— 与 2.3 关切直接相关。

**F9 — 动态 MAX_OPEN 未覆盖 p3 LIVE。** [L1506-1515](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1506-L1515) 仅在 `PROFILE_ID==2` 开启。LIVE 的 p3 在 wide/extreme 档**不会**自动 −2, 反转高波动期并发不降。

**F10 — 相关性敞口无约束 (关键缺口)。** 唯一的冲突检测 [L4210-4242](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4210-L4242) 只做**本轮候选之间**的「同 quote 反向」; 
- **不正查已持仓**(持仓已在更早被排除出 `all_candidates`);
- **不做币种桶**(如「JPY 桶」并发上限)。
实证 [12-28 TIME_EXIT 批次](file:///home/ubuntu/projects/ai_training_cnn/logs/bot_fcv2_p3_live.log): 7 仓中 **4 个 JPY 交叉**(AUD_JPY/EUR_JPY/GBP_JPY/USD_JPY)。JPY 一旦整体反转, 4 仓**同向同亏**。这正是 2.3 所说「巨亏」的结构性来源。

**F11 — ROTATION 深亏豁免是对称保护, 但会「保位」。** 深亏仓不换 → 与当前方向偏差大的仓反而**长期占位**(F10 的相关性敞口因此更顽固)。需权衡。

**F12 — DIRECTION_FLIP 是反转期的主要「主动平反向仓」动作, 但不写冷却。** [L3201](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3201) 明确 DIRECTION_FLIP 不写 post-exit lock。触发需 2 个信号(strength gap ±0.5 + MC 越 45/55), 较保守; 但**震荡反转期可能反复 flip**, 每次都把旧方向亏损兑现 → churn。且 flip **不以盈亏为条件**(亏损也照反手)。

---

## 4. 反转期敞口分析 (对接 2.3)

趋势反转时, 亏损被三重放大:

1. **手数集中**: 满仓 10 笔, 每笔冻结 150-pip SL, 全部同时受同一次反转冲击。
2. **相关性叠加**: 同币种桶(JPY/USD)同向多仓, 反转时**非独立**、近似同时触发 → 实际相关性远高于「N 笔独立」假设(见 F10 的 4×JPY 实例)。
3. **主动平反向仓的二次亏损**: DIRECTION_FLIP 在反转确认前把旧仓兑现亏损, 反手后若为假反转, 再亏一次(F12)。**其规模 = lots × MAX_OPEN × SL**, 与 2.3 的「lots 与 MAX_OPEN 太多 → 巨亏」完全吻合。

当前链路**没有任何**「反转期主动收缩 lots 或 MAX_OPEN」的机制:
- Lots 轴: 只有「顺势加(强动量×2)」, 无「逆势/反转减」;
- MAX_OPEN 轴: 动态收放不覆盖 p3(F9), 相关性桶缺失(F10)。

---

## 5. 修改方案 (分轴 / 可逆 / 标注依赖)

> 排序: 先「可观测」再「收敞口」, 全部可逆(改 env / opt 开关即可回滚)。

### A 组 — Lots 轴

| 编号 | 方案 | 落点 | 可逆性 | 依赖/风险 |
|---|---|---|---|---|
| **A1** | 文档/日志统一把 `LOT_SIZE` 标注为 `units`, 消除「手数」歧义 (纯呈现) | 日志文案, run.env 注释 | 无 | 无伪逻辑改动 |
| **A2** | 填充 `pip_value_usd` / `jpy_net_units`(现已算出却未落盘), 产出每笔「$ 风险」 | [risk_parity_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/risk_parity_sizing.py) 调用处 | 纯落盘 | **前置**: 无 $ 风险则后续总量控制无据 |
| **A3** | risk-parity 影子 → **小范围转正**(先在 p3 LIVE, 或仅对「结构SL>ATR应然」笔) | `RISK_PARITY_SIZING=1` | 一开关回滚 | 实证可削尾 13%~43%(F5); 转正后 below-min 会 **reject** 过小笔(既定语义) |
| **A4** | 复核「强动量 ×2」天花板(=40 units): 是否在反转敏感期收紧 | [L4117-4130](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4117-L4130) | 参数化 | 需先有 A2 的 $ 风险做依据 |

### B 组 — MAX_OPEN 轴 (仓位管理)

| 编号 | 方案 | 落点 | 可逆性 | 说明 |
|---|---|---|---|---|
| **B1** | 动态 MAX_OPEN(波动率档) **覆盖 p3**(现仅 p2): wide/extreme → base−2 | [L1512](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1512) | `MAX_OPEN_DYNAMIC` 开关 | 直接把反转期并发 10→8 |
| **B2** | 冲突检测**升级为敞口上限**: ①对已持仓也查; ②引入币种桶(JPY/USD/…)并发上限 `N_max` | [L4210-4242](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4210-L4242) | 参数化(可设 N_max=不限=旧行为) | 直击 F10 的「4×JPY 同亏」 |
| **B3** | 评估 ROTATION 深亏豁免是否需对称的「深反向 + 多轮占位」强制置换阈值 (防「该换不换」) | [L4275-4290](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4275-L4290) | 阈值化 | 与 B2 搭配; 单独推可能有割地板风险 |

### C 组 — 反转期专项 (对准 2.3)

| 编号 | 方案 | 可逆性 | 说明 |
|---|---|---|---|
| **C1** | **反转期软闸**: 当 D-Gate/MC 出现「全市场某币种整体反向」或宽幅档=wide/extreme 时, **临时**下调 MAX_OPEN 与 base 上限; 反转确认/回归后复原 | 软闸开关 | 「先降敞口再等确认」; 需 A2 定阈值 |
| **C2** | DIRECTION_FLIP **反手后写短冷却**(或加「仅 盈利/flat 才 flip」条件), 抑制震荡期反复 flip 的 churn | 冷却小时数参数 | 现存 flip 不写锁(F12); 需权衡错过真反转 |
| **C3** | **反转期「先减后加」**: 同向多仓遇反向信号时, 优先按「最弱/最远反向」分批减仓, 而非逐个 flip | 策略开关 | 与 C2 互补; 更贴「仓位管理」而非「逐笔反手」 |

### 建议实施顺序 (供 Owner 决策, 非承诺)

1. **A2 → A1**(先可观测, 零风险);
2. **B2 + B1**(收相关性敞口 + 波动率档覆盖 p3) —— 直接对应 2.3;
3. **A3**(risk-parity 转正) —— 削尾;
4. **C1/C2/C3**(反转期专项) —— 依赖 A2 的 $ 风险量化与 A3/B 的基线;
5. A4/B3 视运行数据再议。

### 实施状态 (2026-12-28 更新)

Owner 裁定「按建议顺序全部实施」+ 币种桶上限 = 3。已落地:

| 编号 | 状态 | 落点 | 回滚 |
|---|---|---|---|
| A1 | ✅ 已实施 | 启动日志 `📦 Lot size (base_lot): ... units` ([fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1674-L1677)); [run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env#L20-L28) 注释统一为 units | 纯文案, 无需回滚 |
| A2 | ✅ 已实施 | 新增 `_split_ccy` / `_usd_rate_from_pair_data`; shadow 回填 `pip_value_usd` / `jpy_net_units` 并新增 `risk_usd` 字段 | 纯落盘 |
| A3 | ✅ 已启用 (配置) | [run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env#L164) `OPT_RISK_PARITY_SIZING=1` → `RISK_PARITY_SIZING=True` | 删该行 / 改 0 |
| B1 | ✅ 已实施 | `MAX_OPEN_DYNAMIC = _opt("MAX_OPEN_DYNAMIC", PROFILE_ID in (2, 3))` (原仅 p2) | `OPT_MAX_OPEN_DYNAMIC=0` |
| B2 | ✅ 已实施 | 冲突检测后新增「币种桶并发上限」: 已持仓 + 本轮接受候选按币种计数, 超 `MAX_PER_CURRENCY` 的候选跳过(按 FINAL 降序保留更强者) | `MAX_PER_CURRENCY=0`(默认即不限) |
| C2 | ✅ 已实施 | QUICK-FLIP 与 DIRECTION-FLIP 两条反手路径均先查 `is_post_exit_locked`; 反手成交后 `set_post_exit_lock(..., label="direction-flip")` | `FLIP_LOCK_HOURS=0`(默认即不冷却) |
| **D1** | ✅ 已实施 | F10 续修 · **方向性币种敞口守卫**: 候选若在某共享币种(基础或计价)上与现有净敞口(已持仓 + 本轮已接受候选)方向相反 → 跳过; 与 B2(方向无关计数)互补 | `CCY_DIR_GUARD=0`(默认即关) |
| C1 / C3 | ⏳ 未实施 | 反转期软闸 /「先减后加」分批减仓 | 依赖 A2 的 $ 风险量化再定阈值 |
| A4 / B3 | ⏳ 未实施 | 强动量天花板复核 / ROTATION 深亏豁免对称化 | 视运行数据再议 |

> 说明: B2 / C2 / D1 的代码默认值均为「旧行为」(币种不限 / 反手不冷却 / 方向守卫关), 行为变化**仅**由 [run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env#L156-L190) 第 10 段显式驱动 —— 便于按 profile 灰度与一键回滚。
> 测试: `py_compile` 通过; `tests/` 全量无新增失败(基线既有 32 项失败与本改动无关)。

### D1 · 方向性币种敞口守卫 — 触发场景 (F10 实例)

Live acct `fcv2` (profile2) 2026-12-28 实际出现「同币种反向对冲」误开:

- `09:46:03 ✅ OPEN USD_JPY BUY`(多 USD / **空 JPY**);
- `12:45:59 ✅ OPEN EUR_JPY SELL`(空 EUR / **多 JPY**) —— JPY 腿与前者**方向相反**。

原链路为何漏掉: 现有冲突检测只查**本轮候选之间**的「同 quote 反向」(不查已持仓), 且 B2 币种桶**方向无关**(JPY 计数=2 ≤ 3)。D1 由**已持仓**建立 `币种 → 净方向`(BUY=+1/SELL=−1), 候选按 FINAL 降序纳入, 遇任意共享币种反向即跳过 → 上述 `EUR_JPY SELL` 将被拒(conflict on JPY)。方向未知的聚合持仓币种保守视为冲突。

---

## 6. 证据清单

- 链路与参数: [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3920-L4164)(sizing 主链), [L1611-1632](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L1611-L1632)(base/MIN_LOT), [L4210-L4317](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4210-L4317)(冲突/ROTATION)。
- 参数文件: [run.env](file:///home/ubuntu/projects/ai_training_cnn/run.env)(L25/49/54/65/75-78/146-152), [config_profile.json](file:///home/ubuntu/projects/ai_training_cnn/config_profile.json#L54-L89)(risk_trade+prob_zone)。
- 工具模块: [prob_zone_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/prob_zone_sizing.py), [risk_parity_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/risk_parity_sizing.py), [wide_range_sizing.py](file:///home/ubuntu/projects/ai_training_cnn/utils/wide_range_sizing.py)。
- 实证: [bot_fcv2_p3_live.log](file:///home/ubuntu/projects/ai_training_cnn/logs/bot_fcv2_p3_live.log)(L144-195 手数, L373-375 持仓, 12-28 TIME_EXIT 批次), [sizing_shadow_20261207.jsonl](file:///home/ubuntu/projects/ai_training_cnn/logs/sizing_shadow_20261207.jsonl)(rp_mult<1), [sizing_shadow_20261228.jsonl](file:///home/ubuntu/projects/ai_training_cnn/logs/sizing_shadow_20261228.jsonl)(rp_mult=1)。

---

## 7. 结论 (一句话)

**单笔手数被概率因子强量化且偏小(常态 5 units, 上限 40), 真正「巨亏」风险不在单笔, 而在「MAX_OPEN=10 × 同币种桶相关性 × 冻结 150-pip SL」的叠加, 且当前链路既无 $ 风险度量、也无反转期降敞口机制 —— 与 Owner 2.3 的判断一致。** 建议按 §5 顺序: 先 A2/A1 建可观测, 再 B1/B2 收敞口, 后 A3/C 组做反转期专项。
