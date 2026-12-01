"""Who speaks a line when a voice service fails"""
import logging
from unittest.mock import MagicMock

import pytest
import soundfile as sf

import src.output_manager as output_manager
from src.character_manager import Character
from src.config.definitions.tts_definitions import TTSEnum
from src.games.equipment import Equipment
from src.llm.output.drop_last_sentences import drop_last_sentences_buffer
from src.llm.sentence_content import SentenceContent, SentenceTypeEnum
from src.output_manager import ChatManager
from src.tts.clip_service import ClipVoiceService
from src.tts.registry import TRAINED, VoiceServiceInfo, VoiceServiceRegistry
from src.tts.ttsable import TTSable
from tests.tts.fake_voice_server import tone_wav

spoken_by: list[str] = []


class FakeNewService(ClipVoiceService):
    failing: set[str] = set()

    def built_in_voice(self, gender):
        return "alba" if gender == 1 else "george"

    def speak(self, text, voice, out_path):
        spoken_by.append(self.info.name)
        if self.info.name in FakeNewService.failing:
            raise ConnectionError("internet down")
        with open(out_path, "wb") as f:
            f.write(tone_wav())


class FakeOldService(TTSable):
    """Like Piper, XTTS or xVASynth: not one of the newer services"""
    failing: set[str] = set()

    def __init__(self, config, name):
        super().__init__(config)
        self.name = name

    def change_voice(self, voice, in_game_voice=None, csv_in_game_voice=None, advanced_voice_model=None, voice_accent=None, voice_gender=None, voice_race=None):
        self._last_voice = voice

    def tts_synthesize(self, voiceline, final_voiceline_file, synth_options):
        spoken_by.append(self.name)
        if self.name in FakeOldService.failing:
            raise RuntimeError("program crashed")
        with open(final_voiceline_file, "wb") as f:
            f.write(tone_wav())


@pytest.fixture
def registry(monkeypatch):
    spoken_by.clear()
    FakeNewService.failing = set()
    FakeOldService.failing = set()
    registry = VoiceServiceRegistry()
    for name in ("Online", "Setup", "Backup"):
        registry.add_built_in(VoiceServiceInfo(name, factory=lambda config, game, info: FakeNewService(config, info)))
    registry.add_built_in(VoiceServiceInfo("Old", factory=lambda config, game, info: FakeOldService(config, "Old"), kind=TRAINED, legacy_enum=TTSEnum.XVASYNTH))
    monkeypatch.setattr(output_manager, "voice_services", registry)
    return registry


def manager(voice_config, registry, default: str, backup: str = "Backup") -> ChatManager:
    voice_config.tts_service_name = default
    voice_config.tts_backup_service_name = backup
    default_service = registry.create(registry.find(default), voice_config, None)
    return ChatManager(voice_config, default_service, MagicMock())


def lydia(tts_service: str = "") -> Character:
    return Character("000A2C94", "000A2C94", "Lydia", 1, "<Race: NordRace (00013746)>", False, "", False, False, 0, False,
                     "FemaleEvenToned", "Female Even Toned", "FemaleEvenToned", "", "", Equipment({}), {}, tts_service=tts_service)


def say(chat_manager: ChatManager, character: Character):
    return chat_manager.generate_sentence(SentenceContent(character, "As you wish, my Thane.", SentenceTypeEnum.SPEECH, False))


def test_a_working_service_speaks_once(voice_config, registry):
    sentence = say(manager(voice_config, registry, "Online"), lydia())
    assert spoken_by == ["Online"] and sentence.voice_file and not sentence.error_message
    assert sf.info(sentence.voice_file).channels == 1


def test_a_failing_newer_service_is_tried_twice_then_the_backup_speaks(voice_config, registry):
    FakeNewService.failing = {"Online"}
    sentence = say(manager(voice_config, registry, "Online"), lydia())
    assert spoken_by == ["Online", "Online", "Backup"] and sentence.voice_file and not sentence.error_message


def test_an_npcs_own_newer_service_goes_to_the_backup_not_the_tts_service(voice_config, registry):
    FakeNewService.failing = {"Setup"}
    say(manager(voice_config, registry, "Online"), lydia(tts_service="setup"))
    assert spoken_by == ["Setup", "Setup", "Backup"]


def test_an_npcs_own_old_service_goes_to_the_tts_service_as_before(voice_config, registry):
    FakeOldService.failing = {"Old"}
    FakeNewService.failing = {"Online"}
    sentence = say(manager(voice_config, registry, "Online"), lydia(tts_service="Old"))
    assert spoken_by == ["Old", "Online", "Online", "Backup"] and not sentence.error_message


def shows_without_a_voice(sentence) -> bool:
    """The line goes to the game with a silent sound file as long as the line, so its subtitle shows and the conversation goes on"""
    if sentence.error_message or not sentence.voice_file.endswith(".wav") or sentence.voice_line_duration < ChatManager.SILENT_LINE_LEAST_SECONDS:
        return False
    info = sf.info(sentence.voice_file)
    return abs(info.duration - sentence.voice_line_duration) < 0.01 and not sf.read(sentence.voice_file)[0].any()


def test_when_everything_fails_the_line_shows_without_a_voice_instead_of_ending_the_conversation(voice_config, registry):
    FakeNewService.failing = {"Online", "Backup"}
    sentence = say(manager(voice_config, registry, "Online"), lydia())
    assert spoken_by == ["Online", "Online", "Backup", "Backup"] and shows_without_a_voice(sentence)
    assert sentence.text.strip() == "As you wish, my Thane."


def test_a_line_shown_without_a_voice_keeps_its_actions(voice_config, registry):
    FakeNewService.failing = {"Online", "Backup"}
    actions = [{"identifier": "mantella_npc_follow"}]
    sentence = manager(voice_config, registry, "Online").generate_sentence(
        SentenceContent(lydia(), "Lead the way.", SentenceTypeEnum.SPEECH, False, actions))
    assert shows_without_a_voice(sentence) and sentence.actions == actions and not sentence.is_system_generated_sentence


def test_a_line_without_a_voice_shows_about_as_long_as_it_takes_to_say():
    _, short = ChatManager.silent_line("Yes, my Thane.")
    _, long = ChatManager.silent_line(" ".join(["word"] * 20))
    assert short == ChatManager.SILENT_LINE_LEAST_SECONDS and long == 8.0


def test_a_language_without_spaces_counts_by_its_letters():
    """A 60-character Japanese line has no spaces: counted as one word, it would show for only 2 seconds"""
    japanese = "今日は市場で塩の値段について商人たちがまた言い争っていたので、私は少し立ち止まって聞いていた。"
    assert ChatManager.spoken_words(japanese) > 10 and ChatManager.silent_line(japanese)[1] > 4.0
    assert ChatManager.spoken_words("ไปตลาดกับฉันไหมวันนี้อากาศดีมาก") > 4 # Thai, without spaces either


@pytest.mark.parametrize("text", ["As you wish, my Thane.", "I spent the whole morning hauling firewood up from the river.", "Да, мой тан."])
def test_a_language_with_spaces_still_counts_its_words(text):
    assert ChatManager.spoken_words(text) == len(text.split())


def test_when_the_silent_line_cant_be_made_the_conversation_ends_as_before(voice_config, registry, monkeypatch):
    """Without a sound file the game would play an old line in its place"""
    def cant_write(text):
        raise PermissionError("the temp folder can't be written")
    monkeypatch.setattr(ChatManager, "silent_line", staticmethod(cant_write))
    FakeNewService.failing = {"Online", "Backup"}
    sentence = say(manager(voice_config, registry, "Online"), lydia())
    assert sentence.error_message and sentence.voice_file == ""


def test_a_backup_that_is_the_failing_service_is_not_tried_again(voice_config, registry):
    FakeNewService.failing = {"Online"}
    sentence = say(manager(voice_config, registry, "Online", backup="Online"), lydia())
    assert spoken_by == ["Online", "Online"] and shows_without_a_voice(sentence)


def test_a_failing_old_tts_service_goes_to_the_backup(voice_config, registry):
    FakeOldService.failing = {"Old"}
    sentence = say(manager(voice_config, registry, "Old"), lydia())
    assert spoken_by == ["Old", "Backup"] and sentence.voice_file and not sentence.error_message


def test_an_npcs_own_old_service_goes_to_an_old_tts_service_then_the_backup(voice_config, registry):
    registry.add_built_in(VoiceServiceInfo("Old2", factory=lambda config, game, info: FakeOldService(config, "Old2"), kind=TRAINED, legacy_enum=TTSEnum.XTTS))
    FakeOldService.failing = {"Old", "Old2"}
    sentence = say(manager(voice_config, registry, "Old2"), lydia(tts_service="Old"))
    assert spoken_by == ["Old", "Old2", "Backup"] and not sentence.error_message


def test_an_old_tts_service_with_no_backup_shows_the_line_without_a_voice(voice_config, registry):
    FakeOldService.failing = {"Old"}
    sentence = say(manager(voice_config, registry, "Old", backup="None"), lydia())
    assert spoken_by == ["Old"] and shows_without_a_voice(sentence)


def test_an_unknown_name_in_the_tts_service_column_uses_the_tts_service(voice_config, registry, caplog):
    say(manager(voice_config, registry, "Online"), lydia(tts_service="nobody"))
    assert spoken_by == ["Online"] and "Invalid TTS service 'nobody'" in caplog.text


def test_the_npc_speaks_with_their_voice_type_clip(voice_config, registry, tmp_path):
    import os
    os.makedirs(tmp_path / "voice_clips" / "voice_types")
    with open(tmp_path / "voice_clips" / "voice_types" / "FemaleEvenToned.wav", "wb") as f:
        f.write(tone_wav())
    (tmp_path / "voice_clips" / "voice_types" / "FemaleEvenToned.json").write_text("{}", encoding="utf-8") # what Mantella writes next to a clip
    chat_manager = manager(voice_config, registry, "Online")
    service = chat_manager.tts
    picks = []
    original = service.prepare_voice
    service.prepare_voice = lambda pick: picks.append(pick) or original(pick)
    say(chat_manager, lydia())
    assert picks[0].key == "femaleeventoned" and picks[0].clip_path.endswith("FemaleEvenToned.wav")


def test_a_newer_service_speaks_with_the_custom_voice_and_skips_advanced_voice_model(voice_config, registry, tmp_path):
    import os
    os.makedirs(tmp_path / "voice_clips" / "voice_types")
    for voice_type in ("FemaleEvenToned", "FemaleSultry", "NordFemaleCommoner"):
        with open(tmp_path / "voice_clips" / "voice_types" / f"{voice_type}.wav", "wb") as f:
            f.write(tone_wav())
        (tmp_path / "voice_clips" / "voice_types" / f"{voice_type}.json").write_text("{}", encoding="utf-8")
    chat_manager = manager(voice_config, registry, "Online")
    picks = []
    original = chat_manager.tts.prepare_voice
    chat_manager.tts.prepare_voice = lambda pick: picks.append(pick) or original(pick)
    npc = lydia()
    npc.advanced_voice_model = "NordFemaleCommoner"
    say(chat_manager, npc)
    npc.custom_voice = "FemaleSultry"
    say(chat_manager, npc)
    assert [pick.key for pick in picks] == ["femaleeventoned", "femalesultry"]


def test_an_old_service_still_gets_advanced_voice_model(voice_config, registry):
    npc = lydia()
    npc.advanced_voice_model, npc.custom_voice = "LydiaUniqueReworked", "FemaleSultry"
    chat_manager = manager(voice_config, registry, "Old")
    assert chat_manager.tts.named_voice(npc) == "LydiaUniqueReworked"


def test_stopping_stops_every_service_but_the_one_kept(voice_config, registry):
    chat_manager = manager(voice_config, registry, "Online")
    say(chat_manager, lydia(tts_service="setup")) # starts the NPC's own service too
    stopped = []
    for name in ("Online", "Setup"):
        instance = chat_manager._get_or_create_tts(registry.find(name))
        instance.stop = (lambda n=name: stopped.append(n))
    chat_manager.stop_voice_services(keep=chat_manager.tts)
    assert stopped == ["Setup"]


def test_the_backup_starts_only_when_a_line_needs_it(voice_config, registry):
    started = []
    backup = registry.find("Backup")
    original = backup.factory
    backup.factory = lambda config, game, info: started.append(info.name) or original(config, game, info)
    chat_manager = manager(voice_config, registry, "Online")
    say(chat_manager, lydia())
    assert started == []
    FakeNewService.failing = {"Online"}
    say(chat_manager, lydia())
    assert started == ["Backup"]


def test_the_backup_starts_with_the_game_so_it_is_ready_when_a_line_fails(voice_config, registry):
    started = []
    backup = registry.find("Backup")
    original = backup.factory
    backup.factory = lambda config, game, info: started.append(info.name) or original(config, game, info)
    chat_manager = manager(voice_config, registry, "Online")
    chat_manager.start_backup_voice_service()
    assert started == ["Backup"]
    FakeNewService.failing = {"Online"}
    say(chat_manager, lydia())
    assert started == ["Backup"] and spoken_by[-1] == "Backup" # the one started with the game speaks, not a second one


def test_the_backup_starts_with_the_game_only_for_a_newer_tts_service(voice_config, registry):
    started = []
    backup = registry.find("Backup")
    original = backup.factory
    backup.factory = lambda config, game, info: started.append(info.name) or original(config, game, info)
    manager(voice_config, registry, "Old").start_backup_voice_service() # Piper, XTTS and xVASynth rarely fail: it starts when a line needs it
    manager(voice_config, registry, "Backup").start_backup_voice_service() # the TTS Service is the backup itself
    assert started == ["Backup"] # only the TTS Service made in the second manager


def test_the_log_names_the_failing_service_once(voice_config, registry, caplog):
    FakeNewService.failing = {"Online"}
    say(manager(voice_config, registry, "Online"), lydia())
    assert "Online failed: internet down. Backup speaks the line instead." in caplog.text
    assert "Online failed: Online failed" not in caplog.text and "internet down.." not in caplog.text


def test_the_log_names_who_speaks_with_which_voice(voice_config, registry, caplog):
    caplog.set_level(logging.DEBUG)
    say(manager(voice_config, registry, "Online"), lydia())
    assert "TTS for Lydia: Online speaks with built-in voice 'alba'. If it fails: Backup" in caplog.text


def test_the_log_says_the_backup_spoke_and_with_which_voice(voice_config, registry, caplog):
    caplog.set_level(logging.DEBUG)
    FakeNewService.failing = {"Online"}
    say(manager(voice_config, registry, "Online"), lydia())
    assert "Backup spoke the line with built-in voice 'alba'" in caplog.text and "TTS for Lydia: Backup speaks with built-in voice 'alba'" in caplog.text


def test_the_log_names_the_backup_for_an_old_tts_service(voice_config, registry, caplog):
    caplog.set_level(logging.DEBUG)
    say(manager(voice_config, registry, "Old"), lydia())
    assert "TTS for Lydia: FakeOldService speaks with voice 'Female Even Toned'. If it fails: Backup" in caplog.text


class Collected(list):
    """Stands in for the queue the game takes lines from"""
    put = list.append


def queue_line(chat_manager: ChatManager, text: str, actions: list | None = None) -> Collected:
    collected = Collected()
    chat_manager._queue_parsed_sentence(SentenceContent(lydia(), text, SentenceTypeEnum.SPEECH, False, actions), drop_last_sentences_buffer(0), collected)
    return collected


@pytest.mark.parametrize("text", ["...", " … ", "—", "?!"])
def test_a_line_with_no_words_is_skipped_and_never_sent_to_a_voice_service(voice_config, registry, text):
    assert queue_line(manager(voice_config, registry, "Old"), text) == [] and spoken_by == []


def test_a_line_with_no_words_still_does_its_actions(voice_config, registry):
    actions = [{"identifier": "mantella_npc_follow"}]
    collected = queue_line(manager(voice_config, registry, "Old"), "...", actions)
    assert spoken_by == [] and len(collected) == 1 and not collected[0].text.strip() and collected[0].actions == actions


@pytest.mark.parametrize("text", ["Да.", "はい。", "No.", "Ok", "Hm", "I", "はい"])
def test_a_short_line_with_words_in_any_language_is_spoken(voice_config, registry, text):
    collected = queue_line(manager(voice_config, registry, "Old"), text)
    assert spoken_by == ["Old"] and collected[0].voice_file


def say_text(chat_manager: ChatManager, text: str, actions: list | None = None):
    return chat_manager.generate_sentence(SentenceContent(lydia(), text, SentenceTypeEnum.SPEECH, False, actions))


@pytest.mark.parametrize("text", ["Ok", "Hm", "I"])
def test_a_line_of_one_or_two_letters_is_spoken(voice_config, registry, text):
    """It used to go to the game with no sound file, and the game played an old line in its place"""
    sentence = say_text(manager(voice_config, registry, "Online"), text)
    assert spoken_by == ["Online"] and sentence.voice_file and not shows_without_a_voice(sentence)
    assert not sentence.is_system_generated_sentence # A line the NPC said, so it stays in the conversation


def test_a_line_of_one_or_two_letters_the_service_cant_say_shows_without_a_voice_not_with_the_backup(voice_config, registry, caplog):
    caplog.set_level(logging.DEBUG)
    FakeNewService.failing = {"Online"}
    sentence = say_text(manager(voice_config, registry, "Online"), "Ok")
    assert spoken_by == ["Online", "Online"] and shows_without_a_voice(sentence)
    assert "If it fails" not in caplog.text


def test_a_line_of_one_or_two_letters_an_old_service_cant_say_shows_without_a_voice(voice_config, registry):
    FakeOldService.failing = {"Old"}
    sentence = say_text(manager(voice_config, registry, "Old"), "Hm")
    assert spoken_by == ["Old"] and shows_without_a_voice(sentence)


def test_an_npcs_own_old_service_still_goes_to_the_tts_service_for_a_line_of_one_or_two_letters(voice_config, registry):
    FakeOldService.failing = {"Old"}
    chat_manager = manager(voice_config, registry, "Online")
    sentence = chat_manager.generate_sentence(SentenceContent(lydia(tts_service="Old"), "Ok", SentenceTypeEnum.SPEECH, False))
    assert spoken_by == ["Old", "Online"] and sentence.voice_file and not shows_without_a_voice(sentence)


def test_a_three_letter_line_still_gets_the_backup(voice_config, registry):
    FakeNewService.failing = {"Online"}
    sentence = say_text(manager(voice_config, registry, "Online"), "No.")
    assert spoken_by == ["Online", "Online", "Backup"] and not shows_without_a_voice(sentence)


@pytest.mark.parametrize("text", ["...", "?", "!!"])
def test_a_line_with_no_words_from_elsewhere_shows_without_a_voice_and_no_service_is_asked(voice_config, registry, text):
    """Not from the AI's reply (those are skipped before): e.g. the player's own line, voiced"""
    sentence = say_text(manager(voice_config, registry, "Online"), text)
    assert spoken_by == [] and shows_without_a_voice(sentence)


def test_a_line_with_only_actions_goes_to_the_game_with_no_sound(voice_config, registry):
    actions = [{"identifier": "mantella_npc_follow"}]
    sentence = say_text(manager(voice_config, registry, "Online"), "", actions)
    assert spoken_by == [] and sentence.voice_file == "" and sentence.actions == actions and not sentence.text.strip()
