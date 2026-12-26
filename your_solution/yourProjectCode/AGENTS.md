# Project Engineering Rules — The Trip Quest (PlaceAgents)

## 1. Source of Truth (SDD — Specification-Driven Development)
- All specifications live under `your_solution/yourProjectCode/specs/`:
  - `requirements.md`, `design.md`, `SPEC.md`, `tasks.md`.
- NEVER write production code that contradicts `SPEC.md` or `design.md`.
- If a real contradiction is found against `instructions_and_data/selfValidationTool/validate.py` or `rules.json`, update the Spec FIRST, get approval, and only then update code.
- `instructions_and_data/` is strictly **READ-ONLY**. Never modify any file inside it.

## 2. Strict TDD Workflow (Red -> Green -> Refactor)
- For every logic module, tool, contract, or orchestrator state transition:
  1. **RED:** Write failing `pytest` tests derived directly from `SPEC.md` (STD matrix). Run `pytest` and verify they fail for the right reason.
  2. **GREEN:** Write the minimal clean code to make tests pass.
  3. **REFACTOR:** Clean up while keeping `pytest` 100% green.
- Never mark a task in `tasks.md` complete until its tests pass.

## 3. Hard Architecture Guardrails
- **Entrypoint:** Single CLI entrypoint at `your_solution/yourProjectCode/src/cli.py` (`agent`, `run`). Stage 1 is the standalone `stage1_baseline.py`.
- **No Hardcoding:** Never branch on `scenario_id` (`s1`..`s4`) or traveler names (`noa`, `dana`, etc.) in `src/`. Derive all logic from `rules.json`, `data/*.json`, and input scenario JSON.
- **No Importing `validate.py` in `src/`:** Keep deterministic tools in `src/tools/` independent; use `validate.py` strictly as an external oracle/test gate.
- **Hybrid Boundary:** LLMs choose and explain; deterministic Python tools compute costs (`budget.total` is ALWAYS written by code) and validate rules.
- **Public Repo Hygiene:** Never commit `.env`, API keys, `.venv/`, `__pycache__/`, `.runs/`, or `context_bundle.txt`.

## 4. Execution Discipline
- Work **one Milestone at a time** (M0+M1 -> M2 -> M3 -> M4 -> M5).
- Stop at the end of each Milestone, report `pytest` results, and wait for user approval before starting the next Milestone.

## 5. Critical Review
Be critical; challenge the assumptions and instructions I provide. Do not take anything for granted—verify it.
Do not invent anything.
If you do not know or are unsure, ask.
