# ctp_v6_v2 — MEMORY

**Read this before changing anything.** Everything here was verified against the real
files. Nothing is assumed.

> ## 📄 START WITH `CHANGELOG.md`
>
> **`CHANGELOG.md` is the complete, current record: all 23 deviations, every bug found, every
> retracted claim, every open question for the plant, and the shipped config with v6's value
> beside each deviation.**
>
> This file (`MEMORY.md`) is the **v1 history**. It is still true, but it stops at deviation #11.

---

## ⚠️ THE RULE — **AND HOW IT CHANGED IN v2. READ THIS.**

**v1's rule was:** *"`phases/*.py` are byte-identical copies of `v6_wave_p2/phases/*.py`. Where CTP's
data does not fit v6's expected shape, the fix goes in `adapt_inputs.py` — never in a phase file."*

**THAT IS NO LONGER TRUE, AND SAYING SO WOULD BE A LIE.** In v2, **six phase files are modified.**
The user authorised it explicitly: *"the LOGIC should be the SAME — we correct INSIDE it."*

**v2's rule is the CLASSIFICATION TEST. Apply it to every change, and STATE which it is:**

| Class | Definition | Approval? |
|---|---|---|
| **(A) DEFECT** | The code contains a rule it **fails to execute**, or a rule whose **own stated justification does not exist in CTP's data**. | **NO** — fix it |
| **(B) POLICY** | The code executes its rule **correctly**; we want a **different** rule. | **YES** — config flag, **default = v6** |
| **(C) ALGORITHM** | New machinery. | **Must be explicitly asked for** |

**The question that does the work:** *"Is the rule STATED-AND-BROKEN, or EXECUTED-AND-DISLIKED?"*

**THE CONTRACT — this is what makes "we did not change the algorithm" a TEST, not a promise:**
> With every `(B)`/`(C)` flag **OFF**, the pipeline must reproduce v6's output **byte-for-byte.**

Verify at any time:
```
diff v6_wave_p2/phases/phase6_curing_revision.py  ctp_v6_v2/phases/phase6_curing_revision.py
```

---

## 🔴 THE THREE RULES THAT COST US THE MOST — LEARN THESE FIRST

**1. A CHECK THAT CANNOT FAIL IS NOT A CHECK.**
Three times we shipped a "safety" number that was structurally incapable of returning anything but
PASS — `MATERIAL STARVATION = 0`, `ALL INVARIANTS HOLD`, and the phase1b demand gate — **and quoted
all three as evidence the schedule was sound.** Before quoting any check, ask: **"what input would
make this FAIL?"** If you cannot construct one, it is a decoration. Prove it by corrupting the output
and watching it reject.

**2. WHEN A "TIE-BREAK" BECOMES THE KEY.**
v6 let this happen **three separate times**. Whenever the **leading fields** of a sort key are
**constant or inert on CTP's data**, the trailing "tie-break" silently becomes **the entire policy**:
`phase6:333` (alphabetical press order — **21 DAYS**), `phase5` `elig` (a set of strings iterated in
**hash order** — the building line laid out **by a coin toss**), and `phase5:692` (alphabetical
cold-start dispatch). **THE TEST:** run `nunique()` on **every field** of **every sort key**, on
**THIS plant's real lot table**. If a leading field is constant, **the key has collapsed.**

**3. A MODEL'S JUSTIFICATION IS DATA, NOT DOCTRINE.**
v6's pooled-MHE predecessor rule is correct **on BTP**, where MHE drums exist. On CTP,
`mhe_total == 1` on **6,780/6,780 lots** — and its worked example describes a **Carcass→GT** flow when
**CTP has ZERO Carcass lots.** *It was describing another plant.* Deleting it is therefore a **DEFECT
fix, not a policy change** — the rule's own premise is **absent from the data**. That distinction is
what let it be fixed under the "don't change the algorithm" constraint.

**AND THE META-RULE: NEVER HAND AN EXPERT A PREMISE AS FACT.** I did it four times. Twice it was
echoed straight back as a finding. Once (*"all material is built on time; only the green tyre is
late"*) it was a **measurement artefact** that would have hidden the real bug — and only the expert
who **tested** the premise instead of believing it found the truth.

---

## CTP FACTS (user-confirmed — do not re-litigate)

### MPQ — there is NO MAXIMUM
`ctp_inputfiles/MOQ (3).xlsx`, sheet `PCR`:
- columns are `Item Type | Minimum Order Qty | Maximum Order Qty | UOM`
- **`Maximum Order Qty` is blank for all 12 real item types** (verified).
- there is **no `Fraction Allowed` column** (v6's file has one).

What that means **inside v6's own algorithm** (`phase2.build_mpq_map` :131-146, sizer :557-600):
- `mpq_max = None` → `mhe_total_batch = 1` → **the MHE split never fires** →
  `n_subs = n_dur` (duration cap only, v6:599).
- `Fraction Allowed` absent → v6's reader defaults it `"NO"` → the **else-branch**
  `lot_qty_full = max(raw_qty, mpq_min)` (v6:567-568) — a plain floor, **no rounding up to
  whole MPQ multiples**.
- The compound rows read `"3 Batches"` (text). v6 does `float(...)` → `ValueError` →
  `mn = None` → **no MPQ floor for compounds at all**. That is fine: v6 rounds compounds to
  the routing's `batch_size`, which is the real Banbury batch. **Do not invent a KG number.**

### Changeover — CTP has a plant matrix; v6 has none
`ctp_inputfiles/jkt_changeover_matrix_combined (1).xlsx` (193,928 pairs, 86–88% hit rate).

v6 has **no changeover matrix anywhere**. It derives setup minutes from **machine names**
(`compute_changeover_min`, phase5_v2:139-170): `WBC / LTBC / HTBC / FISCHER / DUPLEX /
TRIPLEX / QUADRAPLEX / DUAL`, else `DEFAULT_CHANGEOVER_MIN = 15`, mixing = 2.

**None of CTP's 123 machine ids match any of those branches** (verified). Under v6's own
rule, every CTP machine falls to a flat 15 min.

**This is the ONE deliberate algorithm deviation in the project**, made on the user's
explicit instruction ("changeover file i have provided use that in ctp"). It is applied
through a single documented hook, not by editing v6's function. See `adapt_inputs.changeover()`.

### Transfer time — from the routing
`routing.transfer_time_min`, per `routed_product`, 98% populated (GT 90 min, Tread 15,
Bead Apex 7, Master Compound 4). User instruction.

**v6's own material floor has NO transfer term** (`earliest_ns`, phase5_v2:978-1002 =
`first_drum_ready + min_aging`). Adding transfer is therefore a CTP addition — flagged, not
hidden.

### Green tyre aging — v6's own override
`phase5_v2:869`:
```python
AGE_OVERRIDE_H = {"GREEN TYRES": (0.0, 72.0), "CARCASS": (0.0, 24.0)}
```
Keyed on the **raw ItemType string**. There is **no green-tyre row in CTP's aging master**
(0 of 2,658), so this override is the only thing that types it — exactly as in v6.

**Requirement:** CTP's itemtype master must type green tyres as literally `GREEN TYRES` for
the override to fire. If it does not, the green tyre falls to
`(DEFAULT_MIN_AGE_H, DEFAULT_MAX_AGE_H) = (8, 8760)` and the plan is nonsense. **Check this
after every itemtype-master update.**

`CARCASS` is irrelevant: **CTP has zero carcass lots** (PCR builds in one stage).

### Machines
- **Ply cutter: TWO machines, `1103` + `1104`.** The routing lists only `1103`; the plant runs
  both (MES `Fisher_O_Production` cuts the same `PBP*` codes and carries 60.8% of real ply
  output). Rate **15 CUTS/MIN = 15 NOS/MIN per machine**; a tyre needs 2 plies.
- **Bead apexing / winding: 15 NOS/min.** The routing's 5.0 NOS/MIN for apexing is wrong.
- **Belt cutter: 1 cut = 1 tyre = 2 belts.**
- **Bead winding is ONE machine (`1201`)** and the routing's rate is correct — at 15 NOS/min
  it would need 768.6 h in a 720 h month (infeasible). Do not "fix" it.
- Drum uses **86 presses**, matching the plant list.

## ⚠️ THE #1 BUG CLASS: "PRESENT-BUT-BLANK" (read this before touching any input)

**Every NaN hazard in this project is one bug, wearing different hats. Learn it once.**

v6 parses numbers like this, everywhere:
```python
try:    v = float(row["Col"])
except (TypeError, ValueError, KeyError):    v = None
```
That is written for a **MISSING column/row**. But **`float(NaN)` returns `NaN` — it does NOT
raise.** So a cell that is **present but blank** yields `NaN`, never `None`. And `NaN` then
defeats *every* downstream guard, because **all NaN comparisons are False**:

| v6 guard | with NaN | result |
|---|---|---|
| `if x is not None and x <= 0:` | `NaN <= 0` → **False** | NaN survives the sanitiser |
| `if x:` | **True** (NaN is truthy) | takes the "value present" branch |
| `if pt <= 0: return 0.0` | **False** | NaN duration propagates |
| `max(0.0, NaN - 8.0)` | **0.0** | window silently collapses to zero |
| `int(math.ceil(a / x))` | 💥 | `ValueError: cannot convert float NaN to integer` |

**v6's OWN masters contain ZERO blanks. That is its input contract, and why it has no guard.
CTP's masters are full of them.** So the two legal ways to express "no value" *in v6's terms*:

1. **Column absent entirely** → `KeyError` fires → `None`. (v6's own `mpq_v2.csv` does this.)
2. **Row absent entirely** → v6's `.get(key, default)` default fires.

**A BLANK CELL IS NEITHER. It is the one thing v6 cannot survive.**

⚠️ Also note `adapt_inputs._read()` uses `keep_default_na=False`, so blanks arrive in the
adapter as **empty strings `""`**, NOT NaN. They only *become* NaN when v6 reads our CSV back.
So `.isna()` alone silently matches nothing — always test `s.isna() | (s.astype(str).str.strip()=="")`.

### Resolved by the adapter (no data invented)
| input | blanks | resolution |
|---|---|---|
| `mpq.Maximum Run Qty` | all (CTP has no max MPQ) | **OMIT THE COLUMN** → v6's `KeyError` path → `mpq_max=None` → MHE split correctly never fires. Writing it blank crashes phase2:575. |
| `aging_master` | 789 of 2,658 rows, all 4 cells empty | **DROP THE ROW** → v6's own default `aging_map.get(item,(0.0,72.0))` fires. Affects 449 SMALL CHEMICAL, **238 Carcass**, 64 Bead Bundle, 17 SLITTED, 13 PRE CUT ROLL, 8 Apex. Latent crash sites this also defuses: phase2:480, **phase5:878**, and a *silent* one at phase3:374 (`max(0.0, NaN-8.0)` = 0.0 → every producer edge severed → orphan lots). |

---

## ⚖️ THE DECLARED HOLE — skip the ITEM, keep the SKU (user decision, 2026-07-13)

> ### USER: *"skip the item only, not the full SKU demand."*

**Do NOT drop the SKU from the plan.** Only the broken `routed_product` is removed from the
routing, so phase1b's `if ch not in routed: continue` skips it cleanly. **Every other component
of that SKU is still made.**

```
SKU 1325225518111HRHB0 : 198 of 199 BOM rows OK   |  BROKEN: GT 2568 HT2   19,036 tyres
SKU 1325214812074TUHL0 : 169 of 170 BOM rows OK   |  BROKEN: GT 1482 UHL   14,670 tyres
SKU 1325225518111HRAT0 : 212 of 213 BOM rows OK   |  BROKEN: TCA313         1,980 tyres
```
VERIFIED: for those SKUs the ONLY unmade items are **MASTER COMPOUND** (which v6 skips by
design, "assumed available"). Tread, belt, ply, bead, cap strip, sidewall — **all made.**

### ⚠️ THE HOLE THIS LEAVES — NEVER LET IT GO SILENT
The curing plan **still cures** those tyres and the plant **makes every part** — but the
**GREEN TYRE IS NEVER BUILT**, because no cycle time exists for it. *The plant would make all
the parts and never assemble them.* 37,833 green tyres short of a 366,902-tyre plan.

**This is acceptable ONLY because it is DECLARED.** It is printed by `adapt_inputs` on every
run AND is the **first sheet** of `CTP_SCHEDULER_REPORT.xlsx` (`A0_DECLARED_HOLE`).
**A known hole you can act on beats a silent one you cannot.**

⚠️ GOTCHA when detecting these: the green tyres are typed **from the routing**
(`department == BUILDING`) — and we have just REMOVED these items from the routing, so they are
**no longer in `itemtype_master`**. Look their type up in **`bom.child_description`** instead
(it IS the ItemType, 99.66% agreement, and it is always there).

### TO CLOSE IT — 5 cells
| item | missing | note |
|---|---|---|
| `GT 2568 HT2` | **only `proc_time`** | machine `"3409"` IS already there — **ONE NUMBER AWAY** |
| `GT 1482 UHL` | `proc_time` + `machines` | |
| `TCA313` | `proc_time` + `machines` + `batch_size` | |

Peer green tyres run **39.5-82 SEC** (median 65). **Do not invent these — get them from the plant.**

---

## 🛑 THE 3 ITEMS (data gap, needs the plant)

These are **incomplete master records**, not just a missing number: no `proc_time`, no
`proc_time_UOM`, **no `machines`**, and no `batch_size` for the compound. Each has exactly ONE
operation, so there is no other row to fall back on. They crash at **phase2:574**.

| routed_product | ItemType | dept | NET demand | what peers run at |
|---|---|---|---|---|
| `GT 2568 HT2` | Green Tyres | BUILDING | **19,036** | 187 peers, median **65 SEC** |
| `GT 1482 UHL` | Green Tyres | BUILDING | **14,670** | 187 peers, median **65 SEC** |
| `TCA313`      | FINAL COMPOUND | FINAL MIXING | 239 | 3,654 peers, median **130.26 SEC/BATCH** |

`TBA827` and `MTCM313` are **MASTER COMPOUND**, which v6 skips outright (phase2:928) — harmless.

**DO NOT "FIX" THIS BY COERCING THE NaN AWAY.** `phase4_cpm.py:368` does
`pd.to_numeric(...).fillna(0)` — so a NaN duration that survives phase2 becomes a **ZERO-HOUR
LOT** (33,706 green tyres built in zero time). **The crash is the only thing currently
preventing a silently-wrong schedule.** Let it crash until the data is supplied.

**Also do not delete the routing rows.** `phase1b:225 if ch not in routed: continue` would then
drop the items from demand entirely — trading a loud crash for the **silent omission of two
green tyres from the curing feed**. There is no default here. A rate must be supplied.

---

## ✅ FIXED — `db_loader.py` was MISSING, and WIP netting was silently doing NOTHING

`db_loader.py` lives in **`v6_wave_p2/phases/db_loader.py`** — it is part of the phases folder
and must be copied with them. It was not, at first. Every phase does
`from db_loader import load_input` **inside a try/except with a CSV fallback**, so nothing
crashed — phase1c just printed one line and moved on:

```
[WARN] Inventory load failed (No module named 'db_loader'); proceeding with no WIP
```

**Consequence: the entire 37,948-row opening WIP was ignored and the plan over-produced by 12%.**

| | rows | qty |
|---|---|---|
| without `db_loader` | 402,367 | (no netting) |
| **with `db_loader`** | **272,018** | saved **3,503,690 units (12.0%)**, 852 WIP items |

**Lesson: a phase that prints a WARN and continues is more dangerous than one that crashes.**

---

## ✅ RESOLVED — inventory `unit` blank → backfilled by EXACT match from the other masters

**User decision:** *"use this correct unit as there in other file, so if not given use the other
files also."* Implemented in `adapt_inputs.inventory()`. **Exact itemcode match only. No fuzzy.**
Priority: (1) sibling WIP row → (2) `bom.child_Unit` → (3) `routing.batch_UNIT` →
(4) `routing.proc_time_UOM` (a rate's numerator IS the unit: `65 M/MIN` ⇒ the item is in **M**).
A source is used only if it yields ONE unambiguous unit for that code. **269 rows** backfilled
from `bom.child_Unit`. **This is a LOOKUP, not a guess.**

**Residual 1000× risk = 0.** All **1,020** WIP rows on demanded LENGTH items now carry `unit=M`
and convert ×1000 correctly. The 19,515 still-blank rows fall to v6's own `fillna(1.0)`, which is
**correct for NOS/KG** — and every remaining blank LENGTH row is on an item **no BOM ever raises**
(dead WIP, never looked up).

⚠️ **I initially over-stated this hazard's severity.** The mechanism below is real, but on the
current data its impact was already nil. Record it honestly.

### (the mechanism, for reference)

`db_loader.load_wip_by_item` / `phase5:1466`:
```python
_f = _inv["unit"].astype(str).str.upper().str.strip().map(_L2MM).fillna(1.0)
```
NaN → `astype(str)` → `"nan"` → `.map()` miss → NaN → **`.fillna(1.0)` → factor 1.0 (= MM)**.
But the real unit is **`M` (×1000)**. So 131,356 M of stock is read as 131,356 MM.

**2,041 rows / 144,501 qty** on length item-types. **100% of their non-blank siblings say `M`:**
Tread (414 `M`), SideWall (302), SLITTED MATERIAL (192), CALANDARED ROLL (104), PRE CUT ROLL (20).

v6 hit this exact bug once and fixed it — its own comment (db_loader:280-285) says the 1/1000th
credit *"drove the cap-strip / ply over-ageing"*. **We are currently re-introducing it.**
`fillna(1.0)` is CORRECT for NOS/KG items and only wrong for length items.

**Needs a user decision** (memory: *"no assumption in the inventory data, exact match only"*).

## ⚠️ OPEN — MPQ `"3 Batches "` is text → the compound lot-size floor VANISHES silently

`MOQ (3).xlsx` says `Minimum Run Qty = "3 Batches "` with `UOM = KG` for MASTER + FINAL
COMPOUND. v6: `float("3 Batches ")` → ValueError → **caught** → `mn = None` → **no MPQ floor at
all**. A stated constraint disappears with zero diagnostics. MASTER COMPOUND is skipped anyway,
but **FINAL COMPOUND (43 demand items) is real**. The KG-per-batch weight is **nowhere in the
CTP masters**. Needs the user.

## 🔴 THE UNTYPED-ITEM TRAP — an item with no ItemType silently escapes EVERY rule

v6 builds its ItemType map from master rows **ONLY** (`build_itype_map`, phase2:126-128). It
**never canonicalises** and **never infers from a code prefix**. An item with no row is simply
`""` — and then, silently:

| v6 rule | keyed on | what happens when untyped |
|---|---|---|
| MPQ floor | ItemType | `mpq_map.get("")` -> **no floor at all** |
| aging | ItemType | falls to v6's default `(0h, 72h)` |
| `planning_max_aging` | ItemType | **never applies** |
| `AGE_OVERRIDE_H` | ItemType | **never fires** |
| MASTER COMPOUND skip | ItemType | the item is **wrongly produced** |

**No crash. No warning. The plan just quietly ignores its own policy.**

### It was hiding 61% of the plan
`CAP 66 - CAPSTRIP` — **15,738,364 M, 42.9 M/tyre, 61% of ALL net demand** — had no row.
`config.yaml` carries `planning_max_aging_h: Cap Strip: 24.0`, and it **never fired**: the item
silently inherited v6's default **72 h**, i.e. **3x its real shelf life**, so the scheduler would
build the plant's single largest item far too early and over-age it.

**USER-CONFIRMED:** *"cap 66 capstrip is capstrip"* -> `Cap Strip`.
Result: untyped demand fell from **15,994,717 (61%)** to **256,354 (1.0%)**, and the 24 h policy
now binds.

### 🔑 THE KEY DISCOVERY: `bom.child_description` **IS** the ItemType column
Not a free-text label. It is the same field, exported from the same source system. **MEASURED:**
```
BOM children that appear in the itemtype master : 1,476
child_description == ItemType                   : 1,471   (99.66%)
```
The 5 disagreements are pre-existing master typos (`TBA827`, `B617`, `BW15011`, 2 chemicals).

**So a produced item missing from the master is NOT a mystery — the BOM already states its type,
hundreds of rows deep.** Filling it is a **LOOKUP FROM THE USER'S OWN DATA**, not an inference
from the machine, the operation, or the code prefix. `adapt_inputs.itemtype()` does this
automatically. **Never hand-type these; never guess from the routing.**

### `itemtype_overrides` in config.yaml — and THEY BEAT THE MASTER
User-confirmed types live in **config.yaml**, visible and editable.

⚠️ **They OVERRIDE the master, because the master is KNOWN to be wrong.** The user's verdict:
> *"CAP30 : Capstrip (in SMART mentioned as calandered roll which is not correct)"*

The master says `CAP30 -> CALANDARED ROLL`. **It is wrong.** So an override that contradicts the
master is applied — and printed LOUDLY on every run with the old value and the new one, so it can
never rot into a silent lie.

⚠️ The 226 green tyres are NOT in that table — they are derived DETERMINISTICALLY from the routing
(`department == BUILDING`). That is a lookup, not a decision.

### RESOLVED — all 13 typed. Untyped demand: **61% -> 0**
User-confirmed 2026-07-13: `CAP 66 - CAPSTRIP`+`CAP30` -> **Cap Strip** · `TRD 1825 UXT`,
`TRD 1776 RAN HPE` -> Tread · `SWRS63` -> SideWall · `IL097` -> Inner Liner · `BA16006` ->
Bead Apex · `MT871`, `MT872`, `MT1511`, `MT1512` -> **MASTER COMPOUND**.
Filled from `bom.child_description`: `CAP30 - CAPSTRIP` -> Cap Strip ·
`CAP 66-MOTHERROLL`, `CAP30-MOTHERROLL` -> **`Capstrip Mother Roll`** (a real ItemType in the
source system — **NOT** `CALANDARED ROLL`; do not collapse it, that distinction is what marks a
slitter feedstock apart from a ply/belt roll).

**Effect:** `Skipping MASTER COMPOUND items: 385 -> 389`. The four `MT####` codes were generating
**REAL PRODUCTION LOTS** (20 h on `440M`, 25 h on `430-1`) — **on top of 49 TONNES of them already
sitting in opening WIP** — because v6's `mc_skip` is keyed on the ItemType string and never fired.

⚠️ NOTE the demand filter: only a BOM *child* that is also *routed* becomes demand
(phase1b:227). The ~240 finished-tyre SKU codes ARE routed (they have a CURING op) but are never a
BOM child, so they need no ItemType — **do not warn on them**, or they drown the real signal.

⚠️ **`Capstrip Mother Roll` is a NEW ItemType** with no `planning_max_aging_h` row and no
`TARGET_WIP_HOURS` entry. It currently has no aging cap. Needs a plant answer (72 h is the
expert's estimate, not a confirmed number).

---

## 🔴 OPEN — `TARGET_WIP_HOURS` never fires for 19 of its 22 keys (a v6 BUG, BTP too)

`phase5:53` declares the rolling-WIP buffer with **Mixed-Case** keys. `phase5:519` builds the
lookup key **UPPER-CASED**:
```python
:519   lot_item_type = dict(zip(lots["lot_id"], lots["item_type"]...str.upper()))
:1124  target_wip_h_default = TARGET_WIP_HOURS.get(itype, 0.0)     # keys are "Cap Strip", ...
```
`"Cap Strip"` -> `"CAP STRIP"` -> **MISS -> 0.0**.

**Only 3 of 22 keys can EVER match** — `FINAL COMPOUND`, `CALANDARED ROLL`,
`PRE CUT ROLL MATERIAL` — purely because they happen to already be upper-case. **DEAD:**
Cap Strip 8h · Tread 24h · SideWall 24h · Inner Liner 24h · Carcass 16h · Green Tyres 8h ·
Bead Bundle 12h · Bead Apex 12h · Steel Belt 12h · Ply 12h · Chaffer 12h · Apex 8h · …

The `.str.upper()` was added for `BUILDING_ITYPES = {"GREEN TYRES","CARCASS"}` (phase5:735) and
`TARGET_WIP_HOURS` was never updated to match. **So typing `Cap Strip` correctly STILL does not
give it the 8 h buffer.** Not yet fixed — it is a real deviation and needs a decision.

## 🔴 DEVIATION 10 — **AN ITEM WITH NO AGING ROW MUST NOT BECOME IMMORTAL**

`phase5:886` — `DEFAULT_MAX_AGE_H = 365 * 24.0`. An item **MISSING** from the aging master
silently inherits an **8,760-hour (365-day) shelf life**.

**AN ABSENT ROW IS THE SAME CLASS OF BUG AS A BLANK CELL.** Both are "no information", and both
must be LOUD — never silently generous. (See the present-but-blank rule at the top.)

### It was catastrophic, and it was invisible
`CAP 66-MOTHERROLL` had no aging row:
```
phase2 gave it     72 h   (via config aging_fallback_by_itemtype)
phase5 gave it  8,760 h   (this default)      <- the two phases disagreed by 121x on ONE item
```
The 8,760 h then **DISABLED the only brake** in `resync_short_life_components` (`phase5:2100`,
`_pred_cap = predecessor_finish + predecessor_max_age`). **1,376 other lots WERE held back by
that guard. Cap strip never was** — so the one-way ratchet smeared it 500 h and the slitter
finished on **12 JULY for a JUNE plan, while sitting HALF IDLE.**

### ✅ PLANT-CONFIRMED value (2026-07-13)
> **USER: "CAP 66-MOTHERROLL — aging 0 to max 24 hr"**

`Capstrip Mother Roll` -> **min 0 h, max 24 h**. ⚠️ **I had guessed 72 h** ("it's a big
interleaved roll, low surface-to-mass"). **WRONG.** The plant says the mother roll has the SAME
24 h shelf life as the strip slit from it. **Do not re-guess this.**

### phase5 now REPORTS every item with no aging row
It found **26 more — all BEAD BUNDLE (`BW#####`), all currently immortal.** ⚠️ **STILL OPEN:**
the plant's aging table has no BEAD_BUNDLE row (`buffer_master.csv` says "Bead, 16 Hrs", but that
is a WIP buffer, not a shelf life). **ASK THE PLANT. Do not invent it.**

---

## 🔴 DEVIATION 11 — the SHORT-LIFE RESYNC is a one-way ratchet. **DISABLED.**

**This was the true root cause of the 34% lateness. I had blamed phase4's CPM. I was WRONG.**

`phase5:2055-2148`, `resync_short_life_components()` — **v6's own pass, not a CTP deviation.**
It pulls short-shelf-life components toward consumption so they do not expire. Good intent.
Two fatal defects:
- **`:2110` — `if _tgt_start <= _old_start: continue  # only ever move LATER`.** A ONE-WAY
  LATE-ONLY RATCHET. There is no counterbalancing pass. It can never walk a lot back.
- It aims each lot at a **POOLED QUANTILE** of the item's consumers — it **never consults
  `successors[lot]`**, the consumers that lot actually feeds. With cap strip's consumers spanning
  1 Jun -> 5 Jul, **producer lot #136 gets aimed at a consumer in JULY.**

### MEASURED, three ways
| | EXPIRED | **NEGATIVE-GAP** (impossible) | late | last finish |
|---|---|---|---|---|
| v6 as-shipped | 47% | **2,688** | 34.2% | 12 Jul |
| fixed + own-consumers + LFT brake | 47.3% | 2,688 | 28.8% | 6 Jul |
| **DISABLED** | 49.5% | **62** | **14.3%** | **5 Jul** |

**The pass buys 2.2 PERCENTAGE POINTS of expiry and pays with 2,626 PHYSICALLY IMPOSSIBLE
edges** — a consumer starting before its producer has finished. **That is not a trade. It is a
bug wearing a justification.**

The dispatcher had already placed `CAP 66 - CAPSTRIP_L0001` correctly at **1 Jun 05:17**. This
pass shoved it to 5 Jun, and kept shoving.

⚠️ The FIXED version (aim at the lot's own consumers + hard-clamp to its own LFT) is **still in
the code** and runs if you set `enable_short_life_resync: true` in config.yaml. It is better than
v6's, and still not worth it.

---

## 🔴 DEVIATION 9 — phase1c's MRP cascade was **DIMENSIONALLY WRONG** and **inflated by the SKU count**

> ⚠️ **AND MY FIRST FIX OF IT WAS ALSO WRONG.** I wrote `mean(child_quantity / Parent_qty)` over
> every BOM ROW — which **AVERAGES the grand_parent branches instead of SUMMING them.** That is
> **exactly the bug DEVIATION #4 exists to fix**, re-introduced two phases later. 97 of 4,534
> pairs carried a wrong weight (error up to **2.93x**), injecting **+102,356 units** of phantom
> demand. **THE ORACLE:** `gross(B186)/gross(CWBHTCP100) = 1.780061`; my weight was
> **0.920672**; the correct one is **1.779967**. A cascade weight MUST reproduce the gross demand
> ratio. **Now: SUM within a SKU, then average across SKUs.** The "ratio varies >5%" WARN fell
> from 99 pairs to 4.

**Two bugs stacked in ~3 lines. Together they over-netted the plan by 44% and broke the BOM's own
geometry.**

### Bug (a) — the ratio has the wrong units
```python
edges[par].append((ch, q))                       # q = child_quantity = PER TYRE
...
reduction_in_window[ch] += total_saved_iw * per_unit    # total_saved_iw is in the PARENT'S units
```
`total_saved_iw` is **metres of cap strip**. `per_unit` is **metres of mother roll PER TYRE**
(phase1b's own docstring: *"child_quantity is the per-tyre consumption... No chain
multiplication."*). v6 multiplied them. **The units do not even match.**

**The fix:** the weight must be the child's consumption **per unit of parent**:
```
per_unit = child_quantity / Parent_qty
```
Both are per-tyre, so the ratio is dimensionless. Check it: `0.1668 / 25.761 = 0.006475 =
1/154.44` — **exactly the cap-strip slit ratio.** Safe, because the BOM satisfies
`Parent_qty(X) == SUM(child_quantity into X)` on 10,755/10,755 nodes (the phase1b gate).

### Bug (b) — ONE EDGE PER BOM ROW, so the cascade fires once per SKU
`edges[par].append(...)` runs **per BOM ROW**. The same `(parent, child)` pair appears once per
SKU — `CAP 66 - CAPSTRIP -> CAP 66-MOTHERROLL` has **213 rows**. The cascade loops over all of
them and **adds the reduction 213 times**. A `(parent, child)` pair has **ONE** consumption ratio,
not 213. Collapse to a single averaged weight. (Edges: 39,717 -> 4,534.)

### What it did — provable, with an invariant
Neither `CAP 66 - CAPSTRIP` nor `CAP 66-MOTHERROLL` has **ANY** opening WIP (0 rows each), yet:

| | v6 (broken) | fixed |
|---|---|---|
| cap strip netted | 1.2% | 1.2% |
| **mother roll netted** | **12.0%** | **1.2%** |
| **NET slit ratio** | **173.40** ❌ | **154.44** ✅ |
| mother roll's first demand | **4 June** | **1 June** |
| total over-netting | 12.2% | **8.5%** |

**The slit ratio is a physical constant** (web_width/strip_width; ±0.05% across 213 SKUs). v6's
cascade broke it, telling the calender to make **12% less mother roll than the slitter consumes**
and pushing the sheet's first demand **3 days AFTER** the strip made from it. **The chain could
not physically close.**

⚠️ **`gross_ratio == net_ratio` is a free, cheap invariant on ANY parent→child pair.** Netting must
be PROPORTIONAL — it cannot change the BOM's geometry. Assert it.

⚠️ WARN on every run: **99 `(parent,child)` pairs have a consumption ratio varying >5% across
SKUs.** A BOM ratio should be a constant. They are averaged, but they are worth a look.

---

## 🔴 DEVIATION 8 — **NEVER DELETE WORK THAT HAS QUANTITY.** v6 silently dropped 55% of cap strip.

**The single worst bug found in this project. It only became visible once the CORRECT aging was
applied — v6's wrong default had been hiding it.**

### The chain
```
1. Cap Strip max_aging set to 24 h   (the PLANT'S OWN TABLE. Correct. v6's generic default was 72 h.)
2. phase3's F1 filter severs an edge when  gap > (max_aging - 8h) = 16 h   -> 6,642 edges severed
3. 67 cap-strip lots can now no longer reach a terminal dept in the DAG
4. phase5's `cascade_orphans` SILENTLY SKIPS any lot that cannot reach a terminal
5. RESULT: 7,459,576 m = 55% OF ALL CAP-STRIP DEMAND deleted from the plan
6. phase5 reports:  infeas: 0   aging_violations: 0        <-- A CLEAN BILL OF HEALTH
```

**The plan was building 327,089 green tyres (100% of them) while making less than half the cap
strip they need. It was not a schedule; it was a lie.** And nothing said so.

⚠️ **The correct data EXPOSED the bug. The wrong data was hiding it.**
`max_aging = 72 h` -> 33 orphans. `max_aging = 24 h` (correct) -> **100 orphans**.
So "the plan looks better" is NOT evidence the data is right. It is often evidence it is wrong.

### The fix (phase5, at the `cascade_orphans` skip)
A short shelf life is **not a reason to delete the work**. The material is demanded, the quantity
is real (80,000-145,000 m per lot), the machine exists. So:
- **orphan with qty > 0  -> PLACE IT** and report loudly (`orphans_FORCED`)
- orphan with qty == 0   -> skip (v6's real intent: a lot nothing needs)

Result: **6,121 / 6,121 lots placed. 0 dropped. Cap strip 100% scheduled.**

The forced-orphan report is a **REAL SIGNAL**, not noise: it means the item's shelf life is
shorter than the span of the lot bucket it landed in, so no consumer sits inside its aging
window. The plant will have to run those lots tight against the shelf life.

⚠️ v6's own code carries a scar from this exact class of bug — the comment above
`cascade_orphans` says a previous version *"dropped 78% of valid lots (47K -> 10K placed, 0 GT
produced — completely broken schedule)"*. **They hit it, patched around it, and left the trap.**

**RULE: deleting work is never the right answer to a constraint.**

---

## ✅ RESOLVED — CAP PLY SLITTER was a PHANTOM bottleneck (280%). The rate was on the wrong basis.

**PLANT-CONFIRMED 2026-07-13:**
```
Cap strip slitter 1 :  33 MPM x 12 bobbins   ->  396 m/min of strip
Cap strip slitter 2 :  60 MPM x 16 bobbins   ->  960 m/min of strip
Bobbin change       :  18 min, 4-5 times per 8 h shift  ->  (480 - 5x18)/480 = 0.8125 availability
```

The routing's `60 M/MIN` was the **WEB (mother-roll) speed**, never the strip rate. The machine
slits the web into many strips **at once** and winds them onto **bobbins in parallel**.
v6 divided the STRIP demand by the WEB speed:
```
13,513,491 m / 60 / 0.96 = 3,910 machine-hours -> 272% of a 720 h month
```
It made the slitter the plant's #1 constraint, pushed **17.2% of lots past the horizon**, and
dragged a JUNE plan out to **25 AUGUST** — 752 green tyres were late purely waiting for cap strip.

**Killer proof it was never the strip rate:** the calender (901) makes this exact web at
**31 M/MIN**. Under the old reading the slitter's web speed was `60/154.4 = 0.389 m/min` —
**80x slower than the calender feeding it.** The median lot was **176 metres of web** allotted
**7.89 HOURS**.

### The fix — `routing_overrides` in config.yaml
```yaml
"CAP PLY SLITTER":
  proc_time:     396      # 33 MPM x 12 bobbins -- the SLOWER slitter
  efficiency:    0.78     # 0.96 machine eff x 0.8125 bobbin-change availability
```
⚠️ **We use 396 (the SLOWER machine) for BOTH.** v6 holds ONE `proc_time` per routed_product and
**cannot** give 701 and 702 different rates — and they differ by **2.4x**. Using the faster rate
for both would promise capacity the plant does not have. This is conservative by design; slitter
2's extra capacity is simply not modelled. **Do not "optimise" this without adding per-machine
rate support.**

Result: slitter **280% -> ~2%**, machines over 100%: **0**, lots past horizon **17.2% -> 1.3%**,
last finish **25 Aug -> 6 Jul**. The top machine is now **building at 96%** — the real constraint.

### The BOM was RIGHT all along — 43.43 m/tyre of cap strip is CORRECT
Verified from first principles, not from the BOM: `turns = cap_strip_m / tread_m` gives 11.9-45.7
turns across 31 SKUs, **monotone with tread circumference**, sorting cleanly into the three real
PCR cap architectures (edge caps only / full-width / full + edge). Mass: 0.41 kg/tyre = **4.6%** of
a 9 kg green tyre (industry band 2-5%). Cap strip is an **8.7 mm ribbon** — same rubber AREA as
the tread, but ~23x the LENGTH because it is narrow. **1.5 crore metres is not an error.**

⚠️ **OUR CODE IS NOT THE BUG. Two expert audits confirmed it.** v6's
`M/MIN -> (qty/pt)/eff` branch is correct, `proc_time_UOM` is literally `M/MIN`, `batch_size`
is NaN (no batch basis being ignored), and the grand_parent SUM fix is a **no-op** here (one
BOM row per SKU). **No UOM is misread anywhere in the pipeline.**

**THE DEFECT:** the routing states the rate on the machine's **INPUT web (the sheet)** while the
BOM raises the quantity on its **OUTPUT (the slit strip)**. They are **154.44x apart**.

**The BOM is right** — mass-verified three independent ways: cap-ply = **0.389 kg/tyre** (2-5% of
an 8-10 kg tyre ✔), area closes to **0.3%**, strip width **8.7 mm**, and the 154.44 slit ratio is
constant to **±0.05% across all 213 SKUs**.

### ⚠️ BOTH readings are wrong — do NOT "fix" this by flipping the basis
| reading | slitter load | why it is impossible |
|---|---|---|
| **(a) strip-out** — what we do today | **320%** | implies the sheet creeps at 0.389 M/MIN and the slitter is **80x slower than the calender feeding it**. At 12,230 tyres/day it needs **147.6 h/day** against 48 available — yet the plant demonstrably builds these tyres. |
| **(b) sheet-in** — the "obvious" fix | **2.1%** | two dedicated machines running **~1 h/day**. That is not a plant either. |

> **The routing is MISSING THE FIELD THAT ACTUALLY GOVERNS A STRIP-WINDING LINE: the spool
> doff / re-thread time.** A 60 m/min line slitting 154 strips is limited by **doffing 154
> bobbins**, not by web speed. There is no field for it.

**DO NOT SILENTLY PICK A BASIS.** The 320% is a phantom bottleneck that is currently distorting
the whole schedule (1,064 lots / 19.1% finish past the horizon, last finish **53 days late**);
but flipping to (b) deletes the constraint entirely. **Needs the plant.**

## 🔴 OPEN — BELT CUTTER `801` = **118%**: `CUTS/MIN` assumes 1 cut = 1 piece
v6 has **no `CUTS/MIN` branch**. It falls through `endswith("/MIN") -> qty/pt`, which is
arithmetically identical to `NOS/MIN` and is **only valid when 1 cut = 1 piece**.
- **PLY CUTTER** — 1 cut = 1 ply (user-confirmed). 47.8%. **Correct.**
- **BELT CUTTER 801** — this is a **bias cut**: one belt ply of 1.824 m consumes only 0.243 m of
  the `CPJ120` roll, i.e. **7.5 belt-widths across the roll**. Whether one CUT yields one PLY is
  a machine fact **the routing never states**. At 1:1 it needs **27.2 h/day against 24**, on the
  plant's **single** belt cutter. The model is wrong by **at least 18%**.

## ✅ FIXED — DEVIATION 6: an unknown UOM now RAISES instead of guessing
v6 ended `op_duration_min` with `return (qty * pt) / eff` — a **silent guess** for any UOM it does
not recognise, which **MULTIPLIES a quantity by a rate**. MEASURED: run the phases on CTP's RAW
routing (72% `MIN/BATCH`, which v6 has no branch for) and it multiplies KILOGRAMS by MINUTES —
the mixers report **9,580%** and **7,518%** utilisation and **nothing errors**.
`adapt_inputs.routing()`'s `MIN/BATCH -> SEC/BATCH` conversion is what prevents this, and it is
**load-bearing**. This guard stops it rotting: a new unrecognised UOM in a refreshed routing now
**STOPS the run** instead of inventing a duration.

## ⚠️ v6's `utilisation_%` COLUMN IS MISLEADING — it is busy/**span**, and the span is stretched
`701` shows `utilisation_% = 100.0` while carrying **2,020 busy hours against a 720 h horizon**
= **281%**. Always recompute `busy_hours / horizon_hours` yourself. `unplaced = 0` lies the same
way (see [[ctp-schedule-executability]]).

## 🔴 OPEN — CAP PLY SLITTER: superseded analysis below (kept for the derivation)

`routing.csv` op 140, machines `701`/`702`: `proc_time = 60`, `proc_time_UOM = M/MIN`.
phase2 applies that rate to the **slit-strip output quantity**:
```
15,738,364 M / 60 M/MIN / 0.96 = 4,554 h / 2 machines = 2,277 h/machine
June horizon = 30 d x 24 h   =   720 h        ->  316% UTILISATION
```
**701/702 are the most overloaded machines in the plant by 2.2x over the next worst.**

**Root cause:** a cap-strip slitter is a slitter-**winder**. It pulls the 1,544 mm sheet through at
line speed and winds ~154 bobbins **in parallel**. Its 60 M/MIN is a **SHEET** speed, not a
strip-output speed. The routing has bolted a sheet-basis RATE onto a strip-basis QUANTITY.

Proof the strip is 10 mm (two independent routes, both from the BOM):
- slit ratio is a constant across 213 rows: **154.44** strips per sheet metre
- areal mass: 1.383 kg/m / (154.443 x 0.010 m) = **0.8955 kg/m²** — dead centre of the 0.81-1.09
  band for a 0.8 mm calendered sheet; nylon alone = 144 g/m², dead centre of 130-160.

**42.90 M/tyre of cap strip is CORRECT — do not "fix" the demand.** The fix is the RATE:
either restate it as **9,266 M/MIN** (= 60 x 154.443) or re-base op 140's quantity on the mother
roll. **NEEDS A PLANT ANSWER — do not change a master on our own reading of the physics.**

## ⚠️ OPEN — the cap-ply chain cannot physically close (10.8% short)
`CAP 66-MOTHERROLL` NET demand = **90,916 M**, but the slitter consumes 15,738,364 / 154.443 =
**101,904 M**. The calender is planned to make **10.8% less mother roll than the slitter consumes**.
Only 13 of 34 capstrip SKUs explode at the BOM's own 154.44 ratio. Not an inventory effect —
`inventory.csv` has ZERO rows for either code.

---

## 🔴 DEVIATION 5 — `db_loader.py` REPLACED: no DB, and **CTP WORKS IN METRES**

> ### ⚖️ USER'S RULES, verbatim:
> ### *"db_loader.py remove this — we are using all the files from the local folder only"*
> ### *"in ctp use m and m/min only"*

`phases/db_loader.py` is **no longer v6's file.** It is a CTP replacement. It keeps the NAME
only because six BYTE-IDENTICAL phases import it as `from db_loader import load_input`.

### (a) No database
v6's version could read MySQL and carried a **hard-coded production DB URL and password in
plain text**. Gone. No sqlalchemy, no engine, no credentials, no DB writes. `write_to_db` and
`get_engine` survive as explicit NO-OPS only so the phases' optional imports resolve.

### (b) 🔴 NO METRE -> MILLIMETRE CONVERSION. This was a 1000x bug.
v6's `load_wip_by_item` hard-coded **BTP's** unit convention:
```python
_LEN_TO_MM = {"M": 1000.0, "MTR": 1000.0, "CM": 10.0, "MM": 1.0}
qty = qty * factor      # "the BOM/demand explosion denominates them in MILLIMETRES"
```
**True for BTP. False for CTP:**

| | BTP / v6 | CTP |
|---|---|---|
| BOM length unit | **MM** (4,538 rows) | **M** (2,301 rows) |
| routing length rate | **MM/MIN** (4,854) | **M/MIN** (2,279) |

CTP's demand leaves phase1b in **METRES**. Multiplying CTP's metre-denominated inventory by
1000 inflated the WIP **1000x**. MEASURED:

```
BCFT002 : the file says      1,621 M of stock
          phase1c was handed 1,621,353          (x1000)
          demand was            21,800 M

items phase1c believed were FULLY COVERED by WIP : 51 of 51
items ACTUALLY fully covered                     :  1 of 51
```

**The plant had 1,621 metres. The scheduler believed it had 1,621 KILOMETRES**, netted the
demand away, and never produced it. **No error. No warning.**

### CTP is self-consistent in METRES — no conversion is needed ANYWHERE
```
demand     (BOM)      M        phase1b emits M
rate       (routing)  M/MIN    op_duration_min: qty(M) / rate(M/MIN) = minutes    OK
inventory  (WIP)      M        netted against M demand, 1:1                       OK
MPQ floor             M        compared against M lot quantities                  OK
```
v6's `op_duration_min` treats `M/MIN` and `MM/MIN` **identically** (`return (qty/pt)/eff`), so
the arithmetic is unit-agnostic as long as the units AGREE. They do. **DO NOT "fix" CTP by
converting it to MM** — that was my first instinct and it is wrong; the user overruled it.

After the fix: factor **1x**, phase1c sees **exactly** the stock that exists, and length
netting drops from "51 of 51 covered" to the true **1 of 51**. Net demand rose from 272,018
to **279,978 rows** — 7,960 rows of real demand that were being netted away by phantom stock.

---

## 🔴 DEVIATION 4 — phase1b MUST SUM BOM rows, not keep the first (THIS IS A BUG FIX)

> ### ⚖️ THE USER'S RULE — verbatim, and it is absolute:
> ### *"use everything which is given in the bom for 1 sku — we use each and every material for bom, if same or not"*
>
> **For a given SKU, EVERY BOM row's material is used. Nothing is deduplicated, nothing is
> discarded, not even rows that look byte-identical.** If you ever find yourself writing
> `.first()`, `.drop_duplicates()` or "pick the best row" against the BOM, **stop** — you are
> re-introducing this bug.
>
> The ONE exception is v6's original UOM case (the same requirement stated as `1470 MM` AND as
> `1 NOS` — summing there would double-count). **CTP's BOM contains ZERO such rows**, so in
> practice every row is summed. Keep the branch anyway; do not delete it.

**v6 was provisioning ONE belt's rubber for a TWO-belt tyre.** Do not undo this.

v6 keyed BOM edges on `(Parent, child)` and, where several rows differed only by
`grand_parent`, kept the FIRST and DISCARDED the rest. But `grand_parent` is the **branch key**
— it says *which component consumes this slice of a shared material*:

```
grand_parent   Parent       child   child_quantity      grand_parent's ItemType
B1-PBLT071     CWBHTCP100   B186    0.5356 KG           Steel Belt   <- belt ply 1
B2-PBLT071     CWBHTCP100   B186    0.4947 KG           Steel Belt   <- belt ply 2

PBP80          B458         MB440   0.5268 KG           Ply
PBP76          B458         MB440   0.6438 KG           Ply
IL078          B458         MB440   0.3490 KG           Inner Liner
```

**These are different physical places in the tyre, not variants.** The BOM's own green-tyre
level lists `B1-PBLT071` and `B2-PBLT071` as SEPARATE children, **1 NOS each**, on **227 of 228
SKUs**. And v6's own explosion computes `Steel Belt = 2.000/tyre` — so it was contradicting
itself: two belts of steel, one belt of rubber.

### THE BOM PROVES THE RULE ITSELF — this is not a judgement call
```
IDENTITY:   Parent_qty(X)  ==  SUM of child_quantity over EVERY row where child == X
```
Measured on all 10,755 same-unit nodes in CTP's BOM:

| rule | match | violations |
|---|---|---|
| v6's first-row rule | 9,463 | **1,292** |
| **SUM every row** | **10,755** | **0** |

Chemistry corroborates independently: masterbatch / final-compound = **0.925** when summed
(correct — curatives are 3-8% of a compound) vs **0.473** first-row-only (**chemically
impossible**; you cannot cure rubber with more sulphur than rubber). Control group: compounds
the dedup never touched all sit at 0.95-0.99. **The corruption correlates ONLY with the dedup.**

### The fix (phase1b `per_tyre_demand`)
- rows for an edge **disagree on UOM** -> v6's ORIGINAL rule, verbatim: pick the row whose UOM
  matches the routing. (Summing there WOULD double-count: `1470 MM` and `1 NOS` are the same
  requirement written twice.) **CTP has ZERO such rows** — but keep the branch.
- rows **share one UOM** -> **SUM them all.** They are distinct consumers.

### Why MASTER COMPOUND (13.89 kg/tyre) is 1.75x FINAL COMPOUND (7.95) — NOT double-counting
This looks alarming and is not. CTP's BOM has **3,777 MC -> MC edges**: a master batch is
**remilled from another master batch** (`MS1066 -> MS66 -> MS65`), with carbon black, oil and
filler added at each stage. So MC is legitimately counted at EVERY stage of a multi-stage mixing
chain, and its total necessarily exceeds FC. (Consistent with master->master ratios running ~0.57-0.73,
well below the 0.92-0.97 of the final->master step.) MC is skipped by phase2 regardless.

### Effect
`FINAL COMPOUND +9.1%` (7.29 -> 7.95 kg/tyre), `MASTER COMPOUND +12.2%` (skipped by phase2).
**Every physical item UNCHANGED**: Green Tyre 1.0000, Steel Belt 2.0000, Bead 2.0000, Bead Apex
2.0000, Tread/Ply/SideWall/Inner Liner/Calandered Roll all identical. A surgical fix.

### THE GATE — and the trap I fell into building it

⚠️ **MY FIRST GATE WAS HOLLOW. An adversarial audit broke it. Learn from this.**

It checked the **BOM data** against its own identity — and never looked at what
`per_tyre_demand()` actually PRODUCED. The auditor monkey-patched v6's first-row bug back in
and ran it: KG demand silently fell 9.7%, and the gate **printed `10,755/10,755, 0 violations`
and returned 0.** It was a data check wearing a regression guard's uniform.

**A guard that does not observe the thing it guards is worse than no guard — it manufactures
false confidence.**

There are now TWO checks, and they do different jobs:

1. **`DEMAND REGRESSION GATE`** — compares the CODE'S OUTPUT (`per_sku`) against an
   INDEPENDENT re-derivation (`groupby(sku, child).sum()` over every routed BOM row, plain
   pandas, sharing no code path). **Tolerance ZERO.** Any mismatch -> `return 1`, run STOPS.
   Verified by re-introducing v6's bug: it now reports `1,765/1,963 [198 mismatches]` and
   **stops the run**. It also **stops if it cannot run at all** — an unverified demand is not
   allowed to pass silently.
   Clean state: `1,963/1,963 cells match [0 mismatches]`.

2. **`BOM master identity`** — validates the BOM MASTER (`Parent_qty == SUM(child_quantity)`).
   It now **reports what it CANNOT see**, instead of pretending to cover everything:
   `10,755/10,755 checkable [0 violations] (not checkable: 865 nodes with Parent_qty == 0, 816
   with a unit mismatch)`. Those 865 are the zero-demand compound chains — a real data hole the
   old gate was structurally blind to.

### !! This is a bug in v6 ITSELF, not in CTP
v6's own BOM has **7,782** such multi-grand_parent groups. **BTP is under-counting its compound
too.** Raise it with the BTP team.

### What it looked like on the shop floor (why it was never caught)
The final mixers were told to mix ~9% less compound than the plant needs — *permanently and
proportionally*. That does not look like a planning error; it looks like **yield loss** or
"the calender is over-consuming". It gets absorbed by emergency FM batches and cannibalised
compound, and you hunt it as a phantom for months. **The plan was wrong, not the floor.**

---

## ✅ RESOLVED BY USER — the deliberate deviations from v6

The user was shown the conflict (*"use transfer time + efficiency from routing"* vs *"no change
in algorithm"* — **these cannot both hold**) and chose: **use them.** They then also authorised
the changeover matrix: *"yes wire the changeover matrix, we don't have [it] in the btp v6 but we
will use it in the ctp."* So 3 phase files are no longer byte-identical.
**These are the ONLY intended differences. Anything else is a bug.**

| file | status |
|---|---|
| `db_loader.py`, `phase0`, `phase1b`, `phase1_5`, `phase1c`, `phase3`, `phase6` | **IDENTICAL to v6** |
| `phase2_lot_sizing.py` | **MODIFIED** (+26/-2) — reads `efficiency` + `transfer_time_min` |
| `phase4_cpm.py` | **MODIFIED** (+31/-1) — transfer lag in CPM |
| `phase5_forward_placement_v2.py` | **MODIFIED** (+72/-0) — transfer lag + changeover matrix |

### DEVIATION 1 — `efficiency` from the routing
v6 phase2:179-180 hardcoded `eff = 1.0` (`# 100% efficiency override (per user spec)`) and
ignored the column. CTP's routing says **0.96 on all 1,510 routed products**. `eff` **divides**
in `op_duration_min`, so every operation now takes **1/0.96 = +4.17% longer**. NaN-safe: a blank
falls back to 1.0 (never NaN — see the present-but-blank rule above).

### DEVIATION 2 — `transfer_time_min` from the routing
v6 has **ZERO references** to it in all 9 phases. It is a **mandatory lag** between a producer
finishing and its consumer starting — **the same shape as `min_aging`**. So it is **ADDED TO
`min_aging` at the single funnel each phase already routes every gap through**:
- `phase4_cpm.get_min_aging()` → inherited by the backward LFT pass, the forward EST pass, and
  the terminal green-tyre→curing anchor.
- `phase5_v2._ages_ns()` → inherited by every `p_min_ns` placement gap (~:997, ~:1243, ~:1300).
  Applied **after** `AGE_OVERRIDE_H`, so a GT with min=0 and a 90-min transfer gets a **1.5h
  floor** before it may be cured.

Carried down the pipeline as a `transfer_time_h` column on `phase2_lots` — the phases do not
re-read the routing.

⚠️ **NEVER add transfer to `get_max_aging` / `mx`.** `max_aging` is a shelf-life **CEILING**,
not a lag. Adding transfer there would **EXTEND shelf life** — the opposite of the truth.

Observed lags: **90 min × 226 green tyres** (building→curing), 15 min × 226, 10 min × 584
(final mixing), 7 min × 131, 4 min × 113 (master mixing), 0 min × 228.

### DEVIATION 3 — the CTP plant changeover matrix (`jkt_changeover_matrix_combined (1).xlsx`)
**v6 has NO changeover matrix.** Its `compute_changeover_min` (phase5:139-170) derives setup
minutes from machine **NAMES** — `WBC` / `LTBC` / `HTBC` / `FISCHER` / `DUPLEX` / `TRIPLEX`.
**Zero of CTP's 123 numeric machine IDs match any branch**, so under v6's own rule every CTP
machine would fall to a flat `DEFAULT_CHANGEOVER_MIN = 15` (or 2 for mixing). The matrix was
being written to `inputs/` and then **never read**.

**⚠️ THE JOIN IS THE WHOLE PROBLEM.** The matrix is keyed on a machine **LINE NAME**
(`"4 RC Calendar"`, 22 of them, spanning **both plants**); the routing is keyed on a machine
**ID** (`"901"`, `"3409"`). **ZERO string overlap.** No bridge exists in the routing, the BOM,
`MM_O_productionM` (machineName/machineCode), or the changeover workbook (one sheet only).

The bridge is **`machine_to_changeover_line` in `config.yaml`**, built from the user's own
plant machine list (`pcr machines.png`). **It is data, not a guess, and it is editable.**
`adapt_inputs.changeover()` **hard-fails** if it names a line the matrix does not contain.

Result: **167,921 `(line, from_item, to_item)` rules on 11 lines**; 12 routing machine IDs
mapped (`901, 1101, 1001, 1002, 1103, 1104, 801, 601, 2401, 2402, 1201, 201, 202`).
Keying on the line also **resolves** the 23 item pairs that carry different times on different
lines (`EG01→EG02` = 10 min on Cap Ply Cutter, 17 on Edge Gum Calendar, 24 on PCR Roller Head) —
with the line known we take the right one instead of guessing.

**111 machines stay unmapped and fall back to v6's rule — this is correct, not a gap:**
92 curing presses (the pinned echo — changeover is meaningless there), 11 GT-building machines,
6 mixers (dept contains `MIX` → v6 gives 2 min), 2 cap-strip slitters. **The matrix simply has
no line for them.** Building therefore still gets a flat 15 min — if the plant has real building
changeover data, that is the next thing to ask for.

Subtlety worth keeping: the routing runs op **`EDGE GUM` on machine `601`**, and the plant
machine list confirms **601 (Cap Ply Cutter) outputs "Cap ply, Edge gum"**. Consistent — 601
correctly maps to the matrix's `Cap Ply Cutter` line. (The list's `1102 Edge gum calender` does
not appear in the CTP routing at all.)

### Latent, not firing today — but will the moment demand touches them
- **`batch_size` blank on 25 routed_products whose UOM is `SEC`** → `if u=="SEC" and bs>0`
  → `NaN > 0` is False → skips the per-BATCH branch → falls to the per-UNIT branch →
  duration inflated by exactly `batch_size`× (measured: **20× on `1325226716123KRMT0`**).
  Silent, no crash. 0 demand today. **Highest-risk latent item in the set.**
- 13 exact-duplicate BOM lines → `B617` demand doubles on 4 SKUs.
- `child_quantity = 0` rows → `FILLIPER2` and `SWRS30` end up with no producer.
- 4 demand items have no `itemtype_master` row (`CAP 66 - CAPSTRIP`, `CAP 66-MOTHERROLL`,
  `MT1511`, `MT1512`) → `itype=""` → no MPQ floor. This IS v6's documented default path.

### Proven BENIGN (audited — do not spend time here again)
`bom.child_quantity` (the only correctly NaN-guarded reader in the codebase), all of `plan.csv`
(`to_numeric(errors="coerce").fillna(0)`), `inventory.inventory`, `buffer_master` (declared in
config but **never loaded by any phase** — dead file), `routing.operation_seq` (never read).

---

## FIVE THINGS THAT SILENTLY DESTROY A v6 RUN — all checked, all clear

v6's phase5 keys critical behaviour on **exact strings**. A mismatch does not crash; it
produces a plausible, wrong plan. Re-check these after ANY master-data update.

| # | v6 expects | CTP reality | status |
|---|---|---|---|
| 1 | `TERMINAL_DEPT_TOKENS = ("BUILD","TBM","CURING")` — a department containing none of these is an **orphan** and is silently never placed (`cascade_orphans`, phase5_v2:629-659, applied :1907) | CTP departments include `BUILDING` and `CURING` | **SAFE** |
| 2 | `BUILDING_ITYPES = {"GREEN TYRES","CARCASS"}` (phase5_v2:708, matched after `.upper()`) — also the key for `AGE_OVERRIDE_H` (:869) | **CTP's itemtype master types 2,862 codes but NOT ONE green tyre** (0 of 226) | **WAS FATAL — FIXED in `adapt_inputs.itemtype()`** |
| 3 | `phase2_lots.csv` must HAVE the columns `is_belt, campaign_id, wire_type, is_campaign_start, is_campaign_end` (unguarded, phase5_v2:407,513-516) — values may be all-False/empty | v6's own phase2 emits them | **SAFE** (v6's phase2 is unmodified) |
| 4 | `aging_master` is unguarded (phase5_v2:343) | supplied | **SAFE** |
| 5 | `outputs2/WIP_simulation_May2026.csv` — if present, phase5 does a **SECOND** WIP netting on top of phase1c and **double-counts** (phase5_v2:411-482) | CTP never writes that file | **SAFE — never create it** |

### #2 in detail — the one that was broken
The green tyre is identified **deterministically from the routing**, not guessed: it is a
`routed_product` whose `department` is `BUILDING` (226 codes — the same GT-prefixed codes
the BOM uses as `Parent`). `adapt_inputs.itemtype()` types them **`Green Tyres`**, v6's exact
string.

Left unfixed, `lot_item_type` is `""` for every green tyre and v6 silently:
- skips `place_building_campaigns` and sends GTs through the ordinary JIT picker (a
  *different algorithm*),
- never fires `AGE_OVERRIDE_H`, so GT aging becomes `(8 h, 8760 h)` instead of **`(0, 72)`**,
- turns the short-life resync into a no-op.

The plan would still "succeed" — and be nonsense. **v6 never canonicalises item types
(`build_itype_map`, phase2:126-128 reads master rows only), so the master must be right.**

`CARCASS` is irrelevant: PCR builds in one stage. CTP has **0 carcass lots**.

---

## DATA RESHAPES IN `adapt_inputs.py` (the ONLY place CTP differs)

| # | Reshape | Why |
|---|---|---|
| 1 | `MIN/BATCH` → `SEC/BATCH`, `proc_time × 60` | v6's `op_duration_min` (phase2:196-213) has **no `MIN/BATCH` branch**; an unmatched UOM falls through to `qty * pt` (a 690 kg batch at 15 min/batch → 10,350 min instead of 15.6). **72% of CTP's routing is `MIN/BATCH`** (10,599 of 14,693 rows); v6's TBR routing uses `SEC/BATCH`. Same rule, converted unit — v6's `SEC/BATCH` branch then yields exactly the intended minutes. |
| 2 | Curing xlsx → v6 `plan.csv` | The CTP export has a title banner + summary line above the header, so the header is not on row 0. Found by probing for `SKUCode/StartTime/Machine`, not by a hard-coded skiprows. |
| 3 | `MOQ (3).xlsx` → v6 `mpq.csv` | v6 wants `Minimum/Maximum Run Qty` + `Fraction Allowed`. Max written blank (CTP has none); `Fraction Allowed` written `NO` explicitly so the behaviour is visible rather than implied. |
| 4 | `opening_wip.csv` → v6 `inventory.csv` | Column names only. |
| 5 | `planning_max_aging_h` (config) → `planning_max_aging.csv` | v6 reads this as a **master file** (phase4:340-347), not config. |
| 6 | changeover matrix → `changeover_matrix.csv` | CTP-only. See above. |
| 7 | **type the 226 green tyres as `Green Tyres`** | CTP's itemtype master does not type them at all. Identified from the routing (`department == BUILDING`), not guessed. Without this the whole plan is silently wrong — see the hazard table above. |

BOM, routing, itemtype and aging masters **already carry v6's exact column names** — they pass
through untouched.

---

## WHAT v6 DOES WHEN CTP'S DATA IS ABSENT (v6's own graceful fallbacks — not changes)

| missing input | v6's behaviour |
|---|---|
| `mg_preference.csv` | phase1a not run (MG excluded by user instruction) |
| `belt_wire_mapping.csv` | `belt_to_wire = {}` → `size_wire_campaigns_per_wave` never fires → every belt lot goes through the ordinary wave-aware sizer |
| `building_cycle_times.csv` | `machine_cycle_sec = {}` → `dur_m_ns = dur_ns` (the routing duration) |
| `building_changeover.csv` | falls back to `BUILDING_CO_SAME_MIN = 40` / `DIFF = 60` |

---

## v6 QUIRKS — port them, do not "fix" them

1. **Six different aging maps, four different defaults.** A code missing from the aging master
   gets `(0.0, 72.0)` in phase2, `(8, 40)` in phase4, `(8, 8760)` in phase5, `72` in phase1c.
   That is drift, not design — but it **is** v6, so it stays.
2. **`_wave_anchor` assumes 3-day waves after the balance pass has split them.**
   `T0 + (wi-1) × 3 days` (phase5_v2:931), but a post-split wave is **not** 3 days wide. Every
   split pushes later waves' anchors past their true start. Real v6 behaviour.
3. **`SUB_WAVE_BUCKET_H_MEDIUM` (24 h), `SUB_WAVE_SAFETY_H` (8 h), `MIXING_ITYPES`** are
   **defined and never referenced** in v6's phase2. There is no 24 h bucket path and no safety
   margin. Do not implement them.
4. **`N_SUB_MAX_DEFAULT = 6`, `N_SUB_MAX_MHE = 20`** — the surrounding comments say 40. The
   comments are stale; the values are 6 and 20.
5. **v6 never reads `buffer_master`** — the file is declared in its config and never loaded.
6. **v6 skips MASTER COMPOUND entirely** (phase2:928-931) — assumed always on hand, never
   produced. CTP's 4 master mixers therefore do not appear in the schedule.
7. **v6's phase0 builds nothing.** It is a skippable report; no phase reads its output. Every
   lookup is rebuilt independently inside phases 1c/2/3/4/5.

---

## RUNNING

```
python adapt_inputs.py      # CTP masters -> inputs/*.csv in v6's schema
python run_pipeline.py      # v6's phases, unmodified
```

Phase order (v6's, minus phase1a):
```
phase0 -> phase1b -> phase1_5 -> phase1c -> phase2 -> phase3 -> phase4 -> phase5 -> phase6
```
