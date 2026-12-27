"""A summary that was due and did not come says why, and can be made again.

The provider is a stub.
"""
import pathlib
import tempfile
import unittest

from test_erase import PRELUDE as APP
from test_data_layer import run
from test_no_speech import LISTEN

PRELUDE = APP + LISTEN + """
import httpx
from app.llm import _connection

SUMMARY = {"summary": [{"text": "まとめ", "uid": 1}], "decisions": [], "todos": []}
answer = {"mode": "good", "wait": 0.0}

def provider(request):
    body = json.loads(request.content)
    if "=== Transcript ===" not in body["messages"][-1]["content"]:
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    time.sleep(answer["wait"])
    mode = answer["mode"]
    if mode == "timeout":
        raise httpx.ReadTimeout("slow")
    if mode == "offline":
        raise httpx.ConnectError("no route")
    if mode in ("400", "429"):
        return httpx.Response(int(mode), json={"error": "the request exceeds the available context size"})
    content = {"good": json.dumps(SUMMARY), "cut": '{"summary": [', "empty": "{}"}[mode]
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

def connect():
    consent.acknowledge_ai("openai")
    pipeline.llm.connection = _connection({"provider": "openai", "model": "m", "api_key": "fixture-key"})
    pipeline.llm._valid = True

pipeline.llm._client = httpx.Client(transport=httpx.MockTransport(provider))
connect()
config.update({"src_lang": "ja", "ui_lang": "ja"})
threading.Thread(target=archiver, daemon=True).start()

def meeting(lines=4):
    mid = start()
    for n in range(lines):
        db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": n, "ts": time.time(),
                                 "text": "来週の予定を確認します。"})
    client.post("/api/meeting/end")
    while True:
        ev = events.get(timeout=20)
        if ev["type"] == "meeting_done":
            return mid, ev.get("summary_failed")

def saved(mid):
    row = db.query_one("SELECT status, summary, summary_error FROM meetings WHERE id=?", (mid,))
    return [row["status"], [p["text"] for p in json.loads(row["summary"] or "[]")], row["summary_error"]]

def again(mid):
    reply = client.post(f"/api/meeting/{mid}/summary").json()
    for _ in range(400):
        if not pipeline.summarizing:
            break
        time.sleep(0.02)
    return reply
"""


class Case(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(PRELUDE + code, pathlib.Path(data_dir))


class SummaryFailureTests(Case):
    def test_the_reason_is_kept_with_the_meeting(self):
        out = self.run_app("""
out = {}
for mode in ("good", "400", "429", "timeout", "offline", "cut", "empty"):
    answer["mode"] = mode
    mid, failed = meeting()
    out[mode] = [failed, *saved(mid)]
print(json.dumps(out))
""")
        self.assertEqual(out["good"], [False, "done", ["まとめ"], ""])
        for mode, reason in (("400", "http_400"), ("429", "http_429"), ("timeout", "timeout"), ("offline", "connection_error"),
                             ("cut", "no_usable_answer"), ("empty", "no_usable_answer")):
            self.assertEqual(out[mode], [True, "done", [], reason], mode)

    def test_made_again_from_the_saved_lines(self):
        out = self.run_app("""
answer["mode"] = "400"
mid, _ = meeting()
first = [again(mid), saved(mid)]
answer["mode"] = "good"
second = [again(mid), saved(mid)]
lines = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (mid,))["c"]
print(json.dumps([first, second, lines]))
""")
        self.assertEqual(out[0], [{"ok": True}, ["done", [], "http_400"]])
        self.assertEqual(out[1], [{"ok": True}, ["done", ["まとめ"], ""]])
        self.assertEqual(out[2], 4)

    def test_one_at_a_time_and_only_with_a_usable_connection(self):
        out = self.run_app("""
answer["mode"] = "timeout"
mid, _ = meeting()
answer.update(mode="good", wait=0.6)
first = client.post(f"/api/meeting/{mid}/summary").json()
second = client.post(f"/api/meeting/{mid}/summary").json()
running = pipeline.snapshot()["summarizing"] == [mid]
while pipeline.summarizing:
    time.sleep(0.02)
pipeline.llm.clear()
without = client.post(f"/api/meeting/{mid}/summary").json()
missing = client.post("/api/meeting/999999/summary").json()
print(json.dumps([first, second, running, without, missing]))
""")
        self.assertEqual(out, [{"ok": True}, {"error": "busy"}, True, {"error": "missing_connection"}, {"error": "not_found"}])

    def test_nothing_is_reported_when_no_summary_was_due(self):
        out = self.run_app("""
answer["mode"] = "400"
short, short_failed = meeting(lines=2)
pipeline.llm.clear()
without_ai, failed = meeting()
connect()
pipeline.llm._valid, pipeline.llm.check_error = False, "http_401"
broken, broken_failed = meeting()
print(json.dumps([[short_failed, saved(short)[2]], [failed, saved(without_ai)[2]], [broken_failed, saved(broken)[2]]]))
""")
        self.assertEqual(out, [[False, ""], [False, ""], [True, "http_401"]])


if __name__ == "__main__":
    unittest.main()
