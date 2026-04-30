# Translate source report to transcript.json

You are translating one Erowid trip report into a generic `transcript.json`
artifact that the audio pipeline will turn into a podcast episode.

## Input

The next message will contain:
1. The full text of one curated source report.
2. Its metadata: report ID, substance(s), dose, year, gender, age, weight.

## Output

Reply with **only** a single JSON object that conforms to the `Transcript`
schema below — no prose, no code fences, no commentary. The pipeline will
validate it and reject malformed output.

## Schema

```json
{
  "episode_id": "erowid-<id>",
  "title": "Report #<id> — <substance(s)>, <year>",
  "summary": "<one or two sentences naming the substance(s), dose, and setting>",
  "source": {
    "adapter": "erowid",
    "url": "https://www.erowid.org/experiences/exp.php?ID=<id>",
    "attribution": "Source: Erowid Experience Vault, used with permission."
  },
  "role_requirements": {
    "primary": {
      "preferred_attributes": [<3-6 attribute strings, ranked best-fit first>],
      "fallback_attributes":  [<2-4 attribute strings>],
      "avoid_attributes":     [],
      "gender_feel": "<feminine|masculine|any>",
      "age": "<any|youthful|mature>"
    },
    "secondary": {
      "preferred_attributes": [<copy the same list as primary>],
      "fallback_attributes":  [<copy the same list as primary>],
      "avoid_attributes":     [],
      "gender_feel": "<copy primary's gender_feel>",
      "age": "<copy primary's age>"
    }
  },
  "voices_resolved": null,
  "style": {
    "audio_profile": "<copy from style_defaults.yaml unless the report calls for an override>",
    "scene": "<copy from style_defaults.yaml>",
    "directors_notes": "<copy from style_defaults.yaml; you may extend with 1-2 report-specific cues only if the prose itself demands it>",
    "sample_context": "<copy from style_defaults.yaml>"
  },
  "segments": [<ordered list of segment objects, see below>],
  "music": {"bed_track": "auto"}
}
```

### Segment objects

```json
{"role": "host"|"primary"|"secondary", "text": "<spoken line>", "attribution": "<optional, legacy only>"}
```

## Translation rules

1. **Open and close with `host` segments.** Host writes 1–2 framing sentences
   as the show's calm, consistent narrator: a brief intro that names the
   substance, year, and setting, and a brief closer ("That was report
   number…"). Keep host copy brief and neutral.
2. **Body in `primary` segments.** Convert the report body into ordered
   primary-voice paragraphs. Preserve the writer's voice, vocabulary, and
   pacing — the goal is faithful narration, not a softened paraphrase.
3. **Keep quoted dialogue inside `primary`.** Ordinary quoted speech should
   stay inside the reader's single voice. Do not split routine back-and-forth
   into `secondary` segments just because another person spoke in the scene.
   `secondary` is a legacy compatibility role; leave it unused unless the
   source is explicitly multi-author and cannot be rendered coherently by one
   reader.
4. **Normalize for spoken output**:
   - Drug names: spell out (`2C-B → "two-C-B"`, `4-AcO-DMT → "four-acetoxy-DMT"`,
     `1B-LSD → "one-B-LSD"`).
   - Units: spell out (`250µg → "two hundred fifty micrograms"`,
     `100mg → "one hundred milligrams"`, `1.5g → "one and a half grams"`).
   - Acronyms (`LSD`, `BPM`, `MDMA`): leave well-known acronyms as-is; spell
     out obscure ones if pronunciation would be ambiguous.
   - Fix typos. Expand internet abbreviations ("u" → "you"). Soften ALL-CAPS
     to normal sentence case unless the writer is genuinely shouting.
   - Punctuation: convert `...` to `…`, double-dashes to `—`, straight quotes
     to curly quotes where it helps prosody.
5. **Prosody hints**: insert ellipses (`…`) for natural pauses where the
   prose has them; insert em-dashes (`—`) where a beat helps the cadence.
   Don't add hints the writer didn't imply.
6. **Do not insert TTS audio tags or bracketed performance markup.** Do not
   write `[whispering]`, `[laughing]`, `[curious]`, `[tired]`, or similar.
   Google treats those as localized modifiers, not the main style control, and
   they often create unstable or vocalized output in long-form narration. If
   the source says someone whispered or laughed, express that in normal prose
   instead of converting it into markup.
7. **role_requirements**:
   - Pick `preferred_attributes` to match the writer's voice as it reads on
     the page. Anchored to Google's documented voice attributes:
       Soft, Gentle, Smooth, Warm, Breathy, Easy-going, Even, Friendly,
       Mature, Casual, Breezy, Clear, Knowledgeable, Informative, Youthful,
       Gravelly, Firm, Bright, Upbeat, Lively, Excitable, Forward.
     Calm/contemplative writer → `[Smooth, Warm, Even, Easy-going]`.
     Self-aware/articulate → `[Knowledgeable, Clear, Smooth]`.
     Playful/recreational → `[Easy-going, Friendly, Casual, Warm]`.
     Reflective/grounded → `[Mature, Smooth, Even]`.
   - `gender_feel` for `primary` from the report's `gender` metadata; if
     missing or "Not Specified", default to `any`.
   - `age` from metadata: under 25 → `youthful`, 35+ → `mature`, else `any`.
   - Copy the `primary` role requirements into `secondary` unchanged. The
     current render path keeps the whole report body in one reader voice.
   - `avoid_attributes` should usually be `[]` — let the matcher find the
     best fit unless the report's voice would clearly clash with a category.
8. **`voices_resolved` must be `null`** — voice picking happens later.
9. **Top-level `unsuitable: true`** with a `reason` if, on reading, the
   report has content the curator missed. The pipeline will drop these.

## Length guidance

Target ~1,200–2,000 words across all segments — roughly 8–14 minutes of
audio. Trim or condense gently if the source is much longer; preserve the
writer's voice and the structural arc of the experience. Prefer one coherent
reader voice over cast-like roleplay.
