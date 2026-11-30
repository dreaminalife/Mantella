import json
import os

from src.config.built_in_texts import BuiltInTexts, fingerprint
from src.config.config_file_writer import ConfigFileWriter
from src.config.config_loader import ConfigLoader
from src.config.past_built_in_texts import PAST_BUILT_IN_TEXTS

OLD_TEXT = "You are {name}.\nAn older built-in line."


def prompts(loader: ConfigLoader):
    return [value for group in loader.definitions.base_groups if group.identifier == "Prompts" for value in group.value]


def write_prompts(folder, prompts_by_name: dict[str, str]):
    lines = ["[Prompts]"] + [f"{name} = {ConfigFileWriter.escape_hash_symbols(json.dumps(text))}" for name, text in prompts_by_name.items()]
    with open(os.path.join(folder, "config.ini"), "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")


def saved_line(folder, name: str) -> bool:
    with open(os.path.join(folder, "config.ini"), encoding="utf-8") as file:
        return any(line.startswith(f"{name} = ") for line in file)


def saved_text(folder, name: str) -> str | None:
    """The text config.ini keeps for a setting, as Mantella reads it back: a text over several lines is written in JSON form, one line as it is"""
    with open(os.path.join(folder, "config.ini"), encoding="utf-8") as file:
        for line in file:
            if line.startswith(f"{name} = "):
                value = ConfigFileWriter.unescape_hash_symbols(line[len(f"{name} = "):].rstrip("\r\n"))
                try:
                    decoded = json.loads(value)
                    return decoded if isinstance(decoded, str) else value
                except ValueError:
                    return value
    return None


def test_the_fingerprint_ignores_indentation_and_empty_lines():
    assert fingerprint("A\n    B\n\nC  ") == fingerprint("A\nB\nC")
    assert fingerprint("A\nB") != fingerprint("A\nB changed")


def test_a_built_in_text_is_recognised_today_and_from_before():
    built_in = BuiltInTexts({"skyrim_prompt": frozenset({fingerprint(OLD_TEXT)})})
    current = "You are {name}.\n{note: what this does}\nToday's line."
    assert built_in.is_built_in("skyrim_prompt", "\n    ".join(OLD_TEXT.split("\n")), current) # an older one, saved indented
    assert built_in.is_built_in("skyrim_prompt", current, current)
    assert built_in.is_built_in("skyrim_prompt", "You are {name}.\nToday's line.", current) # saved before the notes were added


def test_a_text_the_player_changed_is_theirs():
    built_in = BuiltInTexts({"skyrim_prompt": frozenset({fingerprint(OLD_TEXT)})})
    current = "You are {name}.\nToday's line."
    assert not built_in.is_built_in("skyrim_prompt", "You are {name}.\nMy own line.", current)
    assert not built_in.is_built_in("skyrim_prompt", current + "\n{note: my own note}", current)
    assert not built_in.is_built_in("memory_prompt", OLD_TEXT, current) # another prompt's built-in text


def test_every_prompt_follows_its_built_in_text_and_has_its_history(tmp_path):
    loader = ConfigLoader(tmp_path)
    assert all(prompt.follows_built_in for prompt in prompts(loader))
    assert set(PAST_BUILT_IN_TEXTS) == {prompt.identifier for prompt in prompts(loader)}


def test_a_prompt_never_changed_is_not_saved(tmp_path):
    loader = ConfigLoader(tmp_path)
    assert not any(saved_line(tmp_path, prompt.identifier) for prompt in prompts(loader))


def test_a_saved_built_in_prompt_gets_the_newest_text_and_stops_being_saved(tmp_path):
    (tmp_path / "defaults").mkdir()
    defaults = {prompt.identifier: prompt.default_value for prompt in prompts(ConfigLoader(tmp_path / "defaults"))}
    indented = defaults["skyrim_prompt"].replace("\n", "\n        ")
    write_prompts(tmp_path, {"skyrim_prompt": indented, "memory_prompt": "My own memory prompt.", "vision_prompt": defaults["vision_prompt"]})
    loader = ConfigLoader(tmp_path)
    values = {prompt.identifier: prompt.value for prompt in prompts(loader)}
    assert values["skyrim_prompt"] == defaults["skyrim_prompt"]
    assert values["memory_prompt"] == "My own memory prompt."
    assert not saved_line(tmp_path, "skyrim_prompt") and not saved_line(tmp_path, "vision_prompt")
    assert saved_line(tmp_path, "memory_prompt")


def test_replacing_a_saved_prompt_backs_up_config_ini_first(tmp_path):
    (tmp_path / "defaults").mkdir()
    defaults = {prompt.identifier: prompt.default_value for prompt in prompts(ConfigLoader(tmp_path / "defaults"))}
    write_prompts(tmp_path, {"skyrim_prompt": defaults["skyrim_prompt"].replace("\n", "\n        ")})
    original = (tmp_path / "config.ini").read_text(encoding="utf-8")
    ConfigLoader(tmp_path)
    assert (tmp_path / "config_backup_0.ini").read_text(encoding="utf-8") == original


def test_a_prompt_that_is_already_not_saved_makes_no_backup(tmp_path):
    ConfigLoader(tmp_path)
    ConfigLoader(tmp_path)
    assert not (tmp_path / "config_backup_0.ini").exists()


def test_a_refused_prompt_of_the_players_stays_in_config_ini_until_they_change_it(tmp_path):
    broken = "You are {name}. {not_a_variable}"
    write_prompts(tmp_path, {"skyrim_prompt": broken})
    loader = ConfigLoader(tmp_path)
    prompt = loader.definitions.get_config_value_definition("skyrim_prompt")
    assert prompt.value == prompt.default_value # Used meanwhile
    assert saved_text(tmp_path, "skyrim_prompt") == broken
    loader.definitions.get_config_value_definition("radiant_end_prompt").value = "Another change." # config.ini is written again
    assert saved_text(tmp_path, "skyrim_prompt") == broken
    prompt.value = "You are {name}. Fixed."
    assert saved_text(tmp_path, "skyrim_prompt") == "You are {name}. Fixed."


def test_default_gives_up_a_refused_prompt(tmp_path):
    write_prompts(tmp_path, {"skyrim_prompt": "You are {name}. {not_a_variable}"})
    loader = ConfigLoader(tmp_path)
    prompt = loader.definitions.get_config_value_definition("skyrim_prompt")
    prompt.value = prompt.default_value # What Default does when the text kept in config.ini was refused
    assert not saved_line(tmp_path, "skyrim_prompt")
