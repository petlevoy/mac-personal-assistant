# Persistent tasks — Inij 0.5.1

Ordinary tool-using tasks no longer fail at the sixteenth model round. A cycle is 16 model rounds, followed by a checkpoint and context refresh; the same task continues automatically. Document-processing and direct-image pipelines retain their specialized controllers.

## Durable state and context

- `harness.sqlite3.tasks` is the authoritative task checkpoint: original objective, original current user turn, current working messages, summary, progress counters, status and error. The initial request is never silently shortened.
- `.inij-tasks/<task-id>/initial.json`, `state.json` and `transcript.json` in the project workspace expose initial context and complete evidence to `read_file`. Large tool results continue to use `.inij-tool-results/`. These files can contain private source material and are not uploaded automatically.
- Compaction runs at a cycle boundary or before the working context fills. A bounded, tool-free model request makes a working summary. The exact original current request and evidence paths are reinserted. If a summary request itself would not fit, deterministic excerpts plus the previous summary are used, explicitly marked as excerpts. Truncated summaries are marked incomplete, never represented as complete evidence.
- If even the immutable request and application rules cannot fit, the task pauses with an explicit error. Increase context/select a suitable model and use Resume; no need to retype the prompt.
- Context budgeting remains the existing conservative estimator, not a guarantee of inference memory capacity. Large initial prompts still undergo explicit admission checks; full document inputs retain their dedicated processing route.

## Restart, Stop and recovery

The app does **not** silently restart work after app launch or explicit Stop. The original chat displays **«Продолжить задачу» / Resume task**. Clicking it resumes the same task and original request using current settings/permissions. Between normal cycles, no click or repeated prompt is required.

Each tool intent is journaled before execution and its result committed afterwards. A resumed pending batch reattaches completed results without running their actions again. Started-but-unconfirmed actions are reported as uncertain and not automatically replayed. A later model request to repeat an uncertain action still requires one-time approval. Confirmed identical side-effect calls within the task reuse their results; changed arguments remain distinct actions and pass the existing permission gates. Read-only calls remain repeatable within the repeat guard.

## Budgets

- 128 model rounds, 256 tool calls, at most three identical tool requests across all cycles/resumes.
- Two hours of recorded task execution, plus existing specialized image/vision watchdogs. App downtime is not execution time; an unclean process exit can lose the last uncheckpointed elapsed interval, but reserved round/call counters persist.
- These are task-wide limits, not reset at rollover or Resume. Exhaustion preserves results and disables Resume when the corresponding global budget is spent. A new task can explicitly address remaining scope.
- A final model answer (no tool calls) ends the task; the harness does not independently prove semantic completeness of arbitrary research.

## Verification

`tests/test_persistent_tasks.py`: 40 tool rounds across multiple cycles; 128-round global exhaustion; constrained context; original constraints retained; no completed side-effect duplication; subprocess `os._exit` after an effect both before and after journal result commit; explicit Stop/restart/Resume; summary truncation; queued vision preprocessing; duplicate Resume rejection.

`verify_native.py`: actual native Resume-button click on a stopped queued task, completion in its original chat and no inserted duplicate user message.

`verify_persistent_model.py`: actual retained Qwen3 0.6B inference with forced tool selection, stop, Store restart, real model summary, resume and no repeated tools. Uses a one-round cycle to exercise rollover economically. Production cycles stay 16. This is not a claim that the user's larger Qwen model or a full OSINT investigation has been tested.

## Build route

`scripts/release-persistent.sh` reuses the already signed 0.5.0 runtime bundle, replaces app code, compiles Swift, runs tests, signs, verifies native behavior and real inference, then creates and tests a read-only DMG installed in an isolated `/Applications` directory. On this macOS VM, direct SSH binary launch left the app inactive (Finder retained focus), failing the existing keyboard-routing check. LaunchServices `open -n -F -W -a` passed the same unchanged check; the release route uses it, including captures for the pre-package native run. The user's installed app and data are not overwritten by tests.

Compacted wire context ends with an internal user-role continuation instruction, not an assistant summary/prefill. Actual Qwen3 inference returned an empty completion when the summary was the last assistant message; mocked model tests did not expose that template behavior. A regression now asserts the wire-role boundary, and the original visible chat still contains just the user's actual prompt.
