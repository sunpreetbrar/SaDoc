# QA and verification

## Automated tests

The repository test suite is offline and uses mocks/fakes where provider
services would otherwise be required. It covers lint rules, discovery,
configuration, CLI output and exit codes, probe orchestration, redaction, and
canary baseline comparison.

The release-preparation run completed **173 passed** in 9.59 seconds. Run it
with:

```bash
python -m pytest
```

No provider credentials or network access are required for this suite.

## Live provider verification

On **November 24, 2026**, a live run completed **10/10 checks**:

| Service | Verification |
| --- | --- |
| STT (Saaras v4) | Pipecat realtime WebSocket connection, audio transmission, and final transcription |
| TTS (Bulbul v4 Flash) | Pipecat realtime WebSocket connection, non-empty audio, and completion |
| LLM (Sarvam 105B) | Pipecat service loading and response received |

The run reported 10 passed, 0 failed, 0 warnings, and 0 skipped. STT was
manually reviewed and reported WER 0.273 against its configured reference.
This is genuine live API testing through Pipecat transport; it is not a mock
test and is not a test of a complete voice-agent application.

Raw logs, transcripts, generated audio, request identifiers, and local paths
are intentionally not retained.

## Canary baseline

A live canary baseline was recorded on November 24, 2026 using the same STT,
TTS, and LLM checks. Canary compares later results with the saved,
sanitised baseline and classifies contract, performance, behaviour, and
provider-availability changes. Baselines are local state and are ignored by
Git; create one deliberately with `--record-baseline`.

## Limitations and unverified behaviour

- The live result covers one manifest, account, model selection, Pipecat
  version, fixture, and date.
- It does not prove availability, accuracy, latency, or entitlement for every
  account, language, model, region, or Pipecat release.
- It does not exercise a full voice-agent application, LiveKit/Vapi transport,
  browser audio, interruptions, turn-taking, deployment, or production
  observability.
- GitHub Actions scheduling has not been claimed as tested here. The workflow
  example must be validated in the repository that adopts it.
