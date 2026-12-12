class Relay:
    """turns the cameras' streams, whatever they speak, into one stream a player opens over http (Go2rtcRelay)"""

    def sync(self, sources: dict) -> bool:
        """the relay's streams become sources {name: source url with its credentials}. False if the relay can't be reached"""
        raise NotImplementedError

    def has(self, name: str) -> bool:
        raise NotImplementedError

    def mp4_url(self, name: str) -> str:
        """where the stream name plays as fragmented MP4 over http"""
        raise NotImplementedError

    def play_audio(self, name: str, url: str) -> bool:
        """the audio at url (raw PCM, Go2rtcProcess.TALK_INPUT) to the speaker of the camera behind the stream name,
        until it ends. False if the camera takes no audio"""
        raise NotImplementedError
