---
name: phase-gate
description: Run every acceptance test for a Tamily build phase and decide PASS/FAIL before the next phase may start. Use when the user says "/phase-gate N", "check phase N", or a phase looks finished.
argument-hint: <phase number>
---

Gate for Phase $ARGUMENTS.

1. Read the acceptance tests in `docs/plans/phase-N.md` (fall back to Part C of `docs/brief.md`).
2. Launch the `verifier` agent with the full list of tests and how to run each. Ask for the
   PASS/FAIL summary format defined in its instructions. In parallel, launch the `reviewer` agent
   on the phase's diff (`git diff` against the phase start commit or tag).
3. Any test that could not be run counts as **not passed**. Tests needing the owner (visual check
   of Tamil shaping, listening to music, real Kaggle/Supabase run) are listed as "owner check" with
   exact steps; the gate stays open until the owner confirms.
4. Append to the "Gate result" section of `docs/plans/phase-N.md`: date, each test → pass / fail /
   owner-check, reviewer findings that block, and the overall verdict.
5. Report to the user in ≤ 10 lines: verdict, what failed and the next fix. Only on PASS suggest
   `/start-phase N+1` (in a fresh session or after `/compact`).
6. **MCP reminder.** Using the table in CLAUDE.md, tell the owner which servers phase N+1 does not
   need and to switch them OFF in `/mcp` now (and which it will need ON).
