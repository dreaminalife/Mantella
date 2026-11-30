"""Tells whether a prompt saved in config.ini is a built-in text the player never changed: today's, or one Mantella had before.

Mantella used to save every prompt in config.ini, also one the player never touched. That saved copy then hid every later improvement
of the built-in text. Now a prompt is only saved once the player changes it (ConfigValue.follow_built_in). For the copies saved before,
past_built_in_texts.py has a fingerprint of every built-in text each prompt ever had: a saved prompt that matches one goes back to
following the built-in text"""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from typing import Mapping

from src.config.past_built_in_texts import PAST_BUILT_IN_TEXTS
from src.prompt_conditions import strip_notes


def fingerprint(text: str) -> str:
    """The same for two texts that differ only in the spaces around their lines and in empty lines: the indentation older versions
    saved, and the line breaks config.ini may have changed"""
    lines = [line.strip() for line in (text or "").splitlines()]
    return hashlib.sha256("\n".join(line for line in lines if line).encode("utf-8")).hexdigest()


class IBuiltInTexts(ABC):
    @abstractmethod
    def is_built_in(self, identifier: str, text: str, current: str) -> bool:
        """Whether *text*, saved for the prompt *identifier*, is a built-in text the player never changed

        Args:
            current (str): the prompt's built-in text now
        """


class BuiltInTexts(IBuiltInTexts):
    def __init__(self, past: Mapping[str, frozenset[str]] = PAST_BUILT_IN_TEXTS):
        """
        Args:
            past: by prompt, the fingerprints of the built-in texts it had before
        """
        self.__past = past

    def is_built_in(self, identifier: str, text: str, current: str) -> bool:
        # Today's text with its notes ({note: ...}) or without them: copies saved before the notes were added have none.
        # A note the player wrote makes the text their own
        saved = fingerprint(text)
        return saved in self.__past.get(identifier, frozenset()) or saved in (fingerprint(current), fingerprint(strip_notes(current)))
