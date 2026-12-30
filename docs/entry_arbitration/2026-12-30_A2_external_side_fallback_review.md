# A2 补丁合并评审记录 —— 外部聚合仓方向兜底（S3 守卫 unknown 误拒修复）

| 项 | 值 |
|---|---|
| 日期 | 2026-12-30 |
| 分支 | `fix/external-position-direction-fallback`（基线 `v2026d29`） |
| 提交 | `84392b3` — `fix(p1): register external aggregate side for exposure-guard` |
| 改动 | 2 文件，`+81 / −6`：`fx_trade_bot_v685.py`、`tests/test_entry_arbitration.py` |
| 关联诊断 | [`2026-12-30_zero_entry_diagnosis.md`](./2026-12-30_zero_entry_diagnosis.md)（H2 假设对应实现） |
| 评审性质 | 静态 diff 评审 + 代码面复核；运行时验证在合并后由 cron 自然观察 |
| 结论 | **通过（1 个可选打磨项，不阻塞合并）** |

---

## 1. 补丁目标（对应诊断 §6-A2）

另一个 cron（`~/projects/gemini_ai/scheduled_runner_v3.py`，与 v685 profile1 共用 demo 账户 `101-003-39389016-001`）开出的 `USD_JPY long`（tradeID 6756，client_ext 前缀 `GEMINIAIBOT_V3::`）没有本 bot 的 clientExtensions。旧逻辑：

- 只登记 `open_pos_by_oanda[oanda]=True`，方向表 `_direction_by_oanda` 取不到值 → `None`；
- `arbitrate_exposure` 内 `dir_sign(None)==0` → 把 USD/JPY 放入 `unknown` 集合；
- `CCY_DIR_GUARD=1` 对任何触碰 USD/JPY 的新候选一律判 `CCY_DIR_CONFLICT`——本质是“方向未知”，被误记成“方向冲突”。

A2 用 OANDA 聚合仓已返回的 `pos["side"]`（`long` / `short`）兜底方向登记，消除该误拒。

## 2. 变更清单（diff 摘要）

| 位置 | 改动 |
|---|---|
| `fx_trade_bot_v685.py` 新增纯函数 `_merge_direction_map()`（近似 L2802） | 自有仓方向优先；非自有聚合仓按 `external_dir_by_oanda` 兜底；两侧都缺失保持 `None`（旧 unknown 路径）；仅收录 `is_open=True` 的品种 |
| Step 6 初始化（近似 L3522） | 新增 `external_dir_by_oanda = {}`，与 `open_pos_by_oanda` 同生命周期 |
| 外部仓分支（近似 L3594–3604） | `_ext_side = pos.get("side") if isinstance(pos, dict) else None`；非空则登记并追加一条 INFO 日志；WARNING 原文不变 |
| S3 方向表构建（近似 L4756） | 内联 dict 推导改为调用 `_merge_direction_map(owned_trade_by_oanda, external_dir_by_oanda, open_pos_by_oanda)` |
| `tests/test_entry_arbitration.py` | 新增 2 个测试；套件 31 → **33 passed** |

**明确未改**：`run.env`、`config_profile.json`、`crontab`、`utils/entry_arbitration.py`（纯仲裁函数契约不变）、任何下单路径、p2/p3/p4 逻辑。

## 3. 逐项核验

### 3.1 检查点 A：自有仓优先级写法

```python
owned_dir = (owned_by_oanda.get(oanda) or {}).get("direction")
merged[oanda] = owned_dir or external_by_oanda.get(oanda)
```

- 来源核对：`has_open_trade_with_tags()`（`fx_trade_bot_utils.py` 约 L262–275）在 owned=True 时无条件写 `"direction": "long" | "short"`；非 owned 时 `trade=None` → `owned_dir=None`。取值集合只有 `{"long", "short", None}`，不存在空串/0 等假值，`or` 与 `is not None` 等价。
- 结论：**安全**。可选打磨（非阻塞）：
  ```python
  merged[oanda] = owned_dir if owned_dir is not None else external_by_oanda.get(oanda)
  ```
  使优先级语义对未来任意合法空值也严格成立。

### 3.2 检查点 B：注册时机与生命周期

- `external_dir_by_oanda` 在 Step 6 账本初始化处一次性创建，主循环内不重置；
- 外部仓登记发生在 S3 建表之前（Step 6 ≈ L3520–3604 → S3 ≈ L4756）；
- `PositionStatus.ERROR` 时 `pos = {"error": ...}`：`isinstance(pos, dict)` 为真但无 `side` 键 → `_ext_side=None` → 不登记，回退旧 unknown 路径，不抛异常；
- 已平仓品种被 `if not is_open: continue` 排除，测试断言 `{"USD_JPY": False} → {}`。

结论：**正确**。

### 3.3 下游消费者兼容性

`_direction_by_oanda` 全部使用点：

| 使用点 | 对方向值的处理 | 兼容性 |
|---|---|---|
| `arbitrate_exposure(..., direction_by_oanda=...)`（L4743 / L5201 / L5217） | `dir_sign()` 先 `.upper()`，`long/short/BUY/SELL/LONG/SHORT` 均可识别 | ✅ |
| 反手守卫 `flip_direction_ok()`（L5109） | 同样走 `dir_sign()` | ✅ |
| 反手成功写回 `_direction_by_oanda[oanda] = direction`（L4883） | 候选方向 `BUY/SELL`，与外部 `long/short` 混存无冲突 | ✅ |
| `reconcile_post_flip_book()`（L5196） | `dict(direction_by_oanda)` 浅拷贝，外部条目保留 | ✅ |

全文件搜索无 `== "LONG"` 等裸字符串比较作用于该表（L769/771 比较的是 trade dict，不走此表）。

### 3.4 审计字段副作用（已披露，确认无害）

`net_exposure_after` 只在 L5396 写入审计 JSONL，不参与拦截决策；纳入外部腿后审计数值更完整，属预期修正，机制与字段契约不变。

### 3.5 测试证据

- `python -m py_compile fx_trade_bot_v685.py` 通过；
- `python -m pytest tests/test_entry_arbitration.py -q` → **33 passed**（原 31 + 新增 2）；
- 新用例覆盖：自有优先 / 外部兜底 / 两侧缺失回退 `None` / 平仓品种排除；unknown 清空用例断言 `unknown_after == set()`、`signs_after["USD"] == 1`、`signs_after["JPY"] == -1`（与 `dir_sign` 符号约定一致）；
- 测试为纯函数 + AST 抽取，不触网、不发单。

## 4. 预期行为与非目标

| 类别 | 合并后预期 |
|---|---|
| `CCY_DIR_CONFLICT`（由外部 6756 的 unknown 引起） | 降至 ≈0；出现 `🧭 external aggregate side registered: USD_JPY=long` 日志 |
| `CCY_BUCKET`（`MAX_PER_CURRENCY=3` 未动） | **仍可能出现，不是回归**：USD/JPY 计数已达 3–4，`EUR_USD` 等候选仍会被桶拒 |
| 新开仓笔数 | **大概率仍为 0**，直到桶位释放（现有仓 TP/SL/反手退出）或执行 A1/B；本补丁修复的是“错误拒绝”，不直接提高开仓量 |
| 反手守卫 / 净敞口审计 | 外部腿纳入判定与审计，方向更真实 |

## 5. 合并与上线步骤（服务器 `host=arm`）

```bash
cd ~/projects/ai_training_cnn
python -m pytest tests/test_entry_arbitration.py -q          # 先确认 33 passed
git switch v2026d29
git merge --no-ff fix/external-position-direction-fallback    # 或按团队习惯 ff
# 无需重启服务：cron 每 15 分钟以新进程加载脚本；等下一个周期即可
```

观察 3–6 个 cron 周期：

```bash
# 1) 审计 jsonl 原因分布（按 SGT 日期分组，注意 ts 为 UTC，需 +8h）
python - <<'PY'
import json, collections, datetime
rows=[json.loads(l) for l in open('logs/entry_arbitration_pf-a_trend-focused.jsonl')]
c=collections.Counter((r['decision'], r.get('reject_reason')) for r in rows
                       if (datetime.datetime.fromisoformat(r['ts'])+datetime.timedelta(hours=8)).date().isoformat()=='2026-12-30')
print(c)
PY
# 2) 外部方向登记日志
grep "external aggregate side registered" logs/bot_fcv2_p1.log | tail
# 3) 成交标记（预期不增加）
grep -c "✅ EXECUTED" logs/bot_fcv2_p1.log
```

预期：`CCY_DIR_CONFLICT` 明显下降；`CCY_BUCKET` 保持存在；`✅ EXECUTED` 不因本补丁必然增加。

回滚：

```bash
git switch v2026d29
# 或单点回退：
git restore --source=v2026d29 -- fx_trade_bot_v685.py tests/test_entry_arbitration.py
```

## 6. 残留决策项（本补丁不覆盖）

1. **A1 拆账户**（首选结构性解法）：runner v3 改用其他 demo 子账户，消除同账户外部仓。方案见 [`A1_runner_account_separation_plan.md`](../A1_runner_account_separation_plan.md)。
2. **B 参数放松**（次选、有代价）：`CCY_DIR_GUARD=0` / 提高 `MAX_PER_CURRENCY`；会放大 JPY/USD 同向扎堆与相关性回撤，需单独测算 Owner 批准。
3. 若合并后连续多个周期候选均以 `CCY_BUCKET` 被拒，应启动 A1/B 评估，而非反复检查本补丁。

## 7. 证据索引

- 诊断报告：`docs/entry_arbitration/2026-12-30_zero_entry_diagnosis.md` §2.2、§4-H1/H2、§6.4
- 代码：`fx_trade_bot_v685.py` 外部仓分支、`utils/entry_arbitration.py` `arbitrate_exposure` L117–203
- 审计数据：`logs/entry_arbitration_pf-a_trend-focused.jsonl`（SGT 12-30：`CCY_DIR_CONFLICT` 29 / `CCY_BUCKET` 23 / `PERSIST_BARS_NOT_MET` 2）
- 参数：`run.env` `MAX_PER_CURRENCY=3`、`CCY_DIR_GUARD=1`（本补丁未改）
