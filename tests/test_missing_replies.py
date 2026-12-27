"""Replies in the other attitudes that do not come are said not to have come.

The provider is a stub.
"""
import pathlib
import tempfile
import unittest

from test_erase import PRELUDE as APP
from test_data_layer import run

PRELUDE = APP + """
import threading
import httpx
from app.events import bus
from app.llm import _connection

GOOD = {"positive": {"guide": "g", "src": "はい。"}, "negative": {"guide": "g", "src": "難しいです。"}}
answer = {"mode": "good", "wait": 0.0}
asked = []

def provider(request):
    asked.append(1)
    time.sleep(answer["wait"])
    if answer["mode"] == "timeout":
        raise httpx.ReadTimeout("slow")
    content = {"good": json.dumps(GOOD), "cut": '{"positive": {"src": "a', "partial": json.dumps({"positive": GOOD["positive"]})}
    return httpx.Response(200, json={"choices": [{"message": {"content": content[answer["mode"]]}}]})

consent.acknowledge_ai("openai")
config.update({"src_lang": "ja", "ui_lang": "ja"})
pipeline.llm._client = httpx.Client(transport=httpx.MockTransport(provider))
pipeline.llm.connection = _connection({"provider": "openai", "model": "m", "api_key": "fixture-key"})
pipeline.llm._valid = True

events, _ = bus.subscribe()

def alert():
    mid = db.insert("meetings", {"started_at": 1, "created_at": 1})
    pipeline.meeting_id = mid
    iv = db.insert("interventions", {"meeting_id": mid, "type": "RESPOND", "stance": "neutral", "created_at": db.now(),
                                     "replies": json.dumps({"neutral": {"src": "確認します。"}})})
    return mid, iv

def stored(iv):
    replies = json.loads(db.query_one("SELECT replies FROM interventions WHERE id=?", (iv,))["replies"])
    return {stance: "failed" if r.get("failed") else r.get("src") for stance, r in replies.items()}

def updates(iv):
    found = []
    while not events.empty():
        e = events.get()
        if e["type"] == "intervention_update" and e["iv_id"] == iv:
            found.append(e)
    return found
"""


class Case(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(PRELUDE + code, pathlib.Path(data_dir))


class MissingReplyTests(Case):
    def test_whatever_did_not_come_is_marked_and_the_window_told(self):
        out = self.run_app("""
out = {}
for mode in ("good", "timeout", "cut", "partial"):
    answer["mode"] = mode
    mid, iv = alert()
    pipeline._expand_stances(mid, iv, 1)
    seen = updates(iv)
    out[mode] = [stored(iv), bool(seen) and {s: bool(r.get("failed")) for s, r in seen[-1]["replies"].items()}]
print(json.dumps(out))
""")
        self.assertEqual(out["good"][0], {"neutral": "確認します。", "positive": "はい。", "negative": "難しいです。"})
        for mode in ("timeout", "cut"):
            self.assertEqual(out[mode][0], {"neutral": "確認します。", "positive": "failed", "negative": "failed"}, mode)
            self.assertEqual(out[mode][1], {"neutral": False, "positive": True, "negative": True}, mode)
        self.assertEqual(out["partial"][0], {"neutral": "確認します。", "positive": "はい。", "negative": "failed"})

    def test_said_at_the_time_limit_and_replaced_if_the_reply_still_arrives(self):
        out = self.run_app("""
pipeline.reasoning.stance_limits = lambda: (900, 0.3)
answer["wait"] = 1.5
mid, iv = alert()
worker = threading.Thread(target=pipeline._expand_stances, args=(mid, iv, 1))
worker.start()
time.sleep(0.9)
at_limit = stored(iv)
worker.join()
print(json.dumps([at_limit, stored(iv), bool(updates(iv))]))
""")
        self.assertEqual(out[0], {"neutral": "確認します。", "positive": "failed", "negative": "failed"})
        self.assertEqual(out[1], {"neutral": "確認します。", "positive": "はい。", "negative": "難しいです。"})
        self.assertTrue(out[2])

    def test_the_window_is_told_even_when_the_meeting_has_ended(self):
        out = self.run_app("""
answer["mode"] = "timeout"
mid, iv = alert()
pipeline.meeting_id = None
pipeline._expand_stances(mid, iv, 1)
print(json.dumps([e["replies"]["positive"] for e in updates(iv)]))
""")
        self.assertEqual(out, [{"failed": True}])


if __name__ == "__main__":
    unittest.main()
