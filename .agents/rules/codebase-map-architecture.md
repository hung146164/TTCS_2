---
trigger: always_on
description: Codebase-as-a-Map & Flow-First Anti-God-File architecture rules for Antigravity and all coding agents.
---

# Codebase-as-a-Map · Flow-First Architecture Rules (Sweet Spot)

1. **Flow-First 1-Way Structure (`Entry → Features → Shared / Infra`):**
   - Keep entrypoints thin (wire/dispatch only; no heavy business logic).
   - Group code by vertical feature/domain so parallel Dev agents (`dev_1`, `dev_2`, `dev_3`) never collide on shared files.
   - Never allow `shared/` or `infra/` to import from `features/`.
   - Avoid generic junk drawers (`utils.*`, `helpers.*`, `misc.*`, `common.*`); name every file after its concrete domain responsibility.

2. **4-Line GPS Header on New Source Files:**
   - Put a concise 4-line header (`Flow`, `Public`, `Depends`, `CalledBy`) at the top of new modules so any human or AI understands the call graph in seconds.

3. **Sweet-Spot Anti-God-File Budgets (No God Files, No Over-Fragmentation):**
   - Target `<= 300 LOC/file` and single responsibility; warn above `400 LOC`; never create a new non-test module above `650 LOC`.
   - Do not over-fragment tiny apps into dozens of 15-line files; split only when crossing ~300 LOC or mixing distinct layers (UI / pure logic / I/O).
   - For existing large legacy files (e.g. `stage_coding.py`, `db.py`): keep small hotfixes surgical, and extract any new capability into its own cohesive module (like `core/coding_squad.py`).

4. **Living Map (`PROJECT_MAP.md`):**
   - Read `PROJECT_MAP.md` first when orienting in a repo, and update it whenever you add, move, or split a module.
