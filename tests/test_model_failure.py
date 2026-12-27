"""Deban's own window is told why a model could not be got ready, and "Retry"
there does what that reason asks: a bad file is fetched again, a good one never is.

The model files are small stand-ins in a temporary data directory, and nothing
reaches the network (see FAKE_MODELS in test_lifecycle.py).
"""
import unittest

from test_lifecycle import FAKE_MODELS, LeaveCase

WINDOW = r"""
from app import consent
from app.events import bus
published = []
_publish = bus.publish
def publish(event, store=True):
    if event.get("type") == "state" and "asr_error" in event:
        published.append([event["asr_error"], event.get("asr_error_reason", "-")])
    return _publish(event, store=store)
bus.publish = publish
pipeline.ready = True
pair_of_files = lambda: {name: (folder / name).read_bytes() for name in contents if (folder / name).exists()}

def put(files):
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_bytes(content)

def marked():
    import json as _json
    from app import APP_VERSION
    (folder / ".complete").write_text(_json.dumps({"version": APP_VERSION, "sha256": models.SHA256[models.WHISPER]}))

def retry():
    # The button in the window.
    assert window.post("/api/models/prepare").status_code == 200
    time.sleep(.2); quiet()

def told():
    # What the window reads: its two-second look, the state when it opens, the last event.
    look, state = window.get("/api/models/status").json(), window.get("/api/status").json()
    return [[look["asr_error"], look.get("asr_error_reason", "-")],
            [state["asr_error"], state.get("asr_error_reason", "-")], published[-1]]

def served(request, *a, **k):
    name = request.full_url.split("/resolve/")[1].split("?")[0].split("/", 1)[1]
    repo = request.full_url.split("huggingface.co/")[1].split("/resolve/")[0]
    have = request.headers.get("Range")
    fetched.append([name, have])
    data = everything[repo][name]
    if have and int(have[6:-1]) >= len(data):
        raise urllib.error.HTTPError(request.full_url, 416, "Range Not Satisfiable", {}, None)
    import io
    body = io.BytesIO(data[int(have[6:-1]) if have else 0:])
    body.status = 206 if have else 200
    body.headers = {"Content-Length": str(len(body.getvalue()))}
    return body

import urllib.error
everything = {models.WHISPER: contents}
"""


class WindowTests(LeaveCase):
    def run_window(self, code):
        return self.run_life(FAKE_MODELS + WINDOW + code)

    def test_a_download_that_failed_is_said_and_retry_fetches_the_bad_file_again(self):
        out = self.run_window("""
put({**contents, "model.bin": b"damaged"}); marked()      # marked complete, and it is not
def load():
    models.ensure(models.WHISPER)
    if (folder / "model.bin").read_bytes() != contents["model.bin"]:
        raise RuntimeError("cannot be loaded")
    pipeline.asr.engine = object()
pipeline.asr.warmup = load
retry()
first = [told(), (folder / ".complete").exists(), fetched[:]]
models.urllib.request.urlopen = served
retry()
print(json.dumps([first, fetched, told()[0], pair_of_files() == contents, pipeline.can_record]))
""")
        first, fetched, after, whole, ready = out
        self.assertEqual(first, [[["asr_unavailable", "download"]] * 3, False, []])
        self.assertEqual(fetched, [["model.bin", None]])  # the good file is left alone
        self.assertEqual((after, whole, ready), (["", ""], True, True))

    def test_a_load_that_failed_is_said_and_retry_neither_fetches_nor_deletes(self):
        out = self.run_window("""
put(contents); marked()
def no_room():
    models.ensure(models.WHISPER)
    raise MemoryError("not enough memory")
pipeline.asr.warmup = no_room
models.urllib.request.urlopen = served
before = {name: (folder / name).stat().st_mtime_ns for name in contents}
retry()
first = told()
retry()
second = [told(), (folder / ".complete").exists(), pair_of_files() == contents,
          before == {name: (folder / name).stat().st_mtime_ns for name in contents}]
pipeline.asr.warmup = warmup                               # the memory is free again
retry()
print(json.dumps([first, second, fetched, told()[0], pipeline.can_record]))
""")
        first, second, fetched, after, ready = out
        self.assertEqual(first, [["asr_unavailable", "load"]] * 3)
        self.assertEqual(second, [[["asr_unavailable", "load"]] * 3, True, True, True])
        self.assertEqual((fetched, after, ready), ([], ["", ""], True))

    def test_the_last_failure_is_not_shown_while_a_retry_is_fetching(self):
        # Setup reads this to say "failed" instead of how far the download is.
        out = self.run_window("""
retry()                                                    # no network
left = window.get("/api/models/status").json()["error"]
during = []
def seen(request, *a, **k):
    during.append(models.status()["error"])
    return served(request)
models.urllib.request.urlopen = seen
retry()
print(json.dumps([bool(left), during, pipeline.can_record]))
""")
        self.assertEqual(out, [True, ["", ""], True])

    def test_files_that_cannot_be_read_give_no_reason(self):
        out = self.run_window("""
put(contents); marked()
(folder / "model.bin").chmod(0)
def load():
    models.ensure(models.WHISPER)
    raise RuntimeError("cannot be loaded")
pipeline.asr.warmup = load
retry()
print(json.dumps([told(), (folder / ".complete").exists()]))
""")
        self.assertEqual(out, [[["asr_unavailable", ""]] * 3, True])

    def test_a_whole_file_left_under_the_part_name_does_not_stop_every_retry(self):
        # Deban went away between the last byte and the rename: the server has nothing after it.
        out = self.run_window("""
folder.mkdir(parents=True)
(folder / "config.json").write_bytes(contents["config.json"])
(folder / "model.bin.part").write_bytes(contents["model.bin"])
models.urllib.request.urlopen = served
retry()
print(json.dumps([fetched, pair_of_files() == contents, pipeline.can_record]))
""")
        self.assertEqual(out, [[["model.bin", "bytes=100-"], ["model.bin", None]], True, True])

    def test_a_damaged_speaker_model_marked_complete_is_fetched_again_and_a_good_one_is_not(self):
        out = self.run_window("""
import sys, types, torch
voice = {"embedding_model.ckpt": b"v" * 20}
models.SHA256[models.ECAPA] = {n: hashlib.sha256(v).hexdigest() for n, v in voice.items()}
models.FILES[models.ECAPA] = tuple(voice)
everything[models.ECAPA] = voice
where = models.local_dir(models.ECAPA)
where.mkdir(parents=True)
(where / "embedding_model.ckpt").write_bytes(b"damaged")
from app import APP_VERSION
(where / ".complete").write_text(json.dumps({"version": APP_VERSION, "sha256": models.SHA256[models.ECAPA]}))
memory_short = []
class Encoder:
    @classmethod
    def from_hparams(cls, source, savedir, overrides):
        if (where / "embedding_model.ckpt").read_bytes() != voice["embedding_model.ckpt"] or memory_short:
            raise RuntimeError("cannot be loaded")
        return cls()
    def encode_batch(self, t):
        return torch.ones(1, 1, 4)
stand_in = types.ModuleType("speechbrain.inference.speaker")
stand_in.EncoderClassifier = Encoder
sys.modules["speechbrain.inference.speaker"] = stand_in
consent.set_voiceprint(True)
models.urllib.request.urlopen = served
pipeline.asr.engine = object()
retry()
first = [(where / ".complete").exists(), fetched[:], pipeline.speaker_recognition_ready]
memory_short.append(1)
retry()                                                    # fetched again, and then no room for it
second = [(where / ".complete").exists(), fetched[:], pipeline.speaker_recognition_ready]
retry()
third = fetched[:]
memory_short.clear()
retry()
print(json.dumps([first, second, third, fetched, pipeline.speaker_recognition_ready, pipeline.asr_error]))
""")
        first, second, third, fetched, ready, speech = out
        again = [["embedding_model.ckpt", None]]
        self.assertEqual(first, [False, [], False])
        self.assertEqual(second, [True, again, False])
        self.assertEqual((third, fetched), (again, again))
        self.assertEqual((ready, speech), (True, ""))  # the speech model was never in question


if __name__ == "__main__":
    unittest.main()
