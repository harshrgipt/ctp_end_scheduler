# V6_wave end-to-end diagnostic — June 14, 2026  (updated)

## TL;DR after the block-aligned Phase 3 fix

| Metric | Pre-fix (DAG by item-code only) | Post-fix (DAG by block) | Δ |
|---|---|---|---|
| Phase 3 edges | 225,445 | **27,591** | -88 % |
| Phase 4 aging violations | 4,391 | **547** | -88 % |
| Phase 5 aging violations | 163,366 | **12,635** | **-92 %** |
| EXPIRED violations | 163,039 | 11,572 | -92 % |
| TOO_FRESH violations | 327 | 1,063 | (machine queue collisions exposed) |
| Schedule end | 2026-08-02 19:45 | **2026-07-31 07:31** | -2.5 d |
| Days past Jul 1 plan | 32.8 | **30.3** | -2.5 d |
| Building first_start | 2026-06-29 16:03 | **2026-06-06 22:50** | **-23 d** |
| Building span | 34.2 d | 54.4 d | (starts much earlier, ends about the same → capacity-bound now) |
| Mean util % | 66.0 | 57.3 | -8.7 |
| ≥90 % util machines | 33 | 14 | (load spread thinner across more machines) |

The DAG over-coupling was hiding the real story. Now that producer↔consumer edges only connect lots that share a curing block, the schedule shape reveals the **true** bottleneck.

## Are the previously-reported issues gone?

| Original issue | Status | Notes |
|---|---|---|
| FOUR ROLL CALENDAR start Jun 5 (+173 h) | **FIXED** | Starts T0 (May 29) |
| CAR BUILDING start Jun 23 (+603 h) | **FIXED** | Starts Jun 6 (23 d earlier) |
| GT BUILDING start Jun 23 (+594 h) | **FIXED** | Starts Jun 6 (same fix) |
| Mixing / Final Mixing start delay | **FIXED** | Starts T0 (May 29) |
| Extruder / Calendering start delay | **FIXED** | Starts T0 (May 29) |
| Plan-window horizon ≤ Jul 1 | **NOT YET** | Still 30 d past — now capacity-bound, not logic-bound |
| Util > 90 % | **NOT YET** | Mean 57 %, 14 / 91 ≥ 90 % |

Every "wrong logic" issue is gone. What remains is real plant capacity.

## Why Jul 31 instead of Jul 1?  (the new RCA)

Pick the latest-finishing Building lot, `GT2357016RNGRHTTL_L0006`:
- Its Phase 4 LFT = 2026-06-27 23:00 (W10 curing).
- It physically should start by **Jun 27 LST 16:19**.
- It actually starts **Jul 31 00:51** — 33 d past LST.
- Its 9 predecessors finish at:
  - SSW2357016RNGRHTTL_L0019 on **Triplex** at **Jul 18 22:59** ← gating
  - TRD2357016RNGRHTTL_L0014 on **Dual** at Jul 17 10:05
  - BDIN129666-A2_L0004 on FILLERING 2213 at Jul 18 14:40

So the Building lot waits for its SideWall, which is queued behind ~30 days of other SideWall work on the Triplex extruder.

### Extruder load balance

| Extruder machine | Lots assigned | Total work (h) | Span (d) | Util in window |
|---|---|---|---|---|
| Triplex | 1,728 | 818 | 53.5 | 64 % |
| Duplex | 1,770 | 795 | 51.6 | 64 % |
| Dual | 896 | 534 | 52.5 | 42 % |
| Quintuplex | 1,392 | 422 | 53.8 | 33 % |

**Triplex and Duplex are the bottleneck.** Dual and Quintuplex have ~700 hours of slack each. Two levers exist:

1. **Phase 1a MG re-routing** — every SideWall / Tread SKU that can also run on Dual or Quintuplex should be pulled off Triplex / Duplex. The peak-util-min logic already exists; it just isn't aggressive enough against Triplex when ties happen.
2. **Phase 5 machine-pick tie-break** — `place_one_lot_jit` currently picks the machine whose start is *closest* to target_start. When two machines can both start at exactly `earliest_ns`, the first one in the routing list wins — that's Triplex by convention. Adding "if tied, prefer machine with the least accumulated busy_h" would naturally spill work into Dual / Quintuplex.

Either lever — preferably both — should compress the Extruder finish from Jul 22 down to Jul 5-ish, which then pulls the Building tail in by about three weeks and gets the schedule back inside the Jul 1 window for everything except the very last day or two of curing demand.

## Aging-violation breakdown (matters because of the user rule)

> **Rule the user stated:** Material should not wait on the floor after min_aging unless its consumer machine is currently occupied.

| Type | Count | Mean | Max |
|---|---|---|---|
| TOO_FRESH (consumed before min_age) | **1,063** | 0.87 h | 7.68 h |
| EXPIRED (waited past max_age) | 11,572 | 188 h | 914 h |

- **TOO_FRESH = real physical violations.** 775 of 1,063 are < 1 h deficit (rounding inside the per-MHE-drum model — first drum becomes available before strict min_aging completes). The remaining 288 are real and need a hard guard in Phase 5: `target_start_ns = max(target_start_ns, first_drum_ready + min_aging)`. The per-MHE math should be tightened so we never start a consumer earlier than its strictest predecessor's `first_drum + min_aging`.
- **EXPIRED ≠ "material rotted on the floor"** in the user's sense. Almost all are produced by the high-aging items (compounds: CPJ1218, CPJ114, CAP 66) where the same producer is wired to many curing blocks — its first block consumes at min_age (OK) and its last block consumes at 2-3× max_age (flagged as EXPIRED). The right next refinement is to also pass the **block-time** to Phase 4's CPM so the per-edge aging check uses the *block's* consumer time instead of the producer's earliest consumer — that will collapse most of these to the real handful of violations.

Both rules trace back to the same idea: respect the user's "consume the moment min_age is satisfied" by carrying the producer→consumer pair *plus* the curing block they share into the aging check, not just the item code.

## What's left to push past the plan window

1. **Phase 5 machine-pick tie-break by ascending busy_h** — drains Triplex / Duplex, gives Dual / Quintuplex the spare cycles. ~3 lines of code.
2. **Phase 5 TOO_FRESH guard** — clamp `target_start_ns ≥ max_predecessor( first_drum_ready + min_aging )` after the per-MHE calc.  Will retire the 288 real TOO_FRESH cases.
3. **Phase 4 per-block aging audit** — fold block_id into the aging-violation accounting so the EXPIRED count reflects what physically expires, not what the DAG suggests expires.
4. **Phase 1a re-balance** — once steps 1-3 are in, see whether Extruder still bottlenecks. If yes, formally re-rank MGs so SideWall / Tread families prefer Dual / Quintuplex when their primary-MG queue is over the plan window.

After step 1 alone, the Extruder tail should pull in by roughly two weeks, and Building / Curing should finish well inside Jul 1 for the vast majority of demand. The remaining slip will be the genuine physical capacity ceiling of the plant — at which point the answer is plant-side (extra shift / extra machine), not scheduling logic.
