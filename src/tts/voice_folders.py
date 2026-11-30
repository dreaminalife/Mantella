"""Where the voice services keep their files: next to config.ini (Documents\\My Games\\Mantella), so they survive reinstalls"""
import os

from src.config.definitions.game_definitions import GameEnum

VOICE_SETUPS_FILE = "voice_setups.json"
PRONUNCIATION_FOLDER = "pronunciation"
VOICE_CLIPS_FOLDER = "voice_clips"
MANTELLA_SOFTWARE_DATA = ("Plugins", "MantellaSoftware", "data") # under the script extender's folder in the game's Data folder


def voice_setups_file(save_folder: str) -> str:
    return os.path.join(save_folder, VOICE_SETUPS_FILE)


def pronunciation_folder(save_folder: str) -> str:
    return os.path.join(save_folder, PRONUNCIATION_FOLDER)


def mod_pronunciation_folder(mod_path_base: str, game: GameEnum) -> str:
    """Where other mods put their word lists, like the character_overrides folder for bios: Mantella's own list is there too"""
    extender = "F4SE" if game.base_game == GameEnum.FALLOUT4 else "SKSE"
    return os.path.join(mod_path_base, extender, *MANTELLA_SOFTWARE_DATA, PRONUNCIATION_FOLDER)


def voice_clips_folder(save_folder: str) -> str:
    return os.path.join(save_folder, VOICE_CLIPS_FOLDER)
