# Site Visit Copilot Â· Reonic track Â· Big Berlin Hack 2026

> Read the one-pager first. This file has the details you'll need once you start building.

---

## 1. TL;DR

Before an installer can design a solar, battery or heat pump system for a home, someone visits the home. During that visit they take photos and talk to the homeowner. Afterwards they fill out a **checklist** in Reonic: roof, meter cabinet, heating, where a heat pump could go, what the customer wants, and so on.

Filling out that checklist by hand is slow, and important things get missed: an outdated meter cabinet, an asbestos roof, a photo nobody took.

**Your job:** build a copilot that takes the **photos** and the **conversation transcript** from a site visit and **fills out the checklist automatically**. It should show where each answer comes from, sort the photos into the right places, and flag what's missing, contradictory or easy to overlook.

---

## 2. Glossary

| Term | Meaning |
|---|---|
| **Installer** | A company that sells, plans and installs energy systems. Reonicâ€™s customers. |
| **Consultant** | The person from the installer who visits the home, often a sales rep or technician. |
| **Planner** | The person who designs the system and writes the offer, usually in the office. |
| **Homeowner** | The installerâ€™s end customer. |
| **Checklist** | The form an installer fills out about a home in Reonic. Every installer builds their own checklists from the same building blocks (see section 5). |
| **Meeting transcript** | Text of the conversation between consultant and homeowner during the visit, split into segments with speaker and timestamp. |
| **Evidence** | The photo or transcript segment an answer is based on. |

---

## 3. Why it matters

- **Installer capacity is the bottleneck** of the energy transition, not demand. Every hour spent on paperwork or a second visit is an hour not spent installing.
- **Missed details are expensive.** An outdated meter cabinet or an asbestos roof discovered on installation day means extra cost, delays and an unhappy customer.
- **Expert knowledge doesnâ€™t scale.** Experienced consultants know what to photograph and what to look for. New ones donâ€™t yet.

---

## 4. What you get

```
reonic-challenge/
  CONTEXT.md                  this file
  checklist/
    schema.json               the building blocks every checklist is made of
    examples/                 example checklists built from these blocks (empty templates)
  images/                     ~40 AI-generated example photos from site visits
  transcripts/                example meeting transcripts (consultant â†” homeowner)
```

- **Checklist schema and examples:** what a checklist looks like and what your pipeline must fill out.
- **Example photos:** AI-generated, covering typical things a consultant photographs: roofs, roof tiles, meter cabinets, meters, house connection boxes, heating systems, heat pump locations, wall openings. They include variants (old vs. new), hidden or missing details and bad photos. File names describe what is in each photo.
- **Example transcripts:** realistic but fictional conversations in Reonicâ€™s transcript format.

Everything is in **English** and **fictional**. The photos and transcripts are **not linked to each other**: they show you what the data looks like, but they donâ€™t form complete site visits.

### Why no real data?
GDPR. Real site visit photos and conversations contain personal data, so we canâ€™t share them.

### So how do I test?
**Generate your own test cases.** Use an LLM and an image model to build a few complete, fictional site visits where *you* decide the right answers in advance: photos plus a transcript plus the filled checklist you expect. Then check whether your pipeline gets there. Teams that do this well will stand out (see section 9).

---

## 5. The checklist

### Structure
A checklist is a tree:

```
Checklist
 â””â”€ Block          e.g. "PV", "Heat pump"
     â””â”€ Segment    e.g. "PV: Roof planning", "PV: Meter cabinet"
         â””â”€ Item   a single question or field
```

Some blocks or items only appear under certain conditions, e.g. heat pump questions only if a heat pump is relevant. `schema.json` defines the details.

### Building blocks (item types)

| Type | What it is | What your pipeline does |
|---|---|---|
| `Title` | Heading for structure | Nothing |
| `Description` | Hint text for the consultant | Nothing (but useful context) |
| `Radio` | Single choice from fixed options | Pick one option, or leave it empty if unknown |
| `Checkbox` | Multiple choice from fixed options | Pick all options that apply |
| `Freetext` | Free text | Write a short answer |
| `Image` | Photo upload slot | Assign the matching photos |
| `Signature` | Signature by a person | Leave empty. A human signs. |

### Example items from the example checklist

| Segment | Item | Type | Options |
|---|---|---|---|
| PV: Roof planning | Roof tile type | Radio | Beaver tail, flat tile, hollow pan tile, Frankfurt pan tile, other |
| PV: Roof planning | Photos of the roof surfaces | Image | |
| PV: Meter cabinet | Meter cabinet replacement needed? | Radio | Yes, no, not sure |
| PV: Building & scaffolding | Can scaffolding be set up? | Radio | Yes, no |
| Heat pump: Outdoor area | Distance of the heat pump location to neighbouring buildings | Radio | >50 m, 20â€“50 m, 10â€“20 m, 5â€“10 m, <5 m |
| Heat pump: Basics | How is hot water supplied? | Checkbox | Hot water tank, instantaneous water heater |
| PV: Basic customer info | When should the project be implemented? | Radio | ASAP, in 2â€“3 months, â€¦ |

Note how the fields split naturally:
- **From photos:** roof tile type, meter cabinet replacement, scaffolding, heat pump location.
- **From the conversation:** customer wishes, timeline, ownership, listed-building status, hot water setup.

A good pipeline uses both and notices when they **disagree**.

---

## 6. The task

### Input (per site visit)
- **Photos:** unsorted, any angle, any quality
- **Meeting transcript** of the conversation, and optionally a **voice note** the consultant records on site (see stretch goals)
- **The checklist** to fill out

### Output
The filled checklist. For every item:
- **Value:** the selected option(s), text, or assigned photos
- **Status:** filled, missing, conflict or needs human
- **Evidence:** which photo or transcript segment the answer comes from
- **Confidence** (recommended)

Plus a short list of **flags**: things the planner must know, e.g. â€œmeter cabinet likely needs replacementâ€ or â€œpossible asbestos roofâ€.

### Suggested output format (not mandatory)

```json
{
  "items": {
    "roof_tile_type": {
      "value": "Frankfurt pan tile",
      "status": "filled",
      "confidence": 0.9,
      "evidence": [{"type": "photo", "file": "05_roof_tiles_frankfurt_pan.jpg"}]
    },
    "photos_meter_cabinet": {
      "value": ["13_meter_cabinet_old.jpg"],
      "status": "filled"
    },
    "photo_house_connection_box": {
      "value": [],
      "status": "missing",
      "note": "No photo of the house connection box. Ask the consultant or homeowner for one."
    },
    "hot_water_supply": {
      "value": ["Hot water tank"],
      "status": "conflict",
      "evidence": [
        {"type": "transcript", "segment": 14, "quote": "we just have a small heater under the sink"},
        {"type": "photo", "file": "23_gas_boiler_with_tank.jpg"}
      ],
      "note": "Homeowner mentions an instantaneous heater, but the photo shows a tank."
    }
  },
  "flags": [
    {"level": "high", "text": "Old meter cabinet with screw fuses: replacement likely needed."}
  ]
}
```

---

## 7. Goals

### Minimum
1. **Fill out the example checklist** from photos and a transcript: choice fields, free text, and photos sorted into the right image slots.
2. **Show the evidence** for every answer.
3. **Flag gaps and conflicts:** missing photos, missing information, photo vs. conversation disagreements, and things a consultant might overlook (outdated meter cabinet, asbestos).
4. **Let the user refine it:** correct a field or add a photo, and the checklist updates.

### Stretch goals
- **Photo quality check:** detect blurry photos, reflections or fingers in the frame. The example checklist even has an item for this.
- **Voice notes on site:** a simple feature where the consultant records short notes during the visit, transcribed with speech-to-text. You can turn our transcripts into audio with text-to-speech, or record your own.
- **More sources:** other communication with the homeowner, such as emails, can fill fields the visit didnâ€™t cover. No example data is provided, so generate your own.
- **Ask for whatâ€™s missing:** send the homeowner a message or call asking for the missing photo or answer.
- **Any checklist:** make your pipeline work for other checklists built from the same blocks, not just the example.

---

## 8. Domain tips

General rules of thumb. Ask the Reonic experts on site for details.

- **Meter cabinet:** old cabinets (wooden board, screw-in fuses, no free meter space) often have to be replaced before PV or a heat pump can be connected. This is one of the most expensive surprises.
- **House connection box and main fuse:** a heat pump plus a wallbox draw a lot of current. The main fuse rating matters, and itâ€™s often behind a closed cover.
- **Roof tiles:** the tile type decides the mounting system and cost. **Old corrugated fibre cement roofs may contain asbestos.** Always flag them.
- **Roof obstacles:** chimneys, skylights, dormers and satellite dishes reduce usable roof area and cause shading.
- **Existing systems:** existing PV, solar thermal collectors or a wallbox change the plan.
- **Heat pump outdoor unit:** needs space and enough distance to neighbours because of noise.
- **Hot water:** without a hot water tank (combi boiler, instantaneous heater), a heat pump usually needs a new tank.
- **Access:** narrow doors or steep stairs can make it impossible to bring a heat pump indoor unit in.
- **Photo vs. conversation:** homeownersâ€™ statements are often rough or wrong. A photo usually beats a spoken guess, but a photo can also be misleading or show only part of the picture.

---

## 9. How we judge

There is no hidden test set. We judge what we see.

| Criterion | What we look at |
|---|---|
| **Technical depth** | How is your pipeline built? A thoughtful design (e.g. separate steps for sorting photos, extracting facts, cross-checking sources, grounding answers in evidence) beats one giant prompt. How did you test it, e.g. with your own generated test cases? |
| **User fit** | Does it work for the consultant and the planner? Can they see where answers come from, correct them, and trust the result? |
| **Business impact** | Is the value clear, e.g. time saved per visit, fewer second visits, fewer surprises on installation day? |
| **Execution and demo** | Does it work end to end? Are the results visibly right, e.g. does it spot the asbestos roof and the old meter cabinet? |

### The 5-minute demo we want to see
1. **A visit happens:** photos and a transcript or voice note go in.
2. **The checklist fills itself:** answers with evidence, photos in the right slots.
3. **Gaps and conflicts:** something is missing or contradictory, the system flags it, the user fixes it, the checklist updates.
4. **How you know it works:** your own test cases, edge cases, and where it still fails.

---

## 10. Partner tech that fits

| Partner | What it does | Use it for |
|---|---|---|
| **Google DeepMind (Gemini)** | Multimodal models | Reading photos, sorting them, cross-checking with the transcript; generating test images |
| **Gradium** | Real-time voice AI | Voice notes on site (speech-to-text), turning transcripts into audio (text-to-speech) |
| **Vonage** | Calls, SMS, messaging | Asking the homeowner for a missing photo or answer |
| **Tavily** | Web search for agents | Looking up rules, e.g. grid operator requirements or asbestos guidance |
| **ClickHouse** | Fast analytics database | Storing checklists, evidence and test results |
| **Aikido** | Security scanning | Shipping code that handles customer data safely |

You donâ€™t have to use any of them, but they fit this challenge well.

---

## 11. Timing and submission

- **Build:** Saturday 28 November, 11:00 â†’ **Sunday 29 November 2026, 14:00** (submission deadline)
- **Finalist pitches:** Sunday 15:30
- **Submit:**
  1. A working demo that runs end to end, ideally with a short recording as a fallback
  2. Your code (e.g. a GitHub link) with a README on setup, pipeline design and known limitations
  3. A short pitch deck: problem, solution, how you tested it, value for installers

---

## 12. Rules and FAQ

- **Use the provided data only for this hackathon.**
- **Any approach is fine:** your own models, APIs, open-source tools.
- **Donâ€™t over-invest in infrastructure.** A simple solution that runs beats a complex one that doesnâ€™t.
- **Can we generate our own photos and transcripts?** Yes, please do. Thatâ€™s how you build test cases.
- **Can we use public images?** Only if youâ€™re allowed to. Mention it in your README.
- **Stuck on the domain?** Ask a Reonic expert. Thatâ€™s what weâ€™re there for.
