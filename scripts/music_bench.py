"""Benchmark: one ACE-Step 1.5 turbo track on the laptop GPU (4 GB setting). Run in WSL:

    cd ~/.tamily-music/ACE-Step-1.5
    .venv/bin/python /mnt/c/.../scripts/music_bench.py OUT_DIR [--plain] [--duration=18]

Weights first: bash scripts/music_models.sh (no planner LM).

--plain = no offload / no INT8 (to compare). Prints load time, generation time, peak GPU memory.
The prompt describes sound only (hard rule 3); planner LM off, as in kaggle/music/main.py.
"""

import json
import sys
import time
from pathlib import Path

PROMPT = (
    "slow veena and bamboo flute, soft sustained strings, gentle and nostalgic, 62 BPM, no vocals"
)


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    plain = "--plain" in sys.argv
    duration = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--duration=")), 18)
    repo = Path.cwd()
    sys.path.insert(0, str(repo))
    import torch
    from acestep import model_downloader

    # The planner LM stays off (hard rule 3): don't require or download it.
    model_downloader.MAIN_MODEL_COMPONENTS[:] = [
        c for c in model_downloader.MAIN_MODEL_COMPONENTS if "-lm-" not in c
    ]
    from acestep.handler import AceStepHandler
    from acestep.inference import GenerationConfig, GenerationParams, generate_music

    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    h = AceStepHandler()
    msg, ok = h.initialize_service(
        project_root=str(repo), config_path="acestep-v15-turbo", device="cuda",
        offload_to_cpu=not plain, offload_dit_to_cpu=False,
        quantization=None if plain else "int8_weight_only",
    )  # fmt: skip
    if not ok:
        raise SystemExit(f"load failed:\n{str(msg)[-2000:]}")
    t1 = time.time()
    params = GenerationParams(caption=PROMPT, lyrics="[Instrumental]", duration=duration, seed=1234,
                              inference_steps=8, thinking=False)  # fmt: skip
    config = GenerationConfig(batch_size=1, audio_format="wav", use_random_seed=False)
    result = generate_music(h, None, params, config, save_dir=str(out))
    t2 = time.time()
    audios = getattr(result, "audios", None)
    report = {
        "mode": "plain" if plain else "offload+int8",
        "load_s": round(t1 - t0, 1),
        "generate_s": round(t2 - t1, 1),
        "peak_gpu_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "file": audios[0]["path"] if audios else None,
        "error": None if audios else str(getattr(result, "error", result))[-1500:],
    }
    print("BENCH " + json.dumps(report))


if __name__ == "__main__":
    main()
