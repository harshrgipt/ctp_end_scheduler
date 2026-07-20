# v6_wave_p2 — Last Updated Log

**LAST UPDATED: 2026-06-29 15:57 IST** (by ajaygour)

This file records when the v6_wave_p2 code was last changed and what changed.
Newest entry on top. Update this whenever you modify the code.

---

## 2026-06-29 15:57 IST — Inch-aware + soft-inch building optimisation
- **phase1a_mg_assignment.py** — inch-aware MG assignment (group × inch capacity
  balancing) + stage-coupled carcass option (flag-gated, default OFF).
- **phase5_forward_placement_v2.py** — machine-level inch model with SOFT inch
  (preference + size-change penalty, never a hard wall) so all 39 building
  machines are reachable; routing eligibility still enforced (hard).
- **inputs/machine_inch.csv** — per-machine allowed-inch + dominant-inch master.
- Preserved p2 features: phase6 curing-revision, floor-schedule column-trim
  (Consumption_lot_id / FG_SKU_CODE / FG_DESCRIPTION).

**Flags (env vars, defaults shown):**
- `JK_INCH_AWARE=1`  — inch-aware assignment + machine inch model (on)
- `JK_SOFT_INCH=1`   — soft inch (penalty, not hard lock) (on); set 0 for old hard lock
- `JK_STAGE_COUPLED=0` — carcass stage-coupling (off; available, not used)

**Validated:** May run reproduces V6_wave exactly (16,070 lots, 39/39 machines,
93.62% within-month). Run with `PYTHONHASHSEED=0` for deterministic output.

---
<!-- Add new entries above this line, newest on top:
## YYYY-MM-DD HH:MM TZ — short title
- what changed
-->
