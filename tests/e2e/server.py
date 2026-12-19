"""The app server for the browser tests (Tamily-Front tests/e2e), started by serve.sh in a
throwaway clone. `--real` uses the real agent, Gemini and the GPU."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from agent.llm import FakeLLM  # noqa: E402
from app.api import AppSettings, build_routes, make_runs, startup  # noqa: E402
from app.config_edit import all_entries  # noqa: E402
from app.server import serve  # noqa: E402

home, site, real = Path(sys.argv[1]), Path(sys.argv[2]), "--real" in sys.argv
repo = Path.cwd()
words = all_entries(repo / "config")[0]["quote"].split()  # Tamil bytes from the config, not typed
agent = str(Path(__file__).with_name("fake_agent.run.py"))
fake = {} if real else {
    "command": lambda cmd: [sys.executable, agent, *cmd[3:]],
    "llm": lambda: FakeLLM({"draft": {"translation_en": "A drafted translation.",
                                      "meaning_ta": " ".join(words[1:])}}),
}  # fmt: skip
s = AppSettings(repo=repo, config_dir=repo / "config", store=home / "store", runs=home / "runs",
                opener=lambda w: (home / "opened.txt").write_text(w, "utf-8"), **fake)  # fmt: skip
runs = make_runs(s)
srv = serve(build_routes(s, runs), site, 3010)
startup(s, runs)
print("serving", flush=True)
srv.serve_forever()
