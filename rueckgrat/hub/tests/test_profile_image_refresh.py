"""a contact without a profile image (the client's fallback silhouette) gets one in the background when its contacts
are fetched and image generation is online"""
import json
from pathlib import Path

import pytest

from app.tasks.assistant_image_task import AssistantImageTask
from app.utils.contact_model import Contact
from app.utils.db import ChatDB
from app.utils.profile_image_refresh import ProfileImageRefresh

CHARACTERS = next(p / "characters" for p in Path(__file__).resolve().parents if (p / "characters" / "assistant.json").exists())


class FakeInfrastructure:
    def __init__(self, image_online: bool):
        self.image_online = image_online

    def available(self, name: str) -> bool:
        return name == "image" and self.image_online


class FakeQueue:
    """keeps the jobs, the test runs them"""
    def __init__(self):
        self.jobs = []

    def add(self, job):
        self.jobs.append(job)

    def run_all(self):
        jobs, self.jobs = self.jobs, []
        for job in jobs:
            job.execute()
            for callback in getattr(job, "_done_callbacks", ()):
                callback(job)


@pytest.fixture
def db(tmp_path):
    return ChatDB(tmp_path / "chat.db")


@pytest.fixture
def images(tmp_path):
    d = tmp_path / "images"
    d.mkdir()
    return d


def make_contact(db, name="Ada", filled=True):
    user_id = db.get_user_id("martin") or db.create_user("martin", "x")
    contact_id = db.create_contact(user_id, name)
    if filled:
        db.update_contact(user_id, contact_id, Contact.model_validate_json((CHARACTERS / "assistant.json").read_text()))
    return user_id, contact_id


def refresh(db, images, online=True):
    queue = FakeQueue()
    return ProfileImageRefresh(db, FakeInfrastructure(online), queue, image_dir=str(images)), queue


def fake_generation(images, calls):
    def execute(self):
        calls.append(self.contact_id)
        key = f"generated_{self.contact_id}.png"
        (images / key).write_bytes(b"png")
        self.db.add_contact_image(self.contact_id, key, "profile")
    return execute


def test_fallback_contact_gets_a_profile_image_when_image_generation_is_online(db, images, monkeypatch):
    user_id, contact_id = make_contact(db)
    calls = []
    monkeypatch.setattr(AssistantImageTask, "execute", fake_generation(images, calls))
    r, queue = refresh(db, images)

    assert r.refresh_missing(user_id, [contact_id]) == [contact_id]
    assert len(queue.jobs) == 1 and calls == []      # queued, not generated in the request
    queue.run_all()

    assert calls == [contact_id]
    assert db.get_current_profile_image_key(contact_id, str(images)) == f"generated_{contact_id}.png"
    # now it has one: no new job
    assert r.refresh_missing(user_id, [contact_id]) == []


def test_fallback_contact_is_left_alone_while_image_generation_is_offline(db, images):
    user_id, contact_id = make_contact(db)
    r, queue = refresh(db, images, online=False)
    assert r.refresh_missing(user_id, [contact_id]) == []
    assert queue.jobs == []
    # online later: tried right away, the offline fetch did not start a cooldown
    r._infrastructure.image_online = True
    assert r.refresh_missing(user_id, [contact_id]) == [contact_id]


def test_contact_with_a_profile_image_is_not_generated_again(db, images):
    user_id, contact_id = make_contact(db)
    (images / "uploaded.png").write_bytes(b"png")
    db.add_contact_image(contact_id, "uploaded.png", "profile")
    r, queue = refresh(db, images)
    assert r.refresh_missing(user_id, [contact_id]) == []
    assert queue.jobs == []


def test_contact_whose_profile_image_row_has_no_file_is_left_alone(db, images):
    """still rendering, or an upload the hub lost: not the fallback, and a lost upload is never replaced"""
    user_id, contact_id = make_contact(db)
    db.add_contact_image(contact_id, "lost_upload.jpg", "profile")
    r, queue = refresh(db, images)
    assert r.refresh_missing(user_id, [contact_id]) == []


def test_new_contact_without_a_profile_is_not_generated(db, images):
    user_id, contact_id = make_contact(db, "new_contact_1", filled=False)
    r, queue = refresh(db, images)
    assert r.refresh_missing(user_id, [contact_id]) == []
    assert queue.jobs == []


def test_a_queued_job_is_not_queued_twice_and_a_failed_one_waits_for_the_cooldown(db, images, monkeypatch):
    user_id, contact_id = make_contact(db)
    calls = []
    monkeypatch.setattr(AssistantImageTask, "execute", lambda self: calls.append(self.contact_id))   # fails: no image
    r, queue = refresh(db, images)

    assert r.refresh_missing(user_id, [contact_id]) == [contact_id]
    assert r.refresh_missing(user_id, [contact_id]) == []      # still queued
    assert len(queue.jobs) == 1
    queue.run_all()
    assert calls == [contact_id]

    assert r.refresh_missing(user_id, [contact_id]) == []      # cooldown
    r._last_try[contact_id] -= ProfileImageRefresh.COOLDOWN_SECONDS + 1
    assert r.refresh_missing(user_id, [contact_id]) == [contact_id]


def test_an_image_uploaded_while_the_job_waited_is_kept(db, images, monkeypatch):
    user_id, contact_id = make_contact(db)
    calls = []
    monkeypatch.setattr(AssistantImageTask, "execute", fake_generation(images, calls))
    r, queue = refresh(db, images)
    assert r.refresh_missing(user_id, [contact_id]) == [contact_id]

    (images / "uploaded.png").write_bytes(b"png")
    db.add_contact_image(contact_id, "uploaded.png", "profile")
    queue.run_all()

    assert calls == []
    assert db.get_current_profile_image_key(contact_id, str(images)) == "uploaded.png"
