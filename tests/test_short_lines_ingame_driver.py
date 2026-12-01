"""The listening test for very short lines (tests/ingame/short_lines/short_lines_ingame.py) is only run by hand, in the game. These check
the parts of it that can go wrong without the game: its settings exist and leave the voice alone, the stand-in AI service gives the reply
the player asked for, and the report reads the subtitles plugin's log right"""
import os
import re
from datetime import datetime

import pytest
from openai import OpenAI

from src.config.config_loader import ConfigLoader
from tests.ingame.actions.actions_ingame import MODEL
from tests.ingame.short_lines import short_lines_ingame
from tests.ingame.short_lines.short_lines_ingame import MIN_WORDS, REPLIES, VOICE_KEYS, Replies, game_timeline, problems, settings_for_listening, start_stand_in
from tests.ingame.talk_settings.talk_settings_ingame import write_settings


def test_every_setting_the_test_changes_exists(tmp_path):
    ConfigLoader(str(tmp_path)) # Writes a config.ini with every setting
    assert write_settings(os.path.join(tmp_path, "config.ini"), settings_for_listening(5124, "0")) == []


def test_the_voice_stays_the_players_and_the_other_settings_are_the_defaults():
    settings = settings_for_listening(5124, "0")
    assert not set(VOICE_KEYS) & set(settings)
    assert settings["number_words_tts"] == "3"
    assert settings["wait_time_buffer"] == "0"


@pytest.mark.parametrize("what, reply", REPLIES)
def test_every_sentence_plays_as_its_own_line(what: str, reply: str):
    """No sentence has fewer words than Number of Words TTS, so none is joined to the one next to it, and at most 4, Max Sentences per
    Response's default"""
    sentences = [s for s in re.split(r"(?<=[.?!])\s+", reply) if s]
    assert len(sentences) <= 4
    assert all(len(s.split()) >= MIN_WORDS for s in sentences), [s for s in sentences if len(s.split()) < MIN_WORDS]


def test_a_typed_number_picks_that_reply_and_anything_else_the_next():
    replies = Replies()
    assert replies.pick("Hello there") == 0
    assert replies.pick("And then?") == 1
    assert replies.pick("(The location is now The Bannered Mare.) 5") == 4
    assert replies.pick("Go on") == 5
    assert replies.pick(str(len(REPLIES))) == len(REPLIES) - 1
    assert replies.pick("Again") == 0 # Back to the first after the last
    assert replies.pick("99") == 1 # Not a reply's number


def test_the_stand_in_answers_with_the_picked_reply(tmp_path):
    server = start_stand_in(0, str(tmp_path / "stand_in.log")) # Port 0: any free port
    try:
        client = OpenAI(api_key="abc123", base_url=f"http://127.0.0.1:{server.server_address[1]}/v1")
        streamed = "".join(chunk.choices[0].delta.content or "" for chunk in client.chat.completions.create(
            model=MODEL, messages=[{"role": "user", "content": "3"}], stream=True) if chunk.choices)
        assert streamed == REPLIES[2][1]
        whole = client.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": "next"}])
        assert whole.choices[0].message.content == REPLIES[3][1]
        with open(tmp_path / "stand_in.log", encoding="utf-8") as f:
            assert [line.split(" reply ")[1].split(" ")[0] for line in f] == ["3", "4"]
    finally:
        server.shutdown()


# As the subtitles plugin that ships with Mantella writes it: a line's start and its end are both "Received event"
SUBTITLES_LOG = """[2026-11-30 15:38:20.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 80001d8a with subtitle "Before the test."
[2026-11-30 15:38:26.659] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 8018b643 with subtitle "Though I should hope I look decent."
[2026-11-30 15:38:26.678] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:26.700] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 3a155
[2026-11-30 15:38:32.103] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:32.824] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 80001d8a with subtitle "Still, thank you."
[2026-11-30 15:38:32.844] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:38:34.000] [Global] [debug] [1] [Papyrus.cpp:27] Set inject for topic 8018b643 with subtitle "So, what's the plan?"
[2026-11-30 15:38:34.020] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:34.898] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 80001d8b
[2026-11-30 15:38:36.000] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:38.000] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
[2026-11-30 15:38:40.000] [Global] [debug] [1] [plugin.cpp:74] Received event, topic info ID is 8018b644
""".splitlines()


def test_the_timeline_has_each_line_since_the_start_with_the_games_reports_by_slot():
    timeline = game_timeline(SUBTITLES_LOG, datetime(2026, 11, 30, 15, 38, 25))
    assert [line["text"] for line in timeline] == ["Though I should hope I look decent.", "Still, thank you.", "So, what's the plan?"]
    assert [line["slot"] for line in timeline] == [2, 1, 2]
    assert [round(s, 3) for s in timeline[0]["events"]] == [0.019, 5.444] # Not the other topic info (3a155)
    # Its end came after the next line was told to start, and still counts as its own (slot 1), not the next line's (slot 2)
    assert [round(s, 3) for s in timeline[1]["events"]] == [0.02, 2.074]
    assert [round(s, 3) for s in timeline[2]["events"]] == [0.02, 2.0, 4.0, 6.0]


def test_a_line_played_again_and_a_line_started_on_top_of_another_are_pointed_out():
    found = problems(game_timeline(SUBTITLES_LOG, datetime(2026, 11, 30, 15, 38, 25)))
    assert len(found) == 2
    assert found[0] == 'OVERLAP: "So, what\'s the plan?" was told to start 0.90s before "Still, thank you." ended'
    assert found[1].startswith('PLAYED AGAIN: while "So, what\'s the plan?" was the latest line in its slot, the game reported 4 starts and ends')


@pytest.mark.parametrize("was_running, states, checks", [
    (False, [False, False, True, True, False, True], 5), # Started, then closed: the report comes. Not started again after
    (True, [True, False, True, False, True], 4), # Running with the player's settings: restarted with the test's, then closed
])
def test_the_report_comes_once_mantella_with_the_tests_settings_is_closed(monkeypatch, was_running, states, checks):
    asked = iter(states)
    calls = []

    def running(_folder):
        calls.append(1)
        return next(asked)

    monkeypatch.setattr(short_lines_ingame, "is_mantella_running", running)
    short_lines_ingame.wait_until_mantella_closes("folder", was_running, poll_seconds=0)
    assert len(calls) == checks


def test_lines_one_after_another_are_no_problem():
    timeline = game_timeline(SUBTITLES_LOG[:5], datetime(2026, 11, 30, 15, 38, 25))
    assert problems(timeline) == []
