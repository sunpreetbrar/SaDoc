from __future__ import annotations

import pytest

from sarvam_doctor.models import Severity

from .conftest import FakePipecat, findings_for, lint_source, severities_for

TTS_IMPORT = "from pipecat.services.sarvam import SarvamTTSService\n"
STT_IMPORT = "from pipecat.services.sarvam import SarvamRealtimeSTTService\n"
LLM_IMPORT = "from pipecat.services.sarvam import SarvamLLMService\n"
PIPELINE_IMPORT = "from pipecat.pipeline.pipeline import PipelineParams\n"
FRAMES_IMPORT = "from pipecat.frames.frames import TTSUpdateSettingsFrame\n"


def test_sd001_warns_without_installed_pipecat(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(api_key="key", voice="anushka")
""",
        FakePipecat(version=None),
    )
    assert severities_for(result, "SD001_SETTINGS_KWARG") == [Severity.WARN]


def test_sd001_errors_when_installed_constructor_is_strict(tmp_path):
    pipecat = FakePipecat(
        fields={"SarvamTTSService": frozenset({"voice"})},
        ctor={"SarvamTTSService": frozenset({"api_key", "settings"})},
        var_keyword=False,
    )
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(api_key="key", voice="anushka")
""",
        pipecat,
    )
    assert severities_for(result, "SD001_SETTINGS_KWARG") == [Severity.ERROR]


def test_sd001_warns_when_installed_constructor_forwards_kwargs(tmp_path):
    pipecat = FakePipecat(
        fields={"SarvamTTSService": frozenset({"voice"})},
        ctor={"SarvamTTSService": frozenset({"api_key", "settings"})},
        var_keyword=True,
    )
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(api_key="key", voice="anushka")
""",
        pipecat,
    )
    assert severities_for(result, "SD001_SETTINGS_KWARG") == [Severity.WARN]


def test_sd001_negative_when_inside_settings(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(
    api_key="key",
    settings=SarvamTTSService.Settings(voice="anushka"),
)
""",
    )
    assert findings_for(result, "SD001_SETTINGS_KWARG") == []


def test_sd001_allows_llm_model_compatibility_argument_with_installed_pipecat(
    tmp_path,
):
    pipecat = FakePipecat(
        fields={"SarvamLLMService": frozenset({"model"})},
        ctor={"SarvamLLMService": frozenset({"api_key", "settings"})},
        var_keyword=True,
    )
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + """
service = SarvamLLMService(api_key="key", model="sarvam-105b")
""",
        pipecat,
    )
    assert findings_for(result, "SD001_SETTINGS_KWARG") == []


def test_sd001_ignores_dynamic_and_unknown_keywords(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(api_key="key", **options)
other = SarvamTTSService(api_key="key", not_a_setting="value")
""",
    )
    assert findings_for(result, "SD001_SETTINGS_KWARG") == []


def test_sd001_ignores_unrelated_class_with_same_name(tmp_path):
    result = lint_source(
        tmp_path,
        """
from my_project.services import SarvamTTSService

service = SarvamTTSService(voice="anushka")
""",
    )
    assert findings_for(result, "SD001_SETTINGS_KWARG") == []


@pytest.mark.parametrize(
    "model",
    ["sarvam-30b", "sarvam-30b-16k", "sarvam-105b-32k", "sarvam-m"],
)
def test_sd002_flags_every_retired_model(tmp_path, model):
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + f"""
service = SarvamLLMService(api_key="key", model="{model}")
""",
    )
    assert severities_for(result, "SD002_RETIRED_LLM_MODEL") == [Severity.ERROR]


def test_sd002_flags_retired_model_inside_settings(tmp_path):
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + """
service = SarvamLLMService(
    api_key="key",
    settings=SarvamLLMService.Settings(model="sarvam-30b"),
)
""",
    )
    assert severities_for(result, "SD002_RETIRED_LLM_MODEL") == [Severity.ERROR]


def test_sd002_ignores_supported_and_dynamic_models(tmp_path):
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + """
service = SarvamLLMService(api_key="key", model="sarvam-105b")
dynamic = SarvamLLMService(api_key="key", model=selected_model)
""",
    )
    assert findings_for(result, "SD002_RETIRED_LLM_MODEL") == []


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("1.14.0", Severity.WARN),
        ("1.13.0", Severity.WARN),
        ("2.0.0", Severity.ERROR),
        ("2.1.3", Severity.ERROR),
    ],
)
def test_sd003_severity_depends_on_installed_version(tmp_path, version, expected):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + """
settings = SarvamRealtimeSTTService.Settings(language_code="hi-IN")
""",
        FakePipecat(version=version),
    )
    assert severities_for(result, "SD003_STT_LANGUAGE_CODE") == [expected]


def test_sd003_skips_when_version_unknown(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + """
settings = SarvamRealtimeSTTService.Settings(language_code="hi-IN")
""",
        FakePipecat(version=None),
    )
    assert severities_for(result, "SD003_STT_LANGUAGE_CODE") == [Severity.SKIP]


def test_sd003_negative_for_language_and_old_versions(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + """
settings = SarvamRealtimeSTTService.Settings(language="hi-IN")
""",
        FakePipecat(version="2.0.0"),
    )
    assert findings_for(result, "SD003_STT_LANGUAGE_CODE") == []

    old = lint_source(
        tmp_path,
        STT_IMPORT
        + """
settings = SarvamRealtimeSTTService.Settings(language_code="hi-IN")
""",
        FakePipecat(version="1.12.0"),
        name="old.py",
    )
    assert findings_for(old, "SD003_STT_LANGUAGE_CODE") == []


def test_sd003_uses_configured_project_version(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + """
settings = SarvamRealtimeSTTService.Settings(language_code="hi-IN")
""",
        FakePipecat(version=None),
        config_version="2.0.0",
    )
    assert severities_for(result, "SD003_STT_LANGUAGE_CODE") == [Severity.ERROR]
    assert result.pipecat_version_source == "config"


def test_sd004_warns_for_dict_update(tmp_path):
    result = lint_source(
        tmp_path,
        FRAMES_IMPORT
        + """
frame = TTSUpdateSettingsFrame({"voice": "anushka"})
""",
    )
    assert severities_for(result, "SD004_TTS_DICT_UPDATE") == [Severity.WARN]


def test_sd004_warns_for_dict_in_delta(tmp_path):
    result = lint_source(
        tmp_path,
        FRAMES_IMPORT
        + """
frame = TTSUpdateSettingsFrame(delta={"voice": "anushka"})
""",
    )
    assert severities_for(result, "SD004_TTS_DICT_UPDATE") == [Severity.WARN]


def test_sd004_negative_for_typed_settings(tmp_path):
    result = lint_source(
        tmp_path,
        FRAMES_IMPORT
        + TTS_IMPORT
        + """
frame = TTSUpdateSettingsFrame(
    delta=SarvamTTSService.Settings(voice="anushka")
)
""",
    )
    assert findings_for(result, "SD004_TTS_DICT_UPDATE") == []


def test_sd005_warns_for_none_reasoning_with_105b(tmp_path):
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + """
service = SarvamLLMService(
    api_key="key",
    model="sarvam-105b",
    settings=SarvamLLMService.Settings(reasoning_effort=None),
)
""",
    )
    assert severities_for(result, "SD005_REASONING_NONE") == [Severity.WARN]


def test_sd005_negative_for_string_none_or_other_model(tmp_path):
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + """
service = SarvamLLMService(
    api_key="key",
    model="sarvam-105b",
    settings=SarvamLLMService.Settings(reasoning_effort="none"),
)
other = SarvamLLMService(
    api_key="key",
    model="sarvam-30b",
    settings=SarvamLLMService.Settings(reasoning_effort=None),
)
""",
    )
    assert findings_for(result, "SD005_REASONING_NONE") == []


def test_sd005_ignores_dynamic_reasoning(tmp_path):
    result = lint_source(
        tmp_path,
        LLM_IMPORT
        + """
service = SarvamLLMService(
    api_key="key",
    model="sarvam-105b",
    settings=SarvamLLMService.Settings(reasoning_effort=effort),
)
""",
    )
    assert findings_for(result, "SD005_REASONING_NONE") == []


def test_sd006_info_when_model_omitted(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(
    api_key="key",
    settings=SarvamTTSService.Settings(voice="anushka"),
)
""",
    )
    assert severities_for(result, "SD006_TTS_MODEL_IMPLICIT") == [Severity.INFO]


def test_sd006_negative_when_model_is_set(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(
    api_key="key",
    settings=SarvamTTSService.Settings(model="bulbul:v3", voice="anushka"),
)
""",
    )
    assert findings_for(result, "SD006_TTS_MODEL_IMPLICIT") == []


def test_sd006_negative_when_model_is_on_constructor(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(
    api_key="key",
    model="bulbul:v3",
    settings=SarvamTTSService.Settings(voice="anushka"),
)
""",
    )
    assert findings_for(result, "SD006_TTS_MODEL_IMPLICIT") == []


def test_sd006_ignores_dynamic_settings(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + """
service = SarvamTTSService(
    api_key="key",
    settings=SarvamTTSService.Settings(**overrides),
)
""",
    )
    assert findings_for(result, "SD006_TTS_MODEL_IMPLICIT") == []


@pytest.mark.parametrize(
    "snippet",
    [
        "SarvamTTSService.Settings(pace=3.0)",
        "SarvamTTSService.Settings(pitch=-0.6)",
        "SarvamTTSService.Settings(loudness=0.05)",
        "SarvamTTSService.Settings(loudness=2.6)",
        "SarvamTTSService.Settings(min_buffer_size=10)",
    ],
)
def test_sd007_errors_for_out_of_range_literals(tmp_path, snippet):
    result = lint_source(
        tmp_path,
        TTS_IMPORT + f"\nsettings = {snippet}\n",
    )
    assert severities_for(result, "SD007_TTS_RANGE") == [Severity.ERROR]


@pytest.mark.parametrize(
    "snippet",
    [
        "SarvamTTSService.Settings(pace=0.5)",
        "SarvamTTSService.Settings(pace=2.0)",
        "SarvamTTSService.Settings(pitch=-0.5)",
        "SarvamTTSService.Settings(pitch=0.5)",
        "SarvamTTSService.Settings(loudness=0.1)",
        "SarvamTTSService.Settings(loudness=2.5)",
        "SarvamTTSService.Settings(min_buffer_size=30)",
    ],
)
def test_sd007_accepts_boundary_values(tmp_path, snippet):
    result = lint_source(
        tmp_path,
        TTS_IMPORT + f"\nsettings = {snippet}\n",
    )
    assert findings_for(result, "SD007_TTS_RANGE") == []


def test_sd007_ignores_dynamic_values_and_other_services(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + STT_IMPORT
        + """
tts = SarvamTTSService.Settings(pace=speed)
stt = SarvamRealtimeSTTService.Settings(pace=9.0)
""",
    )
    assert findings_for(result, "SD007_TTS_RANGE") == []


def test_sd008_warns_on_stt_pipeline_mismatch(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + PIPELINE_IMPORT
        + """
params = PipelineParams(audio_in_sample_rate=16000)
stt = SarvamRealtimeSTTService(api_key="key", sample_rate=8000)
""",
    )
    assert severities_for(result, "SD008_SAMPLE_RATE_MISMATCH") == [Severity.WARN]


def test_sd008_warns_on_tts_output_mismatch(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + PIPELINE_IMPORT
        + """
params = PipelineParams(audio_out_sample_rate=16000)
tts = SarvamTTSService(api_key="key", sample_rate=24000)
""",
    )
    assert severities_for(result, "SD008_SAMPLE_RATE_MISMATCH") == [Severity.WARN]


def test_sd008_negative_when_rates_match(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + TTS_IMPORT
        + PIPELINE_IMPORT
        + """
params = PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000)
stt = SarvamRealtimeSTTService(api_key="key", sample_rate=16000)
tts = SarvamTTSService(api_key="key", sample_rate=24000)
""",
    )
    assert findings_for(result, "SD008_SAMPLE_RATE_MISMATCH") == []


def test_sd008_ignores_dynamic_rates(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + PIPELINE_IMPORT
        + """
params = PipelineParams(audio_in_sample_rate=in_rate)
stt = SarvamRealtimeSTTService(api_key="key", sample_rate=stt_rate)
""",
    )
    assert findings_for(result, "SD008_SAMPLE_RATE_MISMATCH") == []


def test_sd009_warns_for_allow_interruptions(tmp_path):
    result = lint_source(
        tmp_path,
        PIPELINE_IMPORT
        + """
params = PipelineParams(allow_interruptions=True)
""",
    )
    assert severities_for(result, "SD009_REMOVED_PIPECAT_ARGUMENT") == [Severity.WARN]


def test_sd009_negative_without_the_argument(tmp_path):
    result = lint_source(
        tmp_path,
        PIPELINE_IMPORT
        + """
params = PipelineParams(audio_in_sample_rate=16000)
""",
    )
    assert findings_for(result, "SD009_REMOVED_PIPECAT_ARGUMENT") == []


def test_sd010_warns_for_legacy_stt(tmp_path):
    result = lint_source(
        tmp_path,
        "from pipecat.services.sarvam import SarvamSTTService\n"
        + """
stt = SarvamSTTService(api_key="key")
""",
    )
    assert severities_for(result, "SD010_LEGACY_STT_SERVICE") == [Severity.WARN]


def test_ordinary_valid_configuration_has_no_findings(tmp_path):
    result = lint_source(
        tmp_path,
        STT_IMPORT
        + TTS_IMPORT
        + LLM_IMPORT
        + PIPELINE_IMPORT
        + """
params = PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000)
stt = SarvamRealtimeSTTService(
    api_key="key",
    sample_rate=16000,
    settings=SarvamRealtimeSTTService.Settings(
        model="saarika:v2.5",
        language="hi-IN",
    ),
)
tts = SarvamTTSService(
    api_key="key",
    sample_rate=24000,
    settings=SarvamTTSService.Settings(
        model="bulbul:v3",
        voice="anushka",
        pace=1.0,
        pitch=0.0,
        loudness=1.0,
        min_buffer_size=40,
    ),
)
llm = SarvamLLMService(
    api_key="key",
    model="sarvam-105b",
    settings=SarvamLLMService.Settings(
        temperature=0.7,
        reasoning_effort="none",
    ),
)
""",
    )
    assert result.findings == []


def test_findings_are_sorted_by_file_line_and_rule(tmp_path):
    result = lint_source(
        tmp_path,
        TTS_IMPORT
        + LLM_IMPORT
        + """
tts = SarvamTTSService(api_key="key", voice="anushka")
llm = SarvamLLMService(api_key="key", model="sarvam-30b")
""",
    )
    keys = [(f.file, f.line, f.rule_id) for f in result.findings]
    assert keys == sorted(keys)
