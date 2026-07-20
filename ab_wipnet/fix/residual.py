"""residual.py -- after time-phasing, WHERE is the remaining press starvation?
If it is all in the first ~2 days, it is the plant's cold-start pipeline fill and
phase5's building assignment cannot touch it."""
import pandas as pd, numpy as np
R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")
cure = pd.read_csv(R + "phase6_curing_revision_updated.csv", parse_dates=["startTime", "endTime"])
cure["pressNo"] = cure["pressNo"].astype(str)
gaps = []
for pn, g in cure.groupby("pressNo"):
    g = g.sort_values("startTime"); prev = None
    for r in g.itertuples():
        if prev is not None and r.startTime > prev:
            gaps.append({"press": pn, "gap_h": (r.startTime - prev).total_seconds()/3600,
                         "from": prev})
        prev = max(prev, r.endTime) if prev is not None else r.endTime
G = pd.DataFrame(gaps)
CUT = H0 + pd.Timedelta(days=3)
early = G[G["from"] < CUT]; late = G[G["from"] >= CUT]
print(f"TOTAL press idle {G['gap_h'].sum():8.1f} h in {len(G)} gaps")
print(f"  COLD START (gap begins before 4 Jun 07:00): {early['gap_h'].sum():8.1f} h "
      f"in {len(early)} gaps   <- pipeline fill, upstream of the building ASSIGNMENT")
print(f"  STEADY STATE (gap begins after):             {late['gap_h'].sum():8.1f} h "
      f"in {len(late)} gaps")
print()
# the makespan-binding press
w = cure.groupby("pressNo").apply(lambda x: (x["endTime"]-x["startTime"]).dt.total_seconds().sum()/3600, include_groups=False)
e = cure.groupby("pressNo")["endTime"].max()
eh = (e - H0).dt.total_seconds()/3600
top = eh.idxmax()
print(f"MAKESPAN-BINDING PRESS = {top}")
print(f"  its curing WORK      : {w[top]:.1f} h   <- IRREDUCIBLE, phase5 cannot shrink this")
print(f"  its total starvation : {eh[top]-w[top]:.1f} h")
gt = G[G["press"] == top].sort_values("gap_h", ascending=False)
print(f"  its gaps: cold-start {gt[gt['from']<CUT]['gap_h'].sum():.1f} h | "
      f"steady {gt[gt['from']>=CUT]['gap_h'].sum():.1f} h")
print(f"  ENDS at {eh[top]:.1f} h = {eh[top]/24:.2f} d")
print()
print(f"MAX PRESS WORK over all presses = {w.max():.1f} h = {w.max()/24:.2f} d")
print(f"   ^^ HARD FLOOR. No building schedule can beat it: press {w.idxmax()} must")
print(f"      physically run that many hours, and it starts at t0.")
print(f"ACHIEVED makespan = {eh.max():.1f} h = {eh.max()/24:.2f} d")
print(f"GAP TO FLOOR = {eh.max()-w.max():.1f} h = {(eh.max()-w.max())/24:.2f} d")
