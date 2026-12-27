"""Who is asked to think less without being told to, and what happens when thinking
uses up the room for an answer.

The provider is a stub, so nothing here says whether a real model heeds anything.
"""
import pathlib
import tempfile
import unittest

from test_data_layer import run

PRELUDE = """
import json, threading, time
import httpx
from app import config, consent, db
from app.events import bus
from app.pipeline import pipeline
from app.llm import LLM, LLMUnavailable, _connection

sent, plan = [], []
CLOUD, LOCAL = "https://api.example.com/v1", "http://127.0.0.1:1/v1"
FIELDS = ("reasoning_effort", "chat_template_kwargs")
SHORT = {"content": "", "finish": "length"}
HALF = {"content": '{"out": "ha', "finish": "length"}
GOOD = {"content": '{"out": "whole"}', "finish": "stop"}
REFUSED = {"status": 400}

def provider(request):
    body = json.loads(request.content)
    sent.append(body)
    step = plan.pop(0) if plan else GOOD
    if step.get("status"):
        return httpx.Response(step["status"], json={"error": "unknown parameter"})
    if request.url.path.endswith("/messages"):
        return httpx.Response(200, json={"content": [{"type": "text", "text": step["content"]}],
                                         "stop_reason": "max_tokens" if step["finish"] == "length" else "end_turn"})
    if body.get("stream"):
        events = [{"choices": [{"delta": {"content": step["content"]}}]},
                  {"choices": [{"delta": {}, "finish_reason": step["finish"]}]}]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content="".join(f"data: {json.dumps(e)}\\n\\n" for e in events) + "data: [DONE]\\n\\n")
    return httpx.Response(200, json={"choices": [{"message": {"content": step["content"]}, "finish_reason": step["finish"]}]})

pipeline.llm._client = httpx.Client(transport=httpx.MockTransport(provider))
pipeline.meeting_id = 1

def use(base_url=LOCAL, provider_id="compatible", model="m", **extra):
    consent.acknowledge_ai(provider_id, base_url)
    pipeline.llm.connection = _connection({"provider": provider_id, "model": model, "api_key": "fixture-key",
                                           "base_url": base_url, **extra})
    pipeline.llm._valid = True

def requests(since=0):
    return [[{k: b[k] for k in FIELDS if k in b}, b.get("max_tokens", b.get("max_completion_tokens"))] for b in sent[since:]]

def ask(role="translation", **more):
    before = len(sent)
    try:
        got = pipeline.llm.chat_json("system", "user", 900, role=role, **more)
    except LLMUnavailable as error:
        got = str(error)
    return [got, requests(before)]
"""

LESS = {"reasoning_effort": "low", "chat_template_kwargs": {"enable_thinking": False}}
PLAIN = [{}, 900]
ASKED = [LESS, 4000]
ROOMY = [{}, 4000]
WHOLE = {"out": "whole"}


class Case(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(PRELUDE + code, pathlib.Path(data_dir))


class DefaultTests(Case):
    def test_on_for_a_service_elsewhere_and_off_for_a_model_of_ones_own(self):
        own = ["http://localhost:11434/v1", "http://127.0.0.1:8000/v1", "https://127.8.9.1/v1", "http://[::1]:1/v1",
               "https://0.0.0.0/v1", "https://10.1.2.3/v1", "https://172.16.0.1/v1", "https://172.31.255.254/v1",
               "https://192.168.1.20:8080/v1", "https://169.254.7.7/v1", "https://[fd12:3456::1]/v1",
               "https://[fe80::1]/v1", "https://[::ffff:192.168.0.9]/v1", "https://studio.local/v1",
               "https://STUDIO.Local./v1", "https://nas/v1"]
        elsewhere = ["https://api.example.com/v1", "https://8.8.8.8/v1", "https://172.32.0.1/v1", "https://192.169.0.1/v1",
                     "https://100.64.0.1/v1", "https://[2001:4860:4860::8888]/v1", "https://local.example.com/v1",
                     "https://studio.lan/v1"]
        out = self.run_app(f"""
print(json.dumps([{{u: _connection({{"provider": "compatible", "model": "m", "api_key": "k", "base_url": u}}).thinks_less
                  for u in urls}} for urls in ({own!r}, {elsewhere!r})]
                 + [consent.ai_service("compatible", "https://192.168.1.20/v1") is None]))
""")
        self.assertEqual(out[0], {url: False for url in own})
        self.assertEqual(out[1], {url: True for url in elsewhere})
        self.assertFalse(out[2], "text sent to another computer on the network still takes the notice")

    def test_a_connection_saved_by_an_earlier_version_gets_the_default(self):
        out = self.run_app("""
def upgraded(base_url):
    pipeline.llm._path.write_text(json.dumps({"provider": "compatible", "model": "m", "base_url": base_url,
                                              "has_key": True, "configured": True, "api_key": "fixture-key"}))
    consent.acknowledge_ai("compatible", base_url)
    later = LLM()
    later._client = pipeline.llm._client
    shown = later.connection.public()["less_thinking"]
    later._valid = True
    later.save({"provider": "compatible", "model": "other", "base_url": base_url})  # something else is changed
    return [shown, "less_thinking" in json.loads(later._path.read_text())]
print(json.dumps([upgraded(CLOUD), upgraded(LOCAL)]))
""")
        self.assertEqual(out, [[True, False], [False, False]])

    def test_only_a_switch_set_by_hand_is_kept(self):
        out = self.run_app("""
def save(base_url=CLOUD, provider_id="compatible", model="m", **extra):
    consent.acknowledge_ai(provider_id, base_url)
    pipeline.llm.save({"provider": provider_id, "model": model, "base_url": base_url, "api_key": "fixture-key", **extra})
    stored = json.loads(pipeline.llm._path.read_text())
    return [pipeline.llm.connection.thinks_less, stored.get("less_thinking", "not written")]
steps = [save(), save(less_thinking=False), save(model="n"), save(base_url="https://other.example.com/v1"),
         save("", "openai"), save()]
pipeline.llm.choose_less_thinking(True)
again = LLM()
steps.append([again.connection.thinks_less, json.loads(again._path.read_text())["less_thinking"]])
print(json.dumps(steps))
""")
        self.assertEqual(out, [[True, "not written"], [False, False], [False, False], [False, False], [False, False],
                               [False, False], [True, True]])

    def test_the_window_asks_for_the_default_and_sets_the_switch_alone(self):
        out = self.run_app("""
from app import server
asked = [server.ai_less_thinking_default(u)["on"] for u in (CLOUD, LOCAL)]
nothing = server.ai_less_thinking_choose(server.LessThinkingIn(on=True))
use(CLOUD)
pipeline.state = "recording"
off = server.ai_less_thinking_choose(server.LessThinkingIn(on=False))
tested = len(sent)
print(json.dumps([asked, nothing, off["less_thinking"], off["available"], tested,
                  [server.ai_less_thinking_default(u)["on"] for u in (CLOUD, LOCAL)],
                  server.AIConnectionIn(provider="compatible", model="m").connection_data()["less_thinking"]]))
""")
        self.assertEqual(out, [[True, False], {"error": "invalid_connection"}, False, True, 0, [False, False], None])

    def test_a_half_typed_address_is_not_a_server_error(self):
        out = self.run_app("""
from app import server
print(json.dumps(server.ai_less_thinking_default("https://[")))
""")
        self.assertEqual(out, {"error": "invalid_url"})

    def test_the_switch_checks_again_a_connection_that_was_not_in_use(self):
        out = self.run_app("""
def flip(on, *steps, error="timeout"):
    pipeline.llm._valid, pipeline.llm.check_error = False, error  # failed, or "" for not back yet
    plan[:] = list(steps)
    before = len(sent)
    got = pipeline.llm.choose_less_thinking(on)
    return [got["available"], got.get("check_error", ""), requests(before)]
config.update({"src_lang": "ja", "ui_lang": "ja"})
use()
print(json.dumps([flip(True), flip(True, error=""), flip(False, {"status": 500})]))
""")
        self.assertEqual(out, [[True, "", [[LESS, 4000]]], [True, "", [[LESS, 4000]]], [False, "http_500", [[{}, 700]]]])

    def test_a_service_that_refuses_the_default_is_asked_again_without(self):
        out = self.run_app("""
use(CLOUD)
plan[:] = [REFUSED]
print(json.dumps([ask(), ask()]))
""")
        self.assertEqual(out, [[WHOLE, [ASKED, ROOMY]], [WHOLE, [ROOMY]]])

    def test_a_service_that_will_not_take_the_room_either_is_asked_in_the_request_s_own_size(self):
        out = self.run_app("""
use(CLOUD)
plan[:] = [REFUSED, REFUSED]
first = ask()
plan[:] = [REFUSED]
print(json.dumps([first, ask()]))
""")
        self.assertEqual(out, [[WHOLE, [ASKED, ROOMY, PLAIN]], [WHOLE, [ROOMY, PLAIN]]])


class OutOfRoomTests(Case):
    def test_asked_once_more_to_think_less_when_nothing_or_half_came(self):
        out = self.run_app("""
use()
out = []
for first in (SHORT, HALF):
    plan[:] = [first]
    out.append(ask())
use("https://api.example.com/v1", less_thinking=False)  # switched off by hand
plan[:] = [SHORT]
out.append(ask("opportunity"))
print(json.dumps(out))
""")
        self.assertEqual(out, [[WHOLE, [PLAIN, ASKED]]] * 3)

    def test_whatever_was_asked_the_second_try_has_more_room(self):
        out = self.run_app("""
def run(base_url=LOCAL, provider_id="compatible", **more):
    use(base_url, provider_id, **more)
    plan[:] = [SHORT]
    got = ask()
    return [got[0], [[sorted(f), room] for f, room in got[1]]]
def anthropic():
    use(provider_id="anthropic", base_url="")
    plan[:] = [SHORT]
    before = len(sent)
    got = ask()[0]
    return [got, [[b.get("thinking"), b["max_tokens"]] for b in sent[before:]]]
print(json.dumps([run(CLOUD), run("", "openai"), anthropic()]))
""")
        both = ["chat_template_kwargs", "reasoning_effort"]
        off = {"type": "disabled"}
        self.assertEqual(out, [[WHOLE, [[both, 4000], [both, 8000]]], [WHOLE, [[[], 900], [[], 4000]]],
                               [WHOLE, [[off, 900], [off, 4000]]]])

    def test_still_short_is_said_after_one_more_try(self):
        out = self.run_app("""
out = []
for base_url, provider_id in ((LOCAL, "compatible"), (CLOUD, "compatible"), ("", "openai")):
    use(base_url, provider_id)
    plan[:] = [SHORT, HALF, GOOD]
    got = ask()
    out.append([got[0], len(got[1])])
use()  # an unreadable second answer is asked for again as before, but the room is made only once
plan[:] = [SHORT, {"content": "no json", "finish": "stop"}, SHORT, GOOD]
got = ask()
out.append([got[0], len(got[1])])
print(json.dumps(out))
""")
        self.assertEqual(out, [["out_of_room", 2]] * 3 + [["out_of_room", 3]])

    def test_a_refusal_still_leaves_the_second_try(self):
        out = self.run_app("""
use(CLOUD)
plan[:] = [REFUSED, SHORT]
refused_first = ask()
use()
plan[:] = [SHORT, REFUSED]  # it is the added request to think less that is refused
refused_second = ask()
plan[:] = [SHORT]
print(json.dumps([refused_first, refused_second, ask()]))
""")
        self.assertEqual(out, [[WHOLE, [ASKED, ROOMY, [{}, 8000]]], ["out_of_room", [PLAIN, ASKED]],
                               [WHOLE, [ROOMY, [{}, 8000]]]])

    def test_a_whole_answer_at_the_limit_is_used_and_other_requests_are_left_alone(self):
        out = self.run_app("""
use()
plan[:] = [{"content": GOOD["content"], "finish": "length"}]
whole = ask()
plan[:] = [SHORT, SHORT]
summary = ask("summary")
print(json.dumps([whole, summary]))
""")
        self.assertEqual(out, [[WHOLE, [PLAIN]], [None, [PLAIN, PLAIN]]])

    def test_streamed_answers_too_and_what_was_shown_is_not_asked_for_again(self):
        out = self.run_app("""
use()
seen = []
def early(head):
    seen.append(head)
    return True
plan[:] = [SHORT]
retried = ask("opportunity", early=("ask_native", early))
plan[:] = [{"content": '{"type": "RESPOND", "ask_native": "ha', "finish": "length"}]
shown = ask("opportunity", early=("ask_native", early))
print(json.dumps([retried, shown, seen]))
""")
        self.assertEqual(out, [[WHOLE, [PLAIN, ASKED]], [{"type": "RESPOND"}, [PLAIN]], [{"type": "RESPOND"}]])


class ConnectionTestTests(Case):
    def test_the_test_is_sent_as_an_alert_is(self):
        out = self.run_app("""
def test(base_url, ui_lang, *steps):
    config.update({"src_lang": "ja", "ui_lang": ui_lang})
    use(base_url)
    plan[:] = list(steps)
    before = len(sent)
    try:
        pipeline.llm.test({"provider": "compatible", "model": "m", "base_url": base_url, "api_key": "fixture-key"})
        said = "ok"
    except LLMUnavailable as error:
        said = str(error)
    return [said, requests(before)]
print(json.dumps([test(CLOUD, "ja"), test(LOCAL, "ja"), test(LOCAL, "zh"), test(LOCAL, "ja", SHORT),
                  test(LOCAL, "ja", SHORT, SHORT), test(CLOUD, "ja", SHORT), test(CLOUD, "ja", REFUSED),
                  test(LOCAL, "ja", {"content": "", "finish": "stop"})]))
""")
        self.assertEqual(out, [["ok", [[LESS, 4000]]], ["ok", [[{}, 700]]], ["ok", [[{}, 1400]]],
                               ["ok", [[{}, 700], [LESS, 4000]]], ["out_of_room", [[{}, 700], [LESS, 4000]]],
                               ["ok", [[LESS, 4000], [LESS, 8000]]], ["ok", [[LESS, 4000], [{}, 4000]]],
                               ["empty_response", [[{}, 700]]]])


MEETING = """
config.update({"my_names": ["デバン"], "src_lang": "ja", "ui_lang": "zh", "out_lang": "zh"})
mid = db.insert("meetings", {"started_at": 1, "created_at": 1})
pipeline.meeting_id, pipeline.state = mid, "recording"
uid = db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 1, "ts": 1, "text": "デバンさん"})
events = []
publish = bus.publish
def record(event, store=True):
    events.append(event)
    publish(event, store)
bus.publish = record

def wait(kind, count=1):
    for _ in range(500):
        if len([e for e in events if e["type"] == kind]) >= count:
            break
        time.sleep(0.01)
    time.sleep(0.2)
    return [e for e in events if e["type"] == kind]
"""


class MeetingTests(Case):
    def test_the_card_and_the_banner_say_why(self):
        out = self.run_app(MEETING + """
threading.Thread(target=pipeline._engine_worker, daemon=True).start()
out = []
for base_url in (LOCAL, CLOUD):
    use(base_url)
    plan[:] = [SHORT] * 4
    events.clear()
    pipeline.alert_missed_told.clear()
    pipeline.engine_q.put((mid, uid, "デバンさん、いつですか", 0, "name", time.time()))
    out.append([[e["reason"] for e in wait("intervention_cancel")],
                [[e["reason"], e["think_less"]] for e in wait("alert_missed")]])
print(json.dumps(out))
""")
        # It was asked to think less and still ran out, so the switch is not put forward.
        self.assertEqual(out, [[["out_of_room"], [["error", False]]]] * 2)

    def test_a_missing_translation_is_said_once(self):
        out = self.run_app(MEETING + """
pipeline.cur_translate = True
threading.Thread(target=pipeline._translate_worker, daemon=True).start()
use()
plan[:] = [SHORT] * 4
for n in (1, 2):
    pipeline.translate_q.put((mid, uid, {"uid": uid, "text": "こんにちは", "spk": 0, "ts": 1}, "ja"))
done = [e["text"] for e in wait("translation", 2)]
print(json.dumps([done, len(wait("translation_missed")), len(sent)]))
""")
        self.assertEqual(out, [["", ""], 1, 4])

    def test_other_attitudes_say_why_they_are_missing(self):
        out = self.run_app(MEETING + """
use()
plan[:] = [SHORT] * 2
iv = db.insert("interventions", {"meeting_id": mid, "type": "RESPOND", "stance": "neutral", "created_at": db.now(),
                                 "replies": json.dumps({"neutral": {"src": "はい"}})})
pipeline._expand_stances(mid, iv, uid)
replies = json.loads(db.query_one("SELECT replies FROM interventions WHERE id=?", (iv,))["replies"])
print(json.dumps([replies, len(sent)]))
""")
        self.assertEqual(out, [{"neutral": {"src": "はい"}, "positive": {"failed": True, "reason": "out_of_room"},
                                "negative": {"failed": True, "reason": "out_of_room"}}, 2])


if __name__ == "__main__":
    unittest.main()
