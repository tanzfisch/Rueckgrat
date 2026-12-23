"""the hub stack builds the contacts' sandbox image and runs the smb service when the file share is smb"""
import pytest

from app.cluster import StackRenderer


def _compose(roles, file_share):
    return StackRenderer().render(
        revision="rev-1",
        roles=roles,
        gpu_backend="amd",
        cluster_name="home",
        source_url="/home/martin/dev/Rueckgrat",
        cluster_advanced={"file_share": file_share},
    )["compose_yml"]


def test_hub_stack_builds_sandbox_image_without_starting_it():
    compose = _compose(["hub"], "none")
    assert "  sandbox:\n" in compose
    assert "image: rueckgrat-sandbox:latest" in compose
    assert "context: ${RUECKGRAT_SRC_DIR}/rueckgrat/sandbox" in compose
    assert "    scale: 0\n" in compose


def test_worker_stack_has_no_sandbox_image():
    assert "sandbox:" not in _compose(["image_gen", "cameras"], "smb")
    assert "rueckgrat_smb" not in _compose(["image_gen", "cameras"], "smb")


def test_hub_stack_runs_smb_only_when_file_share_is_smb():
    compose = _compose(["hub"], "smb")
    assert "container_name: rueckgrat_smb" in compose
    assert "context: ${RUECKGRAT_SRC_DIR}/rueckgrat/smb" in compose
    assert '"0.0.0.0:${HUB_SMB_PORT:-445}:445"' in compose
    assert "- hub_smb:/state" in compose
    assert "${HUB_SMB_VOLUMES:-/var/lib/docker/volumes}:/volumes" in compose




def test_hub_stack_has_no_smb_for_other_file_shares():
    for file_share in ("none", "webdav"):
        assert "rueckgrat_smb" not in _compose(["hub"], file_share)


def test_rendered_hub_compose_is_valid_for_docker_compose(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("docker"):
        pytest.skip("docker not installed")
    (tmp_path / "compose.yml").write_text("services:\n" + "".join(
        line + "\n" for line in _compose(["hub"], "smb").splitlines()[1:]))
    result = subprocess.run(["docker", "compose", "-f", str(tmp_path / "compose.yml"), "config", "--services"],
                            capture_output=True, text=True, env={"RUECKGRAT_SRC_DIR": "/src", "PATH": __import__("os").environ["PATH"]})
    if result.returncode != 0 and "compose" in result.stderr and "not a docker command" in result.stderr:
        pytest.skip("docker compose not installed")
    assert result.returncode == 0, result.stderr
    services = result.stdout.split()
    assert "sandbox" in services and "smb" in services
