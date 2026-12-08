# Inij harness 0.4.6

The existing native UI, permissions, offline restrictions and provider adapters remain in place. The backend adds deterministic controls; no additional agent service is required.

## Execution

- Sequential model/tool loop: maximum 16 model rounds, 32 tool calls, three identical calls, 10 minutes per job. Cancellation is propagated to active requests and commands.
- Tool names and arguments are validated against the advertised schema, including required/unknown properties and nested types, before execution. Disabled/offline tools cannot bypass the gate.
- Commands retain the compatible `output` field and additionally return separate `stdout`, `stderr` and `exitCode`. Each output stream is bounded.
- Existing confirmation policies remain; uncertain replay always requires a new one-time confirmation even when global permission was previously granted.

## Persistence and recovery

`harness.sqlite3` in the private application data directory records job state, tool intent before execution, and results after execution. Tool arguments are stored only as a SHA-256 digest; tool results can contain private project content, like the existing transcript.

On restart, unfinished calls become `uncertain`; they are not replayed automatically. The next user turn receives the recorded context. An exact repeated action with an uncertain result requires one-time approval. Recovery is user-initiated, not automatic background execution. The journal is exported using SQLite's consistent backup API and recreated when restoring legacy archives.

## Context

Full transcript remains on disk. Large tool results are saved under `.inij-tool-results` in the project workspace; the model receives a preview and the path. `read_file` accepts character `offset` and `limit` for continued reading (default 2000, maximum 60000).

When history exceeds the estimated budget, complete old user turns can be removed from the model input; system rules, current user request and complete current tool chains remain. The model receives an explicit omission notice. This is deterministic history reduction, **not semantic summarization**; omitted decisions are not guaranteed preserved, and the model is told to ask if missing context matters. A current task that still exceeds the budget fails explicitly rather than silently clipping it. Token counting remains the existing estimate, not the exact tokenizer.

## Local engine

A healthy HTTP endpoint is no longer enough to mark the model ready: one-token graph inference must succeed. Observed Metal OOM/backend-error logs block readiness; compute/OOM HTTP failures invalidate the backend. A dead process is reflected in the next snapshot.

New installs default to 4096 context. Existing user context settings are preserved. Default batch=128 and microbatch=64; forced `-ngl 99` is removed, allowing the bundled engine's default placement. This does not guarantee that any given model fits RAM.

Advanced per-model settings use the existing settings API's `runtimeProfiles` map keyed by the absolute model path:

```json
{"runtimeProfiles":{"/absolute/model.gguf":{"contextCap":4096,"batch":128,"ubatch":64,"gpuLayers":null}}}
```

`gpuLayers: null` uses engine defaults; nonnegative integer values are explicit overrides. `contextCap: null` applies no additional profile cap. Bounds are validated. Profiles are visible in backend state/diagnostics; **a dedicated native profile editor is not added in this release**.

## Verification scope

Backend regressions cover schema rejection, repetition limits, chain-preserving context reduction, crash recovery, uncertain replay approval, legacy restore and SQLite integrity. Native release gates cover actual Qwen3 inference, the application and installer. Exact large Qwen4 generation on the user's M4 Max remains unverified.
