"""a camera's name, login and settings: unknown fields and too long names or logins are refused (422), not ignored or cut"""
from test_camera_access import client, make_db, hub, GUARD      # noqa: F401  (fixtures, app.main with its stubs first)


def camera_id(client) -> int:
    client.user["name"] = GUARD
    return client.scan().json()["cameras"][0]["id"]


def test_the_camera_route_refuses_unknown_fields_and_too_long_names_and_logins(client):
    camera = camera_id(client)
    assert client.patch(f"/cameras/{camera}", json={"name": "Porch"}).status_code == 422
    assert client.patch(f"/cameras/{camera}", json={"label": "x" * 101}).status_code == 422
    assert client.patch(f"/cameras/{camera}", json={"username": "u" * 201}).status_code == 422
    assert client.patch(f"/cameras/{camera}", json={"password": "p" * 201}).status_code == 422
    done = client.patch(f"/cameras/{camera}", json={"label": "x" * 100})
    assert done.status_code == 200 and done.json()["camera"]["name"] == "x" * 100


def test_the_settings_route_refuses_unknown_fields(client):
    camera = camera_id(client)
    assert client.patch(f"/cameras/{camera}/settings", json={"feed_interrupted_black_treshold": 10}).status_code == 422
    assert client.patch(f"/cameras/{camera}/settings", json={"feed_interrupted_black_threshold": 10}).status_code == 200
