# Sarvam Doctor — `lint` Command Specification

**Purpose:** Catch known Sarvam + Pipecat configuration mistakes before the developer runs the voice agent. This is a small, static, best-effort checker—not a Python type checker and not a replacement for Pipecat validation.

**V1 scope:** Python source only; Pipecat only; no execution of the user's application. YAML support is explicitly deferred.

## 1. User experience

```bash
sarvam-doctor lint
sarvam-doctor lint ./app ./src --format json
sarvam-doctor lint --config sarvam-doctor.toml
```

- Default scan: current project, excluding `.git`, `.venv`, `venv`, `node_modules`, `build`, `dist`, `.tox`, and `__pycache__`.
- Optional `sarvam-doctor.toml` supplies scan paths and project context. If absent, scan the current directory.
- Print concise findings to the terminal; support machine-readable JSON for CI.
- Never require `SARVAM_API_KEY`; lint must work offline.

## 2. Implementation approach

1. Build the CLI with Typer (or Click if already used by the repo).
2. Discover `.py` files, parse each with Python's built-in `ast` module, and inspect syntax trees. **Never import or execute application files.**
3. Recognise imports and constructor calls for the Pipecat Sarvam classes documented in the current production guide: `SarvamRealtimeSTTService`, `SarvamTTSService`, `SarvamLLMService`, and the legacy `SarvamSTTService` only to report migration/deprecation guidance.
4. For installed Pipecat environments, use `importlib.metadata` plus safe class/signature introspection to learn the installed version and constructor/`Settings` fields. Do not rely on one hard-coded signature for every Pipecat release. If Pipecat is not installed, run only rules that can be proven from AST and label version-dependent checks `SKIP`.
5. Keep rules in a small registry. Every rule must include: stable ID, severity, description, detection function, remediation, documentation URL, and `verified_against` date. Rules must be independently testable.
6. Do not autofix in V1. Report a suggested code change instead.

## 3. V1 rule set

Implement only rules with a clear, statically detectable condition. A dynamic or ambiguous value must produce `INFO`/`SKIP`, not a false error.

| ID | Severity | Detect | Suggested message |
|---|---|---|---|
| `SD001_SETTINGS_KWARG` | ERROR when statically certain; otherwise WARN | A known Pipecat `Settings` field (e.g. TTS `voice` or STT `language`) is passed directly to a service constructor rather than inside `settings=...`, where the installed version accepts/ignores it. Compare AST with installed class signature/Settings fields. | “This looks like a Settings field passed to the constructor. Put it inside `settings=Service.Settings(...)`. Verify against the installed Pipecat version.” |
| `SD002_RETIRED_LLM_MODEL` | ERROR | One of the retired names documented by Sarvam is passed literally to `SarvamLLMService`: `sarvam-30b`, `sarvam-30b-16k`, `sarvam-105b-32k`, `sarvam-m`. | “This model name is rejected by the current Pipecat Sarvam LLM integration. Select a currently supported model.” |
| `SD003_STT_LANGUAGE_CODE` | WARN/ERROR by installed version | `language_code` is used as a `SarvamRealtimeSTTService.Settings` field. The guide says it is deprecated since Pipecat 1.13 and removed in 2.0; recommend `language`. | “Use `language`; `language_code` is deprecated/removed for this service version.” |
| `SD004_TTS_DICT_UPDATE` | WARN | A dict is passed to `TTSUpdateSettingsFrame` instead of a typed Settings object through `delta=`. | “Use `TTSUpdateSettingsFrame(delta=SarvamTTSService.Settings(...))`.” |
| `SD005_REASONING_NONE` | WARN only | `SarvamLLMService` uses model `sarvam-105b` and explicitly sets `reasoning_effort=None`. Do not assume this is wrong for every workload. | “`None` omits the parameter. If this is a voice agent and you intend to disable reasoning, use the string `\"none\"`.” |
| `SD006_TTS_MODEL_IMPLICIT` | INFO/WARN | `SarvamTTSService.Settings` omits `model`, so Pipecat's documented default is selected. | “TTS model is implicit (currently documented default: `bulbul:v3`). Set it explicitly to make model/voice behaviour reproducible.” |
| `SD007_TTS_RANGE` | ERROR for literal out-of-range values | Check literal `pace` (0.5–2.0), `pitch` (-0.5–0.5), `loudness` (0.1–2.5), and `min_buffer_size` (minimum 30) in the relevant Settings construction. Do not guess values held in variables. | “This literal is outside the documented range for the selected TTS service/model.” |
| `SD008_SAMPLE_RATE_MISMATCH` | WARN/ERROR if both literals are known | Compare `SarvamRealtimeSTTService(sample_rate=...)` to `PipelineParams.audio_in_sample_rate`; compare TTS constructor `sample_rate` to configured transport/output sample rate where statically available. | “The configured service and pipeline sample rates differ; Pipecat does not automatically correct every STT/TTS sample-rate mismatch.” |
| `SD009_REMOVED_PIPECAT_ARGUMENT` | WARN | `allow_interruptions` is passed to `PipelineParams`, which current Pipecat ignores/removes. | “This argument does not configure interruption behaviour in current Pipecat. Configure turn-start strategy instead.” |

Do not implement a generic scan for HTTP status handling in V1: proving that a code correctly handles REST 403 vs WebSocket auth errors is too context-dependent for a small AST linter.

## 4. Finding format and exit codes

Each finding must contain:

```json
{
  "rule_id": "SD001_SETTINGS_KWARG",
  "severity": "ERROR",
  "file": "app/bot.py",
  "line": 42,
  "symbol": "SarvamTTSService",
  "message": "...",
  "remediation": "...",
  "docs_url": "https://docs.sarvam.ai/api/integration/pipecat-production-guide"
}
```

- `0`: no ERROR findings (warnings/info are allowed).
- `1`: one or more ERROR findings.
- `2`: invalid CLI/configuration or unreadable requested paths.
- Use stable ordering: file path, line, rule ID.
- JSON output must include tool version, detected Pipecat version (or `null`), files scanned, and findings.

## 5. Tests and acceptance criteria

- Unit tests for every rule using small Python source snippets; no live API calls.
- Test positive, negative, dynamic-value and unrelated-code cases.
- Test that `.venv`, `.git`, build output and `node_modules` are excluded.
- Test no source file is imported or executed (use a fixture with a side effect and verify it does not run).
- Test behaviour with Pipecat installed and not installed.
- Acceptance: the documented seeded examples are detected; ordinary valid Pipecat code does not produce findings; unknown/dynamic cases are not reported as definite errors; JSON and exit codes are stable.

## 6. Explicit non-goals

No YAML in V1; no automatic code rewriting; no whole-Python static analysis; no network calls; no model entitlement checks; no generic security scanner; no LiveKit/Vapi support.

## 7. Coding-agent efficiency instructions

Implement this command only. First inspect the existing repo and installed Pipecat signatures; do not reread or implement the `probe`/`canary` specs. Build the rule engine and 2–3 representative rules first, run tests, then add the remaining rules. Do not add dependencies unless necessary. Do not browse or invent API behaviour when a rule is not supported by the linked official documentation.

## Official references

- Pipecat Production Guide: https://docs.sarvam.ai/api/integration/pipecat-production-guide
- Sarvam errors and troubleshooting: https://docs.sarvam.ai/api/getting-started/errors-troubleshooting
- Pipecat source: https://github.com/pipecat-ai/pipecat
