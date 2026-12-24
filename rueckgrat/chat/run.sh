#!/bin/bash

cd "$(dirname "$0")" || exit 1

rg_normalize_lang() {
    local raw="${1:-}"
    raw="${raw%%.*}"; raw="${raw%%@*}"; raw="${raw//-/_}"; raw="${raw%%_*}"; raw="${raw,,}"
    case "${raw}" in
        en|de|vi|pl|zh|hi|es|fr|bn|pt|ru) echo "${raw}" ;;
        *) echo "" ;;
    esac
}

rg_detect_lang() {
    local c=""
    if [[ -n "${RUECKGRAT_LANG:-}" ]]; then
        c="$(rg_normalize_lang "${RUECKGRAT_LANG}")"
        [[ -n "${c}" ]] && { echo "${c}"; return; }
    fi
    local v part
    for v in "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}" "${LANGUAGE:-}"; do
        [[ -z "${v}" ]] && continue
        IFS=":" read -ra parts <<< "${v}"
        for part in "${parts[@]}"; do
            c="$(rg_normalize_lang "${part}")"
            [[ -n "${c}" ]] && { echo "${c}"; return; }
        done
    done
    echo "en"
}

RG_LANG="$(rg_detect_lang)"

msg() {
    local key="$1"; shift
    local fmt=""
    case "${RG_LANG}:${key}" in
        en:venv_err) fmt='Error: could not create .venv with pip (install the python3-venv package, e.g. sudo apt install python3-venv)' ;;
        de:venv_err) fmt='Fehler: .venv mit pip konnte nicht erstellt werden (installiere python3-venv, z. B. sudo apt install python3-venv)' ;;
        vi:venv_err) fmt='Lỗi: không thể tạo .venv với pip (hãy cài gói python3-venv, vd. sudo apt install python3-venv)' ;;
        pl:venv_err) fmt='Błąd: nie można utworzyć .venv z pip (zainstaluj pakiet python3-venv, np. sudo apt install python3-venv)' ;;
        zh:venv_err) fmt='错误：无法创建带 pip 的 .venv（请安装 python3-venv 包，例如 sudo apt install python3-venv）' ;;
        hi:venv_err) fmt='त्रुटि: pip के साथ .venv नहीं बन सका (python3-venv पैकेज इंस्टॉल करें, उदा. sudo apt install python3-venv)' ;;
        es:venv_err) fmt='Error: no se pudo crear .venv con pip (instala el paquete python3-venv, p. ej. sudo apt install python3-venv)' ;;
        fr:venv_err) fmt='Erreur : impossible de créer .venv avec pip (installez le paquet python3-venv, ex. sudo apt install python3-venv)' ;;
        bn:venv_err) fmt='ত্রুটি: pip সহ .venv তৈরি করা যায়নি (python3-venv প্যাকেজ ইনস্টল করুন, যেমন sudo apt install python3-venv)' ;;
        pt:venv_err) fmt='Erro: não foi possível criar .venv com pip (instale o pacote python3-venv, ex. sudo apt install python3-venv)' ;;
        ru:venv_err) fmt='Ошибка: не удалось создать .venv с pip (установите пакет python3-venv, напр. sudo apt install python3-venv)' ;;
        en:installing_reqs) fmt='Installing %s into .venv...' ;;
        de:installing_reqs) fmt='Installiere %s in .venv...' ;;
        vi:installing_reqs) fmt='Đang cài đặt %s vào .venv...' ;;
        pl:installing_reqs) fmt='Instalowanie %s w .venv...' ;;
        zh:installing_reqs) fmt='正在将 %s 安装到 .venv...' ;;
        hi:installing_reqs) fmt='.venv में %s इंस्टॉल हो रहा है...' ;;
        es:installing_reqs) fmt='Instalando %s en .venv...' ;;
        fr:installing_reqs) fmt='Installation de %s dans .venv...' ;;
        bn:installing_reqs) fmt='.venv-এ %s ইনস্টল হচ্ছে...' ;;
        pt:installing_reqs) fmt='A instalar %s em .venv...' ;;
        ru:installing_reqs) fmt='Установка %s в .venv...' ;;
        en:install_err) fmt='Error: could not install %s' ;;
        de:install_err) fmt='Fehler: %s konnte nicht installiert werden' ;;
        vi:install_err) fmt='Lỗi: không thể cài đặt %s' ;;
        pl:install_err) fmt='Błąd: nie można zainstalować %s' ;;
        zh:install_err) fmt='错误：无法安装 %s' ;;
        hi:install_err) fmt='त्रुटि: %s इंस्टॉल नहीं हो सका' ;;
        es:install_err) fmt='Error: no se pudo instalar %s' ;;
        fr:install_err) fmt='Erreur : impossible d'\''installer %s' ;;
        bn:install_err) fmt='ত্রুটি: %s ইনস্টল করা যায়নি' ;;
        pt:install_err) fmt='Erro: não foi possível instalar %s' ;;
        ru:install_err) fmt='Ошибка: не удалось установить %s' ;;
        *) fmt="${key}" ;;
    esac
    # shellcheck disable=SC2059
    printf "${fmt}\n" "$@"
}

# The .venv is set up here, the way the removed install.sh did it: create it if missing and install the requirements
# (which bring the shared client_common as -e ../client_common). A stamp inside .venv remembers what was installed,
# so the requirements are only installed again when requirements_desktop.txt or client_common/pyproject.toml changed.
requirements=requirements_desktop.txt
stamp=.venv/.requirements.sha256

create_venv() {
    rm -rf .venv
    python3 -m venv .venv 2>/dev/null && return 0
    # Debian/Ubuntu without the python3-venv package has no ensurepip: make the venv without pip and fetch pip
    rm -rf .venv
    python3 -m venv --without-pip .venv || return 1
    local get_pip
    get_pip=$(mktemp) || return 1
    if curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$get_pip" && .venv/bin/python "$get_pip" --quiet; then
        rm -f "$get_pip"
        return 0
    fi
    rm -f "$get_pip"
    return 1
}

# a venv without pip (e.g. left by a failed earlier attempt) is made again
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    create_venv || { rm -rf .venv; msg venv_err >&2; exit 1; }
fi
wanted=$(cat "$requirements" ../client_common/pyproject.toml | sha256sum | cut -d' ' -f1)
if [ "$(cat "$stamp" 2>/dev/null)" != "$wanted" ]; then
    msg installing_reqs "$requirements"
    .venv/bin/python -m pip install -r "$requirements" || { msg install_err "$requirements" >&2; exit 1; }
    echo "$wanted" > "$stamp"
fi

source .venv/bin/activate
mkdir -p ../../logs

# #273 the full desktop client: the cameras tool's video player (flet-video, mpv)
FLET_DESKTOP_FLAVOR=full .venv/bin/python -m app.main --logfile ../../logs/chat.log "$@"
