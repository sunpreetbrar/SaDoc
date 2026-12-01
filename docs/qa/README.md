# QA and verification

## Automated tests

The repository test suite is offline and uses mocks/fakes where provider
services would otherwise be required. It covers lint rules, discovery,
configuration, CLI output and exit codes, probe orchestration, redaction, and
canary baseline comparison.

The launch-preparation run completed **176 passed**. Run it with:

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

The November 24, 2026 live verification exercised STT, TTS, and LLM. Canary
compares later results with a saved, sanitised baseline and classifies
contract, performance, behaviour, and provider-availability changes. Baselines
are specific to the manifest, fixture hashes, installed Pipecat version,
Python environment, and provider results. They are local state, are ignored by
Git, and are not bundled; first-time users must record their own baseline with
`sarvam-doctor canary --record-baseline` before normal comparisons.

If STT is enabled without an audio fixture, dependency and connection checks
still run, while audio delivery, transcription, and WER checks are recorded as
`SKIP` with an explicit reason. A skipped check is not a passing check.

## Limitations and unverified behaviour

- The live result covers one manifest, account, model selection, Pipecat
  version, fixture, and date.
- It does not prove availability, accuracy, latency, or entitlement for every
  account, language, model, region, or Pipecat release.
- It does not exercise a full voice-agent application, LiveKit/Vapi transport,
  browser audio, interruptions, turn-taking, deployment, or production
  observability.
- The 0.1.0 no-fixture STT connect-only path is covered by offline tests but was
  not part of the November 24 live run and has not been freshly live-tested.
- GitHub Actions is an unverified example workflow. Scheduled execution has not
  been claimed as tested here; validate it in the repository that adopts it.
