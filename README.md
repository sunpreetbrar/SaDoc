# SaDoc

SaDoc is an independent diagnostic and static-analysis CLI for
Sarvam services used through Pipecat. It catches common configuration mistakes
before a voice agent is run, and can deliberately perform small live checks
for STT, TTS, and LLM services.

It exists alongside Sarvam's official Playground and documentation for a
different purpose: those resources explain and demonstrate Sarvam APIs,
whereas this tool checks a project's Python configuration and verifies the
specific Pipecat service/transport path declared in a local manifest. It is
not a replacement for either official resource.

> **Disclaimer:** This is an unofficial, independent project. It is not
> affiliated with, endorsed by, or maintained by Sarvam AI.

## Scope

`lint` is offline. It parses Python with the standard-library `ast` module and
does not import or execute the scanned application. It does not need an API
key.

`probe` is an explicit live diagnostic. It uses the configured Pipecat Sarvam
services and makes real network requests that may consume credits. It checks
service loading, declared configuration, and selected transport-level
operations; it is not a complete voice-agent test.

`canary` repeats a small probe set and compares sanitised results with a local
baseline. It is intended for deliberate or scheduled checks, not continuous
monitoring.

The probe is specifically **Pipecat transport testing**, not generic direct
REST/API testing. A successful probe verifies the selected Pipecat integration
path (including its WebSocket transport where applicable). It does not prove
that an arbitrary direct HTTP client, complete application, browser, telephony
stack, or deployment works.

## Requirements and installation

- Python 3.11 or newer
- Click (installed automatically)
- `pipecat-ai[sarvam]` for live `probe` and `canary` checks

Clone the repository and enter its directory:

```bash
git clone https://github.com/sunpreetbrar/SaDoc.git
cd SaDoc
```

Create an environment and install the package:

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install -e .
python -m pip install -e ".[pipecat]"
```

Install development dependencies to run the tests:

```bash
python -m pip install -e ".[dev]"
```

## Configuration and API keys

Copy the safe example manifest and edit only the services you intend to test:

```bash
cp sarvam-doctor.example.toml sarvam-doctor.toml
```

For PowerShell:

```powershell
Copy-Item sarvam-doctor.example.toml sarvam-doctor.toml
```

The manifest is intentionally ignored because it commonly contains local
fixture paths. Keep any STT fixture short, non-sensitive, mono, 16-bit PCM WAV
at 8 kHz or 16 kHz. Do not use personal/customer recordings or transcripts.

The STT audio fixture is optional. Without one, `probe` and `canary` still
check the STT dependency, WebSocket connection, authentication, and declared
settings. Audio delivery, transcription, and WER checks require a WAV fixture;
without one they are reported as `SKIP` with an explicit reason and no WER is
calculated. A skipped check is not a passing check. Provide a fixture when you
need audio-delivery and transcription coverage.

Provide the API key through the environment:

```bash
export SARVAM_API_KEY="..."
```

In Windows PowerShell, set the variable for the current shell session with:

```powershell
$env:SARVAM_API_KEY = "..."
```

Alternatively, copy `.env.example` to `.env` and use `--dotenv` explicitly.
`.env` is ignored and the key is never accepted as a CLI argument or written
to reports. Never put a real key in a manifest, source file, workflow, issue,
log, or example.

## Usage

### Lint

```bash
sarvam-doctor lint
sarvam-doctor lint ./app ./src
sarvam-doctor lint --format json
```

`lint` checks Python AST patterns for known Sarvam/Pipecat issues such as
retired models, incorrect settings construction, deprecated service arguments,
sample-rate mismatches, and unsafe literal ranges. It performs no network
calls.

Illustrative example (output varies by project and findings):

```text
$ sarvam-doctor lint app
Scanned 3 Python files
WARN SD001_SETTINGS_KWARG app/bot.py:18 ...
0 errors, 1 warning, 0 info
```

### Live probe

```bash
sarvam-doctor probe --config sarvam-doctor.toml
sarvam-doctor probe --config sarvam-doctor.toml --only stt,tts
sarvam-doctor probe --config sarvam-doctor.toml --format json --output probe.json
```

`probe` checks only enabled services in the manifest. It reports `PASS`,
`FAIL`, `WARN`, or `SKIP`, and labels checks as `local_config` or
`pipecat_transport`. It requires an API key and the Pipecat Sarvam extra. It
may consume credits.

The live checks are performed through the configured Pipecat Sarvam services.
They verify service loading, local fixture/configuration conditions, and the
Pipecat transport operations implemented by the selected adapter, such as
realtime WebSocket connection, audio transfer, transcription, synthesis, or
LLM response receipt. They are not independent direct REST checks and do not
test a complete voice-agent application.

Illustrative example (output varies by manifest and provider response):

```text
$ sarvam-doctor probe --config sarvam-doctor.toml
PASS tts.dependency [local_config] model=bulbul:v4-flash
PASS tts.realtime.connection [pipecat_transport] model=bulbul:v4-flash
PASS tts.realtime.audio [pipecat_transport] model=bulbul:v4-flash
summary: 3 passed, 0 failed, 0 warnings, 0 skipped
result: PASS
```

### Canary

```bash
# First run: create your own local baseline
sarvam-doctor canary --record-baseline

# Later runs: compare against that baseline
sarvam-doctor canary

# Equivalent with an explicit manifest path
sarvam-doctor canary --config sarvam-doctor.toml --record-baseline
sarvam-doctor canary --config sarvam-doctor.toml
```

First-time users must run `sarvam-doctor canary --record-baseline` once before
normal comparisons. The command intentionally records a local baseline; in
non-interactive CI use `--yes` when overwriting is explicitly intended. It runs
every enabled service. If no baseline exists, Canary reports `BASELINE
MISSING`, exits with code 2, and tells you to run
`sarvam-doctor canary --record-baseline`.

The baseline is specific to your manifest, fixture hashes, installed Pipecat
version, Python environment, and account/provider results. Create your own
baseline for your configuration; do not copy, commit, or reuse a baseline from
another machine or project. This repository does not bundle a local baseline.
The second command compares current probe results for contract, latency, and
configured STT WER drift. A baseline is not a general health report: it is a
reference for deciding whether the current run introduces a new regression.

A `SKIP` is not a `PASS`. Audio delivery, transcription, and WER checks recorded
as `SKIP` because no STT fixture was configured remain skipped on later runs;
they are never counted as passing coverage. STT dependency and connection
checks can still run and can still regress without a fixture.

The version-1 baseline JSON stores:

- tool, Python, Pipecat, and Click version metadata;
- a sanitised manifest summary and comparable configuration identity;
- SHA-256 hashes and lengths/availability metadata for the STT audio fixture,
  STT reference transcript, TTS test text, and LLM test prompt;
- configured Canary thresholds and numeric STT WER metrics; and
- probe check records, with detected secrets redacted from messages and
  remediations.

It does not intentionally store an API key, auth header, or raw audio. Check
messages are retained and may contain provider-returned text, so use only
non-sensitive fixtures and test inputs. The default path is
`.sarvam-doctor/baseline.json`, which is ignored.

When the baseline is comparable and no new regression is detected, Canary can
report `PASS`. That means the comparison found no confirmed regression; it
does not guarantee that every current check is healthy. If a check was already
failing in the baseline and still fails, Canary reports
`NO NEW REGRESSION (current checks still fail)`: the comparison is not a new
regression, but the overall current status is still failing. A new contract
or behaviour regression produces `REGRESSION`; an unavailable provider is
reported separately as `INFRA_UNAVAILABLE`. Missing or incomparable baselines
are usage failures.

Illustrative example (output varies by baseline and current run):

```text
$ sarvam-doctor canary --config sarvam-doctor.toml
baseline status: COMPARABLE
current status: PASS
summary: 0 regressions, 0 warnings, 10 unchanged checks
result: PASS
```

## GitHub Actions (unverified example workflow)

[`examples/github-actions/sarvam-doctor.yml`](examples/github-actions/sarvam-doctor.yml)
is an unverified example workflow, not a tested deployment. In the consuming
repository:

1. Provide a valid `sarvam-doctor.toml` and any reviewed non-sensitive fixture.
2. Install the project with its `pipecat` extra, or install
   `sarvam-doctor[pipecat]`.
3. Add `SARVAM_API_KEY` under **Settings → Secrets and variables → Actions**.
4. Record a baseline once with `sarvam-doctor canary --record-baseline`
   before enabling normal scheduled comparisons.
5. Run the workflow manually before relying on the weekly schedule.

The example intentionally has no `pull_request` trigger, so an untrusted fork
cannot receive the paid API secret. This repository has not claimed that a
scheduled GitHub Actions execution passed.

## Testing and QA

Run the offline suite:

```bash
python -m pytest
```

QA records, including the genuine live 10/10 STT/TTS/LLM verification from
November 24, 2026 and canary notes, are in [`docs/qa/`](docs/qa/).
Mocked tests and live provider tests are explicitly distinguished there. The
no-fixture STT connect-only path added for 0.1.0 is covered by offline tests,
but it was not part of the November 24 live run and has not been freshly
live-tested.

## Known limitations

- Lint is conservative static analysis, not whole-program verification.
- Live checks cover only the selected manifest and installed Pipecat version.
- Results are not a guarantee of model quality, account entitlement,
  availability, or production reliability.
- The tool does not test complete voice-agent applications, LiveKit/Vapi,
  browsers, telephony, deployment, or hosted monitoring.
- Live checks require network access, valid credentials, compatible Pipecat
  services, and may incur provider charges.

## References

- [Sarvam official documentation](https://docs.sarvam.ai/)
- [Sarvam Pipecat production guide](https://docs.sarvam.ai/api/integration/pipecat-production-guide)
- [Sarvam errors and troubleshooting](https://docs.sarvam.ai/api/getting-started/errors-troubleshooting)
- [Pipecat source](https://github.com/pipecat-ai/pipecat)
