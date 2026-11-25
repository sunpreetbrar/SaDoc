# Sarvam Doctor — `canary` Command Specification

**Purpose:** Re-run a small, stable set of `probe` checks on a schedule and detect meaningful changes in compatibility, model behaviour or latency. Canary must reuse `probe`; do not create a second implementation of API calls.

**V1 scope:** Local baseline management plus a GitHub Actions example. No hosted service, database or alerting integration beyond the CI job result/summary.

## 1. User experience

```bash
# First run: create a baseline intentionally
sarvam-doctor canary --config sarvam-doctor.toml --record-baseline

# Normal run: compare current results with the saved baseline
sarvam-doctor canary --config sarvam-doctor.toml

# Choose a baseline path or output machine-readable results
sarvam-doctor canary --config sarvam-doctor.toml \
  --baseline .sarvam-doctor/baseline.json --format json
```

- Default baseline: `.sarvam-doctor/baseline.json` relative to the project root.
- Never overwrite a baseline implicitly. `--record-baseline` must be explicit and should prompt before overwriting in an interactive terminal; require `--yes` in CI.
- Canary runs only the services enabled in `sarvam-doctor.toml` and uses the same probe adapters, fixtures and result schema as `doctor probe`.

## 2. Baseline format

Use versioned JSON. Include:

- `schema_version`, tool version, UTC creation timestamp.
- Installed `pipecat-ai` version and relevant dependency versions.
- Sanitised manifest/config values (model, service, voice, sample rate, test fixture path/hash; no secret).
- Fixture SHA-256 hashes so changed test inputs are detected.
- Per-check status, scope, model, response/error classification, latency measurements and safe behavioural metrics.
- Documentation/rule-set verification date if applicable.

Never save `SARVAM_API_KEY`, auth headers, arbitrary user audio, or personal/customer transcripts. Only use repository-owned non-sensitive fixtures. If storing a transcript is needed for comparison, store only the result from the non-sensitive fixture and document that choice; otherwise store WER/critical-token metrics and hashes.

If the manifest, fixture hash, major Pipecat version or selected model changes, mark the baseline `INCOMPARABLE` and explain why. Do not silently compare results from different configurations.

## 3. Drift types and comparison rules

Implement three categories, but do not claim more than the tests can measure.

### A. Contract drift (V1 required)

Detect when a previously passing check now fails, a previously supported request is rejected, a model/voice configuration stops being accepted, or the provider error classification changes. This is the most reliable canary signal.

### B. Performance drift (V1 required, configurable)

- Record per-check latency.
- Default to one run to limit API cost; allow `repetitions` (default 1, maximum 3) in config for a median measurement.
- Compare median latency only when a baseline exists.
- Use user-configurable thresholds, e.g. `max_latency_increase_pct`; do not hard-code a universal “slow” threshold.
- Avoid flagging tiny absolute changes. Support an absolute floor or minimum baseline latency before relative thresholds apply.

### C. Behaviour drift (V1 limited/optional)

- Only perform this for a fixed, non-sensitive STT audio fixture with a human-verified reference transcript.
- Calculate WER against the reference; optionally preserve critical names/numbers as explicit checks.
- Compare with configured acceptance thresholds. Do not compare raw generated transcripts for exact equality by default; model output may vary harmlessly.
- If no reference transcript is provided, report `SKIP: no reference transcript`; do not call this behaviour drift detection.

## 4. Configuration additions

Optional section in `sarvam-doctor.toml`:

```toml
[canary]
baseline = ".sarvam-doctor/baseline.json"
repetitions = 1
max_latency_increase_pct = 30
min_latency_baseline_ms = 500
max_wer = 0.15
```

- Validate thresholds and bounds.
- If `max_wer` is omitted or no reference transcript exists, skip the behaviour threshold rather than invent one.
- Do not support Slack, email, or automatic GitHub issue creation in V1.

## 5. GitHub Actions integration

Ship one copy-paste example at `examples/github-actions/sarvam-doctor.yml` (or document the equivalent). It should:

- Run on a schedule (weekly by default) and `workflow_dispatch`.
- Install the project and Sarvam Doctor with the Pipecat extra required by the project.
- Read `SARVAM_API_KEY` from GitHub Actions Secrets.
- Run `sarvam-doctor canary --config sarvam-doctor.toml`.
- Upload the sanitised JSON report as a workflow artifact and write a concise summary to `$GITHUB_STEP_SUMMARY`.
- Fail the workflow on a confirmed regression.
- **Do not run on untrusted fork pull requests** because the workflow needs a paid API secret. Do not print secrets in logs.

Example workflow shape (adjust versions to tested package metadata; don't blindly pin a stale version):

```yaml
name: Sarvam Doctor Canary
on:
  workflow_dispatch:
  schedule:
    - cron: "17 4 * * 1"
jobs:
  canary:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install -e ".[sarvam-doctor,pipecat]"
      - run: sarvam-doctor canary --config sarvam-doctor.toml --format json --output doctor-report.json
        env:
          SARVAM_API_KEY: ${{ secrets.SARVAM_API_KEY }}
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: sarvam-doctor-report
          path: doctor-report.json
```

The exact optional-dependency names must match the implementation's `pyproject.toml`. The workflow must not expose the key to untrusted code.

## 6. Output, exit codes and alert behaviour

- Print baseline timestamp/config identity and a compact comparison table.
- For each changed check, show baseline result, current result, classification, severity and remediation.
- Produce JSON with `baseline_status`, `current_status`, `regressions`, `warnings`, and check-level deltas.
- Exit `0` when there is no regression; `1` for a confirmed regression; `2` for invalid/missing baseline or manifest; `3` for internal tool failure.
- API outage vs regression: classify provider-wide transient outages separately from configuration/compatibility regressions. Still fail CI only according to an explicit policy; default should report `INFRA_UNAVAILABLE` distinctly, not mislabel it as model drift.

## 7. Tests and acceptance criteria

- Unit-test baseline creation, schema migration/version rejection, comparison, thresholds and fixture/config mismatch.
- Mock probe results to test pass→fail, fail→pass, latency threshold, WER threshold, transient outage and incomparable baseline.
- Test `--record-baseline` does not overwrite without explicit confirmation.
- Test baseline and report contain no API key or auth header.
- Acceptance: canary uses the exact same probe adapter; baseline is stable and versioned; config/fixture changes are detected; only meaningful configured changes trigger regression; CI artifact and summary are sanitised.

## 8. Explicit non-goals

No always-on hosted monitoring; no database; no Slack/email; no multi-cloud deployment; no automatic baseline replacement; no generic observability dashboard; no exact transcript equality alerts; no unbounded repeated API calls.

## 9. Coding-agent efficiency instructions

Implement only after `probe` is stable. Reuse probe result types and adapters. First implement local baseline save/load/compare with mocked probe output; then add the GitHub Actions example. Do not add new API clients or duplicate service checks. Keep canary offline-testable; live execution is an explicit CLI operation only.

## Official references

- Pipecat Production Guide: https://docs.sarvam.ai/api/integration/pipecat-production-guide
- Sarvam errors and troubleshooting: https://docs.sarvam.ai/api/getting-started/errors-troubleshooting
- Sarvam changelog: https://docs.sarvam.ai/changelog
- GitHub Actions scheduled workflows: https://docs.github.com/actions/using-workflows/events-that-trigger-workflows#schedule
