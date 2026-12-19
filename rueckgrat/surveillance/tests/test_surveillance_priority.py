"""#312 the priority cameras picked on this device are kept in the surveillance client's settings"""


def test_the_priority_cameras_are_kept_in_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from app.surveillance_config import SurveillanceConfig
    assert SurveillanceConfig().priority_cameras == []
    SurveillanceConfig().priority_cameras = [2, 5]
    assert SurveillanceConfig().priority_cameras == [2, 5]
    SurveillanceConfig().priority_cameras = []
    assert SurveillanceConfig().priority_cameras == []
