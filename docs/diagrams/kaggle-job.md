# Kaggle music job

> ⚠ The `.svg` beside this file is **outdated** (before the 2026-12-12 mood-pool update); this
> Mermaid source is current. Re-render: `npx -y @mermaid-js/mermaid-cli -i <name>.md -o <name>.svg`.

Brief §7 (owner update 2026-12-12). Kaggle makes **music only**, ahead of time, into a **mood pool**
(2 ready tracks per mood). One batch run per refill: nightly + after each Create. Create takes a
ready track; only an empty mood triggers a live run. No old track is ever reused.

```mermaid
flowchart TD
  subgraph GA["GitHub Actions side"]
    PL["Pool planner<br/>stock per mood → missing tracks<br/>prompt from styles.yaml · fresh seed"] --> B["Build notebook<br/>job written into the code"]
    B --> K["kaggle kernels push<br/>tamily-gen · T4"]
    K -.-> PS["Poll status<br/>timeout 30 min · retries flaky checks"]
    PS -- "done" --> DL{"Download output<br/>check manifest per track"}
    PS -- "timeout / busy" --> LATER["Refill fails quietly<br/>retried next time"]
    DL -- "track OK" --> POOL[("Supabase Storage<br/>mood pool · music_pool.json")]
    DL -- "track failed" --> LATER
  end
  subgraph NB["Kaggle notebook · tamily-gen"]
    RJ["Read embedded job<br/>list of tracks"] --> GPU{"GPU check<br/>CUDA · VRAM"}
    GPU -- "no GPU" --> AB["Abort<br/>failed manifest + exit"]
    GPU --> SET["Install ACE-Step (pinned commit) + deps<br/>model downloaded to local disk"]
    SET --> MG{"Music gen per track<br/>ACE-Step 1.5 turbo · 18 s"}
    MG -- "error, 1st time" --> MG
    MG -- "error twice" --> MF["Mark that track failed<br/>others go on"]
    MG --> FX["Audio FX<br/>~0.9× · reverb · low-pass · −14 LUFS"]
    FX --> V["Validate<br/>length · silence in first 15 s · loudness"]
    V --> W["Write outputs<br/>WAV per track · manifest.json"]
    MF --> W
    AB --> W
  end
  K --> RJ
  W --> DL
  POOL --> AR["Create → Asset resolver<br/>takes an unused track of the quote's mood"]
  AR -- "mood empty" --> LIVE["Live Kaggle job<br/>'waiting for Kaggle'"]
  NB -. "status event per step" .-> SS[("Supabase status table")]

  classDef gha fill:#eeeeee,stroke:#666,color:#222
  classDef nb fill:#e3f4ea,stroke:#2f855a,color:#173d2a
  classDef bad fill:#fbefe6,stroke:#b4532a,color:#5a2410
  class PL,B,K,PS,DL,AR gha
  class RJ,GPU,SET,MG,FX,V,W nb
  class AB,MF,LATER,LIVE bad
```
