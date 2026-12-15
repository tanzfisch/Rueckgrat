"""#281 the log level of the whole system is not for a chat user to set: the hub has no route for it"""
from test_camera_access import hub      # app.main with its heavy imports stubbed


def test_the_hub_has_no_log_level_route():
    assert not [route for route in hub.app.routes if "log-level" in getattr(route, "path", "")]
