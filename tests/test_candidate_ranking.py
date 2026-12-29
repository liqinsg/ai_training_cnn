"""Stage A · A1/A2 — candidate ordering (docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md §6.1).

``rank_candidates`` sorts ``all_candidates`` by ``c[0] == -FINAL`` ascending,
which is ``FINAL`` descending.  Python's ``sorted`` is stable, so equal scores
keep the scan order — the deterministic, reproducible rule the design pins in
A2.  ``reserve_rotation_slot`` (S4, §6.3) keeps only the trigger and the
already-held candidates so a weaker pair can never take the freed slot.

Hermetic: the helpers are pure and imported directly.

Run:  python -m pytest tests/test_candidate_ranking.py -q
"""

from utils.candidate_ranking import rank_candidates, reserve_rotation_slot


def _cand(final, pair, direction="BUY", oanda=None):
    """11-element candidate tuple exactly as fx_trade_bot_v685 builds it."""
    return (
        -final,            # c[0] = -FINAL (ascending == FINAL descending)
        final,             # c[1] = FINAL
        pair,              # c[2] = pair
        oanda or pair,     # c[3] = OANDA instrument
        direction,         # c[4] = direction
        1.0,               # current
        0.9,               # sl_price
        1.2,               # tp_price
        None,              # dec
        20.0,              # tp0_pips
        1000,              # size_units
    )


# ── A1 ──────────────────────────────────────────────────────────────────────

def test_a1_ranks_highest_final_first():
    scan = [_cand(52, "EUR_USD"), _cand(61, "GBP_JPY"), _cand(88, "AUD_JPY")]
    ranked = rank_candidates(scan)
    assert [c[2] for c in ranked] == ["AUD_JPY", "GBP_JPY", "EUR_USD"]


# ── A2 ──────────────────────────────────────────────────────────────────────

def test_a2_ties_keep_scan_order():
    scan = [_cand(50, "EUR_USD"), _cand(50, "GBP_JPY"), _cand(50, "AUD_JPY")]
    ranked = rank_candidates(scan)
    assert [c[2] for c in ranked] == ["EUR_USD", "GBP_JPY", "AUD_JPY"]


# ── S4 slot ownership (§6.3) ────────────────────────────────────────────────

def test_reserve_rotation_slot_keeps_only_trigger_and_held():
    scan = [
        _cand(90, "AUD_JPY"),   # trigger — must survive
        _cand(80, "EUR_USD"),   # weaker new entry — dropped this run
        _cand(70, "USD_JPY"),   # already held — kept (needs no new slot)
    ]
    open_pos = {"USD_JPY": True, "AUD_JPY": False, "EUR_USD": False}
    kept = reserve_rotation_slot(scan, "AUD_JPY", open_pos)
    assert [c[2] for c in kept] == ["AUD_JPY", "USD_JPY"]
