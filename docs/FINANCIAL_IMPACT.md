# Financial & Efficiency Impact

This document compares the time, cost, and operational efficiency of a traditional manual site visit against **Remote Site Check** (our voice-guided homeowner copilot with back-office triage).

All numbers are audited from Reonic's public data, Reonic's hackathon dataset, German solar and heat-pump industry benchmarks (2025–2026), and our own evaluation runs. Every table includes a **Conservative–High error margin** so the claims hold up even under pessimistic assumptions.

---

## Summary (Base Case)

| Metric | Today (Manual Visit) | Remote Site Check (Ours) | Change | Conservative–High Range |
|---|---:|---:|---:|---|
| **Installer time per home** | 164.0 min (2.73 h) | **40.2 min (0.67 h)** | **−123.8 min (−75.5%)** | −56.9% to −86.2% |
| **Direct cost per home** | €190.40 | **€47.45** | **−€142.95 (−75.1%)** | −56.3% to −85.7% |
| **Total cost incl. install-day risk** | €242.40 | **€57.20** | **−€185.20 (−76.4%)** | −57.0% to −86.5% |
| **Site-Check Effectiveness (ISCE)** | 16.0% | **50.3%** | **3.14×** | 2.58× to 3.75× |
| **Mid-size installer (60 homes/mo)** | €174.5k/yr spent | **€41.2k/yr spent** | **€133.3k/yr saved** | €60.0k to €262.9k/yr |

On the **70% of homes approved remotely** (directly or after a short call), the installer never leaves the office: **0 min driving, 0 min on-site, 12–24 min total**. On the remaining **30% of flagged or complex homes**, the installer dispatches a targeted physical visit.

---

## What Reonic Publishes vs. Industry Benchmarks

We keep Reonic's own facts separate from external German market numbers:

- **Reonic published figures:** In its *Resoco* customer story, Reonic reports saving **10 hours per person per week** across sales, planning, and operations, and reducing multi-variant quote creation to **10–15 minutes**. Public 2025–2026 milestones put Reonic's customer base at **1,000+ DACH installers** and **4,500+ companies globally**.
- **What Reonic does not publish:** Reonic does not publish a single official average site-visit duration in its public materials or in [CONTEXT.md](./CONTEXT.md). It states the core constraint directly: installer capacity is the bottleneck, and every hour spent on paperwork or a second visit is an hour not spent installing.
- **Reonic hackathon dataset:** The three provided site-visit transcripts ([eval/expected_transcripts.md](../eval/expected_transcripts.md)) average **~29 minutes** of recorded conversation alone (~80% small talk, ~25 homeowner guesses that turn out wrong). The example checklist has **51 fillable items** (18 radio, 3 checkbox, 14 freetext, and 16 image items across **18 photo slots**).
- **German market benchmarks:** Used for travel time, on-site survey time, hourly labor cost, vehicle cost per km, revisit rates, and aborted installation costs (listed in full below).

---

## Input Assumptions & Sources

Each assumption has three values: **Conservative** (worst case for our solution), **Base Case** (defensible midpoint), and **High-Impact** (rural routes, longer surveys, higher wages).

| Parameter | Conservative | Base Case | High-Impact | Source & Reasoning |
|---|---:|---:|---:|---|
| **Round-trip drive time** | 35 min | **50 min** | 70 min | German regional installer average is 30–90 min round trip (25 min each way for Base). |
| **Round-trip distance** | 30 km | **40 km** | 55 km | Matches 50 min at ~48 km/h mixed urban/suburban driving. |
| **Fleet cost per km** | €0.45/km | **€0.55/km** | €0.70/km | ADAC Autokosten 2025/2026 full TCO (fuel, depreciation, maintenance, insurance): €0.42–€0.55/km for mid-size cars, €0.55–€0.75/km+ for service vans. |
| **On-site visit time** | 45 min | **60 min** | 90 min | German PV/heat-pump technical survey (*Vor-Ort-Termin*) takes 60–150 min. Reonic's transcripts alone average 29 min of talk before adding roof/exterior inspection, measurements, and arrival. |
| **Back-office checklist & photo sorting** | 25 min | **35 min** | 45 min | Sorting 15–25 photos into 18 slots and filling 35 data fields by hand after returning to the office. |
| **Second visit (*Nachbesichtigung*) rate** | 15% | **20%** | 25% | Industry range for complex PV/HP retrofits is 15–30% (missing/blurry photos, unmeasured doors, old meter cabinets). Revisit = drive + 30m site + 15m update (95 min Base). |
| **Internal loaded labor rate** | €55/hr | **€60/hr** | €75/hr | German Elektro/SHK external billing rates (*Stundenverrechnungssatz*, ZVSHK) are €65–€110/hr. We use conservative internal full cost (*Selbstkosten*) of €60/hr instead of external billing rates. |
| **Install-day surprise / abort (*Fehlfahrt*)** | 5% × €500 | **8% × €650** | 10% × €800 | Aborted install day costs €400–€900 in wasted call-out and 2-person crew standby (before €1,500–€3,500 surprise meter cabinet disputes). Tracked separately from Direct Cost. |
| **Our triage split (Approve / Call / Visit)** | 35 / 20 / 45% | **50 / 20 / 30%** | 60 / 20 / 20% | Based on our 6 simulated homeowner runs ([eval/results/latest.json](../eval/results/latest.json)): 3 Approve (50%), 1 Call (17%), 2 Visit (33%). |
| **Our AI & API cost per check** | €1.00 | **€0.50** | €0.30 | Audited from our stack: Gradium STT+TTS (~2,400 credits w/ cached scripts ≈ €0.10), Gemini Flash Vision/Extract/Judge (~60k in / 10k out tokens ≈ €0.05–€0.25), Tavily/ClickHouse/SMS (~€0.15). |

---

## Time Comparison

### 1. Single-Home Outcomes (What Happens on One Job)

When a homeowner completes the voice check cleanly, the installer stays in the office. Travel and on-site time are zero.

| Single-Home Outcome | Share of Homes | Travel | On-Site | Office / Call | Total Installer Time | Saved vs. 164 min |
|---|---:|---:|---:|---:|---:|---:|
| **Approve Remotely** | 50% | 0 min | 0 min | 12 min | **12.0 min** | **−152.0 min (−92.7%)** |
| **Approve After Short Call** | 20% | 0 min | 0 min | 24 min | **24.0 min** | **−140.0 min (−85.4%)** |
| **Escalated Physical Visit** | 30% | 50 min | 40 min | 5 min | **95.0 min** *(97.9 w/ 3% revisit)* | **−66.1 min (−40.3%)** |

Even when a physical visit is needed, it is shorter than today because the homeowner already submitted photos and basic answers, and the consultant knows the exact risk flags before leaving.

### 2. Portfolio Average Across All Homes (Base Case + Error Margins)

We also show **Consultant Fallback (Mode 1)** — what happens if an installer still chooses to visit 100% of homes and only uses our copilot on-site for voice capture, photo quality checks, and auto-filling.

| Time Component (Installer Min / Home) | Today (Manual) | Consultant Fallback (100% Visits) | **Remote Site Check (Ours)** | **Ours Saved vs. Today** |
|---|---:|---:|---:|---:|
| **Travel (to home + back)** *(incl. revisits)* | 60.0 min | 52.0 min | **15.5 min** | **−44.6 min (−74.3%)** |
| **On-site at homeowner's house** *(incl. revisits)* | 66.0 min | 51.2 min | **12.3 min** | **−53.7 min (−81.4%)** |
| **Office checklist / review / call** | 38.0 min | 5.6 min | **12.4 min** | **−25.6 min (−67.4%)** |
| **Total Installer Time (Base Case)** | **164.0 min (2.73 h)** | **108.8 min (1.81 h)** | **40.2 min (0.67 h)** | **−123.8 min (−75.5%)** |
| **Throughput Multiplier** | 1.00× | 1.51× | **4.08×** | **+308% capacity** |
| **Error Margin Band (Conservative – High)** | *115.5 – 235.0 min* | *86.5 – 148.6 min* | ***32.5 – 49.8 min*** | ***−65.7 to −202.5 min (−56.9% to −86.2%)*** |

**Why travel and on-site are not 0 in the portfolio table:** `70%` of homes have `0 min` travel and `0 min` on-site, while the `30%` flagged for a physical visit (plus a 3% follow-up rate on those visits = `0.9%` overall) average out to `0.309 × 50 min = 15.5 min` travel and `12.3 min` on-site across the full pipeline.

---

## Cost & Savings Comparison (Per Home)

### Exact Base Case Math

- **Today (Manual):**
  - Time = `145 min first visit + (0.20 × 95 min revisit) = 164.0 min`
  - Labor = `(164 / 60) × €60 = €164.00`
  - Fleet = `1.20 visits × 40 km × €0.55/km = €26.40`
  - Direct cost = **`€190.40`** · Install-day risk (`8% × €650`) = `€52.00` · Total = **`€242.40`**
- **Remote Site Check (Ours):**
  - Overall visits per home = `0.30 × 1.03 = 0.309` (a **74.3% reduction** in truck rolls)
  - Time = `15.45m travel + 12.27m site + 12.435m office/call = 40.16 min` (`40.2 min`)
  - Labor = `(40.155 / 60) × €60 = €40.16`
  - Fleet = `0.309 × 40 km × €0.55/km = €6.80`
  - AI & APIs = `€0.50`
  - Direct cost = **`€47.45`** *(unrounded sum `47.453`)* · Install-day risk (`1.5% × €650`) = `€9.75` · Total = **`€57.20`**

### Cost Comparison Table

| Cost Component (€ per Home) | Today (Manual) | Consultant Fallback (100% Visits) | **Remote Site Check (Ours)** | **Ours: Clean Remote Home** *(Approve / Call)* | **Ours Portfolio Savings** |
|---|---:|---:|---:|---:|---:|
| **Installer Labor (€60/hr)** | €164.00 | €108.80 | **€40.16** | €12.00 – €24.00 | −€123.84 |
| **Vehicle / Fleet (€0.55/km)** | €26.40 | €22.88 | **€6.80** | €0.00 | −€19.60 |
| **AI & APIs** | €0.00 | €0.50 | **€0.50** | €0.50 | +€0.50 |
| **Direct Cost (Base Case)** | **€190.40** | **€132.18** | **€47.45** | **€12.50 – €24.50** | **€142.95 (−75.1%)** |
| **Install-Day Surprise Risk** | €52.00 *(8%)* | €13.00 *(2%)* | **€9.75** *(1.5%)* | €9.75 | −€42.25 |
| **Total Risk-Adjusted Cost (Base)** | **€242.40** | **€145.18** | **€57.20** | **€22.25 – €34.25** | **€185.20 (−76.4%)** |
| **Return on €0.50 AI Spend** | — | 194× | **370×** | — | €0.50 saves €185.20 |
| **Error Margin — Direct Cost** | *€121.40 – €341.88* | *€94.47 – €225.71* | ***€47.45 – €53.01*** | *€12.50 – €26.67* | ***€68.39 – €293.12 (−56.3% to −85.7%)*** |
| **Error Margin — Total Cost** | *€146.40 – €421.88* | *€104.47 – €237.71* | ***€56.75 – €63.01*** | *€20.80 – €36.67* | ***€83.39 – €365.12 (−57.0% to −86.5%)*** |

---

## Efficiency Formulas

Speed alone is the wrong metric for energy installations. A fast but sloppy check causes a missed meter cabinet or asbestos roof on installation day. We measure efficiency with three formulas that combine **time, first-pass completion, data quality, and cost**.

### 1. Installer Site-Check Effectiveness (ISCE)

Modeled after industrial OEE (*Overall Equipment Effectiveness*), scored from `0%` to `100%`:

```text
ISCE = Time Utilization × First-Pass Yield × Evidence Accuracy
     = (T_value_add / T_total) × (1 - Revisit_Rate) × Quality_Score
```

- **Time Utilization (`T_value_add / T_total`):** Share of installer time spent on actual technical review or inspection, excluding driving, small talk, and manual typing.
- **First-Pass Yield (`1 - Revisit_Rate`):** Share of checks finished without a second trip.
- **Evidence Accuracy (`Quality_Score`):** Checklist completeness and critical hazard catch rate (~82% manual vs. ~95% with AI evidence checks and human review; our eval reached 100% flag recall).

### 2. Verified Homes per Installer-Hour (Capacity Efficiency)

```text
Verified Homes / Hour = (Quality_Score × First-Pass Yield) / Total_Installer_Hours
```

### 3. Cost per Verified First-Pass Home (Economic Efficiency)

```text
Cost per Verified Home = Total_Cost / (Quality_Score × First-Pass Yield)
```

### Efficiency Scoreboard

| Efficiency Metric | Today (Manual) | Consultant Fallback | **Remote Site Check (Ours)** | **Improvement (Base)** | **Error Margin Band (Low – High)** |
|---|---:|---:|---:|---:|---|
| **ISCE Score** | 16.0% | 37.7% | **50.3%** | **3.14×** | **2.58× – 3.75×** *(Ours: 48.0% – 51.5%)* |
| **Verified Homes / Installer-Hr** | 0.24 | 0.50 | **1.41** | **5.88×** | **2.89× – 11.80×** *(Ours: 1.10 – 1.77 / hr)* |
| **Cost / Verified First-Pass Home** | €369.51 | €159.19 | **€60.76** | **−83.6% (6.1× cheaper)** | **−65.8% to −91.6%** *(Ours: €59.36 – €69.31)* |

---

## Annual Company & Ecosystem Savings

### Per Installer Company (Remote Site Check, 1 FTE = 1,760 Productive Hours/Year)

| Installer Size | Volume | Hours Freed / Yr *(Base [Low – High])* | FTEs Freed | Direct Savings / Yr *(Base [Low – High])* | Total Savings / Yr *(Base [Low – High])* |
|---|---|---:|---:|---:|---:|
| **Small Installer** | 20 checks/mo (240/yr) | **495 h** *[263 – 810]* | 0.28 | **€34.3k** *[€16.4k – €70.3k]* | **€44.4k** *[€20.0k – €87.6k]* |
| **Mid-Size Installer** | 60 checks/mo (720/yr) | **1,486 h** *[789 – 2,430]* | 0.84 | **€102.9k** *[€49.2k – €211.0k]* | **€133.3k** *[€60.0k – €262.9k]* |
| **Regional Leader** | 150 checks/mo (1,800/yr) | **3,715 h** *[1,972 – 6,076]* | 2.11 | **€257.3k** *[€123.1k – €527.6k]* | **€333.4k** *[€150.1k – €657.2k]* |

**Extra installation capacity:** According to ZVSHK and Fraunhofer ISE, a typical German residential heat-pump installation takes roughly **110 technician hours** (and residential PV ~40 hours). Freeing **1,486 hours/year** at a mid-size installer opens enough skilled capacity for roughly **13 extra heat pump installations** or **35 extra PV installations per year** without hiring another person.

### Across Reonic's Customer Base (Assuming 25 Checks/Month Average)

- **1,000 DACH installers (300,000 checks/yr):** **€55.6M/yr** total savings, **619,000 installer hours freed**, and **10.7M km** of driving avoided (~1,711 tCO₂ at 160 g/km).
- **4,500 global installers (1,350,000 checks/yr):** **€250.0M/yr** total savings, **2.79M installer hours freed**, and **48.1M km** of driving avoided (~7,698 tCO₂).

---

## Handling Tough Questions

1. **"What if baseline visits are shorter, wages are lower, and 45% of homes still need a physical visit?"**
   That is our exact **Conservative (Low)** scenario (45m on-site, 35m drive, €55/hr, €0.45/km, 45% physical visits, €1.00 AI cost). Even then, Remote Site Check cuts time by **56.9%**, cuts total cost by **57.0% (€83.39/home)**, delivers **83× ROI** on AI cost, and saves a mid-size installer **€60,044/year**.
2. **"Installers will not skip visits on older or risky houses."**
   They do not have to. Our model sends a human out on **30% of homes** (up to 45% in the Conservative bound) whenever the copilot flags possible asbestos, an unclear old meter cabinet, or conflicting evidence. Installers skip visits only on clean, verified homes.
3. **"What if an installer insists on visiting 100% of homes anyway?"**
   In **Consultant Fallback** mode (0% visits skipped), the same pipeline still saves **55.2 min/home (−33.7%)** and **€97.22/home (−40.1%)** by removing manual checklist entry, cutting second visits from 20% to 4%, and catching hazards on-site.
