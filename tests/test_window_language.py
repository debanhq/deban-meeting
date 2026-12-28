"""The language chosen in the window lasts over a restart, and only a choice is kept as one.

The desktop app takes a new port at every start, so what its page kept is gone: the service's
copy is the one that counts, and the first word to the page says it.
"""
import pathlib
import tempfile
import unittest

from test_data_layer import run

CODE = """
import asyncio, json
from app import config, shell
from app import server

async def first_word():
    stream = server.events().body_iterator
    said = json.loads((await stream.__anext__())[len("data: "):])
    await stream.aclose()
    return said

def said():
    return [config.get("ui_lang"), config.language(), shell.said_in(), server.status()["ui_lang"]]

out = {}
server.settings_post({"window_lang": "ja"})            # nothing chosen: what the window speaks
out["spoken"] = said() + [asyncio.run(first_word())["ui_lang"]]
server.settings_post({"ui_lang": "zh"})                # chosen
server.settings_post({"window_lang": "ja"})            # the next start, on a Japanese system
config.reload()
out["chosen"] = said() + [asyncio.run(first_word())["ui_lang"]]
server.settings_post({"window_lang": "fr"})
out["unknown"] = config.get("window_lang")
src = config.get("src_lang")
server.pipeline.state = "recording"
kept = config.get("record_audio")
server.settings_post({"window_lang": "en", "src_lang": "zh" if src != "zh" else "ja", "record_audio": not kept})
out["meeting"] = [config.get("window_lang"), config.get("src_lang") != src, config.get("record_audio") == kept]
server.pipeline.state = "idle"
print(json.dumps(out))
"""


class WindowLanguageTests(unittest.TestCase):
    def test_a_choice_outlasts_what_the_window_speaks(self):
        with tempfile.TemporaryDirectory() as d:
            out = run(CODE, pathlib.Path(d), env={"LANG": "en_US.UTF-8"})
        self.assertEqual(out["spoken"], ["", "ja", "ja", "ja", ""])
        self.assertEqual(out["chosen"], ["zh", "zh", "zh", "zh", "zh"])
        self.assertEqual(out["unknown"], "ja")
        self.assertEqual(out["meeting"], ["en", True, True])  # the meeting's language can be put right


if __name__ == "__main__":
    unittest.main()
