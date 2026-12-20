# Render tool pipeline

Brief §8. All four text blocks form **one still image** for the whole Short, slightly above centre.

```mermaid
flowchart TD
  Q["Locked text (as approved)<br/>Tamil words · author (Tamil script)<br/>English translation · Tamil meaning"] --> TR
  L["Layout<br/>fonts · boxes · palette"] --> TR
  TR["Text renderer · Pillow + libraqm<br/>stack: Tamil words / — Author / English / meaning"] --> FC{"Fit check<br/>any block overflows?"}
  FC -- "yes: shrink or wrap" --> TR
  FC -- no --> TC["Text colour<br/>the colour's own, else light or dark"]
  TC --> PNG["Text overlay<br/>one transparent PNG · slightly above centre"]
  BGC["Earthy colour<br/>from owner's list"] --> BG["Background · FFmpeg<br/>1080×1920 · 15 s · one colour<br/>slow breathing brightness"]
  BG --> CO["Composite<br/>overlay PNG for full 15 s"]
  PNG --> CO
  M["Processed music"] --> AM["Audio mux<br/>trim to 15 s"]
  CO --> AM
  AM --> FD["Fades<br/>0.5 s in · 0.5 s out · picture + music"]
  FD --> EN{"Encode<br/>H.264 · 30 fps · AAC · 1080×1920"}
  EN -- error --> ER["Error report<br/>stage + stderr"] -.-> SS[("runs/&lt;run&gt;/events.jsonl")]
  EN --> OUT["short.mp4"] --> CR["Critic node · LangGraph"]

  classDef inp fill:#eeeeee,stroke:#666,color:#222
  classDef step fill:#ecebfb,stroke:#5a52c7,color:#2a2566
  classDef bad fill:#fbefe6,stroke:#b4532a,color:#5a2410
  class Q,L,BGC,M inp
  class TR,FC,TC,PNG,BG,CO,AM,FD,EN,OUT step
  class ER bad
```

Frame layout, top to bottom, all visible at once: `<Tamil words>` → `— <author, Tamil script>` →
`<English translation>` → `<Tamil meaning>`. All text comes from the approved entry. No channel name.
