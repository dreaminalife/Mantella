"""OpenRouter, online (Step 15): any voice model OpenRouter has, picked by its ID, with no code for it. Mantella ships HeyGen's three.

Nothing is saved on any account: a model that copies voices gets the voice's clips with every line, joined into one MP3 (input_references).
A model that doesn't speaks with its own voices. A maker Mantella has rules for (openrouter_makers.py, only HeyGen now) gets its tags
in the line and its settings under provider.options, the HeyGen section's own Similarity and Expressiveness for the same model.
The key: OPENROUTER_SECRET_KEY.txt, the same one speech-to-text uses, else the chat key when the chat AI runs through OpenRouter.
The answer is raw sound (PCM), put into a WAV here. Talking speed is applied to the finished line, never sent: HeyGen refuses it."""
from __future__ import annotations

import base64
import io
import re
import wave
from typing import Any

import numpy as np
import requests
import soundfile as sf

from src.logs.log_topic import LogTopic
from src.logs.topic_logger import get_topic_logger
from src.stt_backends.keys import CHAT_KEY_FILE, key_for_file
from src.tts.audio_cleanup import decode
from src.tts.model_catalog import OPENROUTER_MODELS, ServiceModel, live_value
from src.tts.online_service import CantSpeak, OnlineService, joined_clips
from src.tts.openrouter_makers import rules_for
from src.tts.voice_picker import BUILT_IN, VoicePick, VoiceSpeaker
from src.tts.voice_tags import VoiceTags, rewrite_tags

log = get_topic_logger(LogTopic.VOICES)

NAME = "OpenRouter"
KEY_FILE = "OPENROUTER_SECRET_KEY.txt"
API_URL = "https://openrouter.ai/api/v1"
KEYS_PAGE = "https://openrouter.ai/settings/keys"
WEBSITE = "https://openrouter.ai/"
SIGN_UP_PAGE = "https://openrouter.ai/"
CREDITS_PAGE = "https://openrouter.ai/settings/credits"
PRIVACY_PAGE = "https://openrouter.ai/settings/privacy"
MODELS = OPENROUTER_MODELS
AUDIO_TAGS_SETTING = "openrouter_audio_tags"
CHAT_SERVICE = "OpenRouter" # the chat AI's LLM Service that shares its key
NO_VOICE = "default" # a model with no voices Mantella knows: OpenRouter picks
MP3_BIT_RATE = 64000 # a minute of clips is about 0.5 MB with each line
FREE_LIMITS = "OpenRouter's free models speak 20 lines a minute and 50 a day, or 1,000 a day once you've bought $10 of credit."


def saved_key(config: Any = None) -> str:
    """OPENROUTER_SECRET_KEY.txt, else the chat key when the chat AI runs through OpenRouter"""
    llm_api = str(live_value(config, "llm_api", "") or "") if config is not None else ""
    return key_for_file(KEY_FILE, CHAT_SERVICE, llm_api)[0]


def voice_tags(config) -> VoiceTags:
    """The picked model's maker's sounds and moods with Audio tags on. None for a maker Mantella has no rules for"""
    rules = rules_for(MODELS.picked(config).id)
    return rules.voice_tags() if rules is not None and MODELS.switched_on(config, AUDIO_TAGS_SETTING) else VoiceTags()


def clip_mp3(clip_paths: list[str]) -> bytes:
    """A voice's clips joined into one MP3, so each line's upload stays small"""
    import av
    try:
        samples, rate = sf.read(io.BytesIO(joined_clips(clip_paths)), dtype="float32", always_2d=True)
        samples = samples.mean(axis=1)
    except Exception: # one clip in a format soundfile doesn't read
        samples, rate = decode(clip_paths[0])
    samples = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    out = io.BytesIO()
    with av.open(out, "w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=int(rate))
        stream.bit_rate = MP3_BIT_RATE
        stream.layout = "mono"
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="fltp", layout="mono")
        frame.sample_rate = int(rate)
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return out.getvalue()


def _message(answer: requests.Response) -> str:
    """OpenRouter's words about a refusal, with the maker's own when it passed them on"""
    try:
        error = answer.json().get("error")
    except (ValueError, AttributeError):
        return answer.text[:300]
    if not isinstance(error, dict):
        return answer.text[:300]
    message = str(error.get("message") or error)
    raw = (error.get("metadata") or {}).get("raw") if isinstance(error.get("metadata"), dict) else None
    if raw and str(raw) not in message:
        message = f"{message}: {raw}"
    return message[:300].rstrip(" .")


def _privacy_refusal(message: str) -> bool:
    """OpenRouter has the model, but the account's privacy settings keep lines from it: "No endpoints found matching your data policy" """
    found = message.lower()
    return "data policy" in found or "settings/privacy" in found


def _format(content_type: str) -> tuple[int, int]:
    """The rate and channels of raw sound, from audio/pcm;rate=44100;channels=1"""
    rate = re.search(r"rate=(\d+)", content_type)
    channels = re.search(r"channels=(\d+)", content_type)
    return int(rate.group(1)) if rate else 44100, int(channels.group(1)) if channels else 1


def model_facts(model_id: str) -> dict[str, Any] | None:
    """What OpenRouter says about a model, for Add: whether it copies voices from clips, its own voices and its sound formats.
    None when OpenRouter has no such voice model. Raises requests.RequestException when it doesn't answer"""
    path = model_id.strip().split(":", 1)[0] # heygen/heygen-voice-1-turbo:free is listed without its :free
    answer = requests.get(f"{API_URL}/audio/speech/models/{path}", timeout=15)
    if answer.status_code == 404:
        return None
    answer.raise_for_status()
    found = answer.json()
    if not isinstance(found, dict):
        return None
    found = found.get("data", found) if isinstance(found.get("data"), dict) else found
    inputs = found.get("input_modalities") or []
    recording = any(isinstance(i, dict) and i.get("type") == "audio" and (i.get("supported_inputs") or {}).get("references")
                    for i in inputs)
    outputs = [o for o in (found.get("output_modalities") or []) if isinstance(o, dict)]
    parameters = (outputs[0].get("supported_parameters") or {}) if outputs else {}
    voices = (parameters.get("voice") or {}).get("values") or []
    formats = (parameters.get("response_format") or {}).get("values") or []
    return {"recording": bool(recording), "voices": [str(v) for v in voices], "formats": [str(f) for f in formats]}


class OpenRouter(OnlineService):
    NAME = NAME
    KEY_FILE = KEY_FILE
    API_URL = API_URL
    WEBSITE = WEBSITE
    MODELS = MODELS
    # The voice is copied again on every line: measured on 2026-12-03, a short line with a minute of clips took about 10 seconds on
    # HeyGen Turbo Free (7 with 15 seconds of clips; under a second with a ready voice), so lines get longer than the other services'
    SHORT_LINE_WAIT = 20.0
    LONGEST_LINE_WAIT = 40.0

    # ---- the key ----

    def _read_key(self) -> str:
        return saved_key(self._config)

    def _key_files(self) -> list[str]:
        return [KEY_FILE, CHAT_KEY_FILE]

    # ---- the picked model ----

    def __facts(self, model: ServiceModel) -> dict[str, Any]:
        """What Add looked up about a model the player added. Mantella's own models need none"""
        return {} if model.known else MODELS.facts(self._config, model.id)

    def __takes_recording(self, model: ServiceModel) -> bool:
        """Mantella's models copy voices. A model added: as OpenRouter said, else it is tried, as one of HeyGen's"""
        if model.known:
            return True
        facts = self.__facts(model)
        return bool(facts.get("recording")) if "recording" in facts else rules_for(model.id) is not None

    def __voices(self, model: ServiceModel) -> list[str]:
        return [str(v) for v in self.__facts(model).get("voices") or []]

    def built_in_voice(self, gender: int | None) -> str:
        model = self.model
        own = model.voices.get("female" if gender == 1 else "male") or model.voices.get("male") or model.voices.get("female")
        listed = self.__voices(model)
        return own or (listed[0] if listed else NO_VOICE)

    def has_voice(self, name: str) -> bool:
        model = self.model
        return name.lower() in {v.lower() for v in [*model.voices.values(), *self.__voices(model)]}

    @property
    def clones_voices(self) -> bool:
        """Only a model that copies voices from clips: one that doesn't speaks with its own voices, so the game isn't asked for clips"""
        return self.__takes_recording(self.model)

    @property
    def can_copy_voices(self) -> bool:
        return super().can_copy_voices and self.clones_voices

    @property
    def why_not(self) -> str:
        found = super().why_not
        if found or self.clones_voices:
            return found
        return f"{self.model.name} on OpenRouter doesn't copy voices from clips, so NPCs speak with its own voices."

    def pick_voice(self, speaker: VoiceSpeaker | None, named_voice: str | None = None) -> VoicePick:
        pick = super().pick_voice(speaker, named_voice)
        if pick.clip_path and not self.clones_voices:
            return VoicePick(BUILT_IN, self.built_in_voice(speaker.gender if speaker else None), None)
        return pick

    def prepare_voice(self, pick: VoicePick) -> Any:
        """A built-in voice by its name. A cloned voice: its clips as one MP3, sent with each line"""
        if not pick.clip_path:
            return pick.key
        return "data:audio/mpeg;base64," + base64.b64encode(clip_mp3(self.clips_for(pick))).decode("ascii")

    # ---- a line ----

    def speak_with(self, text: str, voice_id: str, out_path: str, pick: VoicePick | None = None) -> None:
        model = self.model
        rules = rules_for(model.id)
        tags_on = rules is not None and MODELS.switched_on(self._config, AUDIO_TAGS_SETTING)
        body: dict[str, Any] = {"model": model.id, "input": rewrite_tags(text, dict(rules.tag_names) if tags_on else {})[0],
                                "response_format": self.__response_format(model)}
        if voice_id.startswith("data:"):
            body["input_references"] = [{"type": "input_audio", "input_audio": {"data": voice_id}}]
        elif voice_id and voice_id != NO_VOICE:
            body["voice"] = voice_id
        if rules is not None:
            options = rules.options(lambda setting: self.style(pick, setting), model.id, self._language or "")
            if options:
                body["provider"] = {"options": {rules.slug: options}}
        answer = requests.post(f"{type(self).API_URL}/audio/speech", headers=self.__headers(), json=self._request_body(body),
                               timeout=self.line_wait(text))
        if answer.status_code != 200:
            self.__refused(answer, model)
        if not answer.content:
            raise RuntimeError("OpenRouter sent back no sound")
        content_type = answer.headers.get("Content-Type", "").lower()
        if "pcm" in content_type or content_type.startswith("audio/l16"):
            rate, channels = _format(content_type)
            with wave.open(out_path, "wb") as out:
                out.setnchannels(channels)
                out.setsampwidth(2) # 16-bit
                out.setframerate(rate)
                out.writeframes(answer.content)
        elif content_type.startswith("application/json") or content_type.startswith("text/"):
            raise RuntimeError(f"OpenRouter sent back no sound: {answer.text[:300]}")
        else: # MP3 or WAV, for Fields to send with another response_format
            with open(out_path, "wb") as file:
                file.write(answer.content)

    def __response_format(self, model: ServiceModel) -> str:
        """Raw sound (PCM), which every model Mantella knows makes. A model added that doesn't: the first one OpenRouter listed"""
        formats = self.__facts(model).get("formats") or []
        return "pcm" if not formats or "pcm" in formats else str(formats[0])

    def __headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    def __refused(self, answer: requests.Response, model: ServiceModel) -> None:
        message = _message(answer)
        status = answer.status_code
        if status == 401:
            raise CantSpeak(f"OpenRouter doesn't accept your key ({message}). Make a new one at {KEYS_PAGE} and press Save key.")
        if status == 402:
            raise CantSpeak(f"OpenRouter can't speak: {message}. Add credit at {CREDITS_PAGE}: free models stop too while your balance is below zero.")
        if status == 429:
            if model.id.endswith(":free") or model.price == 0:
                raise CantSpeak(f"OpenRouter refused more lines for now ({message}). {FREE_LIMITS}")
            # A paid model: OpenRouter or the voice company is busy for a moment, so only this line goes to the Backup Voice Service
            raise RuntimeError(f"OpenRouter is busy right now ({message})")
        if status == 404 and _privacy_refusal(message):
            raise CantSpeak(f"Your OpenRouter privacy settings don't allow {model.name} ({message}). Change them at {PRIVACY_PAGE}.")
        if status == 404:
            raise CantSpeak(f"OpenRouter has no voice model called {model.id} ({message}). Pick another under OpenRouter on the Text-to-Speech page.")
        if status == 403:
            raise CantSpeak(f"OpenRouter refused the line: {message}.")
        self._check_model_refusal(status, message)
        raise RuntimeError(f"OpenRouter answered {status}: {message}")

    # ---- Check my key ----

    @classmethod
    def check_key(cls, api_key: str, save_folder: str) -> str:
        if not api_key:
            return "Paste your key first."
        try:
            answer = requests.get(f"{cls.API_URL}/key", headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
        except requests.RequestException:
            return "OpenRouter didn't answer. Check your internet connection and try again."
        if answer.status_code == 401:
            return f"OpenRouter doesn't accept this key: {_message(answer)}. Make a new one at {KEYS_PAGE}."
        if answer.status_code != 200:
            return f"OpenRouter answered {answer.status_code}: {_message(answer)}"
        try:
            data = answer.json().get("data") or {}
        except (ValueError, AttributeError):
            data = {}
        found = "Your key works: OpenRouter's voice models can speak."
        if data.get("is_free_tier") is True:
            found += " You haven't bought credit yet, so free models speak 50 lines a day (1,000 once you've bought $10)."
        left = data.get("limit_remaining")
        if isinstance(left, (int, float)) and not isinstance(left, bool):
            found += f" This key has ${left:.2f} left of its spending limit."
        return found
