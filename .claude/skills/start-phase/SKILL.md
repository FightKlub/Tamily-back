---
name: start-phase
description: Start a build phase (0-9) of the Tamily project the planned way - read the phase spec, surface open questions to the owner, and write docs/plans/phase-N.md for approval before any code. Use when the user says "start phase N" or "/start-phase N".
argument-hint: <phase number>
---

Start Phase $ARGUMENTS.

0. **MCP switch check (always first).** From the "MCP servers per phase" table in CLAUDE.md, tell
   the owner exactly which servers to turn ON and which OFF in `/mcp` for this phase (GitHub,
   Supabase, Kaggle; Gmail, Google Calendar, Claude Docs always OFF). Then **stop and wait for his
   "done"**. Afterwards, check the tools you need are really there; if a needed server is missing or
   failing, ask instead of working around it.
1. **Gate check.** If N > 0, open `docs/plans/phase-(N-1).md` and confirm its "Gate result" says
   PASS. If not, stop and tell the user which tests are still open.
2. **Read only what's needed:** Phase N in `docs/brief.md` (Part C) and the Part B sections it
   references; `docs/decisions.md` §2–3; the CLAUDE.md hard rules.
3. **Explore** the existing code that the phase touches (use the `researcher` agent for library /
   API questions, several in parallel if independent).
4. **Questions first.** List every decision this phase needs that the brief doesn't settle. Ask the
   owner with AskUserQuestion (max 4 per call, recommended option first). Record answers in
   `docs/decisions.md` §5 with today's date. Do not assume.
5. **Write `docs/plans/phase-N.md`:**
   - Goal (2 lines) and out of scope.
   - Slices: small, each independently testable, in build order. For each: files, what it does,
     test that proves it.
   - Acceptance tests: copy each test from the brief verbatim and state exactly how it will be
     checked (command / pytest name / manual step by owner).
   - Risks and fallbacks (free-tier limits, Windows vs Linux, missing tools).
   - Secrets needed: for each, name it and say where the owner pastes it (`docs/secrets.md`).
     Never ask for a value in chat.
   - Empty "Gate result" section at the bottom.
6. Stop and ask the owner to review/edit the plan. Code starts only after they approve it.
