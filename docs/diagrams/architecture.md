# Whole system architecture

Website on GitHub Pages → Supabase Auth → Supabase Edge Function → Tamily-back. Status in a
Supabase table; assets and outputs in Supabase Storage. Kaggle makes music only; Gemini is the only LLM.

```mermaid
flowchart LR
  subgraph FRONT["Tamily-Front · GitHub Pages"]
    WEB["Website<br/>edit · Create · progress<br/>download · delete"]
  end
  subgraph SB["Supabase · mznilrbfkcvarvxmewst"]
    direction TB
    AUTH["Auth<br/>owner only"] --> EDGE["Edge Function<br/>GitHub token · Gemini key"]
    STATUS[("Status table<br/>RLS owner only")]
    STORE[("Storage · private bucket<br/>music · short.mp4 · upload.txt")]
  end
  subgraph BACK["Tamily-back · private repo"]
    direction TB
    CFG["config/<br/>content · styles · errors<br/>history.json"] -- "pinned SHA" --> RUN["Actions run<br/>concurrency lock"]
    RUN --> AGENT["LangGraph agent<br/>Director → … → Publish<br/>FFmpeg background"]
  end
  subgraph EXT["Free external services"]
    direction TB
    GEM["Gemini API"]
    KAG["Kaggle T4 notebook<br/>ACE-Step 1.5 · music only"]
  end

  WEB --> AUTH
  EDGE -- "Save = commit · Create = dispatch" --> CFG
  EDGE -- "signed URL · delete" --> STORE
  EDGE -- "Draft with Gemini" --> GEM
  AGENT -- "Director · upload text" --> GEM
  AGENT <-- "job.json → music + manifest" --> KAG
  AGENT <-- "music cache · Publish outputs" --> STORE
  AGENT -- "append history.json" --> CFG
  AGENT -. "status events" .-> STATUS
  KAG -. "status events" .-> STATUS
  STATUS -. "poll 5 s" .-> WEB

  classDef web fill:#eeeeee,stroke:#666,color:#222
  classDef sb fill:#e3f4ea,stroke:#2f855a,color:#173d2a
  classDef gh fill:#ecebfb,stroke:#5a52c7,color:#2a2566
  classDef ext fill:#fbefe6,stroke:#b4532a,color:#5a2410
  class WEB web
  class AUTH,EDGE,STATUS,STORE sb
  class CFG,RUN,AGENT gh
  class KAG,GEM ext
```
