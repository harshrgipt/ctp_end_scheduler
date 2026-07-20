"""co_time.py -- changeover TIME, not just count. Same-inch 40 min vs diff-inch 60 min:
a constant COUNT can still hide a rise in TIME if more switches are different-size."""
import sys
import pandas as pd
R = "outputs2/"
sch = pd.read_csv(R + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])
b = sch[sch["department"].astype(str).str.upper().str.contains("BUILD")].copy()
b = b.sort_values(["machine", "scheduled_start"])
# idle time between consecutive lots on a machine = changeover + waiting-for-material
tot_gap = 0.0
runs = 0
for m, g in b.groupby("machine"):
    prev = None
    for r in g.itertuples():
        if prev is not None and r.item != prev[0]:
            runs += 1
        if prev is not None:
            tot_gap += max(0.0, (r.scheduled_start - prev[1]).total_seconds() / 60)
        prev = (r.item, r.scheduled_finish)
print(f"{sys.argv[1] if len(sys.argv)>1 else '':8s} "
      f"code-switches {runs:4d} | total inter-lot idle+CO {tot_gap/60:8.1f} h | "
      f"building span {(b['scheduled_finish'].max()-b['scheduled_start'].min()).total_seconds()/3600:6.1f} h | "
      f"last build finish {b['scheduled_finish'].max()}")
# distinct machines each item runs on
mp = b.groupby("item")["machine"].nunique()
print(f"         items {len(mp)} | on >1 machine {int((mp>1).sum())} | "
      f"max machines for one item {int(mp.max())} | mean {mp.mean():.2f}")
