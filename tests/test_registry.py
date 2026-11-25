from __future__ import annotations

from sarvam_doctor.rules import RULES, RULES_BY_ID
from sarvam_doctor.models import Severity


def test_rule_registry_is_stable_and_complete():
    assert len(RULES) == 10
    assert len(RULES_BY_ID) == len(RULES)

    for rule in RULES:
        assert rule.id == rule.id.upper()
        assert rule.title
        assert isinstance(rule.default_severity, Severity)
        assert rule.description
        assert rule.remediation
        assert rule.docs_url.startswith("https://docs.sarvam.ai/")
        assert rule.verified_against
        assert callable(rule.check)


def test_rule_ids_are_unique():
    ids = [rule.id for rule in RULES]
    assert len(ids) == len(set(ids))


def test_expected_rule_ids_are_registered():
    assert set(RULES_BY_ID) == {
        "SD001_SETTINGS_KWARG",
        "SD002_RETIRED_LLM_MODEL",
        "SD003_STT_LANGUAGE_CODE",
        "SD004_TTS_DICT_UPDATE",
        "SD005_REASONING_NONE",
        "SD006_TTS_MODEL_IMPLICIT",
        "SD007_TTS_RANGE",
        "SD008_SAMPLE_RATE_MISMATCH",
        "SD009_REMOVED_PIPECAT_ARGUMENT",
        "SD010_LEGACY_STT_SERVICE",
    }
