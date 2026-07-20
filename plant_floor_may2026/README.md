# Plant Floor Schedule — reconstructed from CTP MES actuals (2026-05-15 07:00 → 2026-06-02 07:00)

Built 2026-07-19 from the two MES extracts the plant provided:
- OPROD (output events): `C:\Users\91810\Downloads\excel_run_20260709_143509\`
- IPRODCONS (consumption events): `C:\Users\91810\Downloads\excel_run_20260709_150102\`
  (also contains `PCRIL_I_Production.csv` — the misplaced PCR inner-liner production file —
  and `image (3).png` — the PLANT'S OWN AGING SPEC SHEET, see below)

## Deliverable
**`PLANT_FLOOR_SCHEDULE_May2026.xlsx`** — the reconstructed floor schedule
(campaign-level: machine × item × start/end/qty for every work center), plus
utilization, SKU→machine matrix, daily output, measured aging, and the
comparison against our ctp_v6_v2 shipped June schedule.

## How it was built (`build_floor_schedule.py`)
- Every OPROD event (unit/roll/batch) sorted per machine; consecutive events of the
  same item merged into a campaign; split on item change or silence > 60 min
  (TBM/mixers, ~1 event/min) / > 240 min (roll-level component WCs).
- Plant day = 07:00 → 07:00.
- Actual aging = consumption timestamp − producer timestamp embedded in
  `consumptionProductionID` (`PREFIX+ddmmyyyyHHMMSS` for components,
  `F0x/M0x+yyyymmddHHMMSS_n` for compounds). 97.9% of TBM consumption rows parse.

## Headline findings

| metric | PLANT actual (PCR) | OUR schedule (June, eft-off 38.79d) |
|---|---|---|
| steady daily build rate | 12,770/d | 13,831/d (peaks) |
| ramp days below 90% of steady | **0** | 4 + day-6–10 trough (5–8.7k/d) |
| changeovers per machine-day | 1.83 | 0.43 |
| median building campaign | 7.6 h | 20.2 h |
| machines per GT code (qty-weighted) | 1.36 | 1.37 (identical) |
| **building busy % of window** | **95.8%** | **59.8%** |

1. **The gap is starvation, not assignment.** Our machines-per-code matches the floor
   exactly (1.37 vs 1.36). The plant's TBMs are busy 96% of the time; ours 60%.
2. **The plant runs steady-state, never cold.** Flat 10.5–13.3k/day for 18 days.
   Two TBMs (7, 10) ran ONE SKU (1513 XPC1 MSIL) the whole window; other big SKUs
   each own a dedicated machine; the tail rotates in short 5–8 h campaigns
   (~2 changeovers/machine-day — 4× more than our schedule).
3. **Decoupling point = compound.** Final compounds sit median **31.4 h** before
   consumption (67.7% >24 h; bead compounds median 82.6 h) while everything
   downstream is fresh: components hit building at median **9.5 h** (15.9% >24 h),
   carcass→stage2 in minutes. The floor buffers at the stable stage and pulls after it.
4. **The plant aging spec sheet (image (3).png) ≠ our aging_master:**
   GT max **1 day** (min 15 min); TREAD/SIDEWALL/IL/BEAD_APEX max **3 days**
   (IL min 6 h PCR / 8 h TBR, tread & sidewall min 2 h); BELT/PLY/CAPSTRIP/CHAFFER
   1 day; silica tread 1 day vs carbon 3 days; **FINAL/MASTER COMPOUND: blank (no limit)**.
   The floor complies with THIS sheet (violations 0.2–5%: `aging_vs_spec.csv`),
   not with a blanket 24/48 h. Our unsigned 48 h `aging_master.csv` is wrong on both
   sides: too strict on components/compounds, and GT-1-day makes our 55% GT
   over-24h a genuine spec violation.

## Files
| file | content |
|---|---|
| `PLANT_FLOOR_SCHEDULE_May2026.xlsx` | full deliverable workbook |
| `floor_schedule_actual.csv` | all 22,233 campaigns |
| `machine_summary_actual.csv`, `changeover_stats_actual.csv` | utilization / changeover behavior |
| `sku_machine_matrix_actual.csv` | item × machine share (dedication map) |
| `daily_output_actual.csv`, `daily_building_by_item.csv` | daily curves |
| `aging_actual_components.csv`, `aging_actual_by_item.csv` | measured component aging at building |
| `aging_actual_compounds.csv`, `aging_actual_by_compound.csv` | measured compound aging (master→final, final→component) |
| `aging_vs_spec.csv` | plant compliance vs its own spec sheet |
| `carcass_stage_link.csv` | stage1→stage2 latency (near-JIT, minutes) |
| `comparison_actual_vs_scheduler.csv` | plant vs ctp_v6_v2 shipped |
| `profile_actuals.py`, `build_floor_schedule.py`, `aging_compounds.py`, `aging_vs_spec.py`, `compare_floor_vs_scheduler.py`, `package_deliverable.py` | reproducible pipeline |

## Caveats (incl. vikram-iyer corrections)
- Curing has no OPROD file in this extract — GT→press age is NOT measurable here;
  building/mixing/components are fully covered. No scrap data either (0% populated).
- **AC = stage-1 masterbatch mixing + batch-off weighing** (RAW → AC → MM → extrusion).
  Excluded from the building analysis but IS mixing capacity (~27 t/day, slabs ~10 kg).
- **AC/MM `qty` is a per-batch serial ordinal, NOT a count** — use the `events`
  column as batch count; MM has no usable mass column. Ignore qty sums for AC/MM.
- **MM item labels are control-char corrupted on 4 of 5 mixers** (only Mixer270F
  clean; ItemName too) — MM campaign item identity is unreliable; recover compound
  identity via MM_I (clean) if needed.
- **Tandem pairing is 1:1**: Stage1-N feeds ONLY Stage2-N; carcass dwell median
  4.5 min (PCR) / 9.8 min (TBR). Model each two-stage TBM as ONE resource.
- **Machine rates are heterogeneous**: PCR lines 798–1,504 tyres/day (fast lines
  4/5/7/10 ~0.8 min/tyre; slow 9/11/8). Do not model a uniform rate.
- Calendar: 24/7, Sundays are the HIGHEST-output days, no plant-wide meal break;
  plant day 07:00→07:00; May 15 & Jun 2 are partial days — exclude from rate math.
- `GT` prefix is overloaded (PCR green tyre at PCR-S2, but TBR CARCASS "GT 5xxx"
  at TBR-S1) — always route by work-center file, never by prefix.
- **TEMPORAL MISMATCH (read first): plant MES = 15 May–2 Jun ACTUAL; our schedule =
  plan.csv 1 Jun–1 Jul PLAN. They overlap ~1 day.** So the comparison is same-plant /
  same-lines / adjacent-month / STRUCTURAL only — utilization %, campaign length,
  changeovers, aging dwell, ramp shape and machine dedication are month-invariant and
  valid; the daily-rate LEVEL (12,770 vs 13,831) is demand-dependent and only its
  SHAPE (flat vs rampy) is meaningful; NO lot-by-lot or SKU→machine claim is made.
  A true head-to-head needs the JUNE OPROD/IPRODCONS extract (or a May-demand re-run,
  which is blocked by the missing 15-May inventory snapshot).
- BIASPCR/BODYPLYPCR/BeltPCR/BeltTBR/Fisher/TBRBODYPLY consumption references
  fabric/steel GRN lots without timestamps → no compound-age stats there (they
  consume fabric/steel, not compound). 30–50% traceability holes in some centers.
