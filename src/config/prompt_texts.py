"""The prompts of the deprecated Prompts tab, for the two entries the prompt profiles keep at the top of their list: the Prompts tab's
text (saved in config.ini) and Mantella's built-in text"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from src.config.config_value_constraint import ConfigValueConstraintResult

if TYPE_CHECKING:
    from src.config.config_values import ConfigValues


class IPromptTexts(ABC):
    @abstractmethod
    def saved_text(self, prompt_type: str) -> str:
        """The prompt's text on the deprecated Prompts tab"""

    @abstractmethod
    def built_in_text(self, prompt_type: str) -> str:
        """Mantella's own text for the prompt"""

    @abstractmethod
    def save_text(self, prompt_type: str, text: str) -> ConfigValueConstraintResult:
        """Puts *text* on the deprecated Prompts tab, as if it was typed there. Not saved if the result is an error"""


class ConfigPromptTexts(IPromptTexts):
    def __init__(self, definitions: ConfigValues):
        self.__definitions = definitions

    def saved_text(self, prompt_type: str) -> str:
        return str(self.__definitions.get_config_value_definition(prompt_type).value)

    def built_in_text(self, prompt_type: str) -> str:
        return str(self.__definitions.get_config_value_definition(prompt_type).default_value)

    def save_text(self, prompt_type: str, text: str) -> ConfigValueConstraintResult:
        setting = self.__definitions.get_config_value_definition(prompt_type)
        result = setting.does_value_cause_error(text)
        if result.is_success and setting.value != text:
            setting.value = text
        return result
