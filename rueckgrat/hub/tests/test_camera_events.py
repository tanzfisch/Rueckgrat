"""#273 the camera detection's events at the hub: the db (events, known faces), the CameraBroker fetching them from a
fake camera relay node into the db and the image store"""
import base64

import pytest

from app.utils.db import ChatDB
from app.utils.camera_broker import CameraBroker
from app.utils.image_store import ImageStore
from test_cameras import FakeResponse

JPEG_A = b"\xff\xd8\xff\xe0" + b"a" * 32 + b"\xff\xd9"
JPEG_B = b"\xff\xd8\xff\xe0" + b"b" * 32 + b"\xff\xd9"
ANN_FACE = [1.0] + [0.0] * 127
STRANGER = [0.0, 1.0] + [0.0] * 126


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x")
    db.create_user("bob", "x")
    return db


def camera(db, user, host="10.0.0.5"):
    user_id = db.get_user_id(user)
    camera_id = db.save_cameras(user_id, [{"uid": f"host:{host}", "host": host, "found_by": ["port_probe"]}])[0]
    return user_id, camera_id


def node_event(uid, camera_id, kind="motion", started=1000.0, ended=None, image=JPEG_A, faces=(), revision=1):
    return {"uid": uid, "camera": f"cam{camera_id}", "kind": kind, "started_at": started, "ended_at": ended,
            "revision": revision, "boxes": [{"kind": kind, "box": [0.1, 0.1, 0.5, 0.5]}],
            "faces": [{"box": [0.2, 0.2, 0.3, 0.3], "score": 0.9, "embedding": list(f)} for f in faces],
            "image": base64.b64encode(image).decode() if image else ""}


class EventsNode:
    """the camera relay node's GET /cameras/events: a boot and the events changed after since"""

    def __init__(self):
        self.boot, self.events, self.asked = "boot-1", [], []
        self.clips, self.clip_asks = {}, []     # GET /cameras/events/{uid}/clip
        self.audio = {}                         # #301 the clips' sound
        self.chunks = {}                        # the chunks of the clips: {uid: {number: {frames, audio}}}

    stt_available = False

    def available(self, name):
        return self.stt_available if name == "stt" else True

    def cameras(self, method, route, timeout=30, **kwargs):
        if "/clip?chunk=" in route:             # a chunk of a clip: forgotten on the node once fetched
            uid, number = route.split("/")[3], int(route.partition("chunk=")[2])
            self.clip_asks.append((uid, number))
            found = self.chunks.get(uid, {}).pop(number, None)
            return FakeResponse(200, {"chunk": number, **found}) if found else FakeResponse(404)
        if route.endswith("/clip"):
            uid = route.split("/")[3]
            self.clip_asks.append(uid)
            return FakeResponse(200, {"frames": self.clips[uid], "audio": self.audio.get(uid)}) if uid in self.clips else FakeResponse(404)
        since = int(route.partition("since=")[2] or 0)
        self.asked.append(since)
        events = [e for e in self.events if e["revision"] > since]
        return FakeResponse(200, {"boot": self.boot, "revision": max([e["revision"] for e in self.events] or [0]),
                                  "events": events, "detection": True})


@pytest.fixture
def broker(db, tmp_path):
    node = EventsNode()
    broker = CameraBroker(db, node, ImageStore(db, node, str(tmp_path / "images")))
    (tmp_path / "images").mkdir()
    broker.node = node
    return broker


# ---------------------------------------------------------------- db
def test_events_are_upserted_by_uid_and_listed_by_range(db):
    ann, cam = camera(db, "ann")
    first, _ = db.save_camera_event(cam, ann, node_event("u1", cam), "", "movement detected", "a.jpg", [])
    again, old = db.save_camera_event(cam, ann, node_event("u1", cam, "person", ended=1010.0), "", "person detected", "b.jpg", [])
    assert again == first and old == "a.jpg"
    db.save_camera_event(cam, ann, node_event("u2", cam, started=5000.0), "", "movement detected", "", [])
    listed = db.get_camera_events(900, 1005)
    assert [e["id"] for e in listed] == [first] and listed[0]["kind"] == "person" and listed[0]["has_image"]
    assert listed[0]["ended_at"] == 1010.0 and listed[0]["boxes"][0]["box"] == [0.1, 0.1, 0.5, 0.5]
    assert len(db.get_camera_events(0, 10000)) == 2 and db.get_camera_events(1011, 4999) == []
    assert "image_key" not in listed[0] and db.get_camera_event(first)["image_key"] == "b.jpg"


def test_an_open_event_counts_from_its_start(db):
    ann, cam = camera(db, "ann")
    db.save_camera_event(cam, ann, node_event("u1", cam, started=1000.0), "", "movement detected", "", [])
    assert len(db.get_camera_events(999, 1001)) == 1 and db.get_camera_events(1001, 2000) == []


def test_events_are_shared_by_the_users_and_filtered_by_camera(db):
    ann, a = camera(db, "ann")
    ann, b = camera(db, "ann", "10.0.0.6")
    bob, c = camera(db, "bob", "10.0.0.7")
    ea, _ = db.save_camera_event(a, ann, node_event("ua", a), "", "", "", [])
    db.save_camera_event(b, ann, node_event("ub", b), "", "", "", [])
    eb, _ = db.save_camera_event(c, bob, node_event("uc", c), "", "", "", [])
    assert [e["camera_id"] for e in db.get_camera_events(0, 2000, camera_id=a)] == [a]
    assert len(db.get_camera_events(0, 2000)) == 3 and db.get_camera_event(eb)["camera_id"] == c      # bob's camera too
    assert db.camera_user(c) == bob and db.camera_user(999) is None
    db.delete_camera(a)
    assert db.get_camera_event(ea) is None     # the camera's events go with it


def test_prune_deletes_old_events_and_names_the_unused_images(db):
    ann, cam = camera(db, "ann")
    db.save_camera_event(cam, ann, node_event("old", cam, started=100.0, ended=110.0), "", "", "shared.jpg", [])
    db.save_camera_event(cam, ann, node_event("old2", cam, started=120.0, ended=130.0), "", "", "gone.jpg", [])
    db.save_camera_event(cam, ann, node_event("new", cam, started=1000.0), "", "", "shared.jpg", [])
    assert db.prune_camera_events(500.0) == ["gone.jpg"]
    assert [e["started_at"] for e in db.get_camera_events(0, 2000)] == [1000.0]


# ---------------------------------------------------------------- broker
def test_pull_stores_the_events_with_their_snapshots(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, revision=1)]
    assert broker.pull() == 1
    event = broker.list_events(0, 2000)[0]
    assert event["message"] == "movement detected" and broker.event_image(event["id"]) == JPEG_A
    # the event goes on: a person, another snapshot. the first one is not needed any more
    broker.node.events = [node_event("u1", cam, "person", ended=1012.0, image=JPEG_B, revision=2)]
    assert broker.pull() == 1 and broker.node.asked[-1] == 1
    event = broker.list_events(0, 2000)[0]
    assert event["kind"] == "person" and event["message"] == "person detected" and broker.event_image(event["id"]) == JPEG_B
    assert [p.name for p in (tmp_path / "images").iterdir()] == [db.get_camera_event(event["id"])["image_key"]]


def test_a_restarted_node_is_asked_for_everything(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, revision=5)]
    broker.pull()
    broker.node.boot, broker.node.events = "boot-2", [node_event("u2", cam, started=1100.0, revision=1)]
    assert broker.pull() == 1 and broker.node.asked[-2:] == [5, 0]
    assert len(broker.list_events(0, 2000)) == 2


def test_an_event_of_an_unknown_camera_is_dropped(broker, db):
    broker.node.events = [node_event("u1", 999)]
    assert broker.pull() == 0


def test_a_named_face_names_the_persons_next_events(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, "face", faces=[ANN_FACE], revision=1)]
    broker.pull()
    event = broker.list_events(0, 2000)[0]
    assert event["message"] == "face detected" and event["faces"][0]["name"] == ""
    assert broker.add_face(ann, "Ann", 99999) is None
    face = broker.add_face(db.get_user_id("bob"), "Ann", event["faces"][0]["id"])      # bob names it, ann sees the person too
    assert face["name"] == "Ann" and broker.list_events(0, 2000)[0]["message"] == "Ann detected"
    assert [(f["name"], f["samples"]) for f in broker.list_faces()] == [("Ann", 1)]
    # the next events: Ann's face again (a little different) and a stranger next to her
    near = [0.95, 0.05] + [0.0] * 126
    broker.node.events = [node_event("u2", cam, "face", started=2000.0, faces=[near, STRANGER], revision=2)]
    broker.pull()
    latest = broker.list_events(1500, 3000)[0]
    assert latest["label"] == "Ann" and latest["message"] == "Ann detected"
    assert sorted(f["name"] for f in latest["faces"]) == ["", "Ann"]
    assert broker.delete_face(face["id"]) and broker.list_faces() == [] and not broker.delete_face(face["id"])
    assert broker.list_events(1500, 3000)[0]["faces"][0]["name"] == ""


def test_prune_removes_the_snapshots(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, started=100.0, ended=110.0, revision=1)]
    broker.pull()
    assert len(list((tmp_path / "images").iterdir())) == 1
    assert broker.prune(now=110.0 + 30 * 86400) == 1 and list((tmp_path / "images").iterdir()) == []


def test_messages_name_the_known_people():
    assert CameraBroker.message("person", []) == "person detected"
    assert CameraBroker.message("face", ["Ann"]) == "Ann detected"
    assert CameraBroker.message("face", ["Ann", "Bob", "Cy"]) == "Ann, Bob and Cy detected"
    assert CameraBroker.camera_id("cam12") == 12 and CameraBroker.camera_id("other") is None



# ---------------------------------------------------------------- clips: 1 fps from 5 s before to 5 s after
JPEG_C = b"\xff\xd8\xff\xe0" + b"c" * 32 + b"\xff\xd9"


def clip_frames(*frames):
    return [{"at": at, "image": base64.b64encode(image).decode()} for at, image in frames]


def test_a_complete_clip_is_fetched_once_into_the_image_store(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.clips["u1"] = clip_frames((995.0, JPEG_A), (996.0, JPEG_B), (1000.0, JPEG_C))
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=1), "clip": 3, "clip_complete": False}]
    broker.pull()                                              # still recording its post roll: not asked for
    event = broker.list_events(0, 2000)[0]
    assert event["frames"] == 0 and broker.node.clip_asks == [] and broker.event_frames(event["id"]) == []
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=2), "clip": 3, "clip_complete": True}]
    broker.pull()
    assert broker.node.clip_asks == ["u1"] and broker.list_events(0, 2000)[0]["frames"] == 3
    frames = broker.event_frames(event["id"])
    assert [f["at"] for f in frames] == [995.0, 996.0, 1000.0] and set(frames[0]) == {"id", "at"}
    assert [broker.event_frame(event["id"], f["id"]) for f in frames] == [JPEG_A, JPEG_B, JPEG_C]
    assert broker.event_image(event["id"]) == JPEG_A                       # the snapshot as before
    assert len(list((tmp_path / "images").iterdir())) == 3                      # the snapshot is the first frame's file
    assert broker.event_frames(99999) is None and broker.event_frame(99999, frames[0]["id"]) is None
    assert broker.event_frame(event["id"], 99999) is None
    broker.node.boot = "boot-2"                               # the node asked for everything again: no second fetch
    broker.pull()
    assert broker.node.clip_asks == ["u1"] and len(broker.event_frames(event["id"])) == 3


def test_a_clip_the_node_no_longer_has_leaves_the_event_without_one(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [{**node_event("gone", cam, ended=1000.0, revision=1), "clip": 4, "clip_complete": True}]
    assert broker.pull() == 1
    event = broker.list_events(0, 2000)[0]
    assert broker.node.clip_asks == ["gone"] and event["frames"] == 0 and broker.event_image(event["id"]) == JPEG_A


def test_prune_removes_the_clip_frames_but_keeps_images_newer_events_use(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.clips["old"] = clip_frames((95.0, JPEG_A), (96.0, JPEG_B), (110.0, JPEG_C))
    broker.node.events = [{**node_event("old", cam, started=100.0, ended=110.0, revision=1), "clip": 3, "clip_complete": True},
                          node_event("new", cam, started=100.0 + 30 * 86400, image=JPEG_B, revision=2)]
    broker.pull()
    old = broker.list_events(0, 200)[0]
    assert old["frames"] == 3 and len(list((tmp_path / "images").iterdir())) == 3
    assert broker.prune(now=110.0 + 20 * 86400) == 2           # JPEG_A and JPEG_C, JPEG_B is the new one's snapshot
    names = [p.name for p in (tmp_path / "images").iterdir()]
    assert names == [db.get_camera_event(broker.list_events(0, 10 ** 10)[0]["id"])["image_key"]]
    assert broker.event_frames(old["id"]) is None and broker.list_events(0, 200) == []
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM camera_event_frames").fetchone()[0] == 0


########### #302 when the frame of an event's snapshot and boxes was taken
def test_the_detection_time_is_stored_and_listed_and_old_events_have_none(db, tmp_path):
    ann, cam = camera(db, "ann")
    timed, _ = db.save_camera_event(cam, ann, {**node_event("d1", cam), "detected_at": 1003.5}, "", "person detected", "a.jpg", [])
    old, _ = db.save_camera_event(cam, ann, node_event("d2", cam, started=2000.0), "", "movement detected", "a.jpg", [])
    listed = {e["id"]: e for e in db.get_camera_events(0, 10000)}
    assert listed[timed]["detected_at"] == 1003.5 and listed[old]["detected_at"] is None
    db.save_camera_event(cam, ann, {**node_event("d1", cam, "face", ended=1010.0), "detected_at": 1006.0}, "", "face detected",
                         "b.jpg", [])                                   # a later detection of the same event
    db.save_camera_event(cam, ann, node_event("d1", cam, "face", ended=1011.0), "", "face detected", "b.jpg", [])  # older node
    assert db.get_camera_event(timed)["detected_at"] == 1006.0


def test_a_db_from_before_gets_the_detection_time_column_and_keeps_its_events(db, tmp_path):
    ann, cam = camera(db, "ann")
    event_id, _ = db.save_camera_event(cam, ann, node_event("m1", cam), "", "movement detected", "a.jpg", [])
    path = str(tmp_path / "chat.db")
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE camera_events DROP COLUMN detected_at")          # a db made before
    again = ChatDB(path)
    listed = again.get_camera_events(0, 10000)
    assert [e["id"] for e in listed] == [event_id] and listed[0]["detected_at"] is None



########### #301 the camera's sound with the clips
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28


def test_the_clips_sound_is_stored_with_it_and_served(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.clips["u1"] = clip_frames((995.0, JPEG_A), (996.0, JPEG_B))
    broker.node.audio["u1"] = {"at": 994.8, "wav": base64.b64encode(WAV).decode()}
    broker.node.clips["mute"] = clip_frames((1995.0, JPEG_B))       # a camera without a microphone
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=1), "clip": 2, "clip_complete": True},
                          {**node_event("mute", cam, started=2000.0, ended=2001.0, revision=2), "clip": 1, "clip_complete": True}]
    broker.pull()
    sounding, mute = broker.list_events(0, 3000)
    assert sounding["audio_at"] == 994.8 and broker.event_audio(sounding["id"]) == WAV
    assert mute["audio_at"] is None and broker.event_audio(mute["id"]) is None and broker.event_audio(99999) is None
    assert (tmp_path / "images" / db.get_camera_event(sounding["id"])["audio_key"]).read_bytes() == WAV


def test_sound_that_is_no_wav_is_not_stored(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.clips["u1"] = clip_frames((995.0, JPEG_A))
    broker.node.audio["u1"] = {"at": 994.0, "wav": base64.b64encode(b"not a wav").decode()}
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=1), "clip": 1, "clip_complete": True}]
    broker.pull()
    event = broker.list_events(0, 3000)[0]
    assert event["frames"] == 1 and event["audio_at"] is None


def test_the_sound_goes_with_its_event_when_pruned_deleted_or_kept_as_text_only(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    for uid, started, revision in (("old", 100.0, 1), ("del", 5000.0, 2)):
        broker.node.clips[uid] = clip_frames((started - 5, JPEG_A))
        broker.node.audio[uid] = {"at": started - 5, "wav": base64.b64encode(WAV + uid.encode()).decode()}
    broker.node.events = [{**node_event("old", cam, started=100.0, ended=110.0, revision=1), "clip": 1, "clip_complete": True},
                          {**node_event("del", cam, started=5000.0, ended=5010.0, revision=2), "clip": 1, "clip_complete": True}]
    broker.pull()
    old, deleted = broker.list_events(0, 10000)
    wavs = lambda: sorted(p.name for p in (tmp_path / "images").iterdir() if p.suffix == ".wav")
    assert len(wavs()) == 2
    assert broker.delete_event(deleted["id"]) and len(wavs()) == 1
    broker.prune(now=110.0 + 20 * 86400 - 1000)                       # old is older than EVENT_DAYS, del is gone already
    assert wavs() == [] and broker.event_audio(old["id"]) is None


def test_a_db_from_before_gets_the_sound_columns(db):
    ann, cam = camera(db, "ann")
    event_id, _ = db.save_camera_event(cam, ann, node_event("m1", cam), "", "movement detected", "a.jpg", [])
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE camera_events DROP COLUMN audio_key")
        conn.execute("ALTER TABLE camera_events DROP COLUMN audio_at")
    again = ChatDB(db.db_path)
    assert again.get_camera_events(0, 10000)[0]["audio_at"] is None
    assert again.save_camera_event_frames(event_id, [(995.0, "a.jpg")], (994.0, "s.wav"))
    assert again.get_camera_events(0, 10000)[0]["audio_at"] == 994.0


########### #301 what was said in a clip's sound
import io
import wave

from app.utils.clip_transcriber import ClipTranscriber


def clip_wav(seconds=1.0):
    out = io.BytesIO()
    with wave.open(out, "wb") as data:
        data.setnchannels(1)
        data.setsampwidth(2)
        data.setframerate(16000)
        data.writeframes(bytes(int(seconds * 16000) * 2))
    return out.getvalue()


class FakeStt:
    def __init__(self, text="  hello   there ", available=True):
        self.text, self.is_available, self.asked = text, available, []

    def available(self, kind):
        return self.is_available and kind == "stt"

    def stt(self, pcm16, kind, language="", vad=False):
        self.asked.append((len(pcm16), kind, language, vad))
        return self.text


def sounding_event(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.clips["u1"] = clip_frames((995.0, JPEG_A))
    broker.node.audio["u1"] = {"at": 994.0, "wav": base64.b64encode(clip_wav()).decode()}
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=1), "clip": 1, "clip_complete": True}]
    broker.pull()
    return broker.list_events(0, 3000)[0]


def test_a_clips_sound_is_transcribed_with_the_voice_detection_and_kept_with_the_event(broker, db):
    event = sounding_event(broker, db)
    assert event["transcript"] == ""
    stt = FakeStt()
    transcriber = ClipTranscriber(db, stt)
    transcriber._queue.put((event["id"], clip_wav()))              # as the broker does once the sound is stored
    assert transcriber.transcribe_next() and not transcriber.transcribe_next()
    assert stt.asked == [(32000, "final", "", True)]
    assert broker.list_events(0, 3000)[0]["transcript"] == "hello there"


def test_a_clip_without_speech_and_a_deleted_event_get_no_transcript(broker, db):
    event = sounding_event(broker, db)
    transcriber = ClipTranscriber(db, FakeStt(text=""))
    transcriber._queue.put((event["id"], clip_wav()))
    transcriber.transcribe_next()
    assert broker.list_events(0, 3000)[0]["transcript"] == ""
    transcriber = ClipTranscriber(db, FakeStt())
    transcriber._queue.put((event["id"], clip_wav()))
    assert broker.delete_event(event["id"])                        # deleted while it waited
    transcriber.transcribe_next()
    assert db.get_camera_event(event["id"])["transcript"] == ""
    assert ClipTranscriber.pcm(b"no wav") == b""


def test_without_a_speech_to_text_node_nothing_is_queued(db):
    transcriber = ClipTranscriber(db, FakeStt(available=False))
    transcriber.add(1, clip_wav())
    assert transcriber.waiting() == 0 and transcriber._thread is None


def test_a_deleted_events_transcript_goes_and_an_older_db_gets_the_column(broker, db):
    event = sounding_event(broker, db)
    db.set_camera_event_transcript(event["id"], "hello")
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE camera_events DROP COLUMN transcript")
    again = ChatDB(db.db_path)
    assert again.get_camera_events(0, 3000)[0]["transcript"] == ""
    again.set_camera_event_transcript(event["id"], "hello")
    assert again.delete_camera_event(event["id"]) is not None and again.get_camera_event(event["id"])["transcript"] == ""


########### a long event's clip in chunks: fetched while it goes on, its frames one after the other, its sound joined
def tone_wav(seconds, value, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as data:
        data.setnchannels(1)
        data.setsampwidth(2)
        data.setframerate(rate)
        data.writeframes(value.to_bytes(2, "little", signed=True) * int(seconds * rate))
    return out.getvalue()


def chunk(frames, audio=None):
    return {"frames": clip_frames(*frames), "audio": audio and {"at": audio[0], "wav": base64.b64encode(audio[1]).decode()}}


def chunked(uid, cam, revision, chunks, first=0, complete=False):
    return {**node_event(uid, cam, ended=1000.0 if complete else None, revision=revision), "clip": 3 * chunks,
            "clip_chunks": chunks, "clip_first": first, "clip_complete": complete}


def frame_times(broker, event_id):
    return [f["at"] for f in broker.event_frames(event_id)]


def test_a_long_events_clip_is_fetched_chunk_by_chunk_while_it_goes_on(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.chunks["u1"] = {0: chunk([(995.0, JPEG_A), (996.0, JPEG_B)]), 1: chunk([(997.0, JPEG_C)])}
    broker.node.events = [chunked("u1", cam, 1, 0)]
    broker.pull()                                               # nothing sealed yet
    event_id = broker.list_events(0, 2000)[0]["id"]
    assert broker.node.clip_asks == [] and broker.list_events(0, 2000)[0]["frames"] == 0
    broker.node.events = [chunked("u1", cam, 2, 1)]
    broker.pull()                                               # the first chunk while the event goes on
    assert broker.node.clip_asks == [("u1", 0)] and frame_times(broker, event_id) == [995.0, 996.0]
    broker.node.events = [{**chunked("u1", cam, 3, 1, first=1), "kind": "person"}]
    broker.pull()                                               # another change, no new chunk: not asked again
    assert broker.node.clip_asks == [("u1", 0)]
    broker.node.events = [chunked("u1", cam, 4, 2, first=1, complete=True)]
    broker.pull()
    assert broker.node.clip_asks == [("u1", 0), ("u1", 1)] and frame_times(broker, event_id) == [995.0, 996.0, 997.0]
    assert broker.list_events(0, 2000)[0]["frames"] == 3
    assert [broker.event_frame(event_id, f["id"]) for f in broker.event_frames(event_id)] == [JPEG_A, JPEG_B, JPEG_C]
    broker.node.boot = "boot-2"                                 # everything again: all chunks fetched (and forgotten there)
    broker.node.events = [chunked("u1", cam, 4, 2, first=2, complete=True)]
    broker.pull()
    assert broker.node.clip_asks == [("u1", 0), ("u1", 1)]


def test_a_restarted_hub_goes_on_from_the_oldest_chunk_the_node_kept_and_stores_no_frame_twice(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.chunks["u1"] = {0: chunk([(995.0, JPEG_A), (996.0, JPEG_B)])}
    broker.node.events = [chunked("u1", cam, 1, 1)]
    broker.pull()
    event_id = broker.list_events(0, 2000)[0]["id"]
    restarted = CameraBroker(db, broker.node, broker._image_store)      # knows of no chunk fetched
    broker.node.chunks["u1"] = {1: chunk([(996.0, JPEG_B), (997.0, JPEG_C)]), 2: chunk([(998.0, JPEG_A)])}
    broker.node.events = [chunked("u1", cam, 2, 3, first=1, complete=True)]
    restarted.pull()
    assert broker.node.clip_asks == [("u1", 0), ("u1", 1), ("u1", 2)]
    assert frame_times(broker, event_id) == [995.0, 996.0, 997.0, 998.0]     # 996 of the chunk fetched again left out
    assert db.save_camera_event_frames(event_id, [(997.0, "x.jpg"), (999.0, "y.jpg")])
    assert frame_times(broker, event_id) == [995.0, 996.0, 997.0, 998.0, 999.0]


def test_a_chunk_the_node_does_not_have_is_tried_again_with_the_next_change(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [chunked("u1", cam, 1, 1)]
    broker.pull()                                               # not there (yet): not fetched
    broker.node.chunks["u1"] = {0: chunk([(995.0, JPEG_A)])}
    broker.node.events = [chunked("u1", cam, 2, 1)]
    broker.pull()
    assert broker.node.clip_asks == [("u1", 0), ("u1", 0)] and frame_times(broker, broker.list_events(0, 2000)[0]["id"]) == [995.0]


def test_the_chunks_sound_is_joined_into_one_wav_with_silence_in_its_gaps(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    first, second = tone_wav(1.0, 1), tone_wav(1.0, 2)
    broker.node.chunks["u1"] = {0: chunk([(995.0, JPEG_A)], (994.0, first)), 1: chunk([(997.0, JPEG_B)], (996.0, second))}
    broker.node.events = [chunked("u1", cam, 1, 1)]
    broker.pull()
    event = broker.list_events(0, 2000)[0]
    assert event["audio_at"] == 994.0 and broker.event_audio(event["id"]) == first
    broker.node.events = [chunked("u1", cam, 2, 2, first=1, complete=True)]
    broker.pull()
    event = broker.list_events(0, 2000)[0]
    joined = broker.event_audio(event["id"])
    assert event["audio_at"] == 994.0 and ClipTranscriber.wav_pcm(joined) == (16000, ClipTranscriber.pcm(first) + bytes(32000) + ClipTranscriber.pcm(second))
    assert [p.name for p in (tmp_path / "images").iterdir() if p.suffix == ".wav"] == [db.get_camera_event(event["id"])["audio_key"]]
    assert CameraBroker.joined_audio(joined, 994.0, second, 996.0) is None          # a chunk it has already
    assert CameraBroker.joined_audio(joined, 994.0, first, 990.0) is None           # before its start
    assert CameraBroker.joined_audio(joined, 994.0, tone_wav(1.0, 3, 8000), 998.0) is None     # another rate
    assert CameraBroker.joined_audio(joined, 994.0, b"no wav", 998.0) is None
    overlapping = CameraBroker.joined_audio(first, 994.0, second, 994.5)             # the chunk's sound wins
    assert ClipTranscriber.pcm(overlapping) == ClipTranscriber.pcm(first)[:16000] + ClipTranscriber.pcm(second)


def test_the_sound_is_transcribed_once_when_the_last_chunk_is_stored(broker, db, monkeypatch):
    ann, cam = camera(db, "ann")
    asked = []
    monkeypatch.setattr(broker._transcriber, "add", lambda event_id, wav: asked.append((event_id, wav)) or True)
    broker.node.chunks["u1"] = {0: chunk([(995.0, JPEG_A)], (994.0, tone_wav(1.0, 1))),
                                1: chunk([(997.0, JPEG_B)], (995.0, tone_wav(1.0, 2)))}
    broker.node.events = [chunked("u1", cam, 1, 1)]
    broker.pull()
    assert asked == []                                          # it goes on: not yet
    broker.node.events = [chunked("u1", cam, 2, 2, first=1, complete=True)]
    broker.pull()
    event = broker.list_events(0, 2000)[0]
    assert [(event_id, wav) for event_id, wav in asked] == [(event["id"], broker.event_audio(event["id"]))]
    assert ClipTranscriber.pcm(asked[0][1]) == ClipTranscriber.pcm(tone_wav(1.0, 1)) + ClipTranscriber.pcm(tone_wav(1.0, 2))
    broker.node.events = [chunked("u1", cam, 3, 2, first=2, complete=True)]
    broker.pull()                                               # a change after the end: not again
    assert len(asked) == 1


def test_an_event_kept_without_pictures_gets_no_chunk_of_its_clip_back(broker, db):
    ann, cam = camera(db, "ann")
    db.update_camera_settings(cam, log_mode="text")
    broker.node.chunks["u1"] = {0: chunk([(995.0, JPEG_A)], (994.0, tone_wav(1.0, 1)))}
    broker.node.events = [chunked("u1", cam, 1, 1)]
    broker.pull()
    event_id = broker.list_events(0, 2000)[0]["id"]
    db.update_camera_settings(cam, log_mode="images")              # pictures again, but not for this event
    broker.node.events = [chunked("u1", cam, 2, 1, complete=True)]
    broker.pull()
    event = db.get_camera_event(event_id)
    assert broker.node.clip_asks == [] and event["frames"] == 0 and event["audio_key"] == ""
