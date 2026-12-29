# Tasks

## 1. Global OpenCode configuration

- [x] 1.1 Add `home/opencode/.config/opencode/opencode.json` setting the default model `claude-agent/opus` and registering the remote MCP server `brain` at `https://brain.home.ditscher.me/mcp`; verify the JSON and check that OpenCode accepts the config (the global config shape matches OpenCode v2.6.7, `claude-agent/opus` is in `opencode models`)
- [x] 1.2 Document the configuration and the per-host MCP/Claude Agent sign-ins in `docs/tools.md`
- [x] 1.3 Write the OpenSpec change `opencode-global-config` with the `user-tools` spec delta and design decisions; verify with `openspec validate opencode-global-config --strict`

## 2. Validation and review

- [x] 2.1 `pre-commit run --files home/opencode/.config/opencode/opencode.json docs/tools.md` including the untracked OpenSpec files `openspec/changes/opencode-global-config/{proposal.md,design.md,tasks.md,specs/user-tools/spec.md}`
- [x] 2.2 `scripts/aihealth delta --config .aihealth.toml`: no changed supported files
- [x] 2.3 Review the branch diff against main with a fresh reviewer and address findings (the first review found missing OpenSpec artifacts and missing documentation of work-host exposure; both were addressed; the second review found no blockers or majors and three minor wording/record corrections, which were applied)

## Workflow follow-up

- Archive the change with spec sync after merge and rollout.
