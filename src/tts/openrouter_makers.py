"""How one voice company's models are used through OpenRouter (Step 15): the tags it reads in a line, the settings it takes under
provider.options, and which of Mantella's own sections keeps those settings, so they are shared with it.

A model ID starts with its maker (heygen/heygen-voice-1-turbo:free). A maker with no rules here still speaks: its tags are taken out of
the line, and no provider options are sent. Only HeyGen has rules now (heygen.OPENROUTER_RULES)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from src.tts.voice_tags import VoiceTags


@dataclass(frozen=True)
class MakerRules:
    slug: str # the maker's part of a model ID, and its key under provider.options
    tag_names: Mapping[str, str] # Mantella's word for a sound or mood -> how the maker writes it
    sounds: tuple[str, ...] # with Audio tags on: the sounds and moods offered to the AI
    moods: tuple[str, ...]
    shared_service: str # Mantella's own section for the maker: its settings are the ones used here
    shared_settings: tuple[Any, ...] # those settings (voice_style.StyleSetting), when the maker's model takes them
    # (the value of a shared setting for this line, the maker's own model ID, Mantella's Language) -> provider.options for the maker
    build_options: Callable[[Callable[[Any], Any], str, str], dict]

    def direct_model(self, model_id: str) -> str:
        """The maker's own ID of an OpenRouter model: heygen/heygen-voice-1-turbo:free -> heygen-voice-1-turbo"""
        found = model_id.split(":", 1)[0]
        prefix = f"{self.slug}/"
        return found[len(prefix):] if found.startswith(prefix) else found

    def options(self, value_of: Callable[[Any], Any], model_id: str, language: str) -> dict:
        return self.build_options(value_of, self.direct_model(model_id), language)

    def voice_tags(self) -> VoiceTags:
        return VoiceTags(self.sounds, moods=self.moods)


def maker(model_id: str) -> str:
    """heygen/heygen-voice-1-turbo:free -> heygen"""
    return model_id.split("/", 1)[0].strip().lower() if "/" in model_id else ""


def all_rules() -> list[MakerRules]:
    from src.tts.heygen import OPENROUTER_RULES as HEYGEN
    return [HEYGEN]


def rules_for(model_id: str | None) -> MakerRules | None:
    """The rules for an OpenRouter model's maker. None: a maker Mantella has no rules for"""
    if not model_id:
        return None
    return next((rules for rules in all_rules() if rules.slug == maker(model_id)), None)
