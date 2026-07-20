# Mixer routing audit — for plant engineering team

**Date:** Jun 14, 2026  
**Author:** Scheduling team (Algo8 / Anthropic)  
**Status:** Action requested — please review and respond per compound

---

## The finding

The scheduling engine traces the **first Building lot for June 1 curing** to its critical-path predecessor and finds the gate is Master Mixing on mixer **0205**.

| Building lot | LFT (needed by) | Actually scheduled |
|---|---|---|
| CAR13080R12UXPC1TL_L0001 | May 31 23:09 | **Jun 11 22:49** (12 days late) |

The chain backward from this Building lot:

```
Building     CAR13080R12UXPC1TL  on TBM 7802     Jun 11 22:49
   ↑ waits for
Extruder     SSW13080R12UXPC1    on Dual         Jun 11 20:44   (90 min)
   ↑ waits for (2 h aging)
Final Mix    JT444               on mixer 0203   Jun 11 16:37   (130 min)
   ↑ waits for (4 h aging)
Master Mix   MT3704              on mixer 0205   Jun 11 13:26   (475 min)
   ↑ queued behind 150+ other compounds on the same mixer since May 29 T0
```

Master Mixing **starts at T0 (May 29 07:00)**, but mixer 0205 is given 29 different compound items to process, and MT3704 doesn't get its turn until June 11.

---

## Why this looks wrong vs the running plant

The plant produces ~24,000 tyres/day; the June plan (693,364 tyres) is one month of work. But the routing master, as read by the engine, says:

| Department | Mixers in routing | Compound items routed to that dept | Work in Jun plan | Capacity in plan window |
|---|---|---|---|---|
| Master Mixing | 5 (`0201`,`0202`,`0204`,`0205`,`0201/04/05 AUTO-CHEMICAL`) | 25+ master compounds | ~5,400 h | 3,600 h |
| Final Mixing  | 3 (`0202`,`0203`,etc) | 20+ final compounds | ~4,300 h | 2,160 h |

**Aggregate demand exceeds aggregate capacity by 50-99 %.** The plant either has more mixers than the routing master describes, or the same physical mixer is being used in ways the routing doesn't record (different chemical heads, different dump trough, alternate cycle times).

---

## Per-mixer load skew (the smoking gun)

From the actual schedule run — total work hours each Mixing-dept machine carries:

| Mixer | Lots assigned | Distinct items | Total work (h) over Jun plan |
|---|---|---|---|
| **0205** | 544 | 29 | **1,163 h** ← bottleneck |
| 0201 | 404 | 21 | 709 h |
| 0204 | 755 | 40 | 348 h |
| 0202 | 61 | 15 | 17 h |
| 0203 | 50 | 1 | 8 h |

Mixer 0205 is carrying **162× more work than 0203**. This is not how a balanced plant runs. Either:
- The routing data assigns far more SKUs to 0205 than physically reasonable, **or**
- Some items currently flagged as 0205-only could also run on 0204/0201/0202/0203 but are not listed as alternates.

There are also four rows in routing for "AUTO CHEMICAL" variants (`0201 AUTO CHECMICAL`, `0202 AUTO CHECMICAL`, etc.) that **never get used in the schedule** — possibly because they are not listed as alternates for the items that need them, or because the algorithm treats them as separate machines.

---

## The 14,884-row single-mixer issue

Across the Mixing department, **14,884 of 17,578 routing rows assign a compound to exactly ONE mixer.** Only 2,694 rows allow 2+ mixers. This is what's forcing the queue — there's no degree of freedom for the scheduler to spread load.

Compare to other departments where multi-machine eligibility is the norm:
- Building MGs: 19 / 94 SKUs single-MG
- Extruders: 215 / 353 SideWall rows single-extruder

Mixing is at the extreme end: ~85 % single-machine.

---

## Top 25 compounds the team should review

Each of these compounds in the June plan needs at least 40 h of mixer time, and is currently locked to one mixer. **Please confirm for each whether at least one alternate mixer could carry it.**

| # | Compound | Operation | Routing says mixer(s) | Lots | Work (h) | Alternate mixer the plant could allow? |
|---|---|---|---|---|---|---|
| 1 | MT3704 | Master Mixing | 0205 | 25 | 168 | |
| 2 | MR156 | Master Mixing | 0205 | 25 | 165 | |
| 3 | MT2003 | Master Mixing | 0205 | 24 | 145 | |
| 4 | MR157 | Master Mixing | 0205 | 23 | 143 | |
| 5 | JT444 | Final Mixing | 0202, 0203 | 60 | 133 | (already 2) |
| 6 | MT3702 | Master Mixing | 0201 | 20 | 108 | |
| 7 | T4004 | Final Mixing | 0202, 0203 | 60 | 100 | |
| 8 | JT434 | Final Mixing | 0202, 0203 | 60 | 97 | |
| 9 | R158 | Final Mixing | 0202 | 60 | 90 | |
| 10 | MT1596 | Master Mixing | 0201 | 12 | 81 | |
| 11 | XMT2003 | Master Mixing | 0205 | 18 | 79 | |
| 12 | T542 | Final Mixing | 0202, 0203 | 60 | 79 | |
| 13 | MT7232 | Master Mixing | 0205 | 59 | 66 | |
| 14 | ML406 | Master Mixing | 0201 | 60 | 64 | |
| 15 | XMT1597 | Master Mixing | 0201 | 12 | 56 | |
| 16 | MS146 | Master Mixing | 0205 | 18 | 55 | |
| 17 | MT6580 | Master Mixing | 0205 | 12 | 53 | |
| 18 | MT3708 | Master Mixing | 0201 | 18 | 53 | |
| 19 | MT658 | Master Mixing | 0205 | 12 | 53 | |
| 20 | MB349 | Master Mixing | 0201 | 18 | 53 | |
| 21 | MB614 | Master Mixing | 0201 | 18 | 47 | |
| 22 | MT321 | Master Mixing | 0204 | 18 | 46 | |
| 23 | B350 | Final Mixing | 0202, 0203 | 60 | 45 | |
| 24 | XMB349 | Master Mixing | 0201 | 18 | 43 | |
| 25 | ML405 | Master Mixing | 0201 | 60 | 42 | |

The full audit list (142 compounds, sorted by Jun work hours) is in `MIXER_AUDIT_for_plant.csv` alongside this document.

---

## Suggested questions for the plant team

For each MT/MR/XMT/MB master compound and each JT/T/B/R final compound on the list:

1. Can mixer **0202** physically run this compound? (mixer is currently almost idle in the plan)
2. Can mixer **0203** physically run this compound? (also nearly idle)
3. Are the "AUTO CHEMICAL" variants (0201/0202/0204/0205 AUTO CHEMICAL) separate physical mixers or modes of the same mixer? If the same mixer, the routing should not double-count them; if separate, they should be listed as alternates for the relevant compounds.
4. Does the plant in practice use mixers 0207, 0208, 0209, or similar that aren't listed in routing at all?
5. For multi-tank compounds (MT3704, MR156, MT2003, MR157 — the top four), is a parallel mixer line ever used to make the same compound concurrently? If so, the routing should list those as alternates.

---

## What will change in the schedule when this is corrected

A back-of-envelope test: if we simply add 0204 as a 2nd alternate to the **top 10 single-mixer compounds** (the ones with > 50 h of June work each), Mixing total capacity rises from 3,600 h to ~5,300 h — enough to fit the 5,400 h of demand. That alone should:

- Pull Mixing finish from **Jul 21 → ~Jul 5**.
- Pull Final Mixing finish from **Jul 21 → ~Jul 7**.
- Pull first Building start from **Jun 11 → ~Jun 1-2** (right at T0).
- Pull last Building finish from **Jul 29 → ~Jul 10**.
- Likely fit the schedule entirely inside the Jul 1 plan window or within 5 days of it.

We'll re-run the scheduler with whatever routing additions the plant team confirms and produce the updated horizon.

---

## Files

- `MIXER_AUDIT_for_plant.csv` — full 142-compound audit list with current routing + scheduled mixer + lot count + Jun plan hours.
- This document.

Please return the CSV with the "alternate mixer(s)" column populated for as many compounds as can be physically validated. We'll re-run end-to-end on the corrected routing.
