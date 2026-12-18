# Whole system architecture (laptop, since 2026-12-17)

Everything runs on the owner's laptop. GitHub only stores code, config and `history.json`; Gemini
(free API) is the only online service. Re-render an SVG with
`npx -y @mermaid-js/mermaid-cli -i architecture.md -o architecture.svg`.

```mermaid
flowchart LR
  subgraph LAPTOP["Owner's laptop · WSL Ubuntu"]
    direction TB
    WEB["Local web app (Tamily-Front build)<br/>edit · Draft · Approve · Generate<br/>progress · preview · copy · delete"]
    SRV["Local server (app/)<br/>localhost only"]
    CFG["config/<br/>content · styles · errors<br/>history.json"]
    AGENT["LangGraph agent<br/>Director → … → Publish<br/>FFmpeg background · render · critic"]
    MUSIC["ACE-Step 1.5 turbo<br/>RTX 3050 Ti 4 GB"]
    OUT[("Output folder<br/>short.mp4 · upload.txt")]
    EV[("runs/&lt;run&gt;/events.jsonl")]
  end
  GEM["Gemini API (free)"]
  GH["GitHub · Tamily-back"]

  WEB <--> SRV
  SRV -- "save entry / styles" --> CFG
  SRV -- "Generate" --> AGENT
  SRV -- "Draft with Gemini" --> GEM
  AGENT -- "Director · upload text" --> GEM
  AGENT -- "music for this entry" --> MUSIC
  AGENT --> OUT
  AGENT --> EV
  EV -. "progress, read every 5 s" .-> SRV
  AGENT -- "append history.json" --> CFG
  CFG -- "git commit + push" --> GH

  classDef local fill:#e3f4ea,stroke:#2f855a,color:#173d2a
  classDef ext fill:#fbefe6,stroke:#b4532a,color:#5a2410
  class WEB,SRV,CFG,AGENT,MUSIC,OUT,EV local
  class GEM,GH ext
```
