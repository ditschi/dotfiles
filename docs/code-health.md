# Code health

Code health is measured with [ai-health](https://github.com/epatel/ai-health) (MIT, deterministic, no AI needed), modelled on [CodeScene Code Health](https://codescene.io/docs/guides/technical/code-health.html). Score 1-10 per file and per component; the target is 10 (no finding), 9.5 is the minimum on the way there. Agents develop against it; pre-commit and CI keep it from getting worse.

## Commands

```bash
scripts/aihealth delta --config .aihealth.toml                     # changed files (incl. untracked) vs HEAD; exit 1 if worse
scripts/aihealth delta --config .aihealth.toml --format json       # JSON, for agents
scripts/aihealth scan . --config .aihealth.toml                    # report: every component
scripts/aihealth config --file tests/unit/test_gitconfig.py --config .aihealth.toml   # values one file is scored with
scripts/aihealth scan machine_cli/updates.py --config .aihealth.toml -v   # one file, every finding
uvx nox -s code-health                                             # the scan plus the score of each component
scripts/aihealth_components.py --compare "$(git merge-base origin/main HEAD)" HEAD   # what CI checks
```

`scripts/aihealth` only pins ai-health to a commit (so `uvx` serves it from the cache, also offline after the first run) and passes every argument through. Always give `--config`: `aihealth scan <dir>` otherwise reads `<dir>/.aihealth.toml` and silently falls back to the defaults. Scan the whole repository (`scan .`) or single files, not a subdirectory: the `[[overrides]]` paths are relative to the scanned directory, so `scan tests` scores the tests without them. `delta` and single-file scans resolve paths from the repository root and apply them. `scripts/aihealth_components.py` exists because ai-health has no comparison of component scores between two revisions; it exports both with `git archive`, scans them with the checkout's profile and splits the JSON into components. A full scan takes about 3 s.

## Components

| Component | Files | Config |
| --- | --- | --- |
| `python-cli` | Python outside `tests/`, `openspec/` and `.claude/skills/`, including scripts without an extension (detected by shebang) | `.aihealth.toml` |
| `shell` | sh, bash and zsh files outside `openspec/` and `.claude/skills/`, including `home/**/.local/bin` and `home/**/.shell` | `.aihealth.toml` |
| `python-tests` | Python under `tests/` | `.aihealth.toml`, `[[overrides]]` for `tests/*` |

Not scored:
- Ansible: ansible-lint is its gate (owner decision).
- Test-specific smells (large and duplicated assertion blocks): ai-health has none yet.
- `.claude/skills/`: third-party agent skills, pinned in `skills-lock.json`.

## Profile "strict"

`.aihealth.toml` (owner decision 2026-11-23): CodeScene thresholds - cyclomatic complexity > 9, function > 70 lines, > 4 arguments, nesting 4, bumpy road 2 bumps, complex conditional 2 `and`/`or`, file > 600 lines, primitive obsession > 30 % of typed parameters (ai-health counts `str`, numbers, `bool` and the plain containers `dict`/`list`/`tuple`/`set` as primitive) - plus `decay = 8`, `symbol_cap = 4`, `density_loc = 100000` and `delta.tolerance = 0`. File score `10 - 9 x (1 - e^(-P/8))`, P the sum of the weighted findings; component score = mean of the file scores weighted by lines of code.

An `[[overrides]]` table in the same file sets the weights of `excess_arguments` (pytest fixtures arrive as arguments), `primitive_obsession` and `low_cohesion` (test classes group cases) to 0 for `tests/*`; `aihealth config --file <path>` shows which values a file gets. Test code gets no primitive-obsession suppressions; the smell is off there by config.

## Gate

- pre-commit `aihealth-delta`: `delta --staged`; fails when a staged file gets worse or a new file has a finding.
- CI job `code-health`: `delta` against the merge base with `origin/main`, not its tip, so a branch behind `main` is not charged with newer changes there, the component comparison of merge base and head over the files that exist in both (a component may drop at most 0.01; deleted and new files are left out, new and changed files are judged by `delta`), and the full scan as a report (`delta` does not see duplication across files). The uv cache and `~/.cache/tree-sitter-language-pack` (about 30 MB of grammars) are cached.
- Suppressions are file-wide only: `# aihealth: disable=<smell>[, <smell>] -- <reason>`. Without ` -- ` ai-health takes the reason as part of the smell name, ignores the suppression and only warns (exit 0); it accepts a suppression without a reason. The pygrep hook `aihealth-suppression-reason` rejects suppressions without ` -- ` and a reason of at least ten characters.
- Linting is separate: ruff (format and pycodestyle/pyflakes rules), shellcheck, shfmt, ansible-lint. Their structure rules stay off; each smell has one source, ai-health.

## Steckbrief Code Health

Profile for comparing this approach with the other repositories; the headings are fixed.

### 1. Messumfang

Three components with their own score and the target 10 (minimum 9.5): `python-cli` (all Python outside `tests/`, `openspec/` and `.claude/skills/`), `python-tests` (`tests/`) and `shell` (sh, bash, zsh, including dotfiles in hidden directories, which ai-health lists through `git ls-files`). Python scripts without an extension are scored by their shebang (since ai-health v0.7.0). Not scored: Ansible (ansible-lint only, owner decision); third-party skills in `.claude/skills/`. An overall score is not used for the gate; a large Python share would hide the shell component.

### 2. Tools und Versionen, je Sprache

- Python and shell: ai-health v0.7.2, pinned to commit `1c233dd5bed0fd26c6ab0c8b8eecd34c23f247b7` in `scripts/aihealth`, run with `uvx` (tree-sitter-language-pack for parsing).
- Lint: ruff 0.17.6 (replaces black and flake8), shellcheck 0.11, shfmt 3.10, ansible-lint.
- Before ai-health, this change built an own checker on the Python standard library (`code_health/`, `ast`/`tokenize`, a line-based shell parser, PyYAML for Ansible), cross-checked with radon 6.0.1 (cyclomatic complexity equal for 533 of 537 functions) and complexipy 9.0.0 (cognitive complexity equal for 526 of 537). It found the same hotspots and was removed once ai-health was in place, following the owner's rule of no own logic where a tool exists. Checked and not used: lizard (no shell), ruff's structure rules (pass/fail without values), jscpd (Node).

### 3. Abgebildete Smells

ai-health covers complex method, large method, brain method, excess arguments, primitive obsession, code duplication (also across files in `scan`), deep nesting, bumpy road, complex conditional, cognitive complexity, large file and low cohesion (LCOM4). Not covered: brain class/god class and many functions per module as separate smells, large and duplicated assertion blocks (no test smells for Python yet), constructor over-injection (constructors count like any function). Switched off for `python-tests`: excess arguments, primitive obsession, low cohesion.

### 4. Schwellen, Gewichte und Score-Formel

See [Profile "strict"](#profile-strict). ai-health's default weights (brain method 2.0, large file 1.5, complex method 0.75, ...); severity = value / threshold, at most 3; per symbol the penalties are capped at 4; file score `10 - 9 x (1 - e^(-P/8))`, no density relief for large files.

### 5. Bedienung

`scripts/aihealth delta --config .aihealth.toml` (text or `--format json`), `scripts/aihealth scan . --config .aihealth.toml` (or one file), `uvx nox -s code-health` (the repository's task runner is nox). `delta` checks changed files only (working tree, `--staged`, or `--base`/`--head`). About 3 s for a full scan, well under a second for a small delta after the first run.

### 6. Gate

pre-commit hook `aihealth-delta` (`delta --staged`, tolerance 0, new files without findings) and the CI job `code-health` (delta against the merge base, component comparison with tolerance 0.01, report). No stored baseline: the base revision is the ratchet. Suppressions file-wide with a reason, enforced by a pygrep hook.

### 7. Ergebnis

Before (ai-health v0.4.0 with the final strict profile on `main` 0a3d695, measured 2026-11-24 with `scripts/aihealth_components.py 0a3d695`): `python-cli` 3.97, `python-tests` 6.30, `shell` 8.89. Worst files: `tests/unit/test_update_and_env.py` 1.28, `machine_cli/ssh_client.py` 1.49, `machine_cli/netrc_sync.py` 1.52, `tests/unit/test_host_profiles.py` 1.62, `machine_cli/env_push.py` 1.94. The own checker measured the same hotspots (`python-cli` 3.76, `python-tests` 6.49, `shell` 8.10, `ansible` 8.65).

After (ai-health v0.7.2, same profile, on `main` 4cd9e84, measured 2026-12-03): `python-cli` 9.84, `python-tests` 10.00, `shell` 10.0. 194 of 196 scored files at 10.00; left as findings: `home/work/.local/bin/work-net` 7.82 (large file, 891 lines; the script stays stand-alone so that it works when the `machine` CLI is broken) and `machine_cli/system.py` 9.62 (`system.run` has eight parameters). Since v0.7.0 the Python scripts without an extension are scored as well, so "after" covers more files than "before". File-wide suppressions: `primitive_obsession` in 33 files, `excess_arguments` in `machine_cli/machine` (click hands every option to the command as its own parameter; owner decision 2026-12-02). Refactored in pull requests #5, #6, #17, #20, #21 and #22, each merged with green CI; #6, #17, #20 and #21 compared the collected test IDs before and after (identical).

### 8. Skills

Searched with `npx skills find` (python, refactoring, testing, tdd, debugging, git, code review, documentation, shell, ansible, ci, and more); every adopted SKILL.md was read before. Adopted, project-local under `.claude/skills/` and pinned in `skills-lock.json` (pre-commit leaves them untouched): `obra/superpowers@systematic-debugging`, `obra/superpowers@verification-before-completion`, `mattpocock/skills@writing-for-agents`, `github/awesome-copilot@github-actions-hardening`. Added 2026-11-29 for design and testability: `mattpocock/skills@codebase-design` (deep modules, seams, testing through the interface), `mattpocock/skills@improve-codebase-architecture` (user-invoked review of hotspots), `mattpocock/skills@grilling` (its interview loop) and `mattpocock/skills@retro` (session retrospective). Removed later as unused: `wondelai/skills@refactoring-patterns`, `wshobson/agents@python-testing-patterns`, `obra/superpowers@receiving-code-review`. Test-first and tracer-bullet slicing are repository rules instead of skills: "Validation" in AGENTS.md and the `tasks` rule in `openspec/config.yaml`. Rejected, among others: `codehealth-mcp` (paid CodeScene token), `obra/superpowers@brainstorming`, `writing-plans` and `mattpocock@to-spec` (compete with OpenSpec), `obra/superpowers@using-git-worktrees` (ignores this repository's worktree rule), `getsentry@agents-md` (prescribes `Co-Authored-By`), `test-driven-development` and `mattpocock@tdd` (dogmatic or blocking autonomous work), `wshobson@bash-defensive-patterns` (a blanket `set -Eeuo pipefail` changes behaviour), `mattpocock@domain-modeling` (writes `GLOSSARY.md` and ADRs next to OpenSpec), `mattpocock@to-tickets` (tracer-bullet tickets need an issue tracker and compete with OpenSpec tasks), `mattpocock@diagnosing-bugs` (overlaps `systematic-debugging`), `trailofbits@property-based-testing` (deferred: needs `hypothesis`).

### 9. Erfahrungen

- The delta gate with tolerance 0 and the merge base as ratchet was enough; no stored baseline was needed, and `delta` stayed green on every refactoring pull request.
- `primitive_obsession` with threshold 0.3 is the smell suppressed most (33 files). A review of 22 of these suppressions found four candidates for a real record or data clump; three were changed (#22) and two of them then needed no suppression, `machine_cli/features.py` was left as it is (62 call sites).
- Agents tend to satisfy the gate instead of improving the code: they hid click parameters behind `**options`, and wrapped them in a dataclass that was converted back to the same namespace. ai-health passes such changes; the independent review found them, and the owner decided case by case.
- ai-health details that mattered: override paths are relative to the scanned directory for `scan` but to the repository root for `delta` (so scans run from the root); an unknown name in `disable=` and a suppression without a reason only warn with exit 0 (hence the pygrep hook); scripts without an extension are scored only since v0.7.0.
- Behaviour was checked per pull request with the full unit suite, the collected test IDs compared with `main`, `--help` output compared for the CLI, and a grep for removed names.
