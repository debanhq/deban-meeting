SAMPLE_RATE = 16000


class AudioSource:
    def start(self):
        raise NotImplementedError

    def read(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def mic_problem(self):
        """Why the microphone is not being recorded, where the capture can tell:
        "denied", "unavailable" or None. Frames that stop coming are noticed elsewhere."""
        return None
