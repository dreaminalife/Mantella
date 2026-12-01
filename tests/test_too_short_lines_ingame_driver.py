"""The listening test for lines under 3 characters (tests/ingame/too_short_lines/too_short_lines_ingame.py) is only run by hand, in the
game. These check the parts of it that can go wrong without the game: its settings exist and leave the voice alone, each reply reaches the
game as the test says (Mantella's real reply handling), and the report reads the subtitles plugin's log right"""
import os
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from src.config.config_loader import ConfigLoader
from src.config.definitions.llm_definitions import NarrationHandlingEnum
from src.llm.message_thread import message_thread
from src.llm.sentence_queue import SentenceQueue
from src.output_manager import ChatManager
from tests.ingame.short_lines.short_lines_ingame import game_timeline
from tests.ingame.too_short_lines.too_short_lines_ingame import REPLIES, VOICE_KEYS, findings, is_too_short, settings_for_listening
from tests.ingame.talk_settings.talk_settings_ingame import write_settings
from tests.test_output_manager import MockAIClient


def test_every_setting_the_test_changes_exists(tmp_path):
    ConfigLoader(str(tmp_path)) # Writes a config.ini with every setting
    assert write_settings(os.path.join(tmp_path, "config.ini"), settings_for_listening(5125)) == []


def test_the_voice_stays_the_players():
    assert not set(VOICE_KEYS) & set(settings_for_listening(5125))


async def lines_of(reply: str, default_config, piper, character, characters, monkeypatch) -> list[tuple[str, str]]:
    """What Mantella sends to the game for this reply, with the test's settings: (text, sound file) for each line"""
    piper.synthesize = MagicMock(return_value="voiced.wav")
    monkeypatch.setattr("src.utils.get_audio_duration", lambda *args, **kwargs: 1.0)
    default_config.number_words_tts = 3
    default_config.max_response_sentences_single = 4
    default_config.narration_handling = NarrationHandlingEnum.CUT_NARRATIONS
    manager = ChatManager(default_config, piper, MockAIClient([reply]))
    queue = SentenceQueue()
    await manager.process_response(character, queue, message_thread(default_config, None), characters, [])
    lines = []
    while (sentence := queue.get_next_sentence()) is not None:
        if sentence.text.strip():
            lines.append((sentence.text.strip(), sentence.voice_file))
    return lines


@pytest.mark.asyncio
async def test_the_first_reply_fills_both_slots_with_voiced_lines(default_config, piper, example_skyrim_npc_character, example_characters_pc_to_npc, monkeypatch):
    lines = await lines_of(REPLIES[0][1], default_config, piper, example_skyrim_npc_character, example_characters_pc_to_npc, monkeypatch)
    assert len(lines) == 2 and all(voice == "voiced.wav" for _text, voice in lines)


@pytest.mark.asyncio
@pytest.mark.parametrize("what, reply", REPLIES[1:])
async def test_each_other_reply_sends_a_voiced_line_under_3_characters(what, reply, default_config, piper, example_skyrim_npc_character,
                                                                       example_characters_pc_to_npc, monkeypatch):
    """The case the test is for. Before the fix it went to the game with no sound file, and the game played whatever was left in the slot"""
    lines = await lines_of(reply, default_config, piper, example_skyrim_npc_character, example_characters_pc_to_npc, monkeypatch)
    assert [voice for text, voice in lines if is_too_short(text)] == ["voiced.wav"]
    assert "shrugs" not in " ".join(text for text, _voice in lines) # The narration is cut


# As the subtitles plugin that ships with Mantella writes it: a line's start and its end are both "Received event"
SUBTITLES_LOG = """[2026-11-30 15:38:26.659] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 80001d8a with subtitle "I stacked the last of the firewood."
[2026-11-30 15:38:26.678] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:38:31.678] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:38:32.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 8018b643 with subtitle "The road will be closed."
[2026-11-30 15:38:32.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:35.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:40.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 80001d8a with subtitle "Hm"
[2026-11-30 15:38:40.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:38:45.000] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:38:50.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 8018b643 with subtitle "Ah"
[2026-11-30 15:38:50.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:50.100] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
""".splitlines()


def test_a_short_line_as_long_as_the_old_sound_is_an_old_line_and_a_short_one_is_its_own():
    found, old_lines = findings(game_timeline(SUBTITLES_LOG, datetime(2026, 11, 30, 15, 38, 25)))
    assert old_lines == 1 and len(found) == 2
    assert found[0].startswith('PLAYED AN OLD LINE: "Hm" played for 5.0s') and 'from "I stacked the last of the firewood.", which played for 5.0s' in found[0]
    assert found[1].startswith('"Ah" played for 0.1s: its own sound') and '"The road will be closed."' in found[1]


def later_lines(text: str, seconds: float) -> list[str]:
    """A longer line in slot 2, then *text* in slot 1, playing for *seconds*"""
    end = f"{5.020 + seconds:06.3f}"
    return f"""[2026-11-30 15:38:55.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 8018b643 with subtitle "Pack your things tonight."
[2026-11-30 15:38:55.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:58.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:39:05.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 80001d8a with subtitle "{text}"
[2026-11-30 15:39:05.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:39:{end}] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
""".splitlines()


def test_a_short_line_after_another_in_its_slot_names_the_longer_line_whose_sound_is_old():
    """Before the fix, "Hm" wrote no sound file into slot 1, so "Ok" after it still found the firewood line's sound there"""
    found, old_lines = findings(game_timeline(SUBTITLES_LOG[:9] + later_lines("Ok", 5.0), datetime(2026, 11, 30, 15, 38, 25)))
    assert old_lines == 2
    assert found[1].startswith('PLAYED AN OLD LINE: "Ok" played for 5.0s') and 'from "I stacked the last of the firewood."' in found[1]


def test_a_short_line_shown_without_a_voice_is_its_own_sound():
    """The 2-second silence when the voice service couldn't say it"""
    found, old_lines = findings(game_timeline(SUBTITLES_LOG[:6] + later_lines("Ok", 2.0), datetime(2026, 11, 30, 15, 38, 25)))
    assert old_lines == 0 and found[0].startswith('"Ok" played for 2.0s: its own sound')


def test_a_long_short_line_not_as_long_as_the_old_sound_is_pointed_out_but_not_counted():
    found, old_lines = findings(game_timeline(SUBTITLES_LOG[:6] + later_lines("Ok", 3.5), datetime(2026, 11, 30, 15, 38, 25)))
    assert old_lines == 0 and found[0].startswith('LONGER THAN EXPECTED: "Ok" played for 3.5s')


def test_long_lines_are_not_looked_at():
    assert findings(game_timeline(SUBTITLES_LOG[:6], datetime(2026, 11, 30, 15, 38, 25))) == ([], 0)
