# 评审意见汇总 (Review Summary)

**日期 (Date):** 2026-12-31

## 结论 (Conclusion)

**采纳 `C2_DEVELOPMENT_PLAN_20261231.md` 作为 C2 项目的正式开发计划。**

`1_StepByStep_byDola.md` 中已包含初步评审，其指出的问题是准确且关键的。`C2_DEVELOPMENT_PLAN_20261231.md` 是对前者的有效修正和极大完善，具备直接的落地指导价值。

## 主要评审意见 (Key Review Comments)

1.  **开发纪律修正 (Correction of Development Discipline):**
    *   **认可:** `C2_DEVELOPMENT_PLAN` 明确纠正了 `1_StepByStep` 中错误的 "SHADOW ONLY" 思路。
    *   **采纳:** “一份主代码、三线同台 (SHADOW / DEMO / LIVE)” 的原则是正确的，它确保了从分析到实盘的一致性，降低了代码分叉和集成风险。

2.  **补全关键硬前置 (Inclusion of Critical Prerequisites):**
    *   **认可:** `C2_DEVELOPMENT_PLAN` 识别并补全了 `1_StepByStep` 遗漏的多项阻断级硬前置。
    *   **关键补丁:**
        *   **配对登记表 (`YAHOO_TO_OANDA` 等) 未扩充**会导致新交易对被静默丢弃。
        *   **强弱引擎 (`CURRENCIES`) 未包含 NZD/CAD** 会导致 13/28 的交易对无法被打分。
        *   **候选源 (`build_top_pairs`) 的结构性截断** 使全 28 对评估成为空谈。
    *   **结论:** 这些前置步骤是启动 C2 开发的必要条件，`C2_DEVELOPMENT_PLAN` §4 中列出的顺序和内容是正确的。

3.  **重新定义成功判据 (Redefined Success Criteria):**
    *   **认可:** `C2_DEVELOPMENT_PLAN` 指出，简单地对比 `CCY_BUCKET` 占比是错误的，因为分母已经改变。
    *   **采纳:** 成功的核心判据应是 **“方向分散度上升”**，而不仅仅是开仓数量的增加。这抓住了缓解 USD/JPY 集中度瓶颈问题的本质。同时，必须在固定的 8 对子集上验证行为等价性。

4.  **计划的完整性与风险覆盖 (Plan Completeness and Risk Coverage):**
    *   **认可:** `C2_DEVELOPMENT_PLAN` 提供了更完整、可执行的 P0-P6 阶段划分，每一步都有明确的产出物、验收标准和回滚方案。
    *   **采纳:** 该计划充分考虑了 OOD (Out-of-Distribution) 的真实含义、分数重定标、与 C1 观测期的解耦、以及与其他 Bot 的潜在冲突等风险，并提出了相应的缓解措施。

## 建议 (Recommendation)

1.  **废弃 `1_StepByStep_byDola.md`**，或将其标记为“已过时/Archived”，以避免混淆。
2.  **严格遵循 `C2_DEVELOPMENT_PLAN_20261231.md`** 中 §9 规定的“首选立即任务”启动新 session 的开发工作。
3.  在开发过程中，持续更新 `docs/C2/` 目录下的审计文档，保持文档与代码同步。