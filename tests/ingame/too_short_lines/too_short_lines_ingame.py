"""In-game listening test for lines under 3 characters ("Hm", "Ok"). Mantella used to leave such a line unvoiced and send it to the game
with no sound file. The game then played whatever sound file was left in that line's slot: Mantella's two slots take turns, so that was
usually the NPC's line from two lines before, heard again under the subtitle "Hm". Now Mantella voices it like any other line, and if the
voice service can't say it, it shows with no voice (a silent sound file, not the Backup Voice Service).

You talk to an NPC yourself, and each of your lines gets one of the replies below, voiced with your own voice settings. Type a reply's
number to hear that one (e.g. "2"), anything else to get the next one in order. Start with 1: its two long lines fill both slots with lines
you'll recognize when they come back.

So nothing goes to a real AI service, MantellaSoftware talks to a stand-in on this PC that answers with these replies. Conversation
summaries are off, so the NPC doesn't remember the test.

    python tests/ingame/too_short_lines/too_short_lines_ingame.py run

then follow the steps it prints. When you close Mantella, it lists every line the NPC was told to say, with when the game started and ended it
(from MantellaSubtitles.log in SKSE's log folder). For each line under 3 characters, it shows how long the game played it and which voiced
line's sound was left in its slot: a short line that plays as long as that line is that line heard again. A short line voiced by itself
plays for about a second. If it stops halfway, "cleanup" puts your config.ini back.
"""
import argparse
import json
import os
import re
import shutil
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))
from tests.ingame.actions.actions_ingame import MODEL, answer_for, is_mantella_running, settings_for_test, wait_for_mantella_to_stop # noqa: E402
from tests.ingame.short_lines.short_lines_ingame import default_subtitles_log, game_timeline, short, wait_until_mantella_closes # noqa: E402
from tests.ingame.talk_settings.talk_settings_ingame import LOG_SETTINGS, STARTED, TIME_FORMAT, default_mantella_folder, read_log, write_settings # noqa: E402

PORT = 5125
BACKUP_FILE = "config.ini.bak-too-short-lines-test" # In Mantella's folder: your config.ini before the run
START_FILE = "too_short_lines_test_start.txt" # In Mantella's folder: when the run started
STAND_IN_LOG = "too_short_lines_test_stand_in.log" # In Mantella's folder: which reply each of your lines got

TOO_SHORT = 3 # A line with fewer characters than this used to go unvoiced (ChatManager.VERY_SHORT_LINE)
NOT_VOICED = "Text-to-Speech Error" # What Mantella logs (Voices topic) for a line it couldn't voice, which then shows with no voice
OLD_LINE_LEAST_SECONDS = 1.5 # a short line that plays at least this long, and as long as the voiced line before it in its slot, is that line
SAME_LENGTH_SECONDS = 0.3
OWN_SOUND_MOST_SECONDS = 2.5 # a short line's own sound, or the 2-second silence when it couldn't be voiced, is shorter than this

# (what it tries, the reply). With Mantella's default Number of Words TTS (3), a short sentence is joined to the one next to it, so a short
# line only stays alone as the whole reply, or after a narration (cut, so the NPC doesn't say it)
REPLIES: list[tuple[str, str]] = [
    ("two long lines (fills both slots: start with this one)",
     "I stacked the last of the firewood by the door before the snow started coming down. "
     "The innkeeper says the road to Riverwood will be closed by morning."),
    ('only "Hm"',
     "Hm"),
    ('a long line, a narration, then "Ok"',
     "If you want to leave before the snow, you had better pack your things tonight. *She shrugs.* Ok"),
    ('only "Ah"',
     "Ah"),
]

# The test's settings: every model is the stand-in (as in the actions test), but the voice stays yours
VOICE_KEYS = ("tts_service", "xtts_url", "lip_generation")


def settings_for_listening(port: int) -> dict[str, str]:
    settings = {key: value for key, value in settings_for_test(port).items() if key not in VOICE_KEYS}
    settings.update({"number_words_tts": "3", "max_response_sentences_single": "4", "drop_last_sentences_single": "0", # Mantella's defaults
                     "narration_handling": "Cut narrations",
                     "fast_response_mode": "False"}) # The first line of a reply goes through the game too
    return settings


# The stand-in AI service

def last_user_text(request: dict[str, Any]) -> str:
    user_lines = [m for m in request.get("messages", []) if m.get("role") == "user"]
    content = user_lines[-1].get("content") if user_lines else ""
    return content if isinstance(content, str) else json.dumps(content)


class Replies:
    """Which reply comes next: the number the player typed, or the next one in order"""
    def __init__(self):
        self.__next = 0
        self.__lock = threading.Lock()

    def pick(self, player_text: str) -> int:
        with self.__lock:
            typed = re.search(r"(?<![\d.])(\d{1,2})\W*$", player_text.strip())
            if typed and 1 <= int(typed.group(1)) <= len(REPLIES):
                index = int(typed.group(1)) - 1
            else:
                index = self.__next
            self.__next = (index + 1) % len(REPLIES)
            return index


class StandIn(BaseHTTPRequestHandler):
    """Enough of the OpenAI chat API for MantellaSoftware: a model list, and chat completions, streamed or not"""
    replies = Replies()
    log_path = ""

    def log_message(self, format: str, *args: Any):
        pass

    def __send_json(self, value: dict[str, Any]):
        body = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.__send_json({"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "test"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            request = {}
        text = last_user_text(request)
        if "Who speaks next?" in text: # The Game Master, in a group conversation
            answer = answer_for(request)
        else:
            index = self.replies.pick(text)
            answer = REPLIES[index][1]
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now().strftime(TIME_FORMAT)} reply {index + 1} ({REPLIES[index][0]})\n")
        made = int(time.time())
        if not request.get("stream"):
            self.__send_json({"id": "stand-in", "object": "chat.completion", "created": made, "model": MODEL,
                              "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for delta, finish in [({"role": "assistant", "content": answer}, None), ({}, "stop")]:
            chunk = {"id": "stand-in", "object": "chat.completion.chunk", "created": made, "model": MODEL,
                     "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def start_stand_in(port: int, log_path: str) -> ThreadingHTTPServer:
    StandIn.replies = Replies()
    StandIn.log_path = log_path
    server = ThreadingHTTPServer(("127.0.0.1", port), StandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# What the game did

def is_too_short(text: str) -> bool:
    return len(text.strip()) < TOO_SHORT


def played_seconds(line: dict[str, Any]) -> float | None:
    """From the game's start report to its end report, or None without both"""
    return line["events"][1] - line["events"][0] if len(line["events"]) >= 2 else None


def findings(timeline: list[dict[str, Any]]) -> tuple[list[str], int]:
    """What each line under 3 characters did, and how many of them played another line's sound"""
    found: list[str] = []
    old_lines = 0
    for i, line in enumerate(timeline):
        if not is_too_short(line["text"]):
            continue
        # The old sound the game would play: from the last longer line in the slot. A short line before it may have had no sound file
        before = next((earlier for earlier in reversed(timeline[:i]) if earlier["slot"] == line["slot"] and not is_too_short(earlier["text"])), None)
        seconds = played_seconds(line)
        before_seconds = played_seconds(before) if before else None
        old_sound = (f'The old sound in its slot is from "{short(before["text"])}"' +
                     (f", which played for {before_seconds:.1f}s." if before_seconds is not None else ".")) if before else \
                    "No longer line in its slot earlier in the test, so its old sound is from before it."
        text = line["text"].strip()
        if seconds is None:
            found.append(f'"{text}": the game reported {len(line["events"])} of its start and end. {old_sound}')
        elif before_seconds is not None and seconds >= OLD_LINE_LEAST_SECONDS and abs(seconds - before_seconds) <= SAME_LENGTH_SECONDS:
            old_lines += 1
            found.append(f'PLAYED AN OLD LINE: "{text}" played for {seconds:.1f}s, as long as the old sound. {old_sound}')
        elif seconds > OWN_SOUND_MOST_SECONDS:
            found.append(f'LONGER THAN EXPECTED: "{text}" played for {seconds:.1f}s. Did you hear an old line? {old_sound}')
        else:
            found.append(f'"{text}" played for {seconds:.1f}s: its own sound. {old_sound}')
    return found, old_lines


def report(mantella_folder: str, subtitles_log: str) -> bool:
    start_path = os.path.join(mantella_folder, START_FILE)
    if not os.path.exists(start_path):
        print(f"Nothing to report: the test wasn't run ({start_path} not found)")
        return False
    with open(start_path, encoding="utf-8") as f:
        since = datetime.strptime(f.read().strip(), TIME_FORMAT)
    log = read_log(mantella_folder, since)
    if not any(text.startswith(STARTED) for _level, text in log):
        print(f"Mantella didn't start after {since}, so it ran with your own settings, not the test's. Restart Mantella and run the test again.")
        return False
    not_voiced = sum(NOT_VOICED in text for _level, text in log)
    if not os.path.exists(subtitles_log):
        print(f"No {subtitles_log}, so the game's side can't be shown (--subtitles-log to point at it)")
        return False
    with open(subtitles_log, encoding="utf-8", errors="replace") as f:
        timeline = game_timeline(f.readlines(), since)
    if not timeline:
        print(f"No Mantella line in {subtitles_log} since {since}. It is written anew each time Skyrim starts: was the game restarted?")
        return False
    print("Each line the NPC was told to say, its slot, and when the game reported it (seconds after it was told; a start and an end are normal):")
    for line in timeline:
        events = ", ".join(f"+{seconds:.2f}s" for seconds in line["events"]) or "never"
        print(f'  {line["at"].strftime("%H:%M:%S.%f")[:-3]}  slot {line["slot"]}  "{short(line["text"])}"  {events}')
    print()
    print(f"Mantella couldn't voice {not_voiced} line(s), so they showed with no voice. See its log for which and why." if not_voiced else
          "Mantella voiced every line.")
    found, old_lines = findings(timeline)
    if not found:
        print(f"No line under {TOO_SHORT} characters reached the game. Did you ask for reply 2, 3 or 4?")
        return False
    for finding in found:
        print(finding)
    print(f"{old_lines} short line(s) played an old line." if old_lines else "No short line played an old line.")
    return old_lines == 0


# Setting up and putting back

def setup(mantella_folder: str, port: int):
    config_path = os.path.join(mantella_folder, "config.ini")
    backup_path = os.path.join(mantella_folder, BACKUP_FILE)
    if os.path.exists(backup_path):
        print(f"{backup_path} already exists: run cleanup first, so your own config.ini is put back")
        sys.exit(1)
    shutil.copyfile(config_path, backup_path)
    missing = write_settings(config_path, {**settings_for_listening(port), **LOG_SETTINGS})
    if missing:
        shutil.copyfile(backup_path, config_path)
        os.remove(backup_path)
        print(f"These settings are not in config.ini, so nothing was changed. Start the new Mantella once so it writes them, close it, then run again: {missing}")
        sys.exit(1)
    with open(os.path.join(mantella_folder, START_FILE), "w", encoding="utf-8") as f:
        f.write(datetime.now().strftime(TIME_FORMAT))
    log_path = os.path.join(mantella_folder, STAND_IN_LOG)
    if os.path.exists(log_path):
        os.remove(log_path)


def cleanup(mantella_folder: str):
    backup_path = os.path.join(mantella_folder, BACKUP_FILE)
    if os.path.exists(backup_path):
        wait_for_mantella_to_stop(mantella_folder)
        shutil.copyfile(backup_path, os.path.join(mantella_folder, "config.ini"))
        os.remove(backup_path)
        print("Put your config.ini back. Start Mantella again when you want to play.")
    start_path = os.path.join(mantella_folder, START_FILE)
    if os.path.exists(start_path):
        os.remove(start_path)


def run(mantella_folder: str, subtitles_log: str, port: int) -> bool:
    try:
        server = start_stand_in(port, os.path.join(mantella_folder, STAND_IN_LOG))
    except OSError as e:
        print(f"Can't start the stand-in AI service on port {port} ({e}). Is something else using it? Try --port")
        return False
    was_running = is_mantella_running(mantella_folder)
    setup(mantella_folder, port)
    menu = "\n".join(f"       {i}. {what}" for i, (what, _reply) in enumerate(REPLIES, start=1))
    print(f"""Saved your config.ini as {BACKUP_FILE} and pointed every model at the stand-in AI service (port {port}), which is now running.
Your voice settings stay as they are. Narrations are cut and Fast Response Mode is off for the test.
Now:
  1. Start Mantella, or restart it if it is running, so it reads the test's settings.
  2. Load a save and talk to a named NPC who has a bio, e.g. Hulda in Whiterun's Bannered Mare (console: player.moveto 1A66E).
     Don't save during the test.
  3. Type a number to hear that reply, anything else for the next one:
{menu}
     Start with 1, then try 2, 3 and 4 (1 again in between if you like). When the subtitle says "Hm", "Ok" or "Ah", listen: does the NPC
     say that word, or one of their earlier lines? Wait until the NPC has finished before you type the next line.
  4. End the conversation and close Mantella's window. The report then shows here by itself, and your config.ini is put back.
     Don't restart Skyrim before that: the game's side of the report is in a log it writes anew at each start.
     (Ctrl+C here stops the test without a report; your config.ini is put back all the same.)""")
    try:
        wait_until_mantella_closes(mantella_folder, was_running)
        time.sleep(1) # The game writes its log a moment later
        return report(mantella_folder, subtitles_log)
    finally:
        server.shutdown()
        cleanup(mantella_folder)


def main():
    parser = argparse.ArgumentParser(description="In-game listening test for lines under 3 characters")
    parser.add_argument("command", choices=["run", "report", "cleanup"])
    parser.add_argument("--mantella-folder", default=default_mantella_folder(), help="Mantella's user folder (default: Documents/My Games/Mantella)")
    parser.add_argument("--subtitles-log", default=default_subtitles_log(),
                        help="The subtitles plugin's log (default: Documents/My Games/Skyrim Special Edition/SKSE/MantellaSubtitles.log)")
    parser.add_argument("--port", type=int, default=PORT, help=f"Where the stand-in AI service listens (default: {PORT})")
    args = parser.parse_args()
    if args.command == "run":
        sys.exit(0 if run(args.mantella_folder, args.subtitles_log, args.port) else 1)
    elif args.command == "report":
        sys.exit(0 if report(args.mantella_folder, args.subtitles_log) else 1)
    else:
        cleanup(args.mantella_folder)


if __name__ == "__main__":
    main()
