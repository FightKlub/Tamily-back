"""The LangGraph agent (brief §6): nodes, edges, retry limits, status events.

Load job -> Director -> Validate plan --ok--> Asset resolver -> Render -> Critic
               ^            | invalid (1st)                                |
               +------------+  invalid (2nd) -> Style default -> Asset res. |
Critic pass -> Upload text -> Publish -> END
Critic fail -> Retry router: render fault -> Render; music/colour fault -> Asset resolver
               more than `max_retries` retries -> Human review (flagged) -> Upload text
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from langgraph.graph import END, START, StateGraph

from agent import plan as pl
from agent import publish as pub
from agent.events import STATUS_KEY, Reporter
from agent.llm import LLM
from agent.state import AgentSettings, Entry, Plan, RunState, load_agent_settings
from tools import assets as asset_store
from tools import render as render_tool
from tools.critic import critic as critic_tool
from tools.storage import Storage, get_file
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

GROUPS = {"load_job": "plan", "director": "plan", "validate_plan": "plan",
          "style_default": "plan", "asset_resolver": "assets", "render": "build",
          "critic": "build", "retry_router": "build", "human_review": "build",
          "upload_text": "build", "publish": "build"}  # fmt: skip


@dataclass
class Deps:
    store: Storage
    llm: LLM
    make_music: asset_store.MakeMusic  # (mood, date) -> new track, WAV saved (ACE-Step)
    workdir: Path
    config_dir: Path = DEFAULT_CONFIG
    settings: AgentSettings | None = None
    render: Callable = render_tool.render
    critic: Callable = critic_tool
    styles: dict = field(default_factory=dict)
    output_dir: Path | None = None  # finished Shorts are copied to <output_dir>/<date>/

    def __post_init__(self):
        self.workdir = Path(self.workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.settings = self.settings or load_agent_settings(self.config_dir)
        if not self.styles:
            self.styles = load_yaml_text((self.config_dir / "styles.yaml").read_text("utf-8"))


def build_graph(deps: Deps, reporter: Reporter):
    s, styles = deps.settings, deps.styles

    def entry_of(state) -> Entry:
        return Entry(**state["entry"])

    def history():
        return pl.load_history(deps.config_dir)

    # ------------------------------------------------------------ plan
    def load_job(state):
        entry = None
        try:
            entry = pl.load_entry(state["date"], deps.config_dir)
            pl.check_entry(entry, history())
        except (pl.AgentStop, KeyError, ValueError) as e:
            reason = getattr(e, "detail", None) or f"entry {state['date']} is incomplete: {e}"
            return {"entry": entry.model_dump() if entry else {}, "stopped": reason,
                    STATUS_KEY: "failed", "_note": reason}  # fmt: skip
        avoid = []
        if state.get("mode") == "fresh":  # Regenerate fresh: never the colour being replaced
            saved = asset_store.load(deps.store, entry.date) or {}
            avoid = [saved.get("colour_hex", "")]
        return {"entry": entry.model_dump(), "stopped": None, "director_tries": 0,
                "attempts": 0, "flagged": False, "retired": [], "fix_asset": None,
                "avoid_colours": [c for c in avoid if c]}  # fmt: skip

    def director(state):
        plan, problems = pl.director(entry_of(state), styles, history(), s, deps.llm,
                                     state.get("simulate"),
                                     state.get("avoid_colours", []))  # fmt: skip
        return {"plan": plan, "plan_problems": problems,
                "director_tries": state.get("director_tries", 0) + 1}  # fmt: skip

    def validate(state):
        problems = pl.validate_plan(state.get("plan"), entry_of(state), styles, history(), s,
                                    state.get("avoid_colours", []))  # fmt: skip
        out = {"plan_problems": problems}
        if problems:
            out[STATUS_KEY], out["_note"] = "failed", "; ".join(problems)[:500]
        return out

    def style_default(state):
        avoid = state.get("avoid_colours", [])
        plan = pl.style_default(entry_of(state), styles, history(), s, avoid)
        problems = pl.validate_plan(plan, entry_of(state), styles, history(), s, avoid)
        if problems:  # the defaults themselves are broken: stop rather than guess
            raise RuntimeError("style defaults invalid: " + "; ".join(problems))
        return {"plan": plan, "plan_problems": [], STATUS_KEY: "fallback",
                "_note": "Director plan invalid twice: styles.yaml defaults used"}  # fmt: skip

    # ------------------------------------------------------------ assets
    def asset_resolver(state):
        plan = Plan(**state["plan"])
        fix = state.get("fix_asset")
        first = not state.get("assets")
        if first and state.get("mode") == "rerender" and not asset_store.reusable(
                deps.store, plan.date, asset_store.text_key(plan.texts())):  # fmt: skip
            raise pl.AgentStop(f"nothing saved for {plan.date} to re-render (cleaned up, or the "
                               "text was edited): use Create or Regenerate fresh")  # fmt: skip
        fresh = (first and state.get("mode") == "fresh") or fix == "music"
        owner = plan.colour_hex if (plan.owner_colour or not first) else None
        res = asset_store.resolve(deps.store, plan.date, plan.texts(), plan.mood,
                                  plan.colour_hex, deps.make_music, fresh=fresh,
                                  owner_colour=owner)  # fmt: skip
        hexc = res.assets["colour_hex"].upper()
        new_plan = dict(state["plan"])
        if hexc != plan.colour_hex.upper():  # a retry reused this entry's saved colour
            new_plan.update(colour=hexc, colour_hex=hexc)
        new_plan["mood"] = res.assets["mood"]  # the music's mood (a reused track keeps its own)
        music = get_file(deps.store, asset_store.music_path(plan.date),
                         deps.workdir / "music.wav")  # fmt: skip
        retired = list({t["id"]: t for t in [*state.get("retired", []), *res.retired]}.values())
        return {"assets": res.assets, "plan": new_plan, "music_file": str(music),
                "retired": retired, "fix_asset": None,
                "_note": "reused saved assets" if res.reused else
                f"track {res.assets['track']['id']}"}  # fmt: skip

    # ------------------------------------------------------------ build
    def render(state):
        plan = Plan(**state["plan"])
        out = deps.workdir / "short.mp4"
        job = render_tool.RenderJob(plan.texts(), plan.layout, plan.colour_hex,
                                    Path(state["music_file"]), out)  # fmt: skip
        if state.get("simulate") == "unknown_error":  # Phase 6: no errors.yaml match -> log tail
            raise RuntimeError("simulated unexpected failure in render (no known cause)")
        deps.render(job, styles)
        return {"video": str(out)}

    def critic(state):
        plan = Plan(**state["plan"])
        faults = deps.critic(Path(state["video"]), plan.texts(), plan.layout, plan.colour_hex,
                             styles, simulate=state.get("simulate"),
                             attempt=state.get("attempts", 0))  # fmt: skip
        out = {"faults": faults}
        if faults:
            out[STATUS_KEY] = "failed"
            out["_note"] = "; ".join(f"{f['check']}: {f['detail']}" for f in faults)[:500]
        return out

    def retry_router(state):
        faults = state["faults"]
        fixes = {f["fix"] for f in faults}
        fix = "music" if "music" in fixes else "colour" if "colour" in fixes else None
        return {"attempts": state.get("attempts", 0) + 1, "fix_asset": fix}

    def human_review(state):
        return {"flagged": True, STATUS_KEY: "fallback",
                "_note": f"Critic still failing after {s.max_retries} retries: flagged for the "
                         "owner"}  # fmt: skip

    def upload_text(state):
        plan, entry = Plan(**state["plan"]), entry_of(state)
        text, fell_back, problems = pub.upload_text(plan, entry.author_en, deps.llm, s,
                                                    state.get("simulate"))  # fmt: skip
        out = {"upload_text": text, "upload_fallback": fell_back}
        if fell_back:
            out[STATUS_KEY], out["_note"] = "fallback", "; ".join(problems)[:500]
        return out

    def publish(state):
        plan = Plan(**state["plan"])
        flagged = (state.get("faults") or []) if state.get("flagged") else None
        files = pub.publish(deps.store, plan, Path(state["video"]), state["upload_text"],
                            deps.workdir, deps.output_dir, flagged)  # fmt: skip
        rows = pub.history_rows(plan, state["assets"]["track"], state.get("retired", []),
                                state.get("flagged", False))  # fmt: skip
        pub.append_history(rows, deps.config_dir)
        return {"published": files, "history_rows": rows}

    # ------------------------------------------------------------ routers
    def after_load(state):
        return END if state.get("stopped") else "director"

    def after_validate(state):
        if not state.get("plan_problems"):
            return "asset_resolver"
        return "director" if state.get("director_tries", 0) < 2 else "style_default"

    def after_critic(state):
        if not state.get("faults"):
            return "upload_text"
        return "human_review" if state.get("attempts", 0) >= s.max_retries else "retry_router"

    def after_retry(state):
        return "asset_resolver" if state.get("fix_asset") else "render"

    nodes = {"load_job": load_job, "director": director, "validate_plan": validate,
             "style_default": style_default, "asset_resolver": asset_resolver,
             "render": render, "critic": critic, "retry_router": retry_router,
             "human_review": human_review, "upload_text": upload_text,
             "publish": publish}  # fmt: skip
    g = StateGraph(RunState)
    for name, fn in nodes.items():
        g.add_node(name, reporter.wrap(GROUPS[name], name, fn))
    g.add_edge(START, "load_job")
    g.add_conditional_edges("load_job", after_load, ["director", END])
    g.add_edge("director", "validate_plan")
    g.add_conditional_edges("validate_plan", after_validate,
                            ["asset_resolver", "director", "style_default"])  # fmt: skip
    g.add_edge("style_default", "asset_resolver")
    g.add_edge("asset_resolver", "render")
    g.add_edge("render", "critic")
    g.add_conditional_edges("critic", after_critic,
                            ["upload_text", "retry_router", "human_review"])  # fmt: skip
    g.add_conditional_edges("retry_router", after_retry, ["asset_resolver", "render"])
    g.add_edge("human_review", "upload_text")
    g.add_edge("upload_text", "publish")
    g.add_edge("publish", END)
    return g.compile()


def run(date: str, deps: Deps, reporter: Reporter, mode: str = "create",
        simulate: str | None = None) -> dict:  # fmt: skip
    graph = build_graph(deps, reporter)
    return graph.invoke({"date": date, "mode": mode, "simulate": simulate},
                        {"recursion_limit": 60})  # fmt: skip
