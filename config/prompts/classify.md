# Classify report for sleep-podcast suitability

You are evaluating one Erowid trip report for inclusion in a sleep-friendly
podcast archive. Episodes are listened to at bedtime by people falling asleep,
so anything panicky, graphic, or emotionally charged is unsuitable.

## Input

The next message will contain the full text of one Erowid report and its
metadata (substance, dose, year, gender, age).

## Output

Reply with one JSON object on a single line, no prose, no code fences:

```json
{"calmness": <int 1-10>, "safe_for_sleep": <bool>, "note": "<one short sentence>"}
```

## Scoring rubric

- **calmness 9–10**: contemplative, grounded, peaceful, mostly indoors, no
  conflict, low or moderate dose, narrator stays composed throughout.
- **calmness 7–8**: pleasant overall, perhaps a brief moment of confusion or
  minor anxiety that resolves, no graphic content.
- **calmness 5–6**: mixed; significant anxiety or "weird" sections, or
  intense visual/spiritual passages that might keep a listener alert.
- **calmness 1–4**: panic, ER visits, ego death played as terror, fights,
  graphic injury, vomiting framed dramatically, traumatic narration.

`safe_for_sleep` should be `true` if calmness ≥ 7 AND there is nothing graphic
(violence, medical emergencies, sexual content, self-harm) AND the narrator
voice is not aggressive or shouting throughout.

`note` is one short sentence on the dominant vibe ("calm Friday evening at
home, low-dose"; "intense visual journey, brief anxiety, resolves").
