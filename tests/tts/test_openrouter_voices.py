"""OpenRouter (Step 15): a voice's clips sent with every line as one MP3, HeyGen's models with the HeyGen section's own Similarity and
Expressiveness and its tags, any other model with none, the raw sound put into a WAV, each refusal said plainly, the key (its own file,
else the chat key when the chat AI runs through OpenRouter), and models added by name after OpenRouter is asked about them"""
import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
import soundfile as sf

from src.stt_backends import keys
from src.tts import online_service, openrouter, voice_setups
from src.tts.clip_service import VoiceServiceFailure
from src.tts.model_catalog import OPENROUTER_MODELS
from src.tts.openrouter import OpenRouter
from src.tts.registry import voice_services
from src.tts.voice_picker import BUILT_IN, VOICE_TYPE_CLIP, VoicePick, VoiceSpeaker
from src.tts.voice_style import HEYGEN_EXPRESSIVENESS, HEYGEN_SIMILARITY, OpenRouterStyle, ServiceStyle, style_for
from src.voice_clips.clip_store import VOICE_TYPES
from tests.tts.fake_voice_server import tone_wav

FREE = "heygen/heygen-voice-1-turbo:free"


def pcm(seconds: float = 0.5, rate: int = 44100) -> bytes:
    t = np.arange(int(rate * seconds)) / rate
    return (0.5 * np.sin(2 * np.pi * 220 * t) * 32767).astype("<i2").tobytes()


class FakeOpenRouter:
    """Answers what Mantella asks OpenRouter, and records the lines"""

    def __init__(self) -> None:
        self.spoken: list[dict] = []
        self.headers: list[dict] = []
        self.refusal: tuple[int, dict] | None = None
        self.reply: tuple[bytes, str] = (pcm(), "audio/pcm;rate=44100;channels=1")
        self.key_data: dict = {"label": "sk-or-v1-abc...", "is_free_tier": True, "limit_remaining": None}
        self.models = {
            "heygen/heygen-voice-1-turbo": {"id": "heygen/heygen-voice-1-turbo", "input_modalities": [
                {"type": "text"}, {"type": "audio", "supported_inputs": {"references": {"type": "integer", "min": 1, "max": 1}}}],
                "output_modalities": [{"type": "speech", "supported_parameters": {"voice": {"type": "enum", "values": ["nadine", "bram"]},
                                                                                   "response_format": {"type": "enum", "values": ["pcm"]}}}]},
            "elevenlabs/eleven-v3": {"id": "elevenlabs/eleven-v3", "input_modalities": [{"type": "text"}],
                "output_modalities": [{"type": "speech", "supported_parameters": {"voice": {"type": "enum", "values": ["george", "sarah"]},
                                                                                   "response_format": {"type": "enum", "values": ["mp3", "pcm"]}}}]},
        }
        self.asked_models: list[str] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, code: int, body, content_type: str = "application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                server.headers.append(dict(self.headers))
                if self.path != "/audio/speech":
                    return self.send(404, {})
                if server.refusal:
                    return self.send(*server.refusal)
                server.spoken.append(request)
                self.send(200, *server.reply)

            def do_GET(self):
                if self.path == "/key":
                    if self.headers.get("Authorization") != "Bearer secret":
                        return self.send(401, {"error": {"code": 401, "message": "User not found."}})
                    return self.send(200, {"data": server.key_data})
                prefix = "/audio/speech/models/"
                if self.path.startswith(prefix):
                    model_id = self.path[len(prefix):]
                    server.asked_models.append(model_id)
                    found = server.models.get(model_id)
                    return self.send(200, {"data": found}) if found else self.send(404, {"error": {"code": 404, "message": "Model not found"}})
                self.send(404, {})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture(autouse=True)
def no_problems_left():
    yield
    online_service.set_problem(openrouter.NAME, None)


@pytest.fixture
def fake(monkeypatch):
    server = FakeOpenRouter()
    monkeypatch.setattr(OpenRouter, "API_URL", server.url)
    monkeypatch.setattr(openrouter, "API_URL", server.url)
    yield server
    server.close()


@pytest.fixture
def key_files(monkeypatch):
    """The key files, faked: file name -> key"""
    found = {openrouter.KEY_FILE: "secret"}
    monkeypatch.setattr(keys, "read_key", lambda name: found.get(name, ""))
    return found


def make(voice_config, **settings):
    for name, value in settings.items():
        setattr(voice_config, name, value)
    return OpenRouter(voice_config, voice_services.find(openrouter.NAME))


def clip(tmp_path, name: str = "clip.wav", seconds: float = 0.5) -> str:
    path = tmp_path / name
    path.write_bytes(tone_wav(seconds))
    return str(path)


def test_it_is_listed_as_an_online_service_with_heygens_models():
    info = voice_services.find("openrouter")
    assert info.name == "OpenRouter" and info.runs_online and not info.accepts_ipa and info.clip_seconds == 60.0
    assert [m.id for m in OPENROUTER_MODELS.offered()] == [FREE, "heygen/heygen-voice-1-turbo", "heygen/heygen-voice-1"]
    assert OPENROUTER_MODELS.default().id == FREE and OPENROUTER_MODELS.default().voices == {"male": "bram", "female": "nadine"}


def test_a_cloned_voice_sends_its_clips_as_one_mp3_with_every_line(voice_config, tmp_path, fake, key_files):
    service = make(voice_config)
    pick = VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path))
    service.voice_into("Hello there.", pick, str(tmp_path / "one.wav"))
    service.voice_into("Hello again.", pick, str(tmp_path / "two.wav"))
    first, second = fake.spoken
    data = first["input_references"][0]["input_audio"]["data"]
    assert first["input_references"][0]["type"] == "input_audio" and data.startswith("data:audio/mpeg;base64,")
    assert base64.b64decode(data.split(",", 1)[1])[:3] == b"ID3" and second["input_references"] == first["input_references"]
    assert "voice" not in first and first["model"] == FREE and first["response_format"] == "pcm" and "speed" not in first
    assert fake.headers[0]["Authorization"] == "Bearer secret"
    assert sf.info(str(tmp_path / "one.wav")).duration > 0 # the raw sound became a WAV


def test_a_built_in_voice_sends_its_name(voice_config, tmp_path, fake, key_files):
    service = make(voice_config)
    service.voice_into("Hello.", VoicePick(BUILT_IN, service.built_in_voice(1), None), str(tmp_path / "one.wav"))
    service.voice_into("Hello.", VoicePick(BUILT_IN, service.built_in_voice(0), None), str(tmp_path / "two.wav"))
    assert [r["voice"] for r in fake.spoken] == ["nadine", "bram"] and "input_references" not in fake.spoken[0]


def test_heygens_settings_are_the_heygen_sections_for_the_same_model(voice_config, tmp_path, fake, key_files):
    service = make(voice_config, heygen_similarity="Very high", heygen_expressiveness=0.9)
    lydia = VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path, "lydia.wav"))
    service.voice_into("Hello.", lydia, str(tmp_path / "one.wav"))
    assert fake.spoken[-1]["provider"] == {"options": {"heygen": {"similarity": "extra_high", "expressiveness_boost": 0.9, "language": "en"}}}
    service._clips.set_voice_setting(VOICE_TYPES, "femalenord", "heygen_expressiveness", 0.2, "heygen-voice-1-turbo") # Lydia's own, set under HeyGen
    service.voice_into("Hello.", lydia, str(tmp_path / "two.wav"))
    assert fake.spoken[-1]["provider"]["options"]["heygen"]["expressiveness_boost"] == 0.2


def test_heygens_values_kept_for_turbo_count_while_its_section_shows_another_model(voice_config, tmp_path, fake, key_files):
    stored = {"current": "heygen-voice-1-turbo-free", "models": {"heygen-voice-1-turbo": {"heygen_expressiveness": 0.3, "heygen_similarity": "Medium"}}}
    service = make(voice_config, heygen_model_settings=json.dumps(stored), heygen_expressiveness=0.9)
    service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert fake.spoken[-1]["provider"]["options"]["heygen"] == {"similarity": "medium", "expressiveness_boost": 0.3, "language": "en"}


def test_a_language_heygen_doesnt_speak_is_left_out(voice_config, tmp_path, fake, key_files):
    service = make(voice_config, language="ha")
    service.voice_into("Sannu.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert "language" not in fake.spoken[-1]["provider"]["options"]["heygen"]


def test_heygens_tags_are_written_its_way_with_audio_tags_on(voice_config, tmp_path, fake, key_files):
    service = make(voice_config, openrouter_audio_tags=True)
    pick = VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path))
    service.voice_into("[sigh] [laugh] Fine. [angry] Go.", pick, str(tmp_path / "one.wav"), use_word_lists=False)
    assert fake.spoken[-1]["input"] == "[sighs] Fine. [angry] Go."
    assert openrouter.voice_tags(voice_config).sounds and "angry" in openrouter.voice_tags(voice_config).moods


def test_a_model_with_no_rules_gets_no_tags_and_no_provider_options(voice_config, tmp_path, fake, key_files):
    service = make(voice_config, openrouter_model="elevenlabs/eleven-v3", openrouter_audio_tags=True)
    service.voice_into("[laugh] Fine. [angry] Go.", VoicePick(BUILT_IN, "george", None), str(tmp_path / "one.wav"), use_word_lists=False)
    request = fake.spoken[-1]
    assert request["input"] == "Fine. Go." and "provider" not in request and request["voice"] == "george"
    assert not openrouter.voice_tags(voice_config).any and not OPENROUTER_MODELS.picked(voice_config).takes("openrouter_audio_tags")
    assert HEYGEN_SIMILARITY not in style_for(voice_config, voice_services.find("OpenRouter")).settings()


def test_fields_to_send_are_merged_in_and_win(voice_config, tmp_path, fake, key_files):
    service = make(voice_config, openrouter_extra_request='{"provider": {"options": {"heygen": {"language": "de"}}}, "seed": 4}')
    service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    request = fake.spoken[-1]
    assert request["provider"]["options"]["heygen"]["language"] == "de" and request["provider"]["options"]["heygen"]["similarity"] == "max"
    assert request["seed"] == 4


def test_an_mp3_answer_is_written_as_it_is(voice_config, tmp_path, fake, key_files):
    from src.tts.openrouter import clip_mp3
    mp3 = clip_mp3([clip(tmp_path)])
    fake.reply = (mp3, "audio/mpeg")
    service = make(voice_config)
    service.speak_with("Hello.", "nadine", str(tmp_path / "raw.mp3"))
    assert (tmp_path / "raw.mp3").read_bytes() == mp3


def test_raw_sound_is_read_at_the_rate_openrouter_names(voice_config, tmp_path, fake, key_files):
    fake.reply = (pcm(1.0, 24000), "audio/pcm;rate=24000;channels=1")
    make(voice_config).speak_with("Hello.", "nadine", str(tmp_path / "raw.wav"))
    info = sf.info(str(tmp_path / "raw.wav"))
    assert info.samplerate == 24000 and round(info.duration, 2) == 1.0


@pytest.mark.parametrize("status,said", [
    (401, "doesn't accept your key"),
    (402, "Add credit"),
    (429, "50 a day"),
    (404, "has no voice model called heygen/heygen-voice-1-turbo:free"),
])
def test_a_refusal_pauses_speaking_and_says_why(voice_config, tmp_path, fake, key_files, status, said):
    fake.refusal = (status, {"error": {"code": status, "message": "Refused"}})
    service = make(voice_config)
    with pytest.raises(VoiceServiceFailure): # the backup service speaks
        service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert said in service.why_not and not service.is_ready() and said in online_service.problem(openrouter.NAME)


def test_a_paid_model_too_busy_sends_only_that_line_to_the_backup(voice_config, tmp_path, fake, key_files):
    fake.refusal = (429, {"error": {"code": 429, "message": "Rate limit exceeded"}})
    service = make(voice_config, openrouter_model="heygen/heygen-voice-1-turbo")
    with pytest.raises(VoiceServiceFailure):
        service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert service.is_ready() and "50 a day" not in online_service.problem(openrouter.NAME)


def test_privacy_settings_that_block_a_model_are_named(voice_config, tmp_path, fake, key_files):
    fake.refusal = (404, {"error": {"code": 404, "message": "No endpoints found matching your data policy (Free model publication)"}})
    service = make(voice_config)
    with pytest.raises(VoiceServiceFailure):
        service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert openrouter.PRIVACY_PAGE in service.why_not and "has no voice model" not in service.why_not


def test_fields_to_send_it_refuses_are_blamed(voice_config, tmp_path, fake, key_files):
    fake.refusal = (400, {"error": {"code": 400, "message": "provider.options.heygen.seed is invalid or not supported for this voice"}})
    service = make(voice_config, openrouter_extra_request='{"provider": {"options": {"heygen": {"seed": 4}}}}')
    with pytest.raises(VoiceServiceFailure):
        service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert "Settings Mantella doesn't have yet" in service.why_not


def test_a_server_error_is_tried_again_and_doesnt_pause(voice_config, tmp_path, fake, key_files):
    fake.refusal = (502, {"error": {"code": 502, "message": "Provider returned error"}})
    service = make(voice_config)
    with pytest.raises(VoiceServiceFailure):
        service.voice_into("Hello.", VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path)), str(tmp_path / "one.wav"))
    assert service.is_ready() and online_service.problem(openrouter.NAME) == ""


def test_the_chat_key_is_used_only_when_the_chat_ai_runs_through_openrouter(voice_config, key_files):
    del key_files[openrouter.KEY_FILE]
    key_files["GPT_SECRET_KEY.txt"] = "chat"
    assert make(voice_config, llm_api="OpenAI")._api_key == ""
    assert make(voice_config, llm_api="OpenRouter")._api_key == "chat"
    key_files[openrouter.KEY_FILE] = "own"
    assert make(voice_config, llm_api="OpenRouter")._api_key == "own" # its own file comes first


def test_a_key_saved_in_the_chat_key_box_is_used_from_the_next_line(voice_config, key_files, monkeypatch, tmp_path):
    del key_files[openrouter.KEY_FILE]
    key_files["GPT_SECRET_KEY.txt"] = "old"
    service = make(voice_config, llm_api="OpenRouter")
    assert service._api_key == "old"
    (tmp_path / "GPT_SECRET_KEY.txt").write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(keys, "find_key_file", lambda name: tmp_path / name if (tmp_path / name).is_file() else None)
    keys.save_key("GPT_SECRET_KEY.txt", "new") # the chat key box
    key_files["GPT_SECRET_KEY.txt"] = "new"
    assert service._api_key == "new"
    voice_setups.note_key_saved(openrouter.KEY_FILE) # Save key on the OpenRouter panel
    key_files[openrouter.KEY_FILE] = "panel"
    assert service._api_key == "panel"


def test_check_my_key_says_whether_free_models_are_limited_to_50_a_day(fake):
    assert "Your key works" in OpenRouter.check_key("secret", "") and "50 lines a day" in OpenRouter.check_key("secret", "")
    fake.key_data = {"is_free_tier": False, "limit_remaining": 4.5}
    assert "50 lines" not in OpenRouter.check_key("secret", "") and "$4.50 left" in OpenRouter.check_key("secret", "")
    assert "doesn't accept this key" in OpenRouter.check_key("wrong", "")


def test_adding_a_model_asks_openrouter_without_its_variant(fake):
    assert openrouter.model_facts("heygen/heygen-voice-1-turbo:nitro")["recording"] and fake.asked_models == ["heygen/heygen-voice-1-turbo"]
    assert openrouter.model_facts("nobody/no-such-model") is None
    eleven = openrouter.model_facts("elevenlabs/eleven-v3")
    assert eleven == {"recording": False, "voices": ["george", "sarah"], "formats": ["mp3", "pcm"]}


def test_an_added_model_that_cant_copy_voices_speaks_with_its_first_own_voice(voice_config, tmp_path, fake, key_files):
    facts = {"elevenlabs/eleven-v3": {"recording": False, "voices": ["george", "sarah"], "formats": ["mp3", "pcm"]}}
    service = make(voice_config, openrouter_model="elevenlabs/eleven-v3", openrouter_model_facts=json.dumps(facts))
    assert not service.clones_voices and not service.can_copy_voices and "doesn't copy voices" in service.why_not
    from src.tts.clip_service import ClipVoiceService
    pick = VoicePick(VOICE_TYPE_CLIP, "femalenord", clip(tmp_path))
    original = ClipVoiceService.pick_voice
    try:
        ClipVoiceService.pick_voice = lambda self, speaker, named_voice=None: pick
        chosen = service.pick_voice(VoiceSpeaker(gender=1, voice_type="FemaleNord"))
    finally:
        ClipVoiceService.pick_voice = original
    assert chosen.kind == BUILT_IN and chosen.key == "george" and service.has_voice("Sarah")


def test_the_add_button_saves_what_openrouter_says_and_refuses_unknown_models(fake, tmp_path):
    from tests.tts.test_model_catalog import page
    from src.ui.online_voices_ui import ModelListUI
    config = page(tmp_path)
    ui = ModelListUI.__new__(ModelListUI)
    ui.config, ui.name, ui.models = config, "OpenRouter", OPENROUTER_MODELS
    assert "has no voice model called nobody/x" in ui._ModelListUI__look_up("nobody/x")
    assert ui._ModelListUI__look_up("elevenlabs/eleven-v3") == ""
    assert OPENROUTER_MODELS.facts(config, "elevenlabs/eleven-v3")["voices"] == ["george", "sarah"]


# ---- the settings shared with the HeyGen section ----

def test_openrouters_style_hands_heygens_settings_to_the_heygen_section(tmp_path):
    from tests.tts.test_model_catalog import page
    config = page(tmp_path)
    style = style_for(config, voice_services.find("OpenRouter"))
    assert isinstance(style, OpenRouterStyle) and HEYGEN_SIMILARITY in style.settings(per_voice=True)
    config.definitions.get_config_value_definition("heygen_expressiveness").value = 0.8 # on HeyGen's part, showing Turbo
    assert style.page_value(HEYGEN_EXPRESSIVENESS) == 0.8


def test_a_fixed_model_style_reads_and_writes_that_models_values(tmp_path):
    from tests.tts.test_model_catalog import page, value
    config = page(tmp_path)
    heygen = ServiceStyle(config, "HeyGen")
    heygen.show_model("heygen-voice-1-turbo")
    turbo = ServiceStyle(config, "HeyGen", "heygen-voice-1-turbo")
    assert turbo.set_page_value(HEYGEN_EXPRESSIVENESS, 0.7) and value(config, "heygen_expressiveness") == 0.7 # the page shows Turbo
    other = ServiceStyle(config, "HeyGen", "heygen-voice-1")
    assert other.set_page_value(HEYGEN_EXPRESSIVENESS, 0.1) and value(config, "heygen_expressiveness") == 0.7 # kept for the other model
    assert other.page_value(HEYGEN_EXPRESSIVENESS) == 0.1 and turbo.page_value(HEYGEN_EXPRESSIVENESS) == 0.7
    assert heygen.show_model("heygen-voice-1")["heygen_expressiveness"] == 0.1 # shown when the HeyGen section picks it
    assert not turbo.set_page_value(HEYGEN_SIMILARITY, "Not a choice")


def test_the_shared_settings_say_where_they_are_kept(tmp_path):
    from tests.tts.test_model_catalog import page
    from src.ui.online_voices_ui import SharedSettingsUI
    config = page(tmp_path)
    ui = SharedSettingsUI.__new__(SharedSettingsUI)
    ui.config = config
    turbo, _ = SharedSettingsUI.shared(config, FREE)
    assert ui.note(turbo).startswith("Shared with Turbo in the HeyGen section")
    voice_1, _ = SharedSettingsUI.shared(config, "heygen/heygen-voice-1")
    assert "The HeyGen section doesn't list that model, so change it here" in ui.note(voice_1)
    # The Model box hands back the shown name once it is clicked and left: the sliders still show
    by_name, takes = SharedSettingsUI.shared(config, "HeyGen Turbo Free")
    assert by_name.model.id == "heygen-voice-1-turbo" and HEYGEN_SIMILARITY in takes and HEYGEN_EXPRESSIVENESS in takes
