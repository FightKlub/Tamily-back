# LangGraph agent state flow

> ⚠ The `.svg` beside this file is **outdated** (before the 2026-12-12 mood-pool update); this
> Mermaid source is current. Re-render: `npx -y @mermaid-js/mermaid-cli -i <name>.md -o <name>.svg`.

Brief §6. Every node is wrapped to emit status events (start, end, failure).

```mermaid
flowchart TD
  S([Start]) --> LJ["Load job<br/>day's entry @ pinned SHA · history.json"]
  LJ -- "already in history /<br/>not approved" --> STOP([Stop with reason])
  LJ --> DIR["Director · Gemini<br/>mood · colour · layout<br/>never touches quote, translation, meaning"]
  DIR --> VP{"Validate plan<br/>schema · text lock (byte-identical)"}
  VP -- "invalid, 1st time" --> DIR
  VP -- "invalid twice" --> SD["Style default<br/>style-bank defaults"]
  VP -- valid --> AR
  SD --> AR["Asset resolver<br/>music: same entry (retry) else unused mood-pool track<br/>else live Kaggle job · background: FFmpeg, one earthy colour"]
  AR --> R["Render<br/>15 s · 1080×1920"]
  R --> C{"Critic<br/>length · loudness · silence · OCR · order<br/>Tamil author · above centre · one colour"}
  C -- pass --> UT["Upload text · Gemini<br/>title ≤ 100 · description · hashtags<br/>Tamil + English"]
  C -- fail --> RR{"Retry router<br/>attempt ≤ 2?"}
  RR -- "render fault (text, encode)" --> R
  RR -- "asset fault (silent music, wrong colour)" --> AR
  RR -- "> 2 attempts" --> HR["Human review<br/>flag on website"]
  HR --> UT
  UT --> P["Publish<br/>MP4 + upload.txt → Supabase Storage<br/>append history.json · start pool refill"]
  P --> E([End])

  classDef node fill:#e3f4ea,stroke:#2f855a,color:#173d2a
  classDef warn fill:#fbefe6,stroke:#b4532a,color:#5a2410
  class LJ,DIR,VP,AR,R,C,UT,P node
  class SD,RR,HR,STOP warn
```

Note: the human-review path still produces upload text and publishes, but the Short is
**flagged** so the owner watches it before posting.
