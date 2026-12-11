# Kaggle music job

Brief §7. Kaggle generates **music only**. No fallback track: if music fails, the run stops with
a problem report. The background is never made on Kaggle.

```mermaid
flowchart TD
  subgraph GA["GitHub Actions side"]
    U["Upload job.json<br/>new dataset version"] --> K["kaggle kernels push<br/>start T4 run"]
    K -.-> PS["Poll status<br/>timeout 30 min"]
    PS -- "done" --> DL{"Download output<br/>check manifest.json"}
    PS -- "timeout" --> FAIL["Stop run<br/>problem report"]
    DL -- "OK" --> ST[("Supabase Storage<br/>entry's music")]
    DL -- "music failed / no manifest" --> FAIL
    ST --> AG["Back to LangGraph<br/>Asset resolver"]
  end
  subgraph NB["Kaggle notebook"]
    RJ["Read job.json<br/>prompts · seed"] --> GPU{"GPU check<br/>CUDA · VRAM"}
    GPU -- "no GPU" --> AB["Abort<br/>failed manifest + exit"]
    GPU --> MG{"Music gen<br/>ACE-Step 1.5 · 18 s"}
    MG -- "error, 1st time" --> MG
    MG -- "error twice" --> MF["Mark failed<br/>in manifest"]
    MG --> FX["Audio FX<br/>~0.9× · reverb · low-pass · −14 LUFS"]
    FX --> V["Validate<br/>length · silence · loudness → flags"]
    V --> W["Write outputs<br/>WAV (+ MP4) · manifest.json"]
    MF --> W
    AB --> W
  end
  K --> RJ
  W --> DL
  NB -. "status event per step" .-> SS[("Supabase status table")]

  classDef gha fill:#eeeeee,stroke:#666,color:#222
  classDef nb fill:#e3f4ea,stroke:#2f855a,color:#173d2a
  classDef bad fill:#fbefe6,stroke:#b4532a,color:#5a2410
  class U,K,PS,DL,AG gha
  class RJ,GPU,MG,FX,V,W nb
  class AB,MF,FAIL bad
```
