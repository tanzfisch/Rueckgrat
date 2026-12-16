"""#287 surveillance event categories: how urgent each kind is, what the companion hears and the notify alarm"""
import time

from test_camera_access import client, hub, GUARD, WATCHER      # noqa: F401  (app.main with its stubs first)
from test_camera_face_groups import broker, pull, companion, surveillance_job      # noqa: F401  (fixtures)
from test_camera_detection_settings import event_of
from app.utils import camera_broker


class Sent:
    """the MessageQueue of the camera broker: what went to which user"""
    messages = []

    def send_data(self, data, user_id=None, session=None):
        Sent.messages.append((user_id, data))


def alerts(monkeypatch):
    Sent.messages = []
    monkeypatch.setattr(camera_broker, "MessageQueue", Sent)
    return Sent.messages


def test_the_kinds_have_default_categories_and_critical_notifies(broker):
    categories = broker.categories()
    assert categories["kinds"]["fire"] == "critical" and categories["kinds"]["animal"] == "not_important"
    assert categories["kinds"]["motion"] == "normal"
    assert categories["alarms"]["critical"] == ["notify"] and categories["alarms"]["normal"] == []
    assert categories["categories"] == ["critical", "important", "normal", "not_important"]
    assert categories["alarm_kinds"] == ["notify"]


def test_categories_and_alarms_are_changed_and_unknown_ones_refused(broker):
    changed = broker.update_categories({"animal": "critical"}, {"important": ["notify"]})
    assert changed["kinds"]["animal"] == "critical" and changed["alarms"]["important"] == ["notify"]
    assert broker.db.camera_kind_category("animal") == "critical"
    assert broker.update_categories({"unicorn": "critical"}) is None
    assert broker.update_categories({"animal": "urgent"}) is None
    assert broker.update_categories(alarms={"critical": ["siren"]}) is None
    assert broker.categories()["kinds"]["animal"] == "critical"


def test_a_critical_event_notifies_the_surveillance_users_once(broker, monkeypatch):
    sent = alerts(monkeypatch)
    pull(broker, event_of("f1", broker.cam, "fire", detail="flames"))
    pull(broker, event_of("f1", broker.cam, "fire", detail="flames", ended=time.time(), revision=2))
    guard = broker.db.get_user_id(GUARD)
    assert [user for user, _ in sent] == [guard]        # the watcher has no surveillance tool, the second pull is the same event
    alert = sent[0][1]["camera_alert"]
    assert alert["kind"] == "fire" and alert["category"] == "critical" and alert["camera"]


def test_a_category_without_alarms_notifies_nobody_until_it_gets_one(broker, monkeypatch):
    sent = alerts(monkeypatch)
    pull(broker, event_of("p1", broker.cam, "person"))
    assert sent == []
    broker.update_categories(alarms={"important": ["notify"]})
    pull(broker, event_of("p2", broker.cam, "person", revision=2))
    assert len(sent) == 1 and sent[0][1]["camera_alert"]["category"] == "important"


def test_an_old_event_fetched_again_sets_off_no_alarm(broker, monkeypatch):
    sent = alerts(monkeypatch)
    pull(broker, event_of("old", broker.cam, "fire", started=1000.0, ended=1010.0))
    assert sent == []


def test_the_companion_hears_the_category(broker):
    broker.update_categories({"glass_break": "not_important"})
    mia = companion(broker.db, GUARD)
    pull(broker, event_of("g1", broker.cam, "glass_break", detail="shatter"))
    job = surveillance_job(broker, mia, 12)
    text = job.event_text(broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"]))
    assert "CATEGORY: not important" in text


def test_viewers_read_the_categories_and_managers_change_them(client):
    client.db.create_user("viewer", "x", surveillance_allowed=True)
    assert client.get("/cameras/categories").json()["kinds"]["fire"] == "critical"
    assert client.patch("/cameras/categories", json={"kinds": {"fire": "important"}}).json()["kinds"]["fire"] == "important"
    assert client.patch("/cameras/categories", json={"kinds": {"fire": "urgent"}}).status_code == 400
    client.user["name"] = "viewer"
    assert client.get("/cameras/categories").status_code == 200
    assert client.patch("/cameras/categories", json={"kinds": {"fire": "critical"}}).status_code == 403
    client.user["name"] = WATCHER
    assert client.get("/cameras/categories").status_code == 403
