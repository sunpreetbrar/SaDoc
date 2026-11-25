# Sarvam Doctor — `probe` Command Specification

**Purpose:** Run small, explicit live checks against the Sarvam services a Pipecat project actually uses. Answer: “Does this API key and this declared configuration work right now?” This is the core command.

**V1 scope:** Pipecat only. Probe only enabled services from a project manifest. Never claim a Pipecat integration is verified if the check only tested a different transport or endpoint.

## 1. User experience

```bash
sarvam-doctor probe --config sarvam-doctor.toml
sarvam-doctor probe --config sarvam-doctor.toml --only stt,tts
sarvam-doctor probe --config sarvam-doctor.toml --format json --output probe.json
```

- Read the API key only from `SARVAM_API_KEY` (environment variable or local `.env` if the user explicitly enables dotenv support). Never accept it as a CLI argument or print it.
- Require a manifest so the command tests only services and settings the developer declares they use.
- Make network usage explicit in help text. A probe makes real API calls and may consume credits.
- Do not run automatically during `lint` or ordinary unit tests.

## 2. Project manifest

Use `sarvam-doctor.toml` as a small, explicit description of what should be probed. Validate it with Pydantic or equivalent. Example:

```toml
[project]
framework = "pipecat"

[stt]
enabled = true
service = "SarvamRealtimeSTTService"
model = "saaras:v4"
sample_rate = 16000
audio_fixture = "tests/fixtures/stt-smoke.wav"

[tts]
enabled = true
service = "SarvamTTSService"
model = "bulbul:v4-flash"
voice = "simran_en_customer"
language_code = "en-IN"
test_text = "This is a short Sarvam Doctor test."

[llm]
enabled = false
service = "SarvamLLMService"
model = "sarvam-105b"
reasoning_effort = "none"
test_prompt = "Reply with the word READY."
max_tokens = 16
```

- `voice` is the Pipecat-facing setting; where the underlying Sarvam API calls it `speaker`, map it correctly in the adapter.
- Relative fixture paths resolve from the manifest directory.
- Keep optional services disabled unless the project uses them. Do not require LLM checks for an STT/TTS-only project.
- The fixture should be a short, non-sensitive, mono PCM WAV recording compatible with the declared realtime STT sample rate (Pipecat guide documents 8 kHz or 16 kHz). Include a tiny permissively licensed/original fixture only if licensing is clear; otherwise require the developer to provide one. Never upload arbitrary project audio.

## 3. Probe architecture

1. Load and validate the manifest.
2. Check `SARVAM_API_KEY` exists; never display it.
3. Detect installed `pipecat-ai` and relevant extra/package versions. Report missing or unsupported packages clearly.
4. Run only enabled and selected checks.
5. **Exercise the configured Pipecat service/transport where possible.** For realtime STT and WebSocket TTS, inspect the installed Pipecat service source/tests and use its supported lifecycle in a minimal isolated test pipeline. Do not invent a WebSocket protocol or silently substitute a REST test for a realtime WebSocket integration test.
6. If a full Pipecat-level check cannot safely be implemented in V1, label any direct REST check `API-level only` and mark Pipecat transport verification `SKIP`; never report overall Pipecat compatibility as PASS.
7. Reuse one adapter per service so `probe` and `canary` cannot implement different request behaviour.

## 4. V1 checks

### STT — `SarvamRealtimeSTTService`

- Require a configured short audio fixture for a full smoke test.
- Validate fixture exists, is readable, mono PCM, 16-bit, and sample rate matches the configured Pipecat input rate (8 kHz or 16 kHz as supported by the current guide).
- Instantiate/test the actual configured realtime service with `model` (current guide: `saaras:v4`) and declared settings. Send the fixture through a minimal Pipecat test harness and wait for a final transcription event with a bounded timeout.
- Report separately: dependency/signature check, WebSocket connection/authentication, audio accepted, transcript received, elapsed time.
- If only the WebSocket handshake is tested, call it `HANDSHAKE_ONLY`, not `STT_PASS`.

### TTS — `SarvamTTSService`

- Send a short configured text using the declared `model`, Pipecat `voice`, language and settings.
- Exercise the actual Pipecat TTS WebSocket service for a full integration check. Verify the service emits non-empty audio and completes within a bounded timeout.
- If the implementation only uses Sarvam REST `POST /text-to-speech`, label it `API_LEVEL_ONLY`; do not claim the Pipecat WebSocket service was verified.
- Current REST TTS docs: `POST https://api.sarvam.ai/text-to-speech`; model-specific speaker names; max 2,500 characters. Use these facts only for a separate REST diagnostic, not as a substitute for the Pipecat transport.

### LLM — `SarvamLLMService` (optional)

- Only run when `[llm].enabled = true` and the user selected LLM probing.
- Send one tiny prompt with a small output limit; verify a non-empty response and report elapsed time/model.
- Respect the configured `reasoning_effort`; do not silently modify the developer's setting to make the test pass.
- If a voice configuration uses `sarvam-105b` and the intention is to disable reasoning, the guide says the value is the string `"none"`, not Python `None`.

## 5. Error interpretation and safety

Parse both HTTP status and Sarvam's structured `error.code` where available. Important distinctions:

- REST invalid key: `403` with `invalid_api_key_error`.
- Realtime STT WebSocket invalid key: the current Pipecat guide documents an error event with status `401`, then close code `1003`.
- `402 insufficient_quota_error`: credits exhausted; do not retry.
- `429 rate_limit_exceeded_error`: account rate limit; backoff may help.
- `429 model_rate_limit_exceeded_error`: model/upstream capacity; honour `Retry-After` when present.
- `429 seat_budget_exhausted_error`: budget exhausted; waiting/retrying does not fix it.
- `400`/`422`: request or validation issue; do not retry blindly.
- `500`/`502`/`503`: transient server/model issue; at most one bounded retry in V1, and only where safe.

Never conflate the REST and WebSocket authentication conventions. Never make unbounded retries. Redact keys, auth headers, full raw audio and sensitive content from logs. Do not save audio or transcripts unless the user explicitly asks. A `SKIP` is not a `PASS`.

## 6. Result contract

Each check returns a common structure:

```json
{
  "check_id": "stt.realtime.transcription",
  "service": "stt",
  "status": "PASS",
  "scope": "pipecat_transport",
  "model": "saaras:v4",
  "duration_ms": 1420,
  "http_status": null,
  "provider_error_code": null,
  "request_id": null,
  "message": "Final transcript received.",
  "remediation": null
}
```

Allowed statuses: `PASS`, `FAIL`, `WARN`, `SKIP`. Allowed scopes: `pipecat_transport`, `api_level`, `local_config`. Include tool version, Pipecat version, timestamp, selected services and a sanitised manifest summary in the top-level report. Do not include the API key.

Exit codes: `0` all requested checks pass (warnings/skips are clearly reported); `1` one or more checks fail; `2` invalid manifest/missing required local input; `3` internal tool failure.

## 7. Tests and acceptance criteria

- Unit-test manifest validation and error mapping with mocked responses.
- Test REST 403 and realtime WebSocket 401 separately; test 402 and each meaningful 429 subtype.
- Test missing/invalid audio fixture, timeout, empty transcript/audio and service not installed.
- All tests must run offline by default. Live tests require explicit `SARVAM_API_KEY` and a deliberate `--live` flag or direct invocation of `probe` (never in `pytest`).
- Acceptance: STT/TTS checks exercise the declared transport; LLM is opt-in; results clearly distinguish `PASS`, `FAIL`, and `SKIP`; all secret/audio handling rules are met; report is valid JSON.

## 8. Explicit non-goals

No production load test; no arbitrary endpoint enumeration; no account-wide model catalogue claim; no voice quality scoring; no synthetic TTS-to-STT round trip by default; no live customer data; no browser UI; no server/backend.

## 9. Coding-agent efficiency instructions

Implement this command after the shared result/config types exist. First build manifest validation and error mapping with mocked tests. Then implement one service adapter at a time. Before implementing Pipecat lifecycle calls, inspect the installed Pipecat version's public service API and tests; do not guess frame or WebSocket protocol details. Avoid implementing every service in one pass: STT first, TTS second, optional LLM last.

## Official references

- Pipecat Production Guide: https://docs.sarvam.ai/api/integration/pipecat-production-guide
- Sarvam errors and troubleshooting: https://docs.sarvam.ai/api/getting-started/errors-troubleshooting
- STT REST reference (for API-level checks only): https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/rest-api
- TTS REST reference (for API-level checks only): https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/rest-api
- Pipecat source: https://github.com/pipecat-ai/pipecat
