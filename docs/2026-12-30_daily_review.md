# 2026-12-30 当日开发复审（Daily Review）

- **日期**：2026-12-30
- **复审范围**：`aea2eb9..c4fb643`（6 个提交，2 个代码文件 + 8 篇文档）
- **复审性质**：只读复审。核对了 diff、跑了测试套件；未修改任何代码 / 参数 / cron。
- **结论**：**通过**。当日改动小而聚焦，测试 33/33 通过，文档归档到位。有 1 个低危观察项与 1 个方法论提醒（见 §4）。

---

## 1. 提交清单与判定

| 提交 | 内容 | 判定 |
|---|---|---|
| `84392b3` | 登记外部聚合仓方向（A2 主体），修 `CCY_DIR_GUARD` 对 unknown 方向的误拒 | ✅ 正确 |
| `7340b61` | A2 落地 Dola review：抽纯函数 `_merge_direction_map()` + 2 个测试 | ✅ 正确 |
| `5599a60` | 优先级语义从 `or` 改为 `is not None` | ✅ 更严谨 |
| `418c0cb`–`3efe2ee` | （早间，已在上一窗口合并）`open_pos_count` UnboundLocalError 修复、NO_EDGE 屏蔽 strong-momentum bonus、入场仲裁 S3 面 | ✅ 范围外，未复验 |
| `afda8b3` / `1cea255` / `c4fb643` | 文档：A2 评审记录、28pair 审计、whipsaw 取证、目录归档、当日总结 | ✅ 归档清晰 |

## 2. 代码复审：A2 外部仓方向兜底

### 2.1 正确性

- `_merge_direction_map()` 为纯函数，只收录 `is_open=True` 的品种；自有仓方向（`owned_trade_by_oanda`，由 `has_open_trade_with_tags` 无条件写 `long|short`）优先，非自有聚合仓按 `pos["side"]` 兜底，两侧皆缺保持 `None` → 走旧 unknown 路径。语义正确。
- `5599a60` 把 `owned_dir or external...` 改为 `owned_dir if owned_dir is not None else ...`：对当前值域（仅 `long/short/None`）二者等价，但显式写法对未来空值更稳健，好评。
- 注册时机正确：外部仓登记在 Step 6（≈L3594–3604），早于 S3 建表（≈L4756）；`PositionStatus.ERROR`（dict 无 `side`）安全落回 None，不抛异常。
- 下游兼容性：`dir_sign()` 已能识别 `long/short` 大小写；`reconcile_post_flip_book` 浅拷贝保留外部条目——评审文档 §3.3 的核对结论成立。

### 2.2 风险面（小）

- 外部腿现在**参与** `net_exposure_after` 审计与方向守卫判定——这是预期修正（方向更真实），但也意味着：**若外部 bot（gemini runner v3）在同一账户反手，本 bot 的 S3 守卫会立刻感知到反向敞口**。共用账户期间这是正确行为，但要意识到两个 bot 现在通过 OANDA 聚合仓耦合了。
- 日志新增 `🧭 external aggregate side registered`，可用 `grep "external aggregate side registered" logs/bot_fcv2_p1.log` 验证生效。

### 2.3 预期效果（复核评审文档 §4 的判断，认同）

A2 修的是**错误拒绝**（`CCY_DIR_CONFLICT` 29 → ≈0），不直接提高开仓量；`CCY_BUCKET`（23 次）因 `MAX_PER_CURRENCY=3` 未动预计依旧存在。**真正的解法是 A1 拆账户**，不应反复调 A2 打补丁——评审文档 §6 的判断正确。

## 3. 文档复审

- **28pair 综合打分审计**：证据链完整（代码行号 + 7,684 条日志样本 + 外部交叉评审），三个硬结论（13/28 对缺 NZD/CAD 阻断、S 除数 3.5 顶格饱和 38–42%、不应转 0–1）都有代码与数据支撑。**特别认同 §5：S 的重定标才是正解，改 0–1 纯属自找麻烦。** 该审计明确只读、结论标注"供决策非本次执行"，边界纪律好。
- **whipsaw 冷却取证**：核心发现（窗口内 close→reopen <4h 实例 = 0，最小 gap 240.3min 恰卡 POST-EXIT LOCK 边界）有逐条日志证据。§6 的方法学自我修正（交错汇总日志误报 3 条 → 改用单账户日志后为 0）值得肯定——这正是 12-30 之前"主动关仓损失"误判的同源陷阱，已沉淀为方法论。
- **目录归档**：`docs/entry_arbitration/`、`docs/whipsaw_cooldown/` 建立并同步修复交叉引用，历史报告可检索性提升。
- 小瑕疵：28pair 审计中 `file:///home/ubuntu/...` 链接指向服务器路径，在本机/仓库中不可点；不影响内容，属环境差异。

## 4. 观察项与建议（非阻塞）

1. **`X == 0.0` 回退判定升级**：28pair 审计与 WORK_SUMMARY 都点名 `if X == 0.0 or _xgb_missing` 应改为仅按 `_xgb_missing` 门控——X 合法值可能恰为 0.0。**这是当日所有待办里最接近"正确性修复"的一项，建议下次提交优先做**（改动一行 + 一个测试）。
2. **S 除数重定标应与 8 币扩域同批上线**：单独改 3.5 会改变全部存量对的分数分布，与 MIN_CONVICTION 联动，需一起定标 + 观察期，勿分两次独立上线。
3. **共用账户期间的方向耦合**：A2 生效后，外部仓方向会直接影响本 bot 的守卫判定。若 gemini runner v3 出现异常仓位，本 bot 可能因"真实反向敞口"而被拒——排查时先看 `🧭` 日志确认方向来源，再下结论。
4. **whipsaw 取证窗口仅 5 天**：结论"无缺口"成立于本窗口，但 A 类实例 0 条也可能是样本期恰好无信号翻转。维持"挂每周审计清单"的决定合理，勿因此删除冷却锁代码路径。

## 5. 复验证据

- `git diff aea2eb9..c4fb643 -- fx_trade_bot_v685.py tests/test_entry_arbitration.py` 逐行核过（本文 §2 即基于该 diff）。
- `python -m pytest tests/test_entry_arbitration.py -q` → **33 passed**（与评审文档声明一致）。
- 其余提交均为文档，无运行时影响。

---

*本复审只读，未改动任何代码 / 参数 / cron。*

---

## 6. 附：28 对宇宙准入决策（Owner 问询定夺，2026-12-30）

**问 1**：原目标是 28 对都有进入交易的资格，现在只有白名单对可入选。
**问 2**：28 对是否进入了策略打分系统？

### 6.1 现状（代码事实）

`fx_trade_bot_v685.py` 候选链路存在三层截断：

1. 候选源头即白名单：`build_top_pairs(..., ALL_PAIRS, whitelist=ALLOWED_PAIRS)`（L3104），而 `ALL_PAIRS = P["WHITELIST"]`（L360）——非白名单对从未进入候选。
2. Step 7 入口二次过滤：`pair not in ALLOWED_PAIRS — SKIP`（L3828）。
3. 结构性阻断：13/28 对含 NZD/CAD，`CURRENCIES` 只有 6 币（`utils/strategy_config.py` L10），`strength_gap` 返回 None，即使放进来也算不出 S。

`global_portfolio_router.py` 的 28 对 `UNIVERSE`（L78-84）未被 v685 import，属孤立模块。

**问 2 答案：28 对目前完全没有进入打分系统。**

### 6.2 定夺

**打分资格与下单权限拆为两层：**

- **打分宇宙 = 28 对全量**：全部 28 对进 `calc_weighted_score`，产出 FINAL 与排序，写审计日志——这是"判断依据"层。
- **下单白名单 = 保留但语义收窄**：不再是"谁能被打分"，而是"本轮允许实际下单的对"；竞标全宇宙参与，白名单作为执行端权限闸（保留 6 账户隔离职责，见 v685 L1152-1155 disjoint pools 注释）。

理由：目标本质是"不错过白名单外的机会"。全量打分 + shadow 日志可**先免费拿到 13 对（含 NZD/CAD）的分数分布数据**，用于验证 S 重定标与 gap 分布，而不立即承担其实盘风险；观察期确认分数可信后再逐 profile 扩容白名单。

### 6.3 落地顺序（每步独立可回滚）

| 步 | 内容 | 说明 |
|---|---|---|
| 1 | `X == 0.0` 回退判定改为仅按 `_xgb_missing` 门控 | 正确性修复，前置，一行 + 测试 |
| 2 | 强弱引擎 6→8 币 + 补 NZD/CAD 锚对；**同批**重定标 S 除数 3.5 → 按分位数 ~6–8 | 阻断级；改 S 改变全部分数分布，MIN_CONVICTION 必须联动，勿分开上线 |
| 3 | 接通 28 宇宙打分（shadow 模式）：`signal_eval_pairs` 扩为 28 宇宙；白名单外的走 shadow 路径——正常算分、写审计 JSONL（`shadow=true`），不进执行 | 零下单行为变更，零风险 |
| 4 | 观察期（建议 ≥1 周）后：审 shadow 分数分布 → 决定各 profile 白名单扩容与 MIN_CONVICTION / ROTATION_DELTA 重定标 | 依赖步骤 2/3 数据 |

### 6.4 代价提示

- 步骤 2/3 后每轮 fetch 从 ~13 对涨到 28 对（D-Gate 每对 500 bars），OANDA API 调用约翻倍。
- 步骤 4 扩白名单前需重估 `MAX_PER_CURRENCY=3` 桶结构（NZD/CAD 加入后货币桶变复杂）。

*本节为决策记录，当日未执行任何代码 / 参数改动。*
