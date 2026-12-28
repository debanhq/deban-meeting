"""The speaker model's files are looked at each time before it is loaded, and of its folder
only the weights are used. Made-up files in a folder of their own: nothing is fetched."""
import pathlib
import tempfile
import unittest

from test_data_layer import run

# A folder that is all it should be: the weights are of the real shape, the rest is only text
# that nothing could be built from.
PRELUDE = r"""
import hashlib, json, pathlib, sys
import numpy as np
import torch
from app import APP_VERSION, config, consent, models

fetched = []
def refuse(*args, **kwargs):
    fetched.append(1)
    raise OSError("no network in this test")
models.urllib.request.urlopen = refuse

folder = models.local_dir(models.ECAPA)
folder.mkdir(parents=True)

def put(name, content):
    (folder / name).write_bytes(content)
    models.SHA256[models.ECAPA][name] = hashlib.sha256(content).hexdigest()

def mark():
    (folder / ".complete").write_text(json.dumps({"version": APP_VERSION, "sha256": models.SHA256[models.ECAPA]}))

def weights():
    import io
    from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN
    torch.manual_seed(1)
    net = ECAPA_TDNN(input_size=80, channels=[1024, 1024, 1024, 1024, 3072], kernel_sizes=[5, 3, 3, 3, 1],
                     dilations=[1, 2, 3, 4, 1], attention_channels=128, lin_neurons=192)
    out = io.BytesIO()
    torch.save(net.state_dict(), out)
    return out.getvalue()

for name in models.FILES[models.ECAPA]:
    put(name, weights() if name == "embedding_model.ckpt" else b"plain words, not a description of anything")
mark()
consent.set_voiceprint(True)

def loads():
    from app.speakers import SpeakerStore
    store = SpeakerStore()
    store.load_model()
    return list(store.embed(np.zeros(16000, dtype=np.float32)).shape)
"""


class SpeakerModelFiles(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(PRELUDE + code, pathlib.Path(data_dir))

    def test_nothing_of_the_folder_but_the_weights_is_used(self):
        out = self.run_app(r"""
import hyperpyyaml, speechbrain.inference.speaker as speaker
def used(*args, **kwargs): raise AssertionError("the folder's description was read")
hyperpyyaml.load_hyperpyyaml = used
speaker.EncoderClassifier.from_hparams = used
(folder / "custom.py").write_text("raise AssertionError('planted')")     # other files beside them
(folder / "label_encoder.ckpt").write_text("planted")
shape = loads()
print(json.dumps([shape, "custom" in sys.modules, len(fetched)]))
""")
        self.assertEqual(out, [[192], False, 0])

    def test_a_file_that_is_not_what_it_should_be_is_not_loaded(self):
        out = self.run_app(r"""
seen = []
for name in models.FILES[models.ECAPA]:
    good = (folder / name).read_bytes()
    (folder / name).write_bytes(good + b" changed")
    mark()
    try:
        loads()
        seen.append([name, "loaded"])
    except models.Altered:
        seen.append([name, "refused", (folder / ".complete").exists()])
    (folder / name).write_bytes(good)
print(json.dumps([seen, len(fetched)]))
""")
        seen, fetched = out
        self.assertEqual([each[1:] for each in seen], [["refused", False]] * len(seen), seen)
        self.assertEqual((len(seen), fetched), (5, 0))     # and nothing is fetched by itself

    def test_the_weights_are_read_as_weights_and_nothing_else(self):
        out = self.run_app(r"""
import io
made = io.BytesIO()
torch.save({"mark": pathlib.PurePosixPath("harmless-marker")}, made)      # not a weight
put("embedding_model.ckpt", made.getvalue())
mark()
try:
    loads()
    print(json.dumps("loaded"))
except Exception as error:
    print(json.dumps(type(error).__name__))
""")
        self.assertEqual(out, "UnpicklingError")

    def test_the_window_is_told_and_a_good_copy_is_taken_up_again(self):
        out = self.run_app(r"""
from fastapi.testclient import TestClient
from app.server import app, pipeline
from app import access
client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer " + access.token()})
def seen():
    status = client.get("/api/models/status").json()
    return [status["voice_model_altered"], pipeline.snapshot()["voice_model_altered"], pipeline.speaker_recognition_ready]
good = (folder / "label_encoder.txt").read_bytes()
(folder / "label_encoder.txt").write_bytes(b"changed")
pipeline._prepare_speaker_model()
bad = seen()
(folder / "label_encoder.txt").write_bytes(good)    # as a new download would leave it
pipeline._prepare_speaker_model()
assert seen() == bad                                # not taken up until it is asked for
pipeline.ready, pipeline.prepare_models = True, pipeline._prepare_speaker_model
client.post("/api/models/prepare", json={})
print(json.dumps([bad, seen()]))
""")
        self.assertEqual(out, [[True, True, False], [False, False, True]])


if __name__ == "__main__":
    unittest.main()
