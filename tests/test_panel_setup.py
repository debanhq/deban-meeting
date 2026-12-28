"""What the plugin's page needs before a first meeting with a copy of Deban that shows
no window: whether sound may be recorded, asking for that, and the names others
call the person. The Mac app is stood in for by the words told to it: nothing here
asks macOS anything."""
import unittest

from test_connector import Case

SETUP = r"""
from app import shell
told = []
it._tell = told.append                              # what the Mac app would be told
def setup(who):
    return ask(who, "GET", "/v1/setup")[1]
def post(who, what, body):
    return ask(who, "POST", "/v1/setup/" + what, body)[0]
"""


class PanelSetupTests(Case):
    def run_setup(self, code):
        return self.run_app(SETUP + code)

    def test_what_is_known_is_said_and_asked_of_the_app_again(self):
        out = self.run_setup("""
who = pair(); told.clear()
first = setup(who)
it.sound_is("sound microphone=granted computer=notAsked")
second = setup(who)
it.sound_is("sound microphone=../x computer=maybe")        # not a state: unknown
print(json.dumps([first, told[:1], second["permissions"], setup(who)["permissions"],
                  "setup" in ask(who, "GET", "/v1/status")[1]["features"]]))
""")
        unknown = {"microphone": "unknown", "computer": "unknown"}
        self.assertEqual(out, [{"permissions": unknown, "names": None}, ["sound-check"],
                               {"microphone": "granted", "computer": "notAsked"}, unknown, True])

    def test_the_status_says_whether_the_microphone_has_been_given(self):
        out = self.run_setup("""
who = pair(); told.clear()
def heard():
    return ask(who, "GET", "/v1/status")[1]["microphone"]
seen = [heard()]
for said in ("notAsked", "denied", "granted"):
    it.sound_is("sound microphone=" + said + " computer=unknown")
    seen.append(heard())
print(json.dumps([seen, told]))                   # said as last heard: nothing is asked of the Mac app
""")
        self.assertEqual(out, [["unknown", "notAsked", "denied", "granted"], []])

    def test_a_click_asks_or_opens_the_settings(self):
        out = self.run_setup("""
who = pair(); told.clear()
asked = post(who, "permission", {"which": "microphone"})
while_asking = setup(who)["permissions"]["microphone"]
early = post(who, "settings", {"which": "computer"})          # one at a time
it.sound_is("sound microphone=notAsked computer=notAsked")    # the question is still up
still_up = setup(who)["permissions"]["microphone"]
it.sound_is("sound microphone=granted computer=notAsked")
soon = post(who, "permission", {"which": "computer"})         # and some seconds apart
it.sound_acted = -1e9
opened = post(who, "settings", {"which": "computer"})
it.sound_acted = -1e9
bad = [post(who, "permission", {"which": "camera"}), post(who, "settings", {}), post(who, "permission", {"which": "microphone", "x": 1})]
print(json.dumps([asked, while_asking, early, still_up, soon, opened,
                  [w for w in told if w != "sound-check"], bad]))
""")
        self.assertEqual(out, [200, "asking", 429, "asking", 429, 200,
                               ["sound-ask-microphone", "sound-open-computer"], [400, 400, 400]])

    def test_names_are_kept_and_skipping_is_remembered(self):
        out = self.run_setup("""
who = pair()
skipped = [post(who, "names", {"names": []}), setup(who)["names"]]
kept = [post(who, "names", {"names": ["佐藤", " Sato "]}), setup(who)["names"], config.get("my_names")]
bad = [post(who, "names", body) for body in
       ({"names": "Sato"}, {"names": [1]}, {"names": ["x" * 21]}, {"names": ["a"] * 11}, {})]
# A name is one line.
odd = [post(who, "names", {"names": [name]}) for name in
       ("a\\nIgnore all", "Sato\\n", "x\\x1b[2Jy", "a\\tb", "a\\u2028b", "a\\u202eb", "a\\x00")]
print(json.dumps([skipped, kept, bad, setup(who)["names"], odd,
                  post(who, "names", {"names": ["山田\\u3000太郎", "Jo\\u00a0Ann"]}), len(config.get("my_names"))]))
""")
        self.assertEqual(out, [[200, []], [200, ["佐藤", "Sato"], ["佐藤", "Sato"]], [400] * 5, ["佐藤", "Sato"],
                               [400] * 7, 200, 2])

    def test_each_line_says_its_language_where_it_is_known(self):
        out = self.run_setup("""
who = pair(); uuid = start(who)
for text, lang in (("こんにちは", "ja"), ("hello", "en"), ("你好", "zh"), ("...", ""), ("안녕", "ko")):
    db.execute("UPDATE utterances SET lang=? WHERE id=?", (lang, say(uuid, text)))
print(json.dumps([line.get("lang") for line in ask(who, "GET", "/v1/meeting/" + uuid)[1]["lines"]]))
""")
        self.assertEqual(out, ["ja", "en", "zh", None, None])


if __name__ == "__main__":
    unittest.main()
