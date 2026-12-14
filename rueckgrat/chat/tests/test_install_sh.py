"""#278 install.sh's gum screens and the helpers both setups share. install.sh is sourced (main does not run),
nothing is installed, no terminal: gum is never started, its download is faked with a curl on PATH"""
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "rueckgrat" / "node" / "data" / "registry.json"


def _bash(script: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """runs script after sourcing install.sh, like main would after its option parsing"""
    prelude = f'source ./install.sh\nREGISTRY_JSON="{REGISTRY}"\nCONFIG_FILE="" YES=false PLAIN=false GUM="" LAN_ADDRS=() LAN_NAMES=()\n'
    return subprocess.run(["bash", "-c", prelude + script], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL)


def _fake_curl(tmp_path: Path, body: str) -> dict:
    """a curl on PATH that runs body instead of downloading"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text("#!/bin/bash\n" + body + "\n")
    curl.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}", "XDG_CACHE_HOME": str(tmp_path / "cache")}


@pytest.mark.parametrize("cpu, arch", [("x86_64", "x86_64"), ("amd64", "x86_64"), ("aarch64", "arm64"), ("arm64", "arm64")])
def test_gum_asset_is_the_pinned_release_of_the_cpu(cpu, arch):
    result = _bash(f'gum_asset {cpu}; echo "$GUM_VERSION"; echo "$GUM_SHA256_X86_64 $GUM_SHA256_ARM64"')
    lines = result.stdout.split("\n")
    asset, sha = lines[0].split()
    version, shas = lines[1], lines[2].split()
    assert asset == f"gum_{version}_Linux_{arch}.tar.gz"
    assert len(sha) == 64 and sha in shas


def test_gum_asset_fails_for_a_cpu_without_a_release():
    assert _bash("gum_asset riscv64").returncode == 1


def test_gum_fetch_uses_the_cached_copy_without_downloading(tmp_path):
    env = _fake_curl(tmp_path, "exit 7")
    result = _bash('d="$XDG_CACHE_HOME/rueckgrat/gum-$GUM_VERSION"; mkdir -p "$d"; printf "#!/bin/sh\\n" > "$d/gum"; chmod +x "$d/gum"\n'
                   'gum_fetch', env)
    assert result.returncode == 0
    assert result.stdout.strip().endswith("/gum") and "cache/rueckgrat/gum-" in result.stdout


def test_gum_fetch_offline_fails_and_leaves_nothing(tmp_path):
    env = _fake_curl(tmp_path, "exit 6")    # curl: could not resolve host
    result = _bash('out=$(gum_fetch) || echo "failed [$out]"', env)     # like ui_init calls it
    assert result.stdout == "failed []\n"
    assert not any((tmp_path / "cache").rglob("gum*"))


def test_gum_fetch_refuses_a_download_with_the_wrong_checksum(tmp_path):
    # writes something else to the -o file, like a tampered or truncated download
    env = _fake_curl(tmp_path, 'while [[ $# -gt 0 ]]; do [[ "$1" == -o ]] && echo bad > "$2"; shift; done')
    result = _bash('out=$(gum_fetch) || echo "failed [$out]"', env)
    assert result.stdout == "failed []\n"
    assert not any((tmp_path / "cache").rglob("gum*"))


GUM = str(Path.home() / ".cache" / "rueckgrat" / "gum-2.0.2" / "gum")


def test_ui_init_styles_with_gum_in_every_mode_but_uses_the_screens_only_on_a_terminal():
    # stdout is a pipe here: gum for the style, no gum screens, also with -y and -c
    for setting in ["YES=true", "CONFIG_FILE=my.json", ":"]:
        result = _bash(f'{setting}\ngum_fetch() {{ echo "$HOME/.cache/rueckgrat/gum-2.0.2/gum"; }}\nui_init\necho "gum=[$GUM] ui=[$GUM_UI]"')
        assert f"gum=[{GUM}] ui=[false]" in result.stdout, result.stderr
    plain = _bash('PLAIN=true\ngum_fetch() { echo FETCHED; }\nui_init\necho "gum=[$GUM] ui=[$GUM_UI]"')
    assert "FETCHED" not in plain.stdout and "gum=[] ui=[false]" in plain.stdout


def test_echo_is_styled_with_gum_only_on_the_installers_own_stdout():
    gum = "export CLICOLOR_FORCE=1\nGUM=" + str(Path.home() / ".cache" / "rueckgrat" / "gum-2.0.2" / "gum") + '\n'
    result = _bash(gum + 'echo "✅ done"\nx=$(echo "✅ captured")\necho "[$x]"\necho "✅ piped" | cat')
    lines = result.stdout.split("\n")
    assert lines[0].strip() == "✅ done", result.stdout
    assert lines[1] == "  [✅ captured]" and lines[2] == "✅ piped"
    plain = _bash('echo "✅ done"')
    assert plain.stdout == "✅ done\n"


def test_a_host_goes_through_the_shared_config_writer_unchanged():
    host = {
        "addr": "192.168.2.39", "models_dir": "/data/models",
        "node": {"port": 7400, "services": [
            {"type": "text_to_text", "name": "llama_server", "port": 8090, "model": "Qwen3-4B-Instruct-2507-Q4_K_M",
             "max_context": 8192, "gpu_layers": 20, "flash_attn": "off", "temp": 0.5, "n_parallel": 3, "extra_args": "--foo"},
            {"type": "text_to_instruct", "name": "instruct_server", "port": 8081, "model": "Qwen3-4B-Instruct-2507-Q4_K_M",
             "max_context": 16384, "gpu_layers": -1, "flash_attn": "on", "temp": 0, "n_parallel": 2, "extra_args": "-x"},
            {"type": "text_to_image", "name": "image_gen"},
            {"type": "text_to_speech", "name": "tts", "model": "chatterbox"},
            {"type": "speech_to_text", "name": "stt", "workers": 2},
            {"type": "text_to_embedding", "name": "embedding"},
            {"type": "text_to_decision", "name": "decision"},
            {"type": "camera_relay", "name": "camera_relay"}]},
        "hub": {"port": 14300, "signup_mode": "open",
                "maintenance": {"start": "01:00", "end": "04:00", "batch": 5, "interval": 0, "small_batch": 1},
                "tasks": {"max": 3, "min_interval": 30},
                "file_share": {"kind": "smb", "exclude": ".venv,node_modules", "port": 1445},
                "secret_key": "k" * 40, "nomad_url": "http://192.168.2.5:8080"},
        "chat": {},
        "surveillance": {"hub_host": "rueckgrat.hub", "hub_port": 443},
    }
    result = _bash(f"parse_host_config '{json.dumps(host)}'\nhost_json_from_selection 192.168.2.39")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == host


def test_a_new_host_starts_with_nothing_selected():
    show = 'echo "$INSTALL_HUB $INSTALL_NODE $INSTALL_CHAT $INSTALL_SURVEILLANCE $INSTALL_LLAMA $INSTALL_INSTRUCT $INSTALL_CAMERAS"'
    first = _bash(f"UI_PLAN_JSON='[]'\nui_load_host 10.0.0.1\n{show}")
    assert first.stdout.split() == ["false", "false", "false", "false", "false", "false", "false"], first.stderr
    # back to a host of the plan: its answers
    again = _bash(f"""UI_PLAN_JSON='[{{"addr":"10.0.0.1","hub":{{"port":1}}}}]'\nui_load_host 10.0.0.1\n{show}""")
    assert again.stdout.split()[:3] == ["true", "false", "false"]


def test_the_hugging_face_token_is_saved_top_level_next_to_cloudflare_and_users(tmp_path):
    (tmp_path / "rueckgrat" / "config").mkdir(parents=True)
    hosts = '[{"addr":"10.0.0.1","node":{"port":1,"services":[]}}]'
    write = f'WORKING_DIR="{tmp_path}" HOSTS_JSON=\'{hosts}\' CLOUDFLARE_JSON=\'{{"enabled": false}}\' USERS_JSON=\'[]\' CHAT_APK=false GUM=x\n'
    config = tmp_path / "rueckgrat" / "config" / "infrastructure.json"
    result = _bash(write + 'HF_TOKEN=hf_abc\nwrite_plan_config')
    assert result.returncode == 0, result.stderr
    saved = json.loads(config.read_text())
    assert list(saved) == ["hosts", "cloudflare", "users", "hf_token", "chat_apk"]
    assert saved["hf_token"] == "hf_abc" and "hf_token" not in saved["hosts"][0]["node"]
    _bash(write + 'HF_TOKEN=""\nwrite_plan_config')
    assert "hf_token" not in json.loads(config.read_text())


def test_the_hugging_face_token_is_read_top_level_or_from_an_old_config():
    top = '{"hosts":[{"node":{"hf_token":"hf_old"}}],"hf_token":"hf_new"}'
    old = '{"hosts":[{"node":{}},{"node":{"hf_token":"hf_old"}}]}'
    result = _bash(f"config_hf_token '{top}'\nconfig_hf_token '{old}'\nconfig_hf_token '{{\"hosts\":[]}}'\n"
                   "config_hf_token '{\"node\":{\"hf_token\":\"hf_host\"}}'")
    assert result.stdout.split() == ["hf_new", "hf_old", "hf_host"], result.stderr


def test_the_plain_setup_asks_for_the_hugging_face_token_once_after_the_hosts():
    llm = '[{"addr":"10.0.0.1","node":{"services":[{"type":"text_to_text"}]}},{"addr":"10.0.0.2","node":{"services":[{"type":"text_to_text"}]}}]'
    ask = 'read_tty_s() { echo asked; REPLY=hf_xyz; }\n'
    result = _bash(f"HOSTS_JSON='{llm}'\n{ask}select_hf_token\necho \"[$HF_TOKEN]\"")
    assert result.stdout.count("asked") == 1 and result.stdout.strip().endswith("[hf_xyz]"), result.stderr
    none = _bash(f'HOSTS_JSON=\'[{{"addr":"10.0.0.1","node":{{"services":[]}}}}]\'\n{ask}select_hf_token\necho "[$HF_TOKEN]"')
    assert "asked" not in none.stdout and none.stdout.strip() == "[]", none.stderr


def test_ui_fill_defaults_fills_only_the_empty_settings():
    result = _bash('HUB_PORT=1 NODE_PORT="" HUB_SECRET_KEY=""\nui_fill_defaults\necho "$HUB_PORT $NODE_PORT §{#HUB_SECRET_KEY}"'.replace("§", "$"))
    assert result.stdout.split() == ["1", "7346", "64"]


def test_cloudflare_needs_a_hub_an_address_and_a_token():
    hosts = json.dumps([{"addr": "10.0.0.1"}, {"addr": "10.0.0.2", "hub": {"port": 14300}}])
    on = json.loads(_bash(f"cloudflare_json '{hosts}' 10.0.0.9 tok").stdout)
    assert on == {"enabled": True, "addr": "10.0.0.9", "hub_addr": "10.0.0.2", "hub_port": 14300, "token": "tok"}
    assert json.loads(_bash(f"cloudflare_json '{hosts}' 10.0.0.9 ''").stdout) == {"enabled": False}
    assert json.loads(_bash("cloudflare_json '[{\"addr\":\"10.0.0.1\"}]' 10.0.0.9 tok").stdout) == {"enabled": False}


def test_typed_answers_are_cleaned_the_same_way_in_both_setups():
    result = _bash("nomad_base_url ' 192.168.2.5:8080/home '; nomad_base_url ''; names_list ' .venv , node_modules ,'\n"
                   "users_add '[]' martin ''")
    lines = result.stdout.split("\n")
    assert lines[0] == "http://192.168.2.5:8080"
    assert lines[1] == ".venv,node_modules"
    assert json.loads(lines[2]) == [{"name": "martin", "email": None}]


def test_the_confirm_of_a_plan_from_a_config_offers_install_or_cancel():
    stub = 'GUM="$HOME/.cache/rueckgrat/gum-2.0.2/gum"\nui_summary() { :; }\nui_gum() { echo "choices: ${*:4}" >&2; return 1; }\n'    # esc
    from_config = _bash(stub + 'CONFIG_ARG=sample.json\nui_confirm')
    assert "choices: Install Cancel" in from_config.stderr and "Aborted by user" in from_config.stdout
    screens = _bash(stub + 'CONFIG_ARG=\nui_gum() { echo "choices: ${*:4}" >&2; echo Cancel; }\nui_confirm')
    assert "choices: Install Back Cancel" in screens.stderr


def test_the_plain_confirm_with_yes_does_not_ask(tmp_path):
    config = tmp_path / "sample.json"
    config.write_text(json.dumps({"hosts": [{"addr": "10.0.0.1", "chat": {}}], "cloudflare": {"enabled": False}, "users": []}))
    result = _bash(f'CONFIG_FILE="{config}" YES=true\nconfirm_install_configuration')    # read_tty reads /dev/tty, so asking would fail here
    assert result.returncode == 0 and "Installation plan:" in result.stdout, result.stderr
