# June PCR Floor Schedule — reconstructed from MES, TRUE head-to-head vs ctp_v6_v2

Built 2026-07-20 from the June PCR MES extract `OneDrive_1_19-7-2026\` (whole of
June 2026, PCR-only, **including curing** — the binding constraint that was missing
from the May extract). This is the apples-to-apples comparison: **same month, same
demand** as our scheduler (plan.csv is the June PCR plan).

## Deliverable
**`PLANT_FLOOR_SCHEDULE_June2026.xlsx`** — reconstructed floor schedule (TBM building,
mixing, components, curing/press), press utilization, GT build→cure aging, component
aging, SKU→press dedication, daily curves, and the head-to-head sheet.

## THE HEADLINE — plant is BOTH faster AND fresher on identical demand

Demand parity: **plan.csv = 385,306 PCR GT; plant cured 386,823** — the same June plan.

| metric | PLANT June actual | OUR ctp_v6_v2 June |
|---|---|---|
| makespan for the June plan | **~30 d (fits within June)** | **38.8 d** |
| steady build rate | 12,968/d **FLAT** | 14,144/d but **RAMPY** |
| ramp days below 90% of steady | **0** (warm: 12,690 on June 1) | 4 (871 on day 1, trough 5,197 on day 10) |
| **GT build→press dwell (median)** | **4.34 h** | **27.7 h** |
| GT dwell p90 | 20.4 h | 108.8 h |
| **GT % aged >24h before cure** | **7.1%** | **53–55%** |
| press bank | 90 presses / 180 cavities, cycle 17.3 min | ≈91 presses (model) |
| press utilization | **~87% flat every day** | 88.2% booked but rampy |

**This refutes the "makespan-vs-aging tradeoff."** We believed building faster only
ages tyres because the press is the wall (88% booked). The plant runs the *same*
~90-press bank at ~87% and is faster *and* fresher. The tradeoff was an artifact of
our scheduler, not physics.

## WHY the plant wins (visible in the data)

1. **Warm start.** Plant builds 12,690 GT on June 1 — full rate from hour one (WIP
   already in progress). We start cold from a t=0 snapshot: 871 on day 1, ramping
   over 4 days and troughing to 5,197 on day 10. ~3–4 d of our 8.8 d overrun is this
   cold ramp.
2. **Building is paced to the curing drum.** Plant build ≈ cure ≈ 13k/day, flat all
   month; each green tyre is cured a median **4.3 h** after it is built (near-JIT to
   the press). We build to *plan deadlines*, rampy and decoupled from the press, so
   green tyres wait a median **27 h** and 55% breach the 1-day GT spec.
3. **The press drum leads; building follows.** Presses are recipe-dedicated (median
   2 recipes/press, 63 recipes over 90 presses) and run flat at ~87%. Our phase6
   slides press times *after* phase5 builds — the dependency is inverted vs the plant.

The plant's green-tyre freshness (7.1% >24h, 1.1% >48h) shows it holds the GT
1-day spec; our 55% >24h is a genuine spec breach, not a preference.

## Method / caveats  (vikram-iyer VALIDATED all 5 headline points from raw data)
- Curing event = `curingpcr` `dtandTime` per `gtbarCode`; GT aging = stage2 build
  (`productionID`→build time) joined to curing (`gtbarCode`→cure time). 98.5% matched;
  unmatched are window-edge truncation (symmetric ~5.7k each way).
- **`dtandTime` VALIDATED = cure-cycle START** (not unload): the dtandTime→cycleUpdate
  gap scales 13→24 min with the recipe's programmed cure, so it IS cure-begin. Therefore
  build→cure = true green-tyre dwell with the cure duration EXCLUDED — the correct
  shelf-life anchor. (`cycleStart` is misnamed = the next cycle.) Worst-case error ≤0.4h.
- **Effective press bank = 87 presses / ~175 cavities** (nominal 90/180 includes 3 junk
  presses <1000 cures + 1 phantom cavity on 4808); utilization ~87–89% either way.
- **Component throughput qty = ProductionQuantityLength (METRES), not pieces**, for
  roll-level WCs (bead/belt/apex/bias/chaffer/fourroll/plycutter) — their `TotalQuantity`
  is present-but-blank (the NaN-trap class); fixed 2026-07-20. TBM=tyres, mixer=batches.
- Demand parity VALIDATED: 385,306 plan vs 386,823 cured (+0.39%); SKU-line crosswalk
  (long code ↔ short name) not in extract, so line reconciliation is inferred not proven.
- Our GT dwell uses phase6 `green_age_newest_h` (press_start − last-component-ready),
  an **upper bound** on our true green dwell; even the upper bound (27.7 h / 53%) is
  ~6× the plant. The 55% figure is our shipped FEFO KPI.
- Makespan caveat: our 38.8 d schedules the *net* demand (~337k after WIP netting);
  the plant built the *gross* 385k in 30 d — so on equal-work terms our overrun is if
  anything understated. Makespan is tail-sensitive; the robust signal is the daily
  curve (plant flat vs our rampy) and the dwell distribution.
- xlsx reads are cached to `_cache\*.parquet` (first run slow, re-runs fast).

## Files
| file | content |
|---|---|
| `PLANT_FLOOR_SCHEDULE_June2026_corrected.xlsx` | full deliverable (metres qty + 87/175 press fixes) |
| `floor_schedule_june.csv` | 16,634 campaigns (all PCR WCs) |
| `press_summary_june.csv` | per-press curing utilization + cycle |
| `gt_build_to_cure_june.csv` | GT dwell by SKU (the aging proof) |
| `component_aging_june.csv` | component family age at building |
| `machine_summary_june.csv`, `daily_output_june.csv`, `sku_machine_matrix_june.csv` | utilization / curves / dedication |
| `headtohead_june.csv` | the comparison table |
| `build_june.py`, `headtohead_june.py`, `package_june.py`, `profile_june.py` | reproducible pipeline |
