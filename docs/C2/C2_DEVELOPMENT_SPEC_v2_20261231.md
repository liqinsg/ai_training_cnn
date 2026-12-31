# C2 开发实施文档 v2 — 交易宇宙 8→28

- **日期**：2026-12-31
- **分支**：`feat/c2-28pairs`（基线 `988d199`；本版核对于 `6d07149`，仅静态读代码，未运行 bot）
- **性质**：实施文档。**取代** `C2_DEVELOPMENT_SPEC_20261231.md`；与 [C2_DEVELOPMENT_PLAN_20261231.md](./C2_DEVELOPMENT_PLAN_20261231.md) 冲突处以本文为准（见 §10）。不改任何代码 / 参数 / cron / 配置。
- by Claude
- **⚖️** = 开工前需 Owner 签字。

---

## 0. 相对 v1 的关键修订

| # | v1 的问题                                                                                   | v2 处理                               |
| - | ------------------------------------------------------------------------------------------- | ------------------------------------- |
| 1 | 扩 `WHITELIST` 即放开下单（`ALL_PAIRS`、`ALLOWED_PAIRS` 均取自它），W6 却到 P5 才生效 | W6 前移到 P1 最先；`WHITELIST` 不动 |
| 2 | 不可执行候选会进入冲突收敛，可清掉老对                                                      | 仲裁前剔除（W6）                      |
| 3 | 新锚对改变 USD/JPY 强度，老 8 对无法"一致"                                                  | 新锚对只给 NZD/CAD 记分（W2）         |
| 4 | W3 测试用例写反，且 `XGB_MISSING_NEUTRAL=off` 时会出错                                    | 改按原始 `None` 判断（W3）          |
| 5 | 判据 2 归属函数方向反了，最拥挤的单子会被算作"分散"                                         | 重定义（§5-2）⚖️                   |
| 6 | W5 要求从 `[S1]~[S3]` 取 gap 分布，但该脚本不输出 gap                                     | 审计增加 `gap_raw`（W5）            |
| 7 | 移除新对后，其未平仓位脱离管理                                                              | 持仓管理集合独立（W6）                |
| 8 | P5 "独立状态目录 + 基线新仓记外部仓"与代码不符                                              | 独立检出目录 + 状态快照（§6）        |
| 9 | 回撤公式在累计 P&L 上分母可能为 0                                                           | 分母改用账户净值（§8）               |

---

## 1. 现状核验

| 事实        | 现状                                                                                                | 锚点                                  |
| ----------- | --------------------------------------------------------------------------------------------------- | ------------------------------------- |
| 登记宇宙    | `DEFAULT_PAIRS` 13 对；白名单桶 1/3/4 = 8 对，桶 2 = 13 对                                        | `forex_pairs.json`                  |
| 执行名单    | `WHITELIST` 与 `ALL_PAIRS` 同源；v685 `ALLOWED_PAIRS = P["WHITELIST"]`                        | `config_bot.py` L195-196；v685 L372 |
| 映射表      | `config_bot` 由 `DEFAULT_PAIRS` 派生；v685 内置 8 对兜底                                        | `config_bot.py` L36；v685 L1908     |
| 候选源      | 最强 3 × 最弱 3；`USE_TOP_PAIRS_ONLY` 在 v685 写死 `True`，配置无法关闭                        | v685 L495、L1502、L2274               |
| 强弱        | 6 币、8 锚对；各币强度 = 其锚对动量的加权平均                                                       | `utils/strategy_helpers.py` L194 起 |
| 阈值        | `run.env MIN_GAP=0.9314` 同时决定 `TOP_PAIRS_MIN_GAP` 与 `MIN_STRENGTH_GAP`                   | v685 L465-498                         |
| 冲突收敛    | `ROUTER_CONFLICT_KEEP_BEST=0`：同一 quote 组出现反向即**整组清空**                          | v685 L4785-4835                       |
| XGB 缺失    | 缺模型时传入 `calc_weighted_score` 的是 `None`                                                  | v685 L4106-4135                       |
| 28 对观察层 | `STRENGTH_28_ENABLED` 只控制观察日志，不影响决策；`requirements.txt` 中无 `currency_strength` | v685 L3170-3181                       |

---

## 2. 目标、非目标、开关

**目标**：**评估**宇宙扩到 28 对（附录 A）；执行名单在 P4（仅 demo）/ P6（canary）之前不变；老 8 对行为等价；一份主代码、三线同台。

**非目标**：不以成交笔数为成功；不动 exit / SL / TP / 仓位语义；不新增第二份 28 对定义或第三份强弱实现。

**开关**（拟新增，默认全关；关闭 = `988d199` 行为）。经进程环境变量设置即可让 demo / live 不同（`load_dotenv(override=False)`，进程环境优先；须确认各启动脚本未用 `run.env` 覆盖）。

| 开关                  | 控制                                              |
| --------------------- | ------------------------------------------------- |
| `C2_EVAL_ENABLED`   | 28 对评估（W1/W6）                                |
| `C2_CCY8_ENABLED`   | NZD/CAD 强弱（W2）                                |
| `C2_EXEC_EXTRA`     | 追加到执行名单的新对，逗号分隔，默认空（P4 / P6） |
| `C2_EXEC_FULL_SCAN` | 执行路径弃用 Top 3×3（W4）                       |
| `C2_S_DIVISOR` 等   | 校准值（W5），不设 = 现值                         |

W3 是缺陷修复，不设开关，用单提交 revert。

---

## 3. 工作分解

### W3 XGB 回退门控（独立先行）

- 问题：`if X == 0.0 or _xgb_missing:` 把真实的 X=0 当成缺失。
- 改法：在 L2442 覆盖 `xgb_prob` **之前**记录 `_xgb_none = xgb_prob is None`，L2554 改为 `if _xgb_none:`。不要直接用 `_xgb_missing`：`XGB_MISSING_NEUTRAL` 关闭时它恒为假，缺模型的 SELL 会得 X=100。
- 测试：`xgb_prob` 是 P(up)。① BUY + 0.0 → X=0，不回退；② SELL + 1.0 → X=0，不回退；③ `None` → 回退（开关开、关各测一次）。（SELL + 0.0 时 X=100。）
- 回滚：单提交 revert。

### W6 评估 / 执行 / 持仓管理三集合拆分（P1 第一项）

| 集合               | 定义                                        | 用途                                       |
| ------------------ | ------------------------------------------- | ------------------------------------------ |
| `EXEC_PAIRS`     | 现 profile 白名单 ∪ `C2_EXEC_EXTRA`      | 下单、冲突收敛、敞口仲裁、轮换、持续期计数 |
| `EVAL_PAIRS`     | 开关开时 28 对，否则 = `EXEC_PAIRS`       | 取数、D-Gate、MC、XGB、打分、审计          |
| `POSITION_PAIRS` | `EXEC_PAIRS` ∪ 账户中有本 bot 未平仓的对 | 持仓扫描、exit 管理、`MAX_OPEN` 计数     |

- `WHITELIST` 不改。波动率档动态 `MAX_OPEN` 继续用 `EXEC_PAIRS`。
- `POSITION_PAIRS` 保证移除新对后，其未平仓位仍被管理。
- v685 L3911 的 `continue` 改为打标记，不可执行对照常打分。但它们**不得**：触发 quick-flip / direction-flip、写 `_pending_flips` 或 `held_scores`、下单。
- 在 `rank_candidates` 之后（L4687）取审计快照，不可执行者记 `NOT_EXECUTABLE` 并**立即从 `all_candidates` 移除**（在持续期闸门、冲突收敛、敞口仲裁、轮换之前）。
- `NOT_EXECUTABLE` 行须从 C1 `entry_supply_blocked` 统计中排除，否则污染 `[S1]` 与 §7 分支判定。
- 同时检查 `build_top_pairs(whitelist=…)`（L3183）与 D-Gate 的白名单过滤：评估对须算真实 D-Gate，不能默认 `BOTH`。
- 评估对取数失败只记日志，不得中断本轮；记录整轮耗时（新增请求发生在下单之前）。
- 验收：开关关 → 与基线无差异；开关开、`C2_EXEC_EXTRA` 空 → 审计覆盖 28 对，老对决策、订单、C1 统计与关时一致。
- 测试：构造"不可执行的 SELL EUR_NZD + 可执行的 BUY AUD_NZD"，断言后者不受影响；移出名单的持仓仍进入 exit 管理。

### W1 登记表

- `forex_pairs.json` **新增** `EVAL_UNIVERSE`（28 对）。`DEFAULT_PAIRS` / `ALL_PAIRS` / `WHITELIST` 不改（`ALL_PAIRS` 驱动扫描 / 取数 / D-Gate；缺桶的 profile 回退到 `DEFAULT_PAIRS`）。28 对进入评估走 W6 的 `EVAL_PAIRS`。
- 映射表 = `DEFAULT_PAIRS ∪ EVAL_UNIVERSE`，v685 内置兜底同步。映射**只增不减**，不随开关回滚（未平仓位需要它）。
- `config.py` 另有一份 `DEFAULT_PAIRS`（`retrain_model.py` 使用），本期不动。
- 验收：28 对均可映射；各 profile 的 `ALLOWED_PAIRS` 与基线相同。

### W2 NZD/CAD 强弱层

- 路径 A（本期采用）：`C2_CCY8_ENABLED` 开时增加锚对 NZD_USD、USD_CAD、NZD_JPY、CAD_JPY、AUD_NZD、NZD_CAD，但**只给 NZD / CAD 记分**，原 6 币的样本与分值不变。
- ⚖️ 代价：NZD/CAD 与原 6 币的口径不完全对称，仅作过渡，W5 时复评。若改为全量重算，须放弃 P1 的老 8 对等价验收。
- 现有 `build_top_pairs` 只对原 6 币排名（`C2_EXEC_FULL_SCAN` 关时），否则 NZD/CAD 会挤掉老币种。
- 币域与锚对必须同一提交。`scores` 初值为 0.0，无样本的币种会得到假的 0 强度。
- 验收 / 测试：28 对 `gap != None`；NZD/CAD 样本数 > 0（不足时移出 `scores`，让候选落 `STRENGTH_MISSING`）；已知方向输入下符号正确；只用当前及回看 bar；原 6 币分值与开关关时逐字段相同。

### W7 共享核

- 本期只做观察层。28 对模块返回报告对象，不是 v685 消费的币种分值，不能直接替换路径 A。
- 接入执行层前：`currency_strength` 写入 `requirements.txt`；孤儿 `UNIVERSE` 接线或删除。
- 零耦合检查须带路径：
  ```bash
  d=$(python -c 'import currency_strength,os;print(os.path.dirname(currency_strength.__file__))') &&
  ! grep -rnE --include='*.py' "(import|from) (utils|config)|os\.environ" "$d"
  ```
- `pytest tests/test_strength_matrix_28.py -q` 通过。

### W4 执行路径全扫描

- 评估路径在 W6 中已是全量，本项只决定执行路径。
- 增加真实开关 `C2_EXEC_FULL_SCAN`（现 `USE_TOP_PAIRS_ONLY` 写死）。开启后候选 = `EXEC_PAIRS` 中所有 `gap != None` 的对。
- 这**会**让原先被 Top 3×3 排除的老对入选，属预期变化，按 §5-1 L2 逐条归因。

### W5 S 除数与阈值校准（P3 之后、P4 之前）

- 前置（随 W6 提交）：审计 `score_parts` 增加 `gap_raw`。S 在 100 处截断，事后无法反推 gap；`analyze_exit_audit.py` 也不输出 gap 分布。
- 用 P3 的 28 对 `gap_raw` 分布定除数，勿用旧 15 对外推。
- 同批调整：除数、`MIN_CONVICTION`、`ROTATION_DELTA`、`run.env MIN_GAP`。
- 验收：S 顶格率下降；老 8 对排名序与同码回放对账，序变逐条说明，不得静默放行。
- 回滚：整批撤销开关值，保留 tag。

---

## 4. 阶段编排

| 阶段           | 内容                                                                              | 进入下一阶段的条件               | 回滚                     |
| -------------- | --------------------------------------------------------------------------------- | -------------------------------- | ------------------------ |
| **P0**   | C1 观察 + §7 分支判定（post-T2）                                                 | 判定结果为继续                   | —                       |
| （独立）       | **W3**                                                                      | 测试通过                         | revert                   |
| **P1**   | **W6 → W1 → W2 → W7**，执行名单不变                                      | 各项验收通过                     | 关开关                   |
| **P2**   | **W4**（开关默认关）                                                        | L2 归因完成                      | 关开关                   |
| **P3**   | 28 对离线回放，产出分数与 `gap_raw` 分布。⚠️ 回放入口须先指定（现文档未指明） | 无 look-ahead；覆盖率达标        | 删产物                   |
| **P3.5** | **W5**                                                                      | 校准报告通过                     | 撤销校准值               |
| **P4**   | 仅 demo：`C2_EXEC_EXTRA` = 新对；若上线含全扫描则开启                           | 多日对账；限速、点差、耗时无异常 | 清空开关                 |
| **P5**   | live 只读对账（§6）                                                              | 老 8 对一致                      | 停实例                   |
| **P6**   | live canary：`C2_EXEC_EXTRA` 放少量新对                                         | §5、§8                         | 清空开关（持仓仍受管理） |

按当前日期，C1（12-31 落地）尚不可能积累 2–3 个交易日的 post-T2 数据。W3 不受 P0 阻塞。原 v1 的 P2.5 即本表 P3.5。

---

## 5. 成功判据

1. **老 8 对等价**
   - L1（单对打分）：同一行情窗口与配置下，S/R/G/A/X/M、FINAL 与基线一致。W3 仅影响原 X=0 的病态样本；W5 之后分数差异对账校准报告。
   - L2（入选集合）：28 对结果裁剪到老 8 对，核对候选、相对序、桶计算；因 W4 或新对竞争产生的变化逐条归因。
2. **方向分散度**（P6 起连续 ≥20 交易日）：新增放行且 `FINAL ≥ 60` 的单子中，**不增加 USD 多头、也不增加 JPY 多头**的占比 ≥30%。⚖️
   - 敞口：BUY B/Q → B +1、Q −1；SELL → B −1、Q +1。
   - 现拥挤单为 `EUR_USD`/`GBP_USD`/`AUD_JPY` SELL，即**做多 USD 和 JPY**。v1 的"JPY 敞口 ≠ −1 即分散"会把它们全部算作分散。计划文档与桶灰度文档中"做空 USD/JPY"的表述应一并订正。
   - 按此定义 USD_JPY 任一方向都计为拥挤；是否例外由 Owner 定。
   - 唯一键 `(cycle_id, instrument, direction)`，同周期重复计 1；只计有 `trade_id` 的实际成交，"获准未成交"另列。样本 < 100 条则延窗，不降阈值。
3. **桶触顶缓解**：`[S2] buckets_at_cap` 的 USD / JPY 占比相对 post-T2 基线下降。
4. **无瓶颈迁移**：见 §8 触发条件③。

---

## 6. 三线边界与 P5 隔离

同一段主代码，不加 `shadow` 开关。闸门只管激活范围。

| 线                 | 行情 | 券商 API | 写状态     | 发单                |
| ------------------ | ---- | -------- | ---------- | ------------------- |
| shadow             | 历史 | 否       | 仅影子日志 | 否                  |
| demo               | 实时 | 是       | demo 状态  | 虚拟资金            |
| live 基线          | 实时 | 是       | 生产状态   | 是，不动            |
| live C2 只读（P5） | 实时 | 只读     | 自己的副本 | 否（`--dry-run`） |

- C2 只读实例用**独立检出目录**：`logs/`、cooldown、post-exit lock 均相对代码目录写入。`DRY_RUN` 只拦订单类写操作，不拦状态写入。
- 每周期开始前把基线的状态文件**单向复制**过来，否则两边冷却与持续期计数会分叉。
- 保持相同 profile 与 `APP_VERSION`：订单归属标识由它们决定，C2 应把基线持仓视为自有仓，否则桶与名额计算无法对齐。
- 启动前确认 `--dry-run` 实际生效（CLI 优先于 `run.env DRY_RUN=false`），并屏蔽或区分 Telegram 消息。
- 按 `quote_ts_ms` 对齐对账，不跨周期比较。

---

## 7. P0 分支判定（沿用计划文档 §7）

仅用 `MAX_PER_CURRENCY=5` 上线后的数据；样本不足则延窗；阈值在窗口开始前锁定。按 ① → ③ → ② 评估。

| 分支 | 条件                                                                                                                       | 动作                                   |
| ---- | -------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| ①   | `[S1]` CCY_BUCKET < 40% **且** `[S2]` USD/JPY 触顶 < 10%，连续 ≥3 交易日                                        | 暂缓 C2                                |
| ③   | CCY_BUCKET < 70%，且 `PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT` **升为拒因分布首位**（⚠️ 判定窗即首个 post-T2 数据，**无同口径历史基线可加**；以"升为拒因首位"为**主判据**，"较基线 +≥10 个百分点"待积累 ≥2 个 post-T2 窗后再启用） | 重校准持续期、审视冲突、评估 scale-out |
| ②   | CCY_BUCKET ≥ 70% 持续；①③ 之外的中段也归此                                                                              | 先试精细化配额，再视情立项 C2          |

---

## 8. P6 回滚触发（canary 前锁定）⚖️

任一触发即清空 `C2_EXEC_EXTRA`；老 8 对继续；记录并复盘。

1. **回撤**：`DD = 累计已实现 P&L 的峰谷差 / canary 启动时账户净值`（canary 与老 8 对同法、同期）。`DD_canary > 1.5 × DD_baseline` **且** `DD_canary > 3%`。
   - ⚖️ 改分母后 3% 是相对账户净值，小手数下可能过宽，须按实际手数重定。
2. **胜率**：最近 ≥10 笔已平仓胜率 < 40%（不足 10 笔不计）。
3. **瓶颈迁移**：`PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT` 任一占拒因 ≥25% **且**较启动前上升 ≥10 个百分点。

清空开关只停止新开仓；已有新对仓位按原 SL/TP 与 exit 逻辑处理，是否强平由 Owner 定。

---

## 9. 合入清单与风险

- [ ] W3 三个用例通过
- [ ] W6 开关关零差异；不可执行候选不影响仲裁与 C1 统计；持仓不脱管
- [ ] W1 `ALLOWED_PAIRS` 与基线相同
- [ ] W2 原 6 币分值不变；NZD/CAD 样本、符号、时间对齐
- [ ] W7 零耦合检查与单测通过
- [ ] W4 L2 归因
- [ ] W5 除数与阈值同批，序变说明
- [ ] 每阶段书面审计（`docs/C2/TOPIC_YYYYMMDD.md`）
- [ ] ⚖️ 项已签字：W2 隔离记分、§5-2、§8

| 风险                                                                   | 缓解                                                    |
| ---------------------------------------------------------------------- | ------------------------------------------------------- |
| 扩池只增加同向敞口                                                     | §5-2                                                   |
| 外部聚合仓（`GEMINIAIBOT`）引发 `DUP_OWNED` / `CCY_DIR_CONFLICT` | 扩宇宙解决不了，单独分离统计                            |
| 28 对请求量使下单延迟、触发限速                                        | P4 记录耗时与点差                                       |
| XGB 模型过期后走合成 X，污染分布                                       | P3/P4 前确认 `[ML-STATE]` 为 AVAILABLE                |
| 两份 28 对定义漂移                                                     | 以 `EVAL_UNIVERSE` 为准；`mc_data.yml` 加一致性测试 |

---

## 10. 对计划文档需同步的订正

1. §5 阶段表：加入 W6 前移；P2 / P2.5 编号按本文 §4。
2. §4-⑥："`ALL_PAIRS` 改为评估宇宙"改为三集合拆分。
3. §6 判据 2 与桶灰度文档："做空 USD/JPY"订正为"做多 USD / JPY（相应做空 EUR/GBP/AUD）"。
4. §6 判据 1："8/14 对"类表述统一为 13 对登记、各桶 8 或 13 对。

---

## 附录 A · 28 对（OANDA 命名）

```
EUR_USD GBP_USD USD_JPY USD_CHF AUD_USD EUR_GBP EUR_JPY EUR_AUD
EUR_CHF GBP_JPY GBP_AUD GBP_CHF AUD_JPY AUD_CHF CHF_JPY NZD_USD
USD_CAD EUR_CAD EUR_NZD GBP_CAD GBP_NZD AUD_CAD AUD_NZD NZD_JPY
NZD_CHF NZD_CAD CAD_JPY CAD_CHF
```

前 15 对不依赖 W2；后 13 对含 NZD/CAD。
