# Audit Request Prompt — 2026-12-16 工作审核请求

> **用法**：把下方「提示词正文」（从 `## 0. 你的角色` 到文末）整段复制给待审核的 LLM。
> 若该 LLM 能访问仓库，请一并附上 `fx_trade_bot_v685.py`、`run.env`、`fx_trade_bot_utils_v1.py` 的相关片段或 `git diff`，并请它**以实际文件行号为准**。
> 本文件仅用于发起评审，不含任何可直接执行的下单代码。

---

## 0. 你的角色

你是一位**资深 FX 量化交易系统审核者**（senior trading-system auditor + 代码评审）。任务是**独立、批判性地**审核下方的「被审核工作」，找出：正确性缺陷、资金安全风险、逻辑漏洞、参数治理不一致。**不要复述结论、不要客套**；有疑问就明说，证据不足就标注"需提供 X 才能判定"。

---

## 1. 背景（被审核项目）

- 项目：FX OANDA 交易机器人 `fx_trade_bot_v685.py`（v6.8.4），由 cron 驱动，多 profile（PF-A/B/C/D → profile 1/2/3/4）。
- **账户映射（写死在各 profile）**：`-p 1→-001`、`-p 2→-002`、`-p 3→-003`、`-p 4→-004`（live 账户前缀 `001-003-21515688-00X`）。
- **参数优先级（项目自述规范）**：**CLI 参数 > run.env（`os.getenv`）> config profile（P dict）> 代码默认**。
- 运行环境：Linux 服务器，真实资金账户与 demo 账户共用同一份代码，仅以 `--live` / profile 区分。

---

## 2. 被审核工作（2026-12-16）

### (A) 把并发持仓上限 `MAX_OPEN` 接入 `run.env` 覆盖链

`fx_trade_bot_v685.py`（约 L311–321）：

```python
ALLOWED_PAIRS = P["WHITELIST"]
# 并发持仓上限. 优先级: CLI (暂无暴露) > run.env MAX_OPEN > PROFILE > 代码默认.
MAX_OPEN = P["MAX_OPEN"]
_max_open_source = "config profile"
_env_max_open_raw = os.getenv("MAX_OPEN")
if _env_max_open_raw is not None and _env_max_open_raw.strip():
    try:
        MAX_OPEN = int(float(_env_max_open_raw))
        _max_open_source = "run.env [MAX_OPEN]"
    except ValueError:
        pass
log.info(f"📐 MAX_OPEN: {MAX_OPEN} (source: {_max_open_source})")
```

> 背景：改动前 `MAX_OPEN = P["MAX_OPEN"]` **直接取 profile 字典**，既不过 `cfg_bot()` 也无 `os.getenv`，写在 `run.env` 会被**静默忽略**。

### (B) `run.env` 新增/变更键（节选）

```
MAX_OPEN=10                 # 并发持仓上限（用户手工设 10；原 profile 值 6）
MAX_HOLD_BARS=384           # C2 持仓老化（15m×384≈96h≈4天）
ROTATION_ENABLED=1          # C1 跨对轮换总开关
ROTATION_DELTA=25           # 换仓需领先的最弱持仓 FINAL 分差
ROTATION_MIN_HOLD_BARS=8    # 被换出仓最小持有 bars
ROTATION_DEEP_LOSS_ATR=1.5  # 深亏豁免阈值
LIVE_LOT_SIZE=20
MAX_ENTRIES=10
DRY_RUN=false
```

（`run.env` 头部键清单与 `3b)` 注释块同步补充了 `MAX_OPEN` 的优先级与语义说明。）

### (C) C1 跨对轮换（Evict-Weakest） / C2 持仓老化

**C1 逻辑（`fx_trade_bot_v685.py` 约 L3918–3982，插在 `_rank_limit` 计算前、`Execute Top Candidates` 之前）**：

1. **持仓快照采集时机**：在 `MIN_STRENGTH_GAP` / confluence / PASS 门控**之前**先落 `held_scores[oanda]`（`final` 占位 `0.0`），用于覆盖"信号衰减"的弱仓；本轮若该仓成功评分，再用真实 `FINAL/PASS` 覆盖。
2. **轮换判定**：
   - `_bar_hours` 映射：`{"15m":0.25, "1H":1, "H4":4, "D":24}`；
   - 过滤掉已持仓的候选（`_fresh`）；
   - 取**最强候选** `max(..., key=FINAL)` 与**最弱持仓** `min(held_scores, key=final)`；
   - 若 `最强候选 FINAL − 最弱持仓 FINAL ≥ ROTATION_DELTA(25)` **且** 最弱持仓持有 `≥ ROTATION_MIN_HOLD_BARS(8)` **且** 非深亏（未超过 `−ROTATION_DEEP_LOSS_ATR(1.5)×ATR`）；
   - → 调 `close_wrap(弱仓, reason_code="REBALANCE")` 释放 **1** 个槽位（每轮最多 1 次）；
   - 成功后：`open_pos_by_oanda[弱]=False`、`open_pos_count-=1`，并从 `all_candidates` **剔除被换出的 pair**（防当轮自我占回）。
3. **`REBALANCE` 不写冷却**（冷却仅 `ctype=="TP"` 触发）。

**C2**：`MAX_HOLD_BARS=384` → 触发 `TIME_EXPIRY` 全平。

### (D) 为账户 **-003** 挂 live cron（此前无任何 cron）

新增 crontab 行（第 10 行）：

```
*/15 * * * 1-5 cd $HOME/projects/ai_training_cnn && FX_BOT_MODEL_STEM=models_fcv2/trade_model_xgb OPT_USE_FEATURE_CONTRACT_V2=1 OPT_USE_PROB_SIZING=1 /usr/local/bin/jitter-run.sh -m 3 -- /home/ubuntu/miniconda3/envs/ai-sprint/bin/python fx_trade_bot_v685.py --live -p 3 --lots 20 >> logs/bot_fcv2_p3_livelog10 2>&1
```

- 动机：此前**只有 LIVE -002 挂了 cron**，-003 从不主动开仓（仅有 2 笔遗留无主仓）。
- 决策：用 `-p 3 --live`（因 `-p 3` 的 `account_id_live == 001-003-21515688-003`；`-p 4 --live` 会落到 -004）。
- 未做额外处理，让机器人自然接管遗留仓。

### (E) p3 vs p4 决策结论

结论：**结构/开关层面几乎相同**，实质差异仅两处：
1. `MIN_CONVICTION`：p3 = **55.0** vs p4 = **42.0**（p3 更挑、开仓更少）；
2. 打分口径：p3 偏 **RSI+ADX**（0.20+0.17），p4 偏 **ML+趋势+MC**（0.20+0.15+0.10）。
→ `-003` 维持 `-p 3`。

---

## 3. 必须对照的不变量 / 规则

1. **参数优先级链**：CLI > run.env > profile > 代码默认。任何键若声称支持 `run.env`，必须真的读 `os.getenv`。
2. **`MAX_OPEN` 语义**：同账户"同时最多持有"的单数，**≠** 单轮开仓上限 `MAX_ENTRIES`。
3. **真实资金约束**：`--live` 即实盘下单，任何默认值（lots / DRY_RUN / 账户解析）出错即产生真实盈亏。
4. **只做评审**：你只输出审核意见，不产出可直接执行的下单/改仓代码。

---

## 4. 审核清单（请逐条给出明确结论）

1. **`MAX_OPEN` 解析链**：是否存在遗漏或异常路径？空串 / 纯空白 / 非数字 / 负数 / 0 / 超大值 / 带单位（如 `"10 "`、`"10.0"`）分别会怎样？`int(float(...))` 的截断是否有隐患？与 `cfg_bot` 路径是否冲突或双重覆盖？
2. **账户解析**：`-p 3 --live` 是否**确定**落到 `001-003-21515688-003`？是否存在 profile override、环境变量或 `resolve_account_id` 分支会让它落到别的账户？
3. **C1 正确性**：弱仓快照采集时机是否真的覆盖了"信号衰减/被门控短路"的仓？"剔除被换出 pair"是否足以杜绝自我占回？深亏豁免阈值方向是否正确（`> -1.5×ATR`）？每轮最多 1 次 + 不写冷却，会不会导致连续多轮换仓刷点差/佣金？C1 与 C2、方向翻转、TP 冷却的**交互**是否有打架或重复平仓？
4. **新增 cron 的资金安全**：`--lots 20` 与 `run.env LIVE_LOT_SIZE` 是否一致、会不会双重生效？`DRY_RUN=false` 是否确认？`jitter-run.sh -m 3` 语义是否正确？与既有 job 在 `*/15` 同时触发是否有资源/账户竞争？日志路径是否会与其他 job 混写？
5. **文档—代码一致性**：`run.env` 注释、代码注释与真实行为是否一致？有无"注释说支持、实际不读"的键？
6. **替代方案**：是否有比当前更简、更稳的实现？（例如 `MAX_OPEN` 是否应统一走 `cfg_bot()` 而非各键各自 `os.getenv`？）

### 附加审核对象（可选）：`DeepLogTrace/docs/audit_design_iteration_plan_20261216.md`
若你也能评审它，请回答：其"基线/口径注册表 + `--check` 断言"设计是否可行？I0–I4 的依赖顺序是否合理？有无过度设计（over-engineering）？

---

## 5. 输出格式要求

- 按 **P0 / P1 / P2** 分级（P0 = 资金安全或结论不可信；P1 = 一致性/可维护性；P2 = 工程细节）。
- 每条固定四段：**症状 → 证据（文件:行号 或代码片段） → 后果 → 建议**。
- 无法判定的，写"**需提供 X 才能判定**"，禁止臆测数字或行为。
- 结尾给出：**总体置信度**（高/中/低）+ **最高风险项 Top 3**。
- 语言：中文。

---

## 6. 约束（务必遵守）

- 不臆造代码行为或数字；不确定就标注。
- 只做评审与建议，**不产出可直接执行的下单/改仓代码**。
- 若可访问仓库，请以**实际文件与行号**为准；否则明确说明"基于所给片段评审"。
