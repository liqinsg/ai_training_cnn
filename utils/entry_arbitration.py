"""Pure, side-effect-free helpers for single-run entry arbitration.

Stage A of `docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md` (v1.4). Every function here
is deterministic given its arguments, so it can be unit-tested without importing
the bot (which fires config/API side effects).

Candidate tuple schema (built in ``fx_trade_bot_v685.py``)::

    (-FINAL, FINAL, pair, oanda, direction, current, sl_price, tp_price,
     dec, tp_pips_eff, size_units)

so ``c[0] == -FINAL`` (ascending == FINAL descending) and ``c[3]`` is the OANDA
instrument name (e.g. ``USD_JPY``).
"""

from collections import defaultdict

_LONG = {"BUY", "LONG"}
_SHORT = {"SELL", "SHORT"}


def dir_sign(direction):
    """Signed direction: ``+1`` long/BUY, ``-1`` short/SELL, ``0`` unknown."""
    d = str(direction or "").strip().upper()
    if d in _LONG:
        return 1
    if d in _SHORT:
        return -1
    return 0


def net_ccy_signs(open_pos_by_oanda, direction_by_oanda):
    """Net signed currency exposure across every open position.

    Returns ``(signs, unknown)``:

    * ``signs[ccy]`` — net signed units of that currency (base ``+s``, quote
      ``-s`` for a position with sign ``s``); only non-zero entries matter.
    * ``unknown`` — currencies of positions whose side could not be read. Callers
      treat these as conflicting (conservative), never as neutral.
    """
    signs = defaultdict(int)
    unknown = set()
    for oanda, is_open in open_pos_by_oanda.items():
        if not is_open:
            continue
        parts = str(oanda).split("_")
        if len(parts) < 2:
            continue
        base, quote = parts[0], parts[1]
        s = dir_sign(direction_by_oanda.get(oanda))
        if s == 0:
            unknown.add(base)
            unknown.add(quote)
            continue
        signs[base] += s
        signs[quote] -= s
    return signs, unknown


def flip_direction_ok(
    oanda, pair, new_direction, open_pos_by_oanda, direction_by_oanda
):
    """Would flipping ``pair`` to ``new_direction`` keep shared currencies aligned?

    The pair's own current exposure is removed first (the flip *replaces* it, not
    adds to it), then the new direction is checked against every shared currency.
    Returns ``(ok, hit_currency)`` — ``hit_currency`` names the conflicting
    currency when ``ok`` is False, else ``None``.
    """
    signs, unknown = net_ccy_signs(open_pos_by_oanda, direction_by_oanda)
    base, quote = (str(pair).split("_") + ["", ""])[:2]
    old = dir_sign(direction_by_oanda.get(oanda))
    signs[base] -= old
    signs[quote] += old

    s = dir_sign(new_direction)
    if s == 0:  # unknown new side → cannot prove a conflict
        return True, None
    for ccy, want in ((base, s), (quote, -s)):
        if ccy in unknown:
            return False, ccy
        if signs[ccy] and signs[ccy] * want < 0:
            return False, ccy
    return True, None


def truncate_to_cap(new_candidates, *, cap, entries_this_run, open_pos_count, max_open):
    """Slice pending *new* entries to the single-run quota and free capacity.

    ``min(remaining quota, free MAX_OPEN slots)`` — flips are handled separately
    and never pass through here. Winner-takes-all: the caller loops over exactly
    this slice, so a failed order never promotes a weaker candidate into the slot.
    """
    free = max(0, int(max_open) - int(open_pos_count))
    remaining = max(0, int(cap) - int(entries_this_run))
    return list(new_candidates[: max(0, min(remaining, free))])


def rotation_slot_available(cap, entries_this_run):
    """Rotation (S4) may free a slot only if a new entry can still be placed."""
    return max(0, int(cap) - int(entries_this_run)) >= 1


def strength_gap(strength_scores, base, quote):
    """Directional strength gap ``base - quote``, or ``None`` if a leg is missing.

    A leg absent from ``strength_scores`` means "unknown", NOT a neutral ``0.0``
    (B4). Callers must treat ``None`` as an invalid candidate and drop it with
    ``STRENGTH_MISSING`` — never fall back to ``.get(..., 0)``.
    """
    if base not in strength_scores or quote not in strength_scores:
        return None
    return strength_scores[base] - strength_scores[quote]


def arbitrate_exposure(
    candidates,
    *,
    pair_parts,
    open_pos_by_oanda,
    direction_by_oanda,
    max_per_currency=0,
    ccy_dir_guard=0,
    reject_sink=None,
):
    """S3 (设计 §6.2) — directional guard + currency bucket in ONE pass.

    Candidates are visited strongest-``FINAL`` first (``c[0] == -FINAL``
    ascending). Each candidate is checked against BOTH enabled rules before any
    running total is mutated, so a candidate dropped by either rule can never
    block a later one (B5). Only survivors add their exposure to the totals.

    Held-instrument candidates (flips / duplicates) are skipped entirely: their
    currency exposure is already represented by the position, and a flip must
    not be rejected by its own currency bucket (B6).

    ``ccy_dir_guard`` (方向守卫) rejects a candidate whose side runs against the
    net signed exposure on a shared currency (``CCY_DIR_CONFLICT``).
    ``max_per_currency`` (币种桶) rejects when the currency count would exceed
    the cap (``CCY_BUCKET``). Both default to 0 = off (legacy).
    """
    _do_guard = bool(ccy_dir_guard and ccy_dir_guard > 0)
    _do_bucket = bool(max_per_currency and max_per_currency > 0)

    signs = defaultdict(int)
    unknown = set()
    counts = defaultdict(int)
    for oanda, is_open in open_pos_by_oanda.items():
        if not is_open:
            continue
        parts = str(oanda).split("_")
        if len(parts) < 2:
            continue
        base, quote = parts[0], parts[1]
        if _do_bucket:
            counts[base] += 1
            counts[quote] += 1
        if _do_guard:
            s = dir_sign(direction_by_oanda.get(oanda))
            if s == 0:
                unknown.add(base)
                unknown.add(quote)
            else:
                signs[base] += s
                signs[quote] -= s

    kept = []
    for c in sorted(candidates, key=lambda c: c[0]):
        oanda, pair, direction = c[3], c[2], c[4]
        if open_pos_by_oanda.get(oanda, False):
            kept.append(c)  # flip/duplicate: exposure already counted, never re-checked
            continue
        base, quote = pair_parts[pair]
        s = dir_sign(direction)

        # 1) direction guard — evaluated, not mutated, until both rules pass.
        if _do_guard and s != 0:
            hit = None
            for ccy, want in ((base, s), (quote, -s)):
                if ccy in unknown or (signs[ccy] and signs[ccy] * want < 0):
                    hit = ccy
                    break
            if hit is not None:
                if reject_sink is not None:
                    reject_sink[id(c)] = "CCY_DIR_CONFLICT"
                continue

        # 2) currency bucket (direction-agnostic).
        if _do_bucket:
            if counts[base] + 1 > max_per_currency or counts[quote] + 1 > max_per_currency:
                if reject_sink is not None:
                    reject_sink[id(c)] = "CCY_BUCKET"
                continue
            counts[base] += 1
            counts[quote] += 1

        if _do_guard and s != 0:
            signs[base] += s
            signs[quote] -= s
        kept.append(c)

    return kept


def advance_persistence(state, signals, *, cycle_ts, step_seconds):
    """Advance the signal-age counters by one decision cycle (设计 §6.6).

    ``state`` maps ``"PAIR|DIR"`` → ``{"pair","direction","count","last_cycle_ts"}``.
    ``signals`` is an iterable of ``(pair, direction)`` observed THIS cycle.

    A signal's count increments when its last cycle is the immediately preceding
    one; it is HELD when the very same cycle is re-observed (a same-cycle restart
    must not double-count); and it RESETS to 1 otherwise — a brand-new signal, or
    one seen again after a skipped/missed cycle (R11). Signals absent this cycle
    are dropped (a later reappearance therefore restarts at 1).

    Pure: returns a fresh dict; ``state`` is not mutated. ``step_seconds`` is the
    decision-cycle length used to tell "consecutive" from "gapped".
    """
    out = {}
    for pair, direction in signals:
        prev = state.get(f"{pair}|{direction}")
        if prev is None:
            count = 1
        elif int(prev.get("last_cycle_ts", 0)) == int(cycle_ts):
            count = int(prev.get("count", 1))  # same cycle → no double count
        elif int(prev.get("last_cycle_ts", 0)) + int(step_seconds) == int(cycle_ts):
            count = int(prev.get("count", 0)) + 1  # consecutive cycle
        else:
            count = 1  # skipped a cycle → reset (R11)
        out[f"{pair}|{direction}"] = {
            "pair": pair,
            "direction": direction,
            "count": count,
            "last_cycle_ts": int(cycle_ts),
        }
    return out


def persistence_gate_blocks(count, min_bars, *, is_flip, shadow):
    """Should S2 (最短持续期闸门) BLOCK this candidate? (设计 §6.6)

    * flips (risk-driven reversals) are always exempt → never blocked;
    * ``min_bars <= 0`` disables the gate entirely (legacy, C2);
    * a signal present ``>= min_bars`` consecutive cycles is let through;
    * otherwise it is blocked — unless ``shadow`` is truthy, in which case the
      would-be rejection is only recorded, not enforced (C3).
    """
    if is_flip:
        return False
    if not min_bars or min_bars <= 0:
        return False
    if int(count) >= int(min_bars):
        return False
    return not shadow


def post_flip_position_on_book(status, *, query_ok):
    """Must the ORIGINAL position stay on the local book after a failed flip? (§6.4)

    Conservative by construction — anything short of a *conclusive flat* keeps the
    position, so S3/S5/S6 never validate a conflicting new entry against a stale
    snapshot:

    * the query RAISED (``query_ok=False``) → keep;
    * an inconclusive status (``ERROR`` — neither ``OPEN`` nor the flat sentinel
      ``NONE``) → keep;
    * a genuinely flat result (``NONE``) → release.

    ``status`` may be a ``PositionStatus`` member (uses ``.name``) or a raw
    string; only the flat sentinel ``"NONE"`` (case-insensitive) releases.
    """
    if not query_ok:
        return True
    name = getattr(status, "name", None) or str(status)
    return str(name).strip().upper() != "NONE"


def split_flip_and_new_candidates(all_candidates, *, pending_flips, open_pos_by_oanda):
    """S3b split — separate reverse/held candidates from genuinely new ones (§5).

    A candidate belongs to the flip group when it is a pending reversal for its
    instrument OR the instrument is already on the book; everything else is a NEW
    entry. The flip group executes first (S3b) and is then re-checked against the
    real post-flip book, while the new group is the only one that consumes the
    single-run quota. A held DUPLICATE that is not a pending reversal stays in the
    flip group and is later SKIPped by ``_flip_exec_plan`` ("duplicate") rather
    than double-opened. Returns ``(flips, new_pending)`` in scan order.
    """
    flip_ids = {
        id(c)
        for c in all_candidates
        if pending_flips.get(c[3]) is not None or open_pos_by_oanda.get(c[3], False)
    }
    flips = [c for c in all_candidates if id(c) in flip_ids]
    new_pending = [c for c in all_candidates if id(c) not in flip_ids]
    return flips, new_pending


def reconcile_post_flip_book(
    is_open_now,
    *,
    oanda,
    open_pos_by_oanda,
    open_pos_count,
    direction_by_oanda,
    restore_spec,
):
    """Fold the REAL post-flip position into the local book (§6.4 约束 3).

    Called after a FAILED/REDUCED reverse, once ``post_flip_position_on_book``
    (conservatively) decided whether the original position is still open:

    * still open → mark it on the book, bump the count ONLY when it was not
      already counted (no double count), and restore its direction from the
      pre-flip snapshot when one exists;
    * conclusively flat → drop its direction from the book.

    Pure: returns fresh ``(open_pos_by_oanda, open_pos_count, direction_by_oanda)``
    so the caller never validates a later new entry against a stale snapshot.
    """
    open_after = dict(open_pos_by_oanda)
    dir_after = dict(direction_by_oanda)
    count_after = int(open_pos_count)
    if is_open_now:
        was_on_book = bool(open_after.get(oanda, False))
        open_after[oanda] = True
        if not was_on_book:
            count_after += 1
        if restore_spec:
            dir_after[oanda] = restore_spec["direction"]
    else:
        dir_after.pop(oanda, None)
    return open_after, count_after, dir_after


def rotation_evict_pool(held_scores, flipped_this_run, open_pos_by_oanda):
    """S4 eviction pool — held pairs eligible to be rotated OUT (§6.3).

    Excludes a pair reversed this same run (a just-flipped pair must not be
    evicted by the same run's rotation — needless churn) and any pair no longer
    on the book. An empty result means "nothing to evict", so the caller abandons
    the rotation rather than closing a position for no new entry.
    """
    return {
        o: v
        for o, v in held_scores.items()
        if o not in flipped_this_run and open_pos_by_oanda.get(o, False)
    }


def net_exposure_counterfactual(
    candidate, *, net_signs, pre_run_open, pre_run_dir, pair_parts
):
    """§8 audit — net signed exposure IF this candidate were accepted.

    Each candidate is an independent counterfactual over the SAME pre-run book
    (``_pre_run_open`` / ``_pre_run_dir``), so the whole audit is recomputable
    from the JSONL alone. A held-pair flip first removes that pair's own pre-run
    leg (the flip replaces it), then adds the candidate's side. An unknown side
    contributes nothing (``dir_sign`` → 0).
    """
    base, quote = pair_parts.get(candidate[2], ("", ""))
    oanda = candidate[3]
    c_sgn = dir_sign(candidate[4])
    net_after = dict(net_signs)
    if c_sgn == 0:
        return net_after
    if pre_run_open.get(oanda, False):
        old = dir_sign(pre_run_dir.get(oanda))
        net_after[base] = net_after.get(base, 0) - old
        net_after[quote] = net_after.get(quote, 0) + old
    net_after[base] = net_after.get(base, 0) + c_sgn
    net_after[quote] = net_after.get(quote, 0) - c_sgn
    return net_after
