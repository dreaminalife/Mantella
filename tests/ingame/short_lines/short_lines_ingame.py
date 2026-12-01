"""In-game listening test for short lines between longer ones. A player reported that after an NPC says a short sentence ("No, she
doesn't."), the longer line after it is heard twice, and then the next line plays as usual.

You talk to an NPC yourself, and each of your lines gets one of the replies below, voiced with your own voice settings. Type a reply's
number to hear that one (e.g. "1"), anything else to get the next one in order. Each sentence is its own line: Number of Words TTS is
Mantella's default, 3, for the test, and the short sentences have 3 words, so none are joined to the ones next to them. Wait Time Buffer is
Mantella's default, 0 (--wait-time-buffer to try another value).

So nothing goes to a real AI service, MantellaSoftware talks to a stand-in on this PC that answers with these replies. Conversation
summaries are off, so the NPC doesn't remember the test.

    python tests/ingame/short_lines/short_lines_ingame.py run

then follow the steps it prints. When you close Mantella, it lists every line the NPC was told to say, with when the game started and ended it
(from MantellaSubtitles.log in SKSE's log folder), and points out a line the game played again without being told, or a line that started
while the one before was still playing. If it stops halfway, "cleanup" puts your config.ini back.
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
from tests.ingame.talk_settings.talk_settings_ingame import LOG_SETTINGS, STARTED, TIME_FORMAT, default_mantella_folder, read_log, write_settings # noqa: E402

PORT = 5124
BACKUP_FILE = "config.ini.bak-short-lines-test" # In Mantella's folder: your config.ini before the run
START_FILE = "short_lines_test_start.txt" # In Mantella's folder: when the run started
STAND_IN_LOG = "short_lines_test_stand_in.log" # In Mantella's folder: which reply each of your lines got

# (what it tries, the reply). Each sentence is one line in the game. The short ones have 3 words, the fewest that Number of Words TTS's
# default (3) lets play on their own. At most 4 sentences, Max Sentences per Response's default
REPLIES: list[tuple[str, str]] = [
    ("long, short, long, long (the reported case)",
     "You keep telling me she will understand, but you have never once met the woman. No, she doesn't. "
     "So let's stop dressing it up in words and get on with it. The box, patron, before I lose my patience entirely."),
    ("long, short, long",
     "I spent the whole morning hauling firewood up from the river, and my arms still ache from every single trip. Did you sleep? "
     "I hope so, because tomorrow we have an even longer walk ahead of us than today."),
    ("long, two short, long",
     "The merchants in the market were arguing about the price of salt again when I passed through this morning. Are you sure? "
     "Yes, I am. They say the caravans from Riften stopped coming once the bandits took the old fort by the lake."),
    ("long, then short at the end",
     "You know, for someone who claims to be in a hurry, you certainly spend a lot of time standing around talking to me. Well, go on."),
    ("short, then long",
     "Let me think. I suppose I could tell you about the time the Jarl's steward lost the keys to the treasury and blamed it on a cat."),
    ("only short",
     "Of course, friend."),
    ("short lines in a row, then long",
     "Wait, listen closely. Did you hear? Something is moving out there in the dark, just beyond the light of the fire."),
]
MIN_WORDS = 3 # Number of Words TTS for the test: Mantella's default

# The test's settings: every model is the stand-in (as in the actions test), but the voice stays yours
VOICE_KEYS = ("tts_service", "xtts_url", "lip_generation")


def settings_for_listening(port: int, wait_time_buffer: str) -> dict[str, str]:
    settings = {key: value for key, value in settings_for_test(port).items() if key not in VOICE_KEYS}
    settings.update({"number_words_tts": str(MIN_WORDS), "wait_time_buffer": wait_time_buffer, "max_response_sentences_single": "4",
                     "drop_last_sentences_single": "0"})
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


# What the game did, from the subtitles plugin's log

def default_subtitles_log() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "My Games", "Skyrim Special Edition", "SKSE", "MantellaSubtitles.log")


SUBTITLES_ENTRY = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\].*?'
                             r'(?:Set inject for topic ([0-9a-f]+) with subtitle "(.*)"|Received event, topic info ID is ([0-9a-f]+))\s*$')
# Mantella's two slots for an NPC's line, which take turns: their topics and topic infos in Mantella.esp (the infos' voice files are
# src/games/skyrim.py DIALOGUELINE1/2_FILENAME). The log leaves out leading zeros and starts with the plugin's place in the load order, so
# only the end is compared
SLOT_TOPICS = {"001d8a": 1, "18b643": 2}
SLOT_INFOS = {"001d8b": 1, "18b644": 2}


def slot_of(form_id: str, slots: dict[str, int]) -> int | None:
    return slots.get(form_id.lower()[-6:].rjust(6, "0"))


def game_timeline(lines: list[str], since: datetime) -> list[dict[str, Any]]:
    """Each line the NPC was told to say since then: when (the subtitle was set just before Say) and the seconds after it at which the game
    reported it. The subtitles plugin that ships with Mantella logs a line's start and its end the same way. A report belongs to the latest
    line told to play in its slot, so a line's end that comes after the next line was told to start still counts as its own"""
    timeline: list[dict[str, Any]] = []
    for line in lines:
        found = SUBTITLES_ENTRY.match(line)
        if not found:
            continue
        at = datetime.strptime(found.group(1), "%Y-%m-%d %H:%M:%S.%f")
        if at < since:
            continue
        if found.group(3) is not None:
            timeline.append({"at": at, "text": found.group(3), "slot": slot_of(found.group(2), SLOT_TOPICS), "events": []})
            continue
        slot = slot_of(found.group(4), SLOT_INFOS)
        owner = next((told for told in reversed(timeline) if told["slot"] == slot), None) if slot else None
        if owner:
            owner["events"].append((at - owner["at"]).total_seconds())
    return timeline


def problems(timeline: list[dict[str, Any]]) -> list[str]:
    """A line the game started again without being told (more than a start and an end), and a line told to start while the one before
    was still playing (before the game reported its end)"""
    found = []
    for i, line in enumerate(timeline):
        if len(line["events"]) > 2:
            found.append(f'PLAYED AGAIN: while "{line["text"]}" was the latest line in its slot, the game reported {len(line["events"])} starts '
                         f'and ends (2 is normal). A line in that slot was played again without being told')
        if i + 1 < len(timeline) and len(line["events"]) >= 2:
            gap = (timeline[i + 1]["at"] - line["at"]).total_seconds()
            if gap < line["events"][1]:
                found.append(f'OVERLAP: "{timeline[i + 1]["text"]}" was told to start {line["events"][1] - gap:.2f}s before "{line["text"]}" ended')
    return found


def short(text: str, length: int = 60) -> str:
    return text if len(text) <= length else text[:length - 1] + "…"


def report(mantella_folder: str, subtitles_log: str) -> bool:
    start_path = os.path.join(mantella_folder, START_FILE)
    if not os.path.exists(start_path):
        print(f"Nothing to report: the test wasn't run ({start_path} not found)")
        return False
    with open(start_path, encoding="utf-8") as f:
        since = datetime.strptime(f.read().strip(), TIME_FORMAT)
    if not any(text.startswith(STARTED) for _level, text in read_log(mantella_folder, since)):
        print(f"Mantella didn't start after {since}, so it ran with your own settings, not the test's. Restart Mantella and run the test again.")
        return False
    if not os.path.exists(subtitles_log):
        print(f"No {subtitles_log}, so the game's side can't be shown (--subtitles-log to point at it)")
        return False
    with open(subtitles_log, encoding="utf-8", errors="replace") as f:
        timeline = game_timeline(f.readlines(), since)
    if not timeline:
        print(f"No Mantella line in {subtitles_log} since {since}. It is written anew each time Skyrim starts: was the game restarted?")
        return False
    print("Each line the NPC was told to say, and when the game reported it (seconds after it was told; a start and an end are normal):")
    for line in timeline:
        events = ", ".join(f"+{seconds:.2f}s" for seconds in line["events"]) or "never"
        print(f'  {line["at"].strftime("%H:%M:%S.%f")[:-3]}  "{short(line["text"])}"  {events}')
    found = problems(timeline)
    print()
    for problem in found:
        print(problem)
    print("Nothing played twice or on top of another line." if not found else f"{len(found)} problems.")
    return not found


# Setting up and putting back

def setup(mantella_folder: str, port: int, wait_time_buffer: str):
    config_path = os.path.join(mantella_folder, "config.ini")
    backup_path = os.path.join(mantella_folder, BACKUP_FILE)
    if os.path.exists(backup_path):
        print(f"{backup_path} already exists: run cleanup first, so your own config.ini is put back")
        sys.exit(1)
    shutil.copyfile(config_path, backup_path)
    missing = write_settings(config_path, {**settings_for_listening(port, wait_time_buffer), **LOG_SETTINGS})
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


def wait_until_mantella_closes(mantella_folder: str, was_running: bool, poll_seconds: float = 2.0):
    """Until Mantella has been started with the test's settings and closed again. One that was running at the start has the player's own
    settings, so it has to stop and start again first"""
    phases = [False, True, False] if was_running else [True, False]
    for running in phases:
        while is_mantella_running(mantella_folder) != running:
            time.sleep(poll_seconds)


def run(mantella_folder: str, subtitles_log: str, port: int, wait_time_buffer: str) -> bool:
    try:
        server = start_stand_in(port, os.path.join(mantella_folder, STAND_IN_LOG))
    except OSError as e:
        print(f"Can't start the stand-in AI service on port {port} ({e}). Is something else using it? Try --port")
        return False
    was_running = is_mantella_running(mantella_folder)
    setup(mantella_folder, port, wait_time_buffer)
    menu ="\n".join(f"       {i}. {what}" for i, (what, _reply) in enumerate(REPLIES, start=1))
    print(f"""Saved your config.ini as {BACKUP_FILE} and pointed every model at the stand-in AI service (port {port}), which is now running.
Your voice settings stay as they are. Number of Words TTS is {MIN_WORDS} and Wait Time Buffer {wait_time_buffer} for the test.
Now:
  1. Start Mantella, or restart it if it is running, so it reads the test's settings.
  2. Load a save and talk to a named NPC who has a bio, e.g. Hulda in Whiterun's Bannered Mare (console: player.moveto 1A66E).
     Don't save during the test.
  3. Type a number to hear that reply, anything else for the next one:
{menu}
     Listen for a line heard twice. Wait until the NPC has finished before you type the next line.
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
    parser = argparse.ArgumentParser(description="In-game listening test for very short lines between longer ones")
    parser.add_argument("command", choices=["run", "report", "cleanup"])
    parser.add_argument("--mantella-folder", default=default_mantella_folder(), help="Mantella's user folder (default: Documents/My Games/Mantella)")
    parser.add_argument("--subtitles-log", default=default_subtitles_log(),
                        help="The subtitles plugin's log (default: Documents/My Games/Skyrim Special Edition/SKSE/MantellaSubtitles.log)")
    parser.add_argument("--port", type=int, default=PORT, help=f"Where the stand-in AI service listens (default: {PORT})")
    parser.add_argument("--wait-time-buffer", default="0", help="Wait Time Buffer for the test, in seconds (default: 0, Mantella's default)")
    args = parser.parse_args()
    if args.command == "run":
        sys.exit(0 if run(args.mantella_folder, args.subtitles_log, args.port, args.wait_time_buffer) else 1)
    elif args.command == "report":
        sys.exit(0 if report(args.mantella_folder, args.subtitles_log) else 1)
    else:
        cleanup(args.mantella_folder)


if __name__ == "__main__":
    main()
