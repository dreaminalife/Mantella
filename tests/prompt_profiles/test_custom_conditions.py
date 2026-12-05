"""Custom conditions: the player's own on/off switches for prompts, such as {if narration}, made and ticked on the Prompts tab"""
import json

import pytest

from src.config.config_loader import ConfigLoader
from src.config.definitions.game_definitions import GameEnum
from src.config.definitions.prompt_definitions import NoCustomConditions, PromptDefinitions
from src.prompt_profile_manager import PromptConditionError, PromptProfileManager

NARRATION = ("Speak as {name}.\n"
             "{if narration}\n"
             "Ysolda: Ysolda adjusted the strap of her satchel, glancing warily down the road.\n"
             "{end if}\n"
             "Stay in character.")
WITH_NARRATION = "Speak as {name}.\nYsolda: Ysolda adjusted the strap of her satchel, glancing warily down the road.\nStay in character."
WITHOUT_NARRATION = "Speak as {name}.\nStay in character."


@pytest.fixture
def profiles(tmp_path, monkeypatch) -> PromptProfileManager:
    """A prompt profiles file of its own, whose custom conditions every prompt uses, as Mantella sets it up at startup"""
    manager = PromptProfileManager(str(tmp_path / "prompt_profiles.json"))
    monkeypatch.setattr(PromptDefinitions, "_custom_conditions", NoCustomConditions())
    PromptDefinitions.use_custom_conditions(manager)
    return manager


def test_a_ticked_condition_sends_its_text_and_an_unticked_one_leaves_it_out(profiles):
    assert profiles.add_condition("narration")[0]
    assert PromptDefinitions.apply_prompt_conditions("skyrim_prompt", NARRATION, set()) == WITHOUT_NARRATION # New ones start unticked
    assert profiles.set_conditions_on(["narration"]) == (True, True)
    assert PromptDefinitions.apply_prompt_conditions("skyrim_prompt", NARRATION, set()) == WITH_NARRATION


@pytest.mark.parametrize("prompt_type", ["skyrim_prompt", "skyrim_game_master_prompt", "memory_prompt", "inner_monologue_prompt",
                                         "skyrim_npc_initiative_opener"])
def test_every_prompt_sent_to_an_ai_model_takes_them(profiles, prompt_type):
    profiles.add_condition("narration")
    profiles.set_conditions_on(["narration"])
    text = "A\n{if narration}\nB\n{end if}"
    assert profiles.validate_text(prompt_type, text).is_success
    assert PromptDefinitions.apply_prompt_conditions(prompt_type, profiles.resolve_prompt(prompt_type, text), set()) == "A\nB"


def test_they_combine_with_mantellas_conditions_and_else(profiles):
    profiles.add_condition("narration")
    profiles.set_conditions_on(["narration"])
    text = "{if narration and not shout}\nN\n{else}\nQ\n{end if}"
    assert PromptDefinitions.apply_prompt_conditions("skyrim_game_master_prompt", text, set()) == "N"
    assert PromptDefinitions.apply_prompt_conditions("skyrim_game_master_prompt", text, {"shout"}) == "Q"


def test_speech_to_text_names_still_take_no_blocks(profiles):
    profiles.add_condition("narration")
    assert PromptDefinitions.find_condition_problem("stt_names_prompt", "{if narration}{names}{end if}") is not None


def test_ticks_and_names_are_kept_in_the_prompt_profiles_file(profiles, tmp_path):
    profiles.add_condition("narration")
    profiles.add_condition("gore")
    profiles.set_conditions_on(["gore"])
    again = PromptProfileManager(str(tmp_path / "prompt_profiles.json"))
    assert again.custom_condition_names() == ["gore", "narration"]
    assert again.custom_conditions_on() == {"gore"}
    assert json.loads((tmp_path / "prompt_profiles.json").read_text(encoding="utf-8"))["conditions"] == {"narration": False, "gore": True}


def test_ticking_the_same_conditions_again_changes_nothing(profiles):
    profiles.add_condition("narration")
    assert profiles.set_conditions_on([]) == (True, False)


def test_a_name_in_capitals_is_saved_in_lower_case_as_tags_read_it(profiles):
    ok, message = profiles.add_condition("Narration")
    assert ok and profiles.custom_condition_names() == ["narration"]
    assert "{if narration}" in message
    profiles.set_conditions_on(["narration"])
    assert PromptDefinitions.apply_prompt_conditions("skyrim_prompt", "{if Narration}N{end if}", set()) == "N"


@pytest.mark.parametrize("name, problem", [
    ("", "Enter a condition name."),
    ("two words", "letters, digits, and underscores only"),
    ("shout", "one of Mantella's own conditions"),
    ("audio_tags", "one of Mantella's own conditions"),
    ("model", "a word conditional blocks use"),
    ("not", "a word conditional blocks use"),
    ("endif", "a word conditional blocks use"),
    ("name", "a built-in prompt variable"),
    ("reply_format", "a shared section"),
])
def test_names_that_tags_couldnt_tell_apart_are_refused(profiles, name, problem):
    ok, message = profiles.add_condition(name)
    assert not ok and problem in message
    assert profiles.custom_condition_names() == []


def test_a_name_that_exists_is_refused(profiles):
    profiles.add_condition("narration")
    ok, message = profiles.add_condition("NARRATION")
    assert not ok and "already exists" in message


def test_a_shared_section_cant_take_a_custom_conditions_name(profiles):
    profiles.add_condition("narration")
    ok, message, _created = profiles.save_section("narration", "Text")
    assert not ok and "custom conditions" in message


def test_a_delete_that_cant_be_saved_keeps_the_condition(profiles, monkeypatch):
    """Otherwise Mantella would go on without it until the next start, when the file brings it back"""
    profiles.add_condition("narration")
    profiles.set_conditions_on(["narration"])
    monkeypatch.setattr(profiles, "_save", lambda: False)
    ok, message = profiles.delete_condition("narration")
    assert not ok and "Could not save" in message
    assert profiles.custom_condition_names() == ["narration"] and profiles.custom_conditions_on() == {"narration"}
    assert PromptDefinitions.apply_prompt_conditions("skyrim_prompt", NARRATION, set()) == WITH_NARRATION


def test_a_deleted_condition_blocks_the_prompts_that_use_it_instead_of_quietly_leaving_their_text_out(profiles):
    profiles.add_condition("narration")
    assert profiles.validate_text("skyrim_prompt", NARRATION).is_success
    ok, _message = profiles.delete_condition("narration")
    assert ok and profiles.custom_condition_names() == []
    assert not profiles.validate_text("skyrim_prompt", NARRATION).is_success
    with pytest.raises(PromptConditionError):
        profiles.resolve_prompt("skyrim_prompt", NARRATION)


def test_mantellas_condition_wins_over_a_custom_one_of_the_same_name(tmp_path, monkeypatch):
    """A newer Mantella may add a condition a player already made: the player's tick can't make Mantella's true"""
    (tmp_path / "prompt_profiles.json").write_text(json.dumps({"conditions": {"shout": True, "narration": True}}), encoding="utf-8")
    profiles = PromptProfileManager(str(tmp_path / "prompt_profiles.json"))
    monkeypatch.setattr(PromptDefinitions, "_custom_conditions", profiles)
    text = "{if shout}S{end if}{if narration}N{end if}"
    assert PromptDefinitions.apply_prompt_conditions("skyrim_game_master_prompt", text, set()) == "N"
    assert PromptDefinitions.find_condition_problem("skyrim_prompt", "{if shout}S{end if}") is not None # Still unknown where Mantella's isn't


def test_the_preview_follows_the_ticks(profiles):
    profiles.add_condition("narration")
    assert profiles.preview_text("inner_monologue_prompt", "A{if narration}B{end if}", None) == "A"
    profiles.set_conditions_on(["narration"])
    assert profiles.preview_text("inner_monologue_prompt", "A{if narration}B{end if}", None) == "AB"


def test_mantella_uses_the_custom_conditions_from_startup(tmp_path, monkeypatch):
    """The Prompts tab's prompts in config.ini are checked when Mantella starts, so they must know them by then"""
    monkeypatch.setattr(PromptDefinitions, "_custom_conditions", NoCustomConditions())
    (tmp_path / "prompt_profiles.json").write_text(json.dumps({"conditions": {"narration": True}}), encoding="utf-8")
    config = ConfigLoader(str(tmp_path), game_override=GameEnum.SKYRIM, prompt_profiles_path=str(tmp_path / "prompt_profiles.json"))
    assert PromptDefinitions.custom_condition_names() == {"narration"}
    assert config.definitions.get_config_value_definition("memory_prompt").does_value_cause_error("A{if narration}B{end if}").is_success
