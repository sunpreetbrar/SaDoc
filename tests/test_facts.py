from __future__ import annotations

import ast

from sarvam_doctor.facts import collect_facts, literal_number


def facts_for(source: str):
    return collect_facts(ast.parse(source))


def test_from_import_alias_is_resolved():
    facts = facts_for(
        """
from pipecat.services.sarvam import SarvamTTSService as TTS

service = TTS(api_key="key", voice="anushka")
"""
    )
    assert [call.service for call in facts.services] == ["SarvamTTSService"]


def test_module_import_attribute_is_resolved():
    facts = facts_for(
        """
import pipecat.services.sarvam as sarvam

service = sarvam.SarvamTTSService(api_key="key")
settings = sarvam.SarvamTTSService.Settings(voice="anushka")
"""
    )
    assert [call.service for call in facts.services] == ["SarvamTTSService"]
    assert [call.service for call in facts.settings] == ["SarvamTTSService"]


def test_full_dotted_path_is_resolved():
    facts = facts_for(
        """
service = pipecat.services.sarvam.SarvamLLMService(api_key="key")
"""
    )
    assert [call.service for call in facts.services] == ["SarvamLLMService"]


def test_settings_variable_is_linked_to_service():
    facts = facts_for(
        """
from pipecat.services.sarvam import SarvamTTSService

settings = SarvamTTSService.Settings(voice="anushka")
service = SarvamTTSService(api_key="key", settings=settings)
"""
    )
    assert facts.services[0].settings is not None
    assert facts.standalone_settings == []
    assert "voice" in facts.services[0].all_kwargs()


def test_ambiguous_settings_variable_is_not_linked():
    facts = facts_for(
        """
from pipecat.services.sarvam import SarvamTTSService

if flag:
    settings = SarvamTTSService.Settings(voice="anushka")
else:
    settings = SarvamTTSService.Settings(voice="manisha")
service = SarvamTTSService(api_key="key", settings=settings)
"""
    )
    assert facts.services[0].settings is None
    assert len(facts.standalone_settings) == 2


def test_unrelated_imports_are_not_collected():
    facts = facts_for(
        """
from my_project.services import SarvamTTSService

service = SarvamTTSService(api_key="key")
"""
    )
    assert facts.services == []


def test_literal_number_handles_negative_and_dynamic_values():
    assert literal_number(ast.parse("-0.5", mode="eval").body) == -0.5
    assert literal_number(ast.parse("2", mode="eval").body) == 2.0
    assert literal_number(ast.parse("speed", mode="eval").body) is None
    assert literal_number(ast.parse("True", mode="eval").body) is None
