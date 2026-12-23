"""#285 scripts/build_packages.sh's side of the client self-update: the build number and build.json, the apk's signing key,
the update entry of each build that the release carries. the script is sourced (main does not run), the builds are faked"""
import hashlib
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _bash(script: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """runs script after sourcing scripts/build_packages.sh, like main would after its option parsing"""
    prelude = 'source ./scripts/build_packages.sh\n'
    return subprocess.run(["bash", "-c", prelude + script], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL)


def _git_project(tmp_path: Path, commits: int = 3) -> Path:
    """a project with a changelog and some commits, as WORKING_DIR"""
    project = tmp_path / "project"
    project.mkdir()
    (project / "changelog.md").write_text("# changelog\n\n1.4.2\n\n- this\n\n1.4.1\n\n- that\n")
    git = ["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git[:3], "init", "-q"], check=True)
    for i in range(commits):
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", f"c{i}"], check=True)
    return project


def test_build_version_is_the_newest_changelog_release_and_the_code_counts_the_commits(tmp_path):
    project = _git_project(tmp_path, commits=3)
    result = _bash(f'WORKING_DIR="{project}"; build_version; build_code')
    assert result.stdout.split() == ["1.4.2", "3"], result.stderr


def test_without_changelog_and_git_the_build_is_0_0_0_and_code_0(tmp_path):
    result = _bash(f'WORKING_DIR="{tmp_path}"; build_version; build_code')
    assert result.stdout.split() == ["0.0.0", "0"]


def _fake_chat(project: Path) -> Path:
    """rueckgrat/chat with a flet that records its arguments and the signing environment and makes the apk"""
    chat = project / "rueckgrat" / "chat"
    (chat / ".venv" / "bin").mkdir(parents=True)
    flet = chat / ".venv" / "bin" / "flet"
    flet.write_text('#!/bin/bash\n[[ "$1" == clean ]] && exit 0\n'
                    'echo "$* store=$FLET_ANDROID_SIGNING_KEY_STORE alias=$FLET_ANDROID_SIGNING_KEY_ALIAS '
                    'pw=$FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD" > "$PWD/flet.log"\n'
                    'mkdir -p build/apk && echo apk > build/apk/chat.apk\n')
    flet.chmod(0o755)
    return chat


def test_the_apk_gets_the_build_number_and_the_debug_key_of_this_machine(tmp_path):
    project = _git_project(tmp_path, commits=2)
    chat = _fake_chat(project)
    home = tmp_path / "home"
    (home / ".android").mkdir(parents=True)
    (home / ".android" / "debug.keystore").write_text("not a real keystore")
    result = _bash(f'WORKING_DIR="{project}"; prepare_flet_build() {{ :; }}; :\n'
                   f'build_chat_apk true', {"HOME": str(home), "CI": ""})
    assert result.returncode == 0, result.stdout + result.stderr
    log = (chat / "flet.log").read_text()
    assert "build apk --build-number 2 --build-version 1.4.2" in log
    assert f"store={home}/.android/debug.keystore alias=androiddebugkey pw=android" in log


def test_the_environment_names_another_signing_key(tmp_path):
    project = _git_project(tmp_path, commits=1)
    chat = _fake_chat(project)
    store = tmp_path / "release.jks"
    store.write_text("x")
    env = {"HOME": str(tmp_path), "CI": "", "FLET_ANDROID_SIGNING_KEY_STORE": str(store),
           "FLET_ANDROID_SIGNING_KEY_ALIAS": "upload", "FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD": "secret"}
    result = _bash(f'WORKING_DIR="{project}"; prepare_flet_build() {{ :; }}; :\nbuild_chat_apk true', env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"store={store} alias=upload pw=secret" in (chat / "flet.log").read_text()


def test_without_a_key_flutter_signs_and_the_installer_warns(tmp_path):
    project = _git_project(tmp_path, commits=1)
    chat = _fake_chat(project)
    result = _bash(f'WORKING_DIR="{project}"; prepare_flet_build() {{ :; }}; :\nbuild_chat_apk true',
                   {"HOME": str(tmp_path), "CI": ""})
    assert result.returncode == 0
    assert "store= alias=" in (chat / "flet.log").read_text()
    assert "no signing key" in result.stdout


def test_the_windows_build_writes_build_json_its_build_number_and_its_update_entry():
    root = Path(__file__).resolve().parents[3]
    script = (root / "scripts" / "windows_installer.ps1").read_text(encoding="utf-8")
    assert script.isascii()
    assert "rev-list --count HEAD" in script and '"$assets\\build.json"' in script
    assert "--build-number $code --build-version $release" in script
    assert "Get-FileHash $setup -Algorithm SHA256" in script and '"$dist\\$name-update-windows.json"' in script
    assert "windows = $build" in script and "files = [ordered]@{ exe = $exe }" in script
    assert script.index("update-windows.json") > script.index("& $iscc")
    assert "update_signing_key" not in script


def _entry(project: Path, app: str, platform: str) -> dict:
    return json.loads((project / "dist" / f"rueckgrat-{app}-update-{platform}.json").read_text())


def test_update_entry_lists_a_build_with_its_code_and_checksum(tmp_path):
    project = _git_project(tmp_path, commits=4)
    (project / "dist").mkdir()
    (project / "dist" / "rueckgrat-chat-v1.4.2.apk").write_bytes(b"apk 1")
    result = _bash(f'WORKING_DIR="{project}"\nupdate_entry chat android apk "{project}/dist/rueckgrat-chat-v1.4.2.apk"')
    assert result.returncode == 0, result.stdout + result.stderr
    build = _entry(project, "chat", "android")["chat"]["android"]
    assert build["version"] == "1.4.2" and build["code"] == 4
    assert build["files"] == {"apk": {"file": "rueckgrat-chat-v1.4.2.apk", "sha256": hashlib.sha256(b"apk 1").hexdigest(), "size": 5}}


def test_one_build_adds_its_kinds_another_build_starts_the_entry_anew(tmp_path):
    project = _git_project(tmp_path, commits=1)
    (project / "dist").mkdir()
    for name in ("a.deb", "a.rpm", "b.deb"):
        (project / "dist" / name).write_text(name)
    one = _bash(f'WORKING_DIR="{project}"\nupdate_entry surveillance linux-x86_64 deb "{project}/dist/a.deb"\n'
                f'update_entry surveillance linux-x86_64 rpm "{project}/dist/a.rpm"')
    assert one.returncode == 0, one.stdout + one.stderr
    assert set(_entry(project, "surveillance", "linux-x86_64")["surveillance"]["linux-x86_64"]["files"]) == {"deb", "rpm"}
    subprocess.run(["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    _bash(f'WORKING_DIR="{project}"\nupdate_entry surveillance linux-x86_64 deb "{project}/dist/b.deb"')
    build = _entry(project, "surveillance", "linux-x86_64")["surveillance"]["linux-x86_64"]
    assert build["code"] == 2 and set(build["files"]) == {"deb"} and build["files"]["deb"]["file"] == "b.deb"


def test_build_packages_signs_and_publishes_nothing():
    script = (Path(__file__).resolve().parents[3] / "scripts" / "build_packages.sh").read_text(encoding="utf-8")
    for gone in ("update_signing_key", "publish_update", "dist/update", "openssl dgst"):
        assert gone not in script, gone


def test_the_release_apk_is_signed_with_the_keystore_secret_or_not_built():
    import yaml
    root = Path(__file__).resolve().parents[3]
    jobs = yaml.safe_load((root / ".github" / "workflows" / "release.yml").read_text())["jobs"]
    steps = jobs["apk"]["steps"]
    names = [step.get("name") for step in steps]
    restore = steps[names.index("Restore the signing key")]
    assert "secrets.ANDROID_KEYSTORE_BASE64" in restore["env"]["KEYSTORE"]
    assert "FLET_ANDROID_SIGNING_KEY_STORE=" in restore["run"] and "GITHUB_ENV" in restore["run"]
    assert "exit 1" in restore["run"]                       # no key: the job fails
    build = steps[names.index("Build the APK")]
    assert names.index("Restore the signing key") < names.index("Build the APK")
    assert build["run"] == "./scripts/build_packages.sh --apk --yes"
    assert "secrets.ANDROID_KEYSTORE_PASSWORD" in build["env"]["FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD"]
    assert "secrets.ANDROID_KEY_ALIAS" in build["env"]["FLET_ANDROID_SIGNING_KEY_ALIAS"]


def test_every_release_job_attaches_its_update_entry_with_the_full_history():
    import yaml
    root = Path(__file__).resolve().parents[3]
    jobs = yaml.safe_load((root / ".github" / "workflows" / "release.yml").read_text())["jobs"]
    builds = {name: jobs[name] for name in ("apk", "linux-packages", "windows-installer")}
    for job in builds.values():
        checkout = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout"))
        assert checkout["with"]["fetch-depth"] == 0             # the build number counts the commits
    uploads = {name: next(step["run"] for step in job["steps"] if "gh release upload" in step.get("run", ""))
               for name, job in builds.items()}
    assert "dist/rueckgrat-chat-update-android.json" in uploads["apk"]
    assert "dist/rueckgrat-${{ matrix.app }}-*-${{ matrix.arch }}.*" in uploads["linux-packages"]     # matches rueckgrat-<app>-update-linux-<arch>.json
    assert "dist/rueckgrat-${{ matrix.app }}-update-windows.json" in uploads["windows-installer"]


def test_build_packages_is_valid_bash():
    result = subprocess.run(["bash", "-n", "scripts/build_packages.sh"], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_install_dependencies_keeps_the_callers_package_name():
    """a .deb named pkg-config (the last build tool install_dependencies checked) replaced the system's pkg-config:
    bash locals are visible to the functions they call, so install_dependencies' loop variable pkg overwrote
    build_linux_packages' local pkg="rueckgrat-<app>"
    """
    for app, tools in (("chat", "curl ninja-build libgtk-3-dev clang cmake pkg-config"),
                       ("surveillance", "curl ninja-build libgtk-3-dev clang cmake pkg-config libmpv-dev")):
        result = _bash(f'''
caller() {{
    local pkg="rueckgrat-{app}"
    read_tty() {{ REPLY=n; }}  # never install anything that is missing on this machine
    install_dependencies python3 python3-venv {tools}
    echo "$pkg"
}}
caller
''')
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().splitlines()[-1] == f"rueckgrat-{app}", result.stdout
