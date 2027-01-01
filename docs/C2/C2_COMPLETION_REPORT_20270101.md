# C2 完成报告 — P1 + P2（交易宇宙 8→28）

- **日期**：2027-01-01
- **分支**：`feat/c2-28pairs`
- **基线**：`988d199`
- **依据文档**：[C2_DEVELOPMENT_SPEC_v2_20261231.md](./C2_DEVELOPMENT_SPEC_v2_20261231.md)（首要实施文档）
- **范围**：**P1**（W3 / W6 / W1 / W2 / W7）+ **P2**（W4）
- **性质**：完成报告。本轮全部开关**默认关**，关闭 = 基线行为。

---

## 1. 结论

- **P1 全部落地并通过验收**：W3（XGB 回退门控修复）、W6（评估/执行/持仓三集合拆分）、W1（28 对登记表）、W2（NZD/CAD 强弱层，路径 A）、W7（共享核观察层 + 零耦合检查）。
- **P2（W4）落地**：执行路径全扫描开关 `C2_EXEC_FULL_SCAN`，默认关、与基线逐位一致。
- **老 8 对行为等价**：开关关时三集合塌缩到 EXEC（与基线逐位一致）；开关开时评估覆盖 28 对，但**下单集合仍受 Top-3×3 约束**（`(Top 3×3 ∩ EXEC_PAIRS) ∪ C2_EXEC_EXTRA`）。
  - ⚠️ **订正**：本报告原称「老 6 币的最强3∪最弱3 已覆盖全部 6 币，Top-3×3 对老对不构成排除」**有误**。每对需一强一弱两腿，**两腿落在同一组（同强或同弱）的对会被排除**（如 EUR 与 AUD 同处强组时，EUR_AUD 即落选——而非「EUR 强、AUD 弱」时出局，后者反而是可交易形态）。故开启 `C2_EXEC_FULL_SCAN` **确实**会改变老对交易，**L2 归因仍需要**——与 spec [§W4 L120](./C2_DEVELOPMENT_SPEC_v2_20261231.md) 一致。该错误声明亦出现在 commit `1e7c20c` 与代码注释中，已在 `1ba62d3` 一并订正。
- **未完成项**均为**数据/运行期依赖**或**明确归属后续阶段**（P0 分支判定、P3 离线回放、P3.5·W5 校准、P4–P6 上线），不在本轮代码交付范围内（见 §6）。
- **代码层验收**：全套件（忽略既存收集错误的 `test_risk_control.py`）**32 failed / 578 passed**，与基线失败集**完全一致**，零新增回归（第二轮复审后 +1 测试）。

---

## 2. 提交清单（基线 `988d199` → HEAD `1ba62d3`）

| 提交 | 内容 |
| --- | --- |
| `1ba62d3` | **fix(c2-w6)**：可执行集合 = `(Top 3×3 ∩ EXEC_PAIRS) ∪ C2_EXEC_EXTRA`；"top" 取数名单同并入；空 Top-3×3 两路回退对齐；订正「Top-3×3 不排除老对」错误声明 |
| `738c2f9` | **chore(c2-w7)**：移除 repo 内共享核重复副本 `currency_strength/`（先备份至 `/home/ubuntu/backups/currency_strength_repo_copy_20270101/`） |
| `e48ce4b` | **chore(c2-w6)**：记录整轮耗时（spec §W6 L86） |
| `cd654db` | **fix(c2-w6)**：`POSITION_PAIRS` 并入账户中本 bot 未平仓的对 |
| `02c925d` | **fix(c2-w6)**：评估开启时仍以 Top-3×3 ∩ EXEC_PAIRS 约束可执行集合 |
| `98dfe0b` | **docs(c2)**：本报告**第一版**（早于上表 3 个 fix，其「提交清单 / `POSITION_PAIRS` 描述」以本表为准） |
| `1e7c20c` | **feat(c2-w4)**：执行路径全扫描开关 `C2_EXEC_FULL_SCAN`（默认关）+ 纯函数 `_select_scan_source`（其提交信息含已被 `1ba62d3` 订正的错误声明） |
| `9368409` | **test(c2-w7)**：共享核零耦合检查（AST 遍历，跳过懒加载遗留模块） |
| `e6c1efb` | **feat(c2-w2)**：NZD/CAD 强弱层（路径 A，只给 NZD/CAD 记分） |
| `bc9e2ab` | **feat(c2-w6-w1)**：评估/执行/持仓三集合拆分 + 28 对评估宇宙登记表 |
| `57e6ce5` | **test(c2-w3)**：行为测试直调真函数 `calc_weighted_score` |
| `3423ca3` | **fix(c2-w3)**：XGB 回退门控仅按原始 `None`（不再把真实 X=0 当缺失） |
| `dd4a98e` / `9ef222b` / `a230964` | docs(c2)：v1→v2 实施文档与评审订正 |
| `151261f` 及更早 | 28 对观察层（W7 共享核 + 影子日志 + fail-safe 接线） |

- ⚠️ 外部提交 `b95daa2`（"currency strength bugfix"）曾在 repo 根新增共享核重复副本 `currency_strength/`，已由 `738c2f9` 移除；规范副本为 gemini_ai 的 editable 安装。

---

## 3. 逐项验收证据

### W3 — XGB 回退门控（独立先行，缺陷修复）

- **问题**：`if X == 0.0 or _xgb_missing:` 把真实的 X=0 误判为缺失。
- **改法**：覆盖 `xgb_prob` 前记录 `_xgb_none = xgb_prob is None`，判定改为 `if _xgb_none:`。
- **测试**：`tests/test_xgb_fallback_gate_w3.py` 直调真函数 `calc_weighted_score`（按复审意见，非逻辑副本）—— **9 passed**，覆盖 BUY+0.0 / SELL+1.0 不回退、`None` 回退（开关开、关各一次）。
- **回滚**：单提交 revert（无开关）。

### W6 — 三集合拆分（P1 第一项）

- **集合派生**（[fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2078-L2092)）：
  - `EXEC_PAIRS` = 现 profile 白名单 ∪ `C2_EXEC_EXTRA` → 下单、冲突收敛、敞口仲裁、轮换、持续期计数
  - `EVAL_PAIRS` = 开关开时 28 对，否则 = `EXEC_PAIRS` → 取数、D-Gate、MC、XGB、打分、审计
  - `POSITION_PAIRS` = `EVAL_PAIRS ∪ EXEC_PAIRS`（导入时；开关关时塌缩为 `EXEC_PAIRS`）→ 持仓扫描、exit 管理、`MAX_OPEN` 计数
- **可执行集合**（运行期，`_resolve_exec_roster`，`1ba62d3`）：
  - 开关关 → `EXEC_PAIRS` 逐位（基线）；
  - 开关开 + 全扫描关 → `(Top 3×3 ∩ EXEC_PAIRS) ∪ C2_EXEC_EXTRA`，仍受 `MIN_STRENGTH_GAP` 逐对闸门；
  - 开关开 + 全扫描开 → `EXEC_PAIRS`（W4 有意放宽）；空 Top-3×3 → 回退全部 `EXEC_PAIRS`（两路一致）。
  - NZD/CAD canary 说明：Top-3×3 只对原 6 币排名，含 NZD/CAD 的对（如 `EUR_NZD`）**加进 `C2_EXEC_EXTRA` 后即可在正常周期交易**——"top" 取数名单与可执行集合两处均并入，缺一不可。⚠️ **同时须开 `C2_CCY8_ENABLED=1`**：只设 `C2_EXEC_EXTRA` 时 NZD/CAD 拿不到强弱分，该对没有 strength gap，仍无法交易。
- **POSITION_PAIRS 运行期并入**（`_owned_position_pairs`，`cd654db`）：`main()` 起始处读一次账户 OpenTrades，把**本 bot 拥有**的未平仓标的映射回内部对并入 `POSITION_PAIRS`——回滚 canary 后其仓位仍受 trailing / time-expiry 管理。
- **关键改造**：Step 7 白名单硬 `continue` 改为 `_exec_pair` 打标（不可执行对照常打分/审计）；`rank_candidates` 后经 `_drop_non_executable` 立即移除并记 `NOT_EXECUTABLE`（在持续期闸门/收敛/仲裁/轮换之前）；quick-flip / direction-flip / pyramiding / `_pending_flips` / `held_scores` 全部 `and _exec_pair` 门控；`NOT_EXECUTABLE` 行从 C1 `entry_supply_blocked` 排除。
- **整轮耗时**：`main()` 末尾记 `⏱️ CYCLE TIME`（`e48ce4b`，spec §W6 L86）。
- **W5 前置**：审计 `score_parts` 增加 `gap_raw`（随 W6 提交）。
- **测试**：`tests/test_c2_w6_sets.py`（19 passed）+ `tests/test_c2_w6_exec_roster.py`（8 passed，真值表覆盖并集/去重/空集回退；extra 可执行且不放宽老对；接线源码守卫）+ `tests/test_c2_w6_position_pairs.py`。

### W1 — 28 对登记表

- [forex_pairs.json](file:///home/ubuntu/projects/ai_training_cnn/forex_pairs.json#L64-L93) **新增** `EVAL_UNIVERSE`（28 对，OANDA 命名）；`DEFAULT_PAIRS`（13）与 `WHITELIST`（桶 1/3/4=8、桶 2=13）**未改**。
- [config_bot.py](file:///home/ubuntu/projects/ai_training_cnn/config_bot.py#L38-L53)：映射表 = `DEFAULT_PAIRS ∪ EVAL_UNIVERSE`，**只增不减**，不随开关回滚；v685 内置兜底同步 28 对。
- **验收**：28 对全可映射；各 profile `ALLOWED_PAIRS` 与基线相同（并入 W6 测试）。

### W2 — NZD/CAD 强弱层（路径 A）

- [utils/strategy_config.py](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_config.py#L12-L24) 新增 `C2_CCY8_CURRENCIES` / `C2_CCY8_STRENGTH_PAIRS`；[utils/strategy_helpers.py](file:///home/ubuntu/projects/ai_training_cnn/utils/strategy_helpers.py#L196-L250) `build_strength_matrix(c2_ccy8=False)`：开关开时加入 NZD/CAD 锚对，但**只给 NZD/CAD 记分**，原 6 币样本与分值**逐字段不变**；无样本的 NZD/CAD 从结果移除（落 `STRENGTH_MISSING`）。
- Top-3×3 分支只对原 6 币排名（NZD/CAD 不挤掉老币种）。
- **测试**：`tests/test_c2_w2_ccy8.py` — **7 passed**（默认参数=基线；原 6 币逐字段不变；NZD>0/CAD<0 符号正确；扩展对不触碰老腿；无样本被移除；开 28 对均有 gap）。
- ⚖️ 代价：NZD/CAD 与原 6 币口径不对称，仅作过渡，W5 复评。

### W7 — 共享核（观察层）

- 28 对模块返回**报告对象**（非 v685 消费的币种分值），**不能**直接替换路径 A；`STRENGTH_28_ENABLED` 只控制观察日志，fail-safe、不参与决策。
- **零耦合检查**（spec §W7 带路径）：`tests/test_strength_matrix_28.py::test_shared_core_has_zero_project_coupling` 用 AST 遍历 `currency_strength` 包，断言不 `import utils/config`、不读 `os.environ`。
- **测试**：`tests/test_strength_matrix_28.py` — **5 passed**（含 universe=28、开关默认 off、离线 build_report OK、零耦合）。
- **共享核单副本**（`738c2f9`）：repo 内 `currency_strength/` 曾是 `b95daa2` 引入的 3 文件剥离副本，从 repo 根运行时会**遮蔽** gemini_ai 的 editable 规范安装，致另一份的修复到不了本 bot。已先备份（`/home/ubuntu/backups/currency_strength_repo_copy_20270101/`）再从 git 移除；现 `import currency_strength` 解析到 gemini_ai 规范安装。
- **接入执行层前**（前置，未做，见 §6）：`currency_strength` 写入 `requirements.txt`；孤儿 `UNIVERSE` 接线或删除。

### W4 — 执行路径全扫描（P2）

- [fx_trade_bot_v685.py](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L3310-L3318)：新增 `C2_EXEC_FULL_SCAN`（默认关）；三路选择抽成纯函数 `_select_scan_source(eval, top_pairs_only, full_scan)`（镜像 `_drop_non_executable`，供测试直调真函数）。
  - `C2_EVAL_ENABLED` → `"eval"`（评估宇宙优先、全量取数）
  - Top-3×3 → `"top"`（基线）
  - `C2_EXEC_FULL_SCAN` → `"full"`（整个 `EXEC_PAIRS`，逐对 gap 仍由 `MIN_STRENGTH_GAP` 把关）
- **测试**：`tests/test_c2_w4_full_scan.py` — **5 passed**（真值表 7 组、基线仍选 Top、开关读 env、接线守卫）。
- **L2 归因**属运行期产物（开关开、老对入选逐条说明），待开开关跑 demo 后补。

---

## 4. 开关表与"三线同台"

一份主代码、三线同台，**无 `shadow` 开关**；开关只控制激活范围（`load_dotenv(override=False)`，进程环境优先）。全部默认关。

| 开关 | 控制 | 默认 |
| --- | --- | --- |
| `C2_EVAL_ENABLED` | 28 对评估（W1/W6） | 关 |
| `C2_CCY8_ENABLED` | NZD/CAD 强弱（W2） | 关 |
| `C2_EXEC_EXTRA` | 追加到执行名单的新对（逗号分隔） | 空 |
| `C2_EXEC_FULL_SCAN` | 执行路径弃用 Top-3×3（W4） | 关 |

- **shadow**：历史行情、不连券商、只写影子日志 → 用离线/观察层。
- **demo / live**：实时 + 券商 API；同一主代码，仅靠**进程环境变量**区分激活范围。
- demo 无风险，live 最轻仓；`C2_EXEC_EXTRA` 留空 = 执行名单不变。

---

## 5. 回滚

- **W3**：单提交 revert。
- **W6 / W1 / W2 / W7 / W4**：关开关即回到 `988d199` 行为；映射表只增不减、不随开关回滚（未平仓位需要它）。
- **W5**（后续）：整批撤销开关值，保留 tag。

---

## 6. 未完成 / 阻塞项（含归属）

| 项 | 状态 | 原因 / 归属 |
| --- | --- | --- |
| **P0 · §7 分支判定** | **阻塞** | 需 `MAX_PER_CURRENCY=5` 上线后累计 ≥3 交易日 post-T2 数据；C1（12-31 落地）尚不可能积累，样本不足则延窗。 |
| **P3 · 28 对离线回放** | **未定义** | 文档明确"回放入口须先指定"，且需真实 28 对运行数据产出分数与 `gap_raw` 分布；入口未定无法忠实实现。 |
| **P3.5 · W5 S 除数/阈值校准** | **阻塞** | 依赖 P3 的 28 对 `gap_raw` 分布（`gap_raw` 前置已随 W6 交付）；勿用旧 15 对外推。 |
| **P4–P6 · 上线** | **运营，非代码** | demo 追加执行对、live 只读对账、live canary；各阶段回滚=清空开关。 |
| **W7 "接入执行层前"前置** | **已清** | ① `currency_strength` 写入 `requirements.txt`——以 git URL 钉死 `gemini_ai@391dee1`、`#subdirectory=currency_strength`、非 editable（`0acb22b`），避免本机 editable 指向缺 `strength/` 的 checkout 时被当作空 namespace package、静默禁用观察层；② 孤儿 `UNIVERSE`（[global_portfolio_router.py](file:///home/ubuntu/projects/ai_training_cnn/global_portfolio_router.py) 等）接线到单一来源 `EVAL_UNIVERSE`（`6341ad4`），并加一致性测试。二者按 spec 属"接入执行层前"闸门，均已清。 |
| **L2 归因** | **待运行期补** | W4 开关开、老对入选逐条说明。⚠️ 订正：`C2_EXEC_FULL_SCAN` **会**改变老对入选（Top-3×3 确实排除老对，见 §1），**与执行名单币种数无关**；原「只在含 >6 币时才改变集合」的表述有误。 |

---

## 7. Owner 签字项（本轮已批准）

| ⚖️ 项 | 采纳口径 |
| --- | --- |
| W2 NZD/CAD 隔离记分 | 采用**路径 A**：只给 NZD/CAD 记分，原 6 币不变，W5 复评。 |
| §5-2 方向分散度 | 按 v2 重定义（BUY B/Q → B+1、Q−1）；`USD_JPY` 任一方向计为拥挤，**不设例外**。 |
| §8 P6 回撤触发 | 分母 = canary 启动时账户净值；3% 阈值按实际手数在 P6 前重定。 |
| canary 对数 | 待 P4/P6 按 5 笔/日 目标实测后定。 |

> 上述四项于 2027-01-01 经 Owner 复审确认（含 `USD_JPY` **不设例外**）。

---

## 8. 复现命令

```bash
# 全量回归（忽略既存收集错误的模块）
python -m pytest tests/ -q --ignore=tests/test_risk_control.py

# 本轮各工作项
python -m pytest tests/test_xgb_fallback_gate_w3.py -q      # W3
python -m pytest tests/test_c2_w6_sets.py -q                # W6 + W1
python -m pytest tests/test_c2_w6_exec_roster.py -q         # W6 可执行集合（含 C2_EXEC_EXTRA 并入）
python -m pytest tests/test_c2_w6_position_pairs.py -q      # W6 POSITION_PAIRS 并入
python -m pytest tests/test_c2_w2_ccy8.py -q                # W2
python -m pytest tests/test_strength_matrix_28.py -q        # W7
python -m pytest tests/test_c2_w4_full_scan.py -q           # W4
```

---

## 9. 风险与后续

- 扩池只增同向敞口 → §5-2 判据（P6 起连续 ≥20 交易日）。
- 28 对请求量 → 下单延迟/限速 → P4 记录耗时与点差。
- XGB 模型过期走合成 X → P3/P4 前确认 `[ML-STATE]` 为 AVAILABLE。
- 两份 28 对定义漂移 → 单一事实来源 `EVAL_UNIVERSE`；`mc_data.yml` 加一致性测试；孤儿 `global_portfolio_router.py` 已收敛（`6341ad4` 接线到 `EVAL_UNIVERSE`）。
- 共享核副本漂移 → 单一副本（`gemini_ai@391dee1`，以 git URL 钉死 commit 安装、非 editable）；repo 内副本已移除（`738c2f9`），备份在 `/home/ubuntu/backups/`。
- **下一步**：等 post-T2 数据 → P0 分支判定；指定 P3 回放入口 → 产出 `gap_raw` 分布 → W5 校准 → P4 demo（`C2_EXEC_EXTRA` 放新对；如含全扫描则开 `C2_EXEC_FULL_SCAN`，并补 L2 归因）。
