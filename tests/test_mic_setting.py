"""An open start page follows the microphone's setting: the service says it with every
word about the settings, the first of a connection among them."""
import pathlib
import tempfile
import unittest

from test_data_layer import run

CODE = """
import asyncio, json
from app import server

told = []
server.bus.publish = lambda event, **kept: told.append(event)

async def first_words():
    stream = server.events().body_iterator
    said = [json.loads((await stream.__anext__())[len("data: "):]) for _ in range(2)]
    await stream.aclose()
    return [e for e in said if e["type"] == "settings"]

out = {"at_first": [e["mic_enabled"] for e in asyncio.run(first_words())]}
server.settings_post({"mic_enabled": False})
out["told"] = [e["mic_enabled"] for e in told if e["type"] == "settings"]
out["again"] = [e["mic_enabled"] for e in asyncio.run(first_words())]
print(json.dumps(out))
"""


class MicrophoneSettingTests(unittest.TestCase):
    def test_every_word_about_the_settings_says_the_microphones(self):
        with tempfile.TemporaryDirectory() as d:
            out = run(CODE, pathlib.Path(d))
        self.assertEqual(out, {"at_first": [True], "told": [False], "again": [False]})


if __name__ == "__main__":
    unittest.main()
