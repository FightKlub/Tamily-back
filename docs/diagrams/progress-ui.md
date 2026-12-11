# Generation progress panel (website)

Brief §9. The website polls the Supabase status table every 5 s. Statuses: done, running,
fallback, failed, stalled (no heartbeat for 3 min), waiting.

```mermaid
flowchart TB
  subgraph RUN["Run header"]
    H["Run #42 · 15 Dec · quote (Tamil)<br/>state badge · progress bar · stage X of Y · elapsed"]
  end
  subgraph PLAN["Plan · LangGraph"]
    P1["Load job"] --- P2["Director"] --- P3["Validate plan"]
  end
  subgraph ASSETS["Assets · Kaggle + FFmpeg"]
    A1["GPU check"] --- A2["Music gen"] --- A3["Audio FX"] --- A4["Validate music"] --- A5["Background"]
  end
  subgraph BUILD["Build · LangGraph"]
    B1["Render"] --- B2["Critic"] --- B3["Upload text"] --- B4["Publish"]
  end
  subgraph PROB["Problem card (failed or fallback stage)"]
    PC["where · error · likely cause · action taken · suggested fix<br/>(cause + fix from errors.yaml; unknown → log tail)"]
    PB["View log · Edit styles · Retry stage"]
  end
  subgraph DONE["Finished Short"]
    D1["Preview MP4 · Download (signed URL)<br/>title · description · hashtags + Copy"]
    D2["Re-render<br/>same music + colour"]
    D3["Regenerate fresh<br/>new music + colour; old recorded as used"]
    D4["Delete<br/>remove files from Storage"]
    FL["Human-review flag, if Critic failed > 2"]
  end
  PAUSE["Supabase paused banner<br/>'Project paused — restore it in the Supabase dashboard'"]

  RUN --> PLAN --> ASSETS --> BUILD --> DONE
  ASSETS -. "on failure" .-> PROB
  BUILD -. "on failure" .-> PROB

  classDef ok fill:#e3f4ea,stroke:#2f855a,color:#173d2a
  classDef warn fill:#fbefe6,stroke:#b4532a,color:#5a2410
  classDef neutral fill:#eeeeee,stroke:#666,color:#222
  class P1,P2,P3,A1,A2,A3,A4,A5,B1,B2,B3,B4 ok
  class PC,PB,FL,PAUSE warn
  class H,D1,D2,D3,D4 neutral
```
