#!/usr/bin/env python3
"""Currency-bucket grey-release shadow replay (read-only, zero live deployment).

Implements Dola's "币种桶灰度实验" T1/T2 arms over the already-audited window:

    baseline MAX_PER_CURRENCY = 3   (observed logs)
    T1       MAX_PER_CURRENCY = 4
    T2       MAX_PER_CURRENCY = 5

Everything except the bucket cap is frozen: the S2 persistence gate, the
per-cycle entry quota (MAX_ENTRIES=1), MAX_OPEN, the direction guard
(CCY_DIR_CONFLICT) and the composite score are all taken verbatim from the
observed §8 entry-arbitration logs.

Method (per decision cycle)
---------------------------
1. The candidate list, their FINAL scores and their OBSERVED fates come from
   `logs/entry_arbitration_pf-*.jsonl` (one row per candidate).
2. The pre-run book (owned + external aggregate) is reconstructed from the
   per-profile `POSITIONS_SNAPSHOT` log plus the residual that the candidate
   rows imply (`net_exposure_after` minus the candidate's own leg). The
   candidate rows are exact, so the residual pins the non-owned aggregate leg
   that OANDA reports but our own snapshot does not contain.
3. The bucket gate is re-evaluated at cap 3/4/5 over that book. Only the
   direction guard / persistence / duplicate fates stay exactly as observed
   (they are cap-independent), so the delta between caps is attributable to the
   bucket alone.
4. MAX_ENTRIES=1 then lets at most one surviving NEW candidate through per
   cycle (highest FINAL first), exactly like the live router.

This proves *which* extra positions a wider bucket would structurally open and
how concentrated the book becomes. It does NOT compute P&L — that needs the MC
bundle / price path and is explicitly out of scope for a shadow replay.

Read-only: opens logs, writes nothing to the trading system.
"""
from __future__ import annotations

import json
import glob
import os
import sys
from collections import defaultdict, Counter
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WINDOW = ("2026-12-29T01:30:00+00:00", "2026-12-31T00:47:00+00:00")
CAPS = [3, 4, 5]
MAX_ENTRIES = 1
MAX_OPEN = 10
# [C1] entry_supply_blocked 阈值: 统计「高分供给被 S3 币种桶/方向守卫拦下」时只计入
# FINAL >= 此值者. 与 bot 内 SUPPLY_BLOCK_MIN_FINAL、归因报告 20261231 口径一致,
# 让影子线与实盘/demo 线产出同一指标, 可三方对账.
SUPPLY_MIN_FINAL = 60
# [C1] 归一已知自由文本拒因 → 稳定 token(与 bot 内 _SUPPLY_REASON_ALIAS 保持一致)。
# §8 审计里 `_flip_exec_plan` 的 SKIP 原因透传了自由文本, 直接按原文计数会把同义项
# 拆成多桶; 指标统一用 doc 里的分类 token。未收录的原样保留。
REASON_ALIAS = {
    "owned position already open — duplicate": "DUP_OWNED",
}

# OANDA instrument names of the PF-B live whitelist (the traded universe).
UNIVERSE = [
    "AUD_JPY", "EUR_JPY", "GBP_JPY", "USD_JPY", "AUD_USD",
    "EUR_USD", "GBP_USD", "USD_CHF", "GBP_AUD", "EUR_CHF",
    "AUD_CHF", "GBP_CHF", "EUR_AUD",
]

PROFILES = {
    "PF-A": ("logs/entry_arbitration_pf-a_trend-focused.jsonl",
             "logs/profile_pf-a_trend-focused.jsonl"),
    "PF-B": ("logs/entry_arbitration_pf-b_balanced.jsonl",
             "logs/profile_pf-b_balanced.jsonl"),
    "PF-C": ("logs/entry_arbitration_pf-c_conservative.jsonl",
             "logs/profile_pf-c_conservative.jsonl"),
    "PF-D": ("logs/entry_arbitration_pf-d_structure_d-gate_g-a.jsonl",
             "logs/profile_pf-d_structure_d-gate_g-a.jsonl"),
}

ACCT_TO_PROFILE = {
    "101-003-39389016-001": "PF-A",
    "101-003-39389016-002": "PF-B",
    "001-003-21515688-002": "PF-B",
    "101-003-39389016-003": "PF-C",
    "001-003-21515688-003": "PF-C",
    "101-003-39389016-004": "PF-D",
}

_LONG = {"LONG", "BUY"}
_SHORT = {"SHORT", "SELL"}


def _ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def _sign(d):
    d = str(d or "").strip().upper()
    if d in _LONG:
        return 1
    if d in _SHORT:
        return -1
    return 0


def _net(book):
    """Signed net exposure per currency for a {instrument: direction} book."""
    signs = defaultdict(int)
    for inst, d in book.items():
        parts = str(inst).split("_")
        if len(parts) < 2:
            continue
        s = _sign(d)
        if s == 0:
            continue
        signs[parts[0]] += s
        signs[parts[1]] -= s
    return {k: v for k, v in signs.items() if v}


def _counts(book):
    """Direction-agnostic gross currency-leg count (the CCY_BUCKET basis)."""
    c = defaultdict(int)
    for inst, d in book.items():
        parts = str(inst).split("_")
        if len(parts) < 2:
            continue
        c[parts[0]] += 1
        c[parts[1]] += 1
    return c


def _sub_net(net, inst, direction):
    """net minus one position's contribution."""
    parts = str(inst).split("_")
    s = _sign(direction)
    out = dict(net)
    if s == 0:
        return out
    out[parts[0]] = out.get(parts[0], 0) - s
    out[parts[1]] = out.get(parts[1], 0) + s
    return {k: v for k, v in out.items() if v}


def load_snapshots(path):
    """[{t, book}] for every POSITIONS_SNAPSHOT in the window."""
    lo, hi = _ts(WINDOW[0]), _ts(WINDOW[1])
    out = []
    for line in open(path):
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        if o.get("type") != "POSITIONS_SNAPSHOT":
            continue
        try:
            t = _ts(o["ts"])
        except (KeyError, ValueError):
            continue
        if not (lo <= t <= hi):
            continue
        book = {}
        for p in o.get("positions", []):
            inst = p.get("oanda_instrument")
            if inst:
                book[inst] = str(p.get("direction", "")).upper()
        out.append({"t": t, "book": book})
    out.sort(key=lambda x: x["t"])
    return out


def load_cycles(path):
    """{(account_id): {snapshot_run_id: [rows]}} restricted to the window."""
    lo, hi = _ts(WINDOW[0]), _ts(WINDOW[1])
    cyc = defaultdict(lambda: defaultdict(list))
    for line in open(path):
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        acct = o.get("account_id") or "UNKNOWN"
        try:
            t = _ts(o["ts"])
        except (KeyError, ValueError):
            continue
        if not (lo <= t <= hi):
            continue
        o["_t"] = t
        cyc[acct][o.get("snapshot_run_id")].append(o)
    return cyc


def _explain_residual(residual, max_pos=2):
    """Find <=max_pos universe positions whose net equals `residual`."""
    if not residual:
        return []
    items = [(inst, d) for inst in UNIVERSE for d in ("LONG", "SHORT")]
    # size 0/1/2 search
    for a in range(len(items)):
        one = _net({items[a][0]: items[a][1]})
        if one == residual:
            return [items[a]]
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            both = _net({items[a][0]: items[a][1], items[b][0]: items[b][1]})
            if both == residual:
                return [items[a], items[b]]
    return None


def reconstruct_book(cycle_rows, snaps):
    """Return (full_book, pre_net, owned_book, external, how)."""
    t = cycle_rows[0]["_t"]
    pre_net = None
    for r in cycle_rows:
        if r.get("was_flip"):
            continue
        ne = r.get("net_exposure_after")
        if not ne:
            continue
        oanda = r.get("oanda") or r.get("pair")
        pre_net = _sub_net(ne, oanda, r.get("direction"))
        break
    if pre_net is None:
        pre_net = {}

    # candidate snapshots within +/-20 min, closest first
    near = sorted(snaps, key=lambda s: abs((s["t"] - t).total_seconds()))
    near = [s for s in near if abs((s["t"] - t).total_seconds()) <= 1200][:8]
    for s in near:
        owned = s["book"]
        residual = _sub_net(pre_net, *("_", "")) if False else dict(pre_net)
        for c, v in _net(owned).items():
            residual[c] = residual.get(c, 0) - v
        residual = {k: v for k, v in residual.items() if v}
        ext = _explain_residual(residual)
        if ext is not None:
            full = dict(owned)
            for inst, d in ext:
                full[inst] = d
            return full, pre_net, owned, ext, "snapshot+residual"
    # fallback: nearest snapshot, no external explanation
    owned = near[0]["book"] if near else {}
    return dict(owned), pre_net, owned, [], "snapshot-only"


def replay_cycle(cycle_rows, book):
    """Return {cap: {'entered': row_or_None, 'released': bool}}."""
    counts = _counts(book)
    open_pos_owned = len(book)

    eligible = []  # (final, row) candidates that could open a NEW position
    for r in cycle_rows:
        reason = r.get("reject_reason")
        if r.get("decision") == "APPROVED":
            eligible.append((float(r.get("final") or 0.0), r, "approved"))
            continue
        if r.get("was_flip"):
            continue  # flips are bucket-exempt
        if reason in ("CCY_DIR_CONFLICT", "PERSIST_BARS_NOT_MET", "DUP_OWNED",
                      "ORDER_FAILED", "QUOTA_EXCEEDED"):
            continue  # cap-independent → unchanged under every arm
        if reason in ("CCY_BUCKET", None):
            eligible.append((float(r.get("final") or 0.0), r, "bucket"))
    eligible.sort(key=lambda x: -x[0])

    out = {}
    for cap in CAPS:
        # running count starts from the observed opening book
        run = defaultdict(int, counts)
        entered = None
        for final, r, tag in eligible:
            if tag == "approved":
                entered = r
                break
            if MAX_OPEN and open_pos_owned >= MAX_OPEN:
                break
            b, q = r.get("base_ccy"), r.get("quote_ccy")
            if b is None or q is None:
                continue
            if run[b] + 1 > cap or run[q] + 1 > cap:
                continue
            run[b] += 1
            run[q] += 1
            entered = r
            break  # MAX_ENTRIES=1
        out[cap] = {"entered": entered}
    return out


def main():
    summary = []
    per_pair = defaultdict(lambda: defaultdict(int))
    uniq_pair = defaultdict(set)
    risk_by_cap = defaultdict(lambda: {"n": 0, "sum_abs_net": 0.0,
                                       "max_abs": 0, "sell": 0, "pos": 0})
    recon = Counter()
    supply = Counter()  # [C1] entry_supply_blocked tally (FINAL >= SUPPLY_MIN_FINAL)
    total_cycles = 0

    for prof, (arb, snap_path) in PROFILES.items():
        snaps = load_snapshots(os.path.join(ROOT, snap_path))
        cycles = load_cycles(os.path.join(ROOT, arb))
        for acct, byc in cycles.items():
            for cid, rows in byc.items():
                rows = [r for r in rows if r.get("oanda") or r.get("pair")]
                if not rows:
                    continue
                total_cycles += 1
                # [C1] 高分供给去留: 每条 final>=阈值 的候选按拒因归档(与实盘/demo 同口径).
                for r in rows:
                    fin = r.get("final")
                    if fin is None or float(fin) < SUPPLY_MIN_FINAL:
                        continue
                    _reason = r.get("reject_reason") or "APPROVED"
                    supply[REASON_ALIAS.get(_reason, _reason)] += 1
                book, pre_net, owned, ext, how = reconstruct_book(rows, snaps)
                recon[how] += 1
                res = replay_cycle(rows, book)
                ent = {cap: (res[cap]["entered"] or {}).get("pair") for cap in CAPS}
                if ent[3] != ent[4]:
                    per_pair[ent[4]][prof] += 1
                if ent[4] != ent[5]:
                    per_pair[ent[5]][prof] += 1
                for cap in CAPS:
                    r = res[cap]["entered"]
                    if not r:
                        continue
                    uniq_pair[cap].add((r.get("pair"), str(r.get("direction", "")).upper()))
                    full = dict(book)
                    full[r.get("oanda")] = str(r.get("direction", "")).upper()
                    net = _net(full)
                    absn = sum(abs(v) for v in net.values())
                    rr = risk_by_cap[cap]
                    rr["n"] += 1
                    rr["sum_abs_net"] += absn
                    rr["max_abs"] = max(rr["max_abs"], max((abs(v) for v in net.values()), default=0))
                    rr["pos"] = max(rr["pos"], len(full))
                    if _sign(r.get("direction")) < 0:
                        rr["sell"] += 1
                if any(ent[c] for c in CAPS):
                    summary.append((prof, acct, rows[0]["ts"], ent, how,
                                    len(book), pre_net))

    # ── report ──
    print("=" * 78)
    print("币种桶灰度影子回放  T1=4 / T2=5  （基线 3，冻结其余全部参数）")
    print("=" * 78)
    print(f"窗口: {WINDOW[0]} → {WINDOW[1]}")
    print(f"决策周期总数: {total_cycles}  账本重建: {dict(recon)}")
    print("（口径=只读反事实：在【观测账本】下把桶放到该档,该周期是否放行一笔新开仓。")
    print("  同一账本会在连续多个 15min 周期重复 → 计的是『可开仓决策周期』,不是新增仓位笔数。）")
    print()
    print("每档供给/风险（仅统计放桶后放行新开仓的决策周期）:")
    for cap in CAPS:
        rr = risk_by_cap[cap]
        pct = (100.0 * rr['n'] / total_cycles) if total_cycles else 0
        print(f"  MAX_PER_CURRENCY={cap}: 放行周期 {rr['n']:4d} ({pct:5.1f}%) | 平均Σ|净敞口| "
              f"{rr['sum_abs_net']/rr['n'] if rr['n'] else 0:5.2f} | 单币种最大敞口 {rr['max_abs']} "
              f"| 最大持仓数 {rr['pos']} | SELL占比 "
              f"{(100.0*rr['sell']/rr['n']) if rr['n'] else 0:4.1f}% | 去重pair数 {len(uniq_pair[cap])}")
    print()
    print("放行的去重 (pair,direction)：")
    for cap in CAPS:
        rows = sorted(uniq_pair[cap])
        print(f"  cap={cap}: " + ", ".join(f"{p}:{d}" for p, d in rows))
    print()
    print("T1(4) / T2(5) 相对基线(3) 新增放行的 pair（决策周期计数，按 profile）:")
    for pair, d in sorted(per_pair.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"  {pair:9s} total={sum(d.values()):3d}  {dict(d)}")
    print()
    print("明细（放行新开仓的决策周期，尾部):")
    for prof, acct, ts, ent, how, nb, pre in summary[-25:]:
        print(f"  {ts[:19]} {prof} {acct[-3:]} book={nb} [{how}] 3→{ent[3]} 4→{ent[4]} 5→{ent[5]}")

    # ── [C1] entry_supply_blocked (影子线) ──
    print()
    print(f"[C1] entry_supply_blocked 指标 (影子线, FINAL>={SUPPLY_MIN_FINAL}):")
    _sup_tot = sum(supply.values())
    print(f"  高分候选总数 {_sup_tot} | 去留分布 {dict(supply.most_common())}")
    print(f"  其中 币种桶拦 CCY_BUCKET={supply.get('CCY_BUCKET', 0)} | "
          f"方向守卫拦 CCY_DIR_CONFLICT={supply.get('CCY_DIR_CONFLICT', 0)} | "
          f"成交 ENTRY={supply.get('APPROVED', 0)}")
    print("  （口径与 bot 内 entry_supply_blocked_{profile}.jsonl / 每日日志 SUPPLY-BLOCKED 一致, 三线对账）")


if __name__ == "__main__":
    main()
