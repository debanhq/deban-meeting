"""The speaker recognition model, built here and given its weights alone.

What is built is written below (the published model's own settings). Of the downloaded folder
only the weights are taken: checked against their checksum as they are read, and read as
weights."""
import hashlib
import io

from . import models

WEIGHTS = "embedding_model.ckpt"


class SpeakerModel:
    """A voice's embedding from 16 kHz sound: the features, their mean taken off, the network."""

    def __init__(self, features, normalise, network):
        self.features, self.normalise, self.network = features, normalise, network

    def encode_batch(self, wavs):
        import torch
        lengths = torch.ones(wavs.shape[0])
        feats = self.normalise(self.features(wavs.float()), lengths)
        return self.network(feats, lengths)


def load(folder) -> SpeakerModel:
    import torch
    from speechbrain.lobes.features import Fbank
    from speechbrain.lobes.models.ECAPA_TDNN import ECAPA_TDNN
    from speechbrain.processing.features import InputNormalization

    weights = (folder / WEIGHTS).read_bytes()  # once: what was checked is what is loaded
    if hashlib.sha256(weights).hexdigest() != models.SHA256[models.ECAPA][WEIGHTS]:
        raise models.Altered(models.ECAPA)
    network = ECAPA_TDNN(input_size=80, channels=[1024, 1024, 1024, 1024, 3072], kernel_sizes=[5, 3, 3, 3, 1],
                         dilations=[1, 2, 3, 4, 1], attention_channels=128, lin_neurons=192)
    network.load_state_dict(torch.load(io.BytesIO(weights), map_location="cpu", weights_only=True))
    parts = (Fbank(n_mels=80), InputNormalization(norm_type="sentence", std_norm=False), network)
    for part in parts:
        part.eval()
        part.requires_grad_(False)
    return SpeakerModel(*parts)
