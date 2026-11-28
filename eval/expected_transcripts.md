# Expected checklist answers for Reonic's 3 example transcripts (hand-labelled, draft)

These are the answers we expect from the **transcript alone** (no photos). Use them as the first 3 eval cases.
Labelled by reading the transcripts on Sat 28 Nov; **a teammate should double-check before we trust the scores.**

How to read the table:
- **t=** is the `timeSeconds` of the segment that holds the evidence. Segments have no ids, so we use the index or the time.
- **TRAP** marks a case where a naive pipeline gets it wrong.
- **Status values:** `filled`, `missing` (not in the conversation), `needs_human` (genuinely ambiguous).
- Photo slots and signatures are left out here. Signatures are never filled.

Speaker 1 is always the consultant. Speakers 2 and 3 are household members. Speaker 4 in transcript 2 is a customer in a reference video, not the household: **TRAP**, so ignore that speaker.

---

## Transcript 1: "First appointment - heat pump and PV" (Becker, detached house from the 1950s)

| Item | Expected | Evidence / note |
|---|---|---|
| Desired system size in kWp | 10-15 kWp | t=1290 (10.8 kWp planned), t=1304 "Ten, eleven is plenty" |
| Smart energy management? | Yes | t=1356–1365 energy manager: "That makes sense". **TRAP:** they reject the *dynamic tariff* (t=197–212), not energy management |
| When should the project be carried out? | In 4-6 months | **TRAP:** t=55 "as soon as possible" is overridden by t=1610 "four, five, six months from now" |
| Competing offer received? | No (`needs_human`) | **TRAP:** t=1512, the brother's offer belongs to someone else; t=1595 they *will* get more offers |
| Other customer wishes | Battery wanted (10 kWh), backup power important, no dynamic tariff, no wallbox or EV, keep the gas cooker | t=1342, 1352, 212, 1372–1378, 609 |
| Is the building listed? | — `missing` | not discussed |
| Ownership | Owner and primary residence | t=378 "when we bought the place", they live there |
| Can scaffolding be put up? | Yes | t=984–1007 along the eaves; 1.50 m between wall and hedge; paved terrace |
| More information about the building | Built 1958/59; 3 floors + basement; formerly a three-family house, now one house; walls not insulated; roof insulated | t=302, 342, 716 |
| Roof pitch | 28° | **TRAP:** t=1158 "about twenty-five" is corrected at t=1164 by the drone: 28° |
| Tile type | Frankfurt pan tile | **TRAP:** homeowner says beaver tail (t=1169), consultant corrects (t=1174). Conflict *inside* the transcript |
| Meter cabinet replacement | Yes | t=792 "this whole cabinet has to go", old fuses, no room |
| Meter cabinet number | — `missing` | the meter numbers given are not the cabinet number |
| How is hot water supplied? | Hot water storage tank **and** Instantaneous water heater | t=564 160 L tank; t=571 attic electric instantaneous heater |
| Is there a solar thermal system? | No | **TRAP:** t=119 homeowner *wanted* solar thermal and was talked out of it |
| More information about the hot water | 160 L tank heated by the gas boiler, runs out with guests; separate instantaneous heater in the attic shower; new hybrid tank planned | t=564–612 |
| Narrowest/lowest passage | Door 72 cm wide × 192 cm high (stairs 85 cm wide) | t=484, 494 |
| Anything else noticeable (boiler room) | Ceiling 2.02 m, so a special low tank is needed (+€715); Vaillant 2004, 24 kW; gas line stays for the cooker | t=516–532, 551, 613 |
| Distance to neighbouring buildings | 10-20 m | t=952 "about fourteen metres" (paced) |
| More information about the outdoor area | Unit on the ground where the rhubarb is; small foundation; level ground; about 7 m of pipe included (+€100 net per extra metre) | t=867–922, 659 |
| Customer's date of birth | 17 March 1966 (the wife, Speaker 3, who holds the electricity contract) | **TRAP:** t=1712 the husband starts, the wife takes over (t=1718) |
| Reduced grid fees (§14a) | Module 1 | t=849 |
| Connection to the control box | — `missing` | not discussed |
| Existing PV system | No | **TRAP:** t=1316–1331 he has 17 + 83 kWp *at the company*, nothing at home (t=1326) |
| Meter number | 1ESY1161204937 | t=756 (spoken digit by digit, so it has to be normalised) |
| Meter location | Hallway, under the basement stairs | t=672 |
| If meters are merged: both numbers | 1ESY1161204937 and 1EMH0015882306 | t=756, 780 |
| Property type | Single-family house | t=724 (formerly a three-family house) |
| Meters need merging? | Yes | t=747 |
| Meter change needed? | Yes | t=797, a two-way meter once the PV is on |
| HP block: Apply for a meter? | No | t=853 "no separate meter for the heat pump" |
| (Photo evidence) Meter 1.8.0 reading | 37906 | t=762 |

## Transcript 2: "First appointment - PV, battery and heat pump" (Fischer, house from 1920 renovated in 2000)

| Item | Expected | Evidence / note |
|---|---|---|
| Desired system size in kWp | As much as possible | **TRAP:** t=319 "ten kilowatt peak" changes to t=1466 18 kWp; the wife says "the whole roof" (t=450, 1485) |
| Smart energy management? | Yes | t=1513 "One system, one app" |
| When should the project be carried out? | In 2-3 months | **TRAP:** t=1674 "as soon as possible" is overridden by t=1687 "two, three months" |
| Competing offer received? | — `missing` | not discussed |
| Other customer wishes | 2×15 kWh battery (30 kWh); 11 kW wallbox; backup power; dynamic tariff; everything done in one go; solar balcony railing on hold; asked for air conditioning (not offered) | t=1436, 1508, 1520, 760, 1696, 1538–1565, 1568 |
| Is the building listed? | No | t=72 |
| Ownership | Owner and primary residence | t=148 they have lived there since 2000 |
| Can scaffolding be put up? | Yes | t=519–532, the pavement in front (2 m) and the paving in front of the balcony |
| More information about the building | Built 1920 with 1940s extension, gutted 1999/2000; in practice 3 units but officially one house; 1.6 m overhang on the garden side; windy; snow guards and roof steps must be moved | t=82–112, 115–143, 331, 554 |
| Roof pitch | About 40° on the main roof; the dormers are flatter | t=351 (homeowner's estimate, not measured) |
| Tile type | Frankfurt pan tile | **TRAP:** the dormers have beaver tails (t=355–360); the main roof is Frankfurt pans. Note both |
| Meter cabinet replacement | No | t=653–662, built in 2000 with a free meter space |
| Meter cabinet number | — `missing` | |
| How is hot water supplied? | Hot water storage tank | t=870, 300 L solar tank plus 200 L in the boiler |
| Is there a solar thermal system? | Yes | t=59 9 m², on the west face, 2 collectors broken, to be removed |
| More information about the hot water | 300 L solar tank under the stairs plus the boiler's 200 L; new 300 L tank and 80 L buffer planned; family worried about the 330 L bathtub | t=870–897 |
| Narrowest/lowest passage | 76 cm clear width × 185 cm (vault at the bottom of the stairs) | **TRAP:** t=935 "eighty" corrected at t=942 to 76 clear |
| Anything else noticeable (boiler room) | Low-temperature oil boiler, 1997, 35 kW; about 3,500 L of oil left in the tank room; the battery goes in the tank room; chimney stays (for a future wood stove); pipes run along the ceiling and the customer opens the drywall; 2 weeks' notice needed | t=819–835, 853, 917, 957, 992–1044 |
| Distance to neighbouring buildings | 5-10 m | **TRAP:** the homeowner guesses 10–12 m (t=1157); the measurement is 7.40 m (t=1177) |
| More information about the outdoor area | Along the garage wall on a concrete plinth; brought in through the garage (side passage 60 cm, unit 56 cm deep); rats, so a metal duct; pipes run high; future concrete balcony; a boundary wall up to 1.75 m is possible | t=1128–1221 |
| Customer's date of birth | — `missing` | t=1703–1713, to be sent on a form |
| Reduced grid fees (§14a) | Module 1 | t=785 |
| Connection to the control box | — `needs_human` | t=787, the electrician decides on site |
| Existing PV system | Yes | **TRAP:** the wife says "No, nothing" (t=477); the husband corrects her: a balcony kit (t=481) |
| Details of the existing system | 2×400 W modules, 800 W micro-inverter (brand unknown), installed 2024 | t=492–508 |
| Meter number | 1ESY1161842907 | t=691 |
| Meter location | Basement, in the middle, next to the boiler room | t=632–636 |
| If meters are merged: both numbers | 1ESY1161842907 and 1EBZ0104472318 | t=691, 711 |
| Property type | Single-family house (`needs_human`: in practice 3 units) | t=130–143 |
| Meters need merging? | Yes | t=679 |
| Meter change needed? | Yes | t=737, smart meter |
| HP block: Apply for a meter? | No | t=757–785 |
| (Photo evidence) 1.8.0 / 2.8.0 | 61874 / 112 kWh | t=707, 725 |

## Transcript 3: "First appointment - replacing oil heating with a heat pump" (Hoffmann, mid-terrace house from 1980)

| Item | Expected | Evidence / note |
|---|---|---|
| **Whole PV block** | Mostly `missing`. PV is postponed (t=311 "maybe next year, maybe not at all") | **TRAP:** don't invent PV wishes. Ideally the copilot suggests marking the PV block not applicable |
| Desired system size in kWp | — `missing` | |
| Smart energy management? | — `missing` | |
| When should the project be carried out? | `needs_human` (installation offered for end of August, customer undecided) | t=83, 1620–1703 |
| Competing offer received? | No (`needs_human`) | t=1512, the *neighbour* has an offer; he'll talk to him |
| Ownership | Owner and primary residence | t=1340 "we moved in when it was built" |
| Can scaffolding be put up? | Yes | t=1201, front garden and patio, used for the roof |
| Roof pitch | 35° | **TRAP:** t=1189 "forty degrees, I think" is corrected at t=1750 from the roofer's invoice: 35° |
| Tile type | Pantile | t=1195 "Clay. Pantiles, the red ones." |
| Meter cabinet replacement | Not sure | t=707, the electrician has to check |
| How is hot water supplied? | Hot water storage tank **and** Instantaneous water heater | t=493 300 L tank; t=887 electric heater under the attic washbasin |
| Is there a solar thermal system? | Yes | t=182, 3 flat collectors, new last year (t=1174) |
| More information about the hot water | 300 L tank with two coils plus a solar station; circulation pump on a timer; integrating the solar is possible (about +€2,000) but not recommended | t=493–512, 262–273 |
| Narrowest/lowest passage | Beam on the stairs 185 cm high; boiler-room door 71 × 198 cm | **TRAP:** the homeowner says "about eighty" (t=397); measured 71 (t=415) |
| Anything else noticeable (boiler room) | Viessmann Vitola 200, 2005, 22 kW (oversized); 3×1,000 L plastic oil tanks; past groundwater problems, now drainage and a pump shaft; ceiling 2.15 m; an existing 10 cm wall opening | t=482, 515, 626–641, 665, 570 |
| Distance to neighbouring buildings | < 5 m | **TRAP:** the homeowner guesses 6 m (t=1070); measured 3.60 m (t=1084) |
| More information about the outdoor area | Front of the house, under the kitchen window; 1.10 m from the drainage shaft (R290 needs at least 1 m); condensate seeps away under the overhang; concrete slab with separate footings | t=961, 1015–1050, 1100–1123 |
| HP grid: Customer's date of birth | 11 February 1946 | t=1562 |
| HP grid: Reduced grid fees (§14a) | Module 1 | t=1582–1600, inferred from "no second meter" |
| HP grid: Connection to the control box | EEBUS (digital) | t=1600 |
| HP grid: Meter number | 1ITR0057214869 | t=752 |
| HP grid: Meter location | Hallway by the stairs (`conflict`: "cellar hallway" at t=1565) | t=670 vs t=1565 |
| HP grid: Apply for a meter? | No | t=1596 "Forget it. Keep it simple." |
| PV grid: Existing PV system | No | solar thermal only. **TRAP:** "solar module on the roof" (t=148) means solar thermal |
| PV grid: Property type | `needs_human` (mid-terrace, t=1316, isn't an option; closest is single-family) | |
| (Photo evidence) Meter 1.8.0 | 48213 (Ferraris disc meter) | t=752 |

---

## What these transcripts tell us about the pipeline

1. **Later statements override earlier ones,** and the consultant's measurement beats the homeowner's guess. This happens in every transcript: pitch, distance, door width, timeline. The transcript reader must keep *all* candidate facts with times, and the resolver must apply "latest measured > latest stated > earlier".
2. **Who said it matters.** We need a speaker-role step: consultant, household member, or other (the video in transcript 2). Speaker labels are just "Speaker N".
3. **Numbers are spoken.** Meter numbers come digit by digit ("one E S Y, one one six one…"), so normalise them in code and check them against the meter-number format.
4. **Most of the transcript is noise:** coffee, lizards, rhubarb, politics. Send the model only the relevant segments for each checklist segment (retrieval by topic), not all 1,700 seconds.
5. **The checklist repeats itself:** date of birth, §14a, control box, meter number and meter location appear in both "Step 1" blocks. Fill each once, then mirror it to the other.
