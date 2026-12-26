#!/usr/bin/env bash
# Uninstalls rueckgrat-agent and everything Rückgrat deployed on this machine,
# keeping downloaded models (/var/lib/Rueckgrat/models) by default.
# Use --keep-data to keep Docker data volumes, or --purge-models / --purge-all to also delete models.
set -euo pipefail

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
        en:usage) fmt='Usage: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <code>] [-h|--help]
Removes rueckgrat-agent (%s), its data directory (%s), and all deployed Rückgrat containers, data volumes and locally built images.
By default, everything except downloaded models is removed (--purge-volumes is accepted as a compatibility alias).
Use --keep-data to keep Docker data volumes, or --purge-models / --purge-all to also delete models. Override language with --lang or RUECKGRAT_LANG.' ;;
        de:usage) fmt='Verwendung: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <Code>] [-h|--help]
Entfernt rueckgrat-agent (%s), das Datenverzeichnis (%s) sowie alle Rückgrat-Container, Datenvolumes und lokal gebauten Images.
Standardmäßig wird alles außer heruntergeladenen Modellen entfernt (--purge-volumes wird aus Kompatibilitätsgründen akzeptiert).
Mit --keep-data bleiben Docker-Datenvolumes erhalten, mit --purge-models / --purge-all werden auch Modelle gelöscht. Sprache per --lang oder RUECKGRAT_LANG.' ;;
        vi:usage) fmt='Cách dùng: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <mã>] [-h|--help]
Gỡ bỏ rueckgrat-agent (%s), thư mục dữ liệu (%s) cùng mọi container, volume dữ liệu và image xây cục bộ của Rückgrat.
Mặc định xóa mọi thứ trừ mô hình đã tải (--purge-volumes được chấp nhận để tương thích).
Dùng --keep-data để giữ volume dữ liệu, hoặc --purge-models / --purge-all để xóa cả mô hình. Chọn ngôn ngữ qua --lang hoặc RUECKGRAT_LANG.' ;;
        pl:usage) fmt='Użycie: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <kod>] [-h|--help]
Usuwa rueckgrat-agent (%s), katalog danych (%s) oraz wszystkie kontenery, wolumeny danych i lokalnie zbudowane obrazy Rückgrat.
Domyślnie usuwa wszystko poza pobranymi modelami (--purge-volumes działa jako alias zgodności).
Użyj --keep-data, aby zachować wolumeny danych, lub --purge-models / --purge-all, aby usunąć też modele. Język: --lang lub RUECKGRAT_LANG.' ;;
        zh:usage) fmt='用法: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <代码>] [-h|--help]
卸载 rueckgrat-agent (%s)、数据目录 (%s) 以及所有部署的 Rückgrat 容器、数据卷和本地构建的镜像。
默认删除除已下载模型外的所有内容（--purge-volumes 作为兼容别名保留）。
使用 --keep-data 保留 Docker 数据卷，使用 --purge-models / --purge-all 一并删除模型。可通过 --lang 或 RUECKGRAT_LANG 指定语言。' ;;
        hi:usage) fmt='उपयोग: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <कोड>] [-h|--help]
rueckgrat-agent (%s), डेटा निर्देशिका (%s) और सभी Rückgrat कंटेनर, डेटा वॉल्यूम व स्थानीय इमेज हटाता है।
डिफ़ॉल्ट रूप से डाउनलोड किए गए मॉडल को छोड़कर सब कुछ हटाया जाता है (--purge-volumes संगतता के लिए स्वीकृत है)।
डेटा वॉल्यूम रखने के लिए --keep-data, या मॉडल भी हटाने के लिए --purge-models / --purge-all उपयोग करें। भाषा: --lang या RUECKGRAT_LANG।' ;;
        es:usage) fmt='Uso: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <código>] [-h|--help]
Elimina rueckgrat-agent (%s), su directorio de datos (%s) y todos los contenedores, volúmenes de datos e imágenes locales de Rückgrat.
Por defecto elimina todo excepto los modelos descargados (--purge-volumes se acepta por compatibilidad).
Usa --keep-data para conservar volúmenes de datos, o --purge-models / --purge-all para borrar también los modelos. Idioma: --lang o RUECKGRAT_LANG.' ;;
        fr:usage) fmt='Utilisation : uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <code>] [-h|--help]
Supprime rueckgrat-agent (%s), son dossier de données (%s) ainsi que tous les conteneurs, volumes de données et images locales Rückgrat.
Par défaut tout est supprimé sauf les modèles téléchargés (--purge-volumes est accepté par compatibilité).
Utilisez --keep-data pour conserver les volumes, ou --purge-models / --purge-all pour supprimer aussi les modèles. Langue : --lang ou RUECKGRAT_LANG.' ;;
        bn:usage) fmt='ব্যবহার: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <কোড>] [-h|--help]
rueckgrat-agent (%s), ডেটা ডিরেক্টরি (%s) এবং সব Rückgrat কনটেইনার, ডেটা ভলিউম ও লোকাল ইমেজ মুছে ফেলে।
ডিফল্টভাবে ডাউনলোড করা মডেল ছাড়া সব কিছু মুছে ফেলা হয় (--purge-volumes সামঞ্জস্যের জন্য গৃহীত)।
ডেটা ভলিউম রাখতে --keep-data, অথবা মডেলও মুছতে --purge-models / --purge-all ব্যবহার করুন। ভাষা: --lang বা RUECKGRAT_LANG।' ;;
        pt:usage) fmt='Utilização: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <código>] [-h|--help]
Remove rueckgrat-agent (%s), a pasta de dados (%s) e todos os contentores, volumes de dados e imagens locais do Rückgrat.
Por predefinição remove tudo exceto os modelos transferidos (--purge-volumes é aceite por compatibilidade).
Use --keep-data para manter volumes de dados, ou --purge-models / --purge-all para apagar também os modelos. Idioma: --lang ou RUECKGRAT_LANG.' ;;
        ru:usage) fmt='Использование: uninstall.sh [--keep-data] [--purge-models] [--purge-all] [--purge-volumes] [-y|--yes] [--dry-run] [--lang <код>] [-h|--help]
Удаляет rueckgrat-agent (%s), каталог данных (%s) и все контейнеры, тома данных и локальные образы Rückgrat.
По умолчанию удаляется всё, кроме загруженных моделей (--purge-volumes принимается для совместимости).
Используйте --keep-data для сохранения томов данных, или --purge-models / --purge-all для удаления и моделей. Язык: --lang или RUECKGRAT_LANG.' ;;
        en:unknown_opt) fmt='Unknown option: %s' ;;
        de:unknown_opt) fmt='Unbekannte Option: %s' ;;
        vi:unknown_opt) fmt='Tùy chọn không hợp lệ: %s' ;;
        pl:unknown_opt) fmt='Nieznana opcja: %s' ;;
        zh:unknown_opt) fmt='未知选项：%s' ;;
        hi:unknown_opt) fmt='अज्ञात विकल्प: %s' ;;
        es:unknown_opt) fmt='Opción desconocida: %s' ;;
        fr:unknown_opt) fmt='Option inconnue : %s' ;;
        bn:unknown_opt) fmt='অজানা অপশন: %s' ;;
        pt:unknown_opt) fmt='Opção desconhecida: %s' ;;
        ru:unknown_opt) fmt='Неизвестный параметр: %s' ;;
        en:need_root) fmt='Please run as root (e.g. sudo rueckgrat-agent-uninstall or sudo ./uninstall.sh). Use --dry-run to preview without root.' ;;
        de:need_root) fmt='Bitte als Root ausführen (z. B. sudo rueckgrat-agent-uninstall oder sudo ./uninstall.sh). Mit --dry-run auch ohne Root als Vorschau.' ;;
        vi:need_root) fmt='Vui lòng chạy với quyền root (vd. sudo rueckgrat-agent-uninstall hoặc sudo ./uninstall.sh). Dùng --dry-run để xem trước không cần root.' ;;
        pl:need_root) fmt='Uruchom jako root (np. sudo rueckgrat-agent-uninstall lub sudo ./uninstall.sh). Użyj --dry-run, aby podejrzeć bez uprawnień root.' ;;
        zh:need_root) fmt='请以 root 身份运行（例如 sudo rueckgrat-agent-uninstall 或 sudo ./uninstall.sh）。使用 --dry-run 可无需 root 预览。' ;;
        hi:need_root) fmt='कृपया root के रूप में चलाएँ (उदा. sudo rueckgrat-agent-uninstall या sudo ./uninstall.sh)। बिना root पूर्वावलोकन के लिए --dry-run उपयोग करें।' ;;
        es:need_root) fmt='Ejecútalo como root (p. ej. sudo rueckgrat-agent-uninstall o sudo ./uninstall.sh). Usa --dry-run para previsualizar sin root.' ;;
        fr:need_root) fmt='Veuillez exécuter en tant que root (ex. sudo rueckgrat-agent-uninstall ou sudo ./uninstall.sh). Utilisez --dry-run pour un aperçu sans root.' ;;
        bn:need_root) fmt='অনুগ্রহ করে root হিসেবে চালান (যেমন sudo rueckgrat-agent-uninstall বা sudo ./uninstall.sh)। root ছাড়া পূর্বরূপ দেখতে --dry-run ব্যবহার করুন।' ;;
        pt:need_root) fmt='Execute como root (ex. sudo rueckgrat-agent-uninstall ou sudo ./uninstall.sh). Use --dry-run para pré-visualizar sem root.' ;;
        ru:need_root) fmt='Запустите с правами root (например, sudo rueckgrat-agent-uninstall или sudo ./uninstall.sh). Используйте --dry-run для предпросмотра без root.' ;;
        en:dry_run_notice) fmt='Dry run — nothing will be changed.' ;;
        de:dry_run_notice) fmt='Probelauf — es wird nichts geändert.' ;;
        vi:dry_run_notice) fmt='Chạy thử — sẽ không có gì bị thay đổi.' ;;
        pl:dry_run_notice) fmt='Próbne uruchomienie — nic nie zostanie zmienione.' ;;
        zh:dry_run_notice) fmt='演练模式 — 不会更改任何内容。' ;;
        hi:dry_run_notice) fmt='ड्राई रन — कुछ भी नहीं बदला जाएगा।' ;;
        es:dry_run_notice) fmt='Simulación — no se modificará nada.' ;;
        fr:dry_run_notice) fmt='Simulation — rien ne sera modifié.' ;;
        bn:dry_run_notice) fmt='ড্রাই রান — কোনো কিছুই পরিবর্তন করা হবে না।' ;;
        pt:dry_run_notice) fmt='Simulação — nada será alterado.' ;;
        ru:dry_run_notice) fmt='Пробный запуск — ничего не будет изменено.' ;;
        en:confirm_header) fmt='This will remove:' ;;
        de:confirm_header) fmt='Folgendes wird entfernt:' ;;
        vi:confirm_header) fmt='Các mục sau sẽ bị xóa:' ;;
        pl:confirm_header) fmt='Zostanie usunięte:' ;;
        zh:confirm_header) fmt='将要删除以下内容：' ;;
        hi:confirm_header) fmt='निम्नलिखित हटाया जाएगा:' ;;
        es:confirm_header) fmt='Se eliminará lo siguiente:' ;;
        fr:confirm_header) fmt='Ceci va supprimer :' ;;
        bn:confirm_header) fmt='নিম্নলিখিতগুলি মুছে ফেলা হবে:' ;;
        pt:confirm_header) fmt='Será removido:' ;;
        ru:confirm_header) fmt='Будет удалено:' ;;
        en:confirm_kept_header) fmt='This will keep:' ;;
        de:confirm_kept_header) fmt='Folgendes bleibt erhalten:' ;;
        vi:confirm_kept_header) fmt='Các mục sau sẽ được giữ lại:' ;;
        pl:confirm_kept_header) fmt='Zostanie zachowane:' ;;
        zh:confirm_kept_header) fmt='将保留以下内容：' ;;
        hi:confirm_kept_header) fmt='निम्नलिखित सुरक्षित रहेगा:' ;;
        es:confirm_kept_header) fmt='Se conservará:' ;;
        fr:confirm_kept_header) fmt='Ceci sera conservé :' ;;
        bn:confirm_kept_header) fmt='নিম্নলিখিতগুলি রাখা হবে:' ;;
        pt:confirm_kept_header) fmt='Será mantido:' ;;
        ru:confirm_kept_header) fmt='Будет сохранено:' ;;
        en:confirm_prompt_default) fmt='Proceed? [Y]es, delete everything except models / [k]eep data volumes / [n]o, cancel [Y/k/n]: ' ;;
        de:confirm_prompt_default) fmt='Fortfahren? [Y]a, alles außer Modellen löschen / [k] Datenvolumes behalten / [n]ein, abbrechen [Y/k/n]: ' ;;
        vi:confirm_prompt_default) fmt='Tiếp tục? [Y] Có, xóa mọi thứ trừ mô hình / [k] Giữ volume dữ liệu / [n] Không, hủy [Y/k/n]: ' ;;
        pl:confirm_prompt_default) fmt='Kontynuować? [Y] Tak, usuń wszystko poza modelami / [k] Zachowaj wolumeny danych / [n] Nie, anuluj [Y/k/n]: ' ;;
        zh:confirm_prompt_default) fmt='是否继续？[Y] 是，删除除模型外的所有内容 / [k] 保留数据卷 / [n] 否，取消 [Y/k/n]: ' ;;
        hi:confirm_prompt_default) fmt='आगे बढ़ें? [Y] हाँ, मॉडल छोड़कर सब हटाएँ / [k] डेटा वॉल्यूम रखें / [n] नहीं, रद्द करें [Y/k/n]: ' ;;
        es:confirm_prompt_default) fmt='¿Continuar? [Y] Sí, borrar todo excepto modelos / [k] Conservar volúmenes de datos / [n] No, cancelar [Y/k/n]: ' ;;
        fr:confirm_prompt_default) fmt='Continuer ? [Y] Oui, tout supprimer sauf les modèles / [k] Conserver les volumes / [n] Non, annuler [Y/k/n]: ' ;;
        bn:confirm_prompt_default) fmt='এগিয়ে যাবেন? [Y] হ্যাঁ, মডেল ছাড়া সব মুছুন / [k] ডেটা ভলিউম রাখুন / [n] না, বাতিল করুন [Y/k/n]: ' ;;
        pt:confirm_prompt_default) fmt='Continuar? [Y] Sim, apagar tudo exceto modelos / [k] Manter volumes de dados / [n] Não, cancelar [Y/k/n]: ' ;;
        ru:confirm_prompt_default) fmt='Продолжить? [Y] Да, удалить всё кроме моделей / [k] Сохранить тома данных / [n] Нет, отмена [Y/k/n]: ' ;;
        en:confirm_prompt_purge_models) fmt='Proceed? [Y]es, delete everything including models / [k]eep data volumes / [n]o, cancel [Y/k/n]: ' ;;
        de:confirm_prompt_purge_models) fmt='Fortfahren? [Y]a, alles inkl. Modellen löschen / [k] Datenvolumes behalten / [n]ein, abbrechen [Y/k/n]: ' ;;
        vi:confirm_prompt_purge_models) fmt='Tiếp tục? [Y] Có, xóa tất cả gồm cả mô hình / [k] Giữ volume dữ liệu / [n] Không, hủy [Y/k/n]: ' ;;
        pl:confirm_prompt_purge_models) fmt='Kontynuować? [Y] Tak, usuń wszystko wraz z modelami / [k] Zachowaj wolumeny danych / [n] Nie, anuluj [Y/k/n]: ' ;;
        zh:confirm_prompt_purge_models) fmt='是否继续？[Y] 是，删除包括模型在内的所有内容 / [k] 保留数据卷 / [n] 否，取消 [Y/k/n]: ' ;;
        hi:confirm_prompt_purge_models) fmt='आगे बढ़ें? [Y] हाँ, मॉडल सहित सब हटाएँ / [k] डेटा वॉल्यूम रखें / [n] नहीं, रद्द करें [Y/k/n]: ' ;;
        es:confirm_prompt_purge_models) fmt='¿Continuar? [Y] Sí, borrar todo incluidos los modelos / [k] Conservar volúmenes / [n] No, cancelar [Y/k/n]: ' ;;
        fr:confirm_prompt_purge_models) fmt='Continuer ? [Y] Oui, tout supprimer y compris les modèles / [k] Conserver les volumes / [n] Non, annuler [Y/k/n]: ' ;;
        bn:confirm_prompt_purge_models) fmt='এগিয়ে যাবেন? [Y] হ্যাঁ, মডেলসহ সব মুছুন / [k] ডেটা ভলিউম রাখুন / [n] না, বাতিল করুন [Y/k/n]: ' ;;
        pt:confirm_prompt_purge_models) fmt='Continuar? [Y] Sim, apagar tudo incluindo modelos / [k] Manter volumes / [n] Não, cancelar [Y/k/n]: ' ;;
        ru:confirm_prompt_purge_models) fmt='Продолжить? [Y] Да, удалить всё включая модели / [k] Сохранить тома данных / [n] Нет, отмена [Y/k/n]: ' ;;
        en:confirm_prompt_keep_data) fmt='Proceed (keeping data volumes)? [Y/n]: ' ;;
        de:confirm_prompt_keep_data) fmt='Fortfahren (Datenvolumes behalten)? [Y/n]: ' ;;
        vi:confirm_prompt_keep_data) fmt='Tiếp tục (giữ lại volume dữ liệu)? [Y/n]: ' ;;
        pl:confirm_prompt_keep_data) fmt='Kontynuować (zachowując wolumeny danych)? [Y/n]: ' ;;
        zh:confirm_prompt_keep_data) fmt='是否继续（保留数据卷）？[Y/n]: ' ;;
        hi:confirm_prompt_keep_data) fmt='आगे बढ़ें (डेटा वॉल्यूम रखते हुए)? [Y/n]: ' ;;
        es:confirm_prompt_keep_data) fmt='¿Continuar (conservando los volúmenes de datos)? [Y/n]: ' ;;
        fr:confirm_prompt_keep_data) fmt='Continuer (en conservant les volumes de données) ? [Y/n]: ' ;;
        bn:confirm_prompt_keep_data) fmt='এগিয়ে যাবেন (ডেটা ভলিউম রেখে)? [Y/n]: ' ;;
        pt:confirm_prompt_keep_data) fmt='Continuar (mantendo os volumes de dados)? [Y/n]: ' ;;
        ru:confirm_prompt_keep_data) fmt='Продолжить (с сохранением томов данных)? [Y/n]: ' ;;
        en:aborted) fmt='Uninstall canceled. Nothing was changed.' ;;
        de:aborted) fmt='Deinstallation abgebrochen. Es wurde nichts geändert.' ;;
        vi:aborted) fmt='Đã hủy gỡ cài đặt. Không có gì bị thay đổi.' ;;
        pl:aborted) fmt='Anulowano odinstalowanie. Nic nie zostało zmienione.' ;;
        zh:aborted) fmt='已取消卸载。未更改任何内容。' ;;
        hi:aborted) fmt='अनइंस्टॉल रद्द किया गया। कुछ भी नहीं बदला गया।' ;;
        es:aborted) fmt='Desinstalación cancelada. No se modificó nada.' ;;
        fr:aborted) fmt='Désinstallation annulée. Rien n'\''a été modifié.' ;;
        bn:aborted) fmt='আনইনস্টল বাতিল করা হয়েছে। কোনো কিছুই পরিবর্তন করা হয়নি।' ;;
        pt:aborted) fmt='Desinstalação cancelada. Nada foi alterado.' ;;
        ru:aborted) fmt='Удаление отменено. Ничего не было изменено.' ;;
        en:stopping_service) fmt='==> Stopping and removing systemd service %s...' ;;
        de:stopping_service) fmt='==> Stoppe und entferne systemd-Dienst %s...' ;;
        vi:stopping_service) fmt='==> Đang dừng và xóa dịch vụ systemd %s...' ;;
        pl:stopping_service) fmt='==> Zatrzymywanie i usuwanie usługi systemd %s...' ;;
        zh:stopping_service) fmt='==> 正在停止并移除 systemd 服务 %s...' ;;
        hi:stopping_service) fmt='==> systemd सेवा %s रोकी और हटाई जा रही है...' ;;
        es:stopping_service) fmt='==> Deteniendo y eliminando el servicio systemd %s...' ;;
        fr:stopping_service) fmt='==> Arrêt et suppression du service systemd %s...' ;;
        bn:stopping_service) fmt='==> systemd পরিষেবা %s বন্ধ এবং মুছে ফেলা হচ্ছে...' ;;
        pt:stopping_service) fmt='==> A parar e remover o serviço systemd %s...' ;;
        ru:stopping_service) fmt='==> Остановка и удаление службы systemd %s...' ;;
        en:service_missing) fmt='==> Systemd service %s not found, skipping.' ;;
        de:service_missing) fmt='==> Systemd-Dienst %s nicht gefunden, überspringe.' ;;
        vi:service_missing) fmt='==> Không tìm thấy dịch vụ systemd %s, bỏ qua.' ;;
        pl:service_missing) fmt='==> Nie znaleziono usługi systemd %s, pomijam.' ;;
        zh:service_missing) fmt='==> 未找到 systemd 服务 %s，跳过。' ;;
        hi:service_missing) fmt='==> systemd सेवा %s नहीं मिली, छोड़ा जा रहा है।' ;;
        es:service_missing) fmt='==> No se encontró el servicio systemd %s, omitiendo.' ;;
        fr:service_missing) fmt='==> Service systemd %s introuvable, ignoré.' ;;
        bn:service_missing) fmt='==> systemd পরিষেবা %s পাওয়া যায়নি, বাদ দেওয়া হচ্ছে।' ;;
        pt:service_missing) fmt='==> Serviço systemd %s não encontrado, a ignorar.' ;;
        ru:service_missing) fmt='==> Служба systemd %s не найдена, пропуск.' ;;
        en:stopping_stack) fmt='==> Stopping and removing Rückgrat stack (%s)...' ;;
        de:stopping_stack) fmt='==> Stoppe und entferne Rückgrat-Stack (%s)...' ;;
        vi:stopping_stack) fmt='==> Đang dừng và xóa stack Rückgrat (%s)...' ;;
        pl:stopping_stack) fmt='==> Zatrzymywanie i usuwanie stosu Rückgrat (%s)...' ;;
        zh:stopping_stack) fmt='==> 正在停止并移除 Rückgrat 容器组 (%s)...' ;;
        hi:stopping_stack) fmt='==> Rückgrat स्टैक (%s) रोका और हटाया जा रहा है...' ;;
        es:stopping_stack) fmt='==> Deteniendo y eliminando la pila de Rückgrat (%s)...' ;;
        fr:stopping_stack) fmt='==> Arrêt et suppression de la pile Rückgrat (%s)...' ;;
        bn:stopping_stack) fmt='==> Rückgrat স্ট্যাক (%s) বন্ধ এবং মুছে ফেলা হচ্ছে...' ;;
        pt:stopping_stack) fmt='==> A parar e remover a stack Rückgrat (%s)...' ;;
        ru:stopping_stack) fmt='==> Остановка и удаление стека Rückgrat (%s)...' ;;
        en:removing_path) fmt='==> Removing %s...' ;;
        de:removing_path) fmt='==> Entferne %s...' ;;
        vi:removing_path) fmt='==> Đang xóa %s...' ;;
        pl:removing_path) fmt='==> Usuwanie %s...' ;;
        zh:removing_path) fmt='==> 正在移除 %s...' ;;
        hi:removing_path) fmt='==> %s हटाया जा रहा है...' ;;
        es:removing_path) fmt='==> Eliminando %s...' ;;
        fr:removing_path) fmt='==> Suppression de %s...' ;;
        bn:removing_path) fmt='==> %s মুছে ফেলা হচ্ছে...' ;;
        pt:removing_path) fmt='==> A remover %s...' ;;
        ru:removing_path) fmt='==> Удаление %s...' ;;
        en:done_dry_run) fmt='Dry run complete. Would remove:' ;;
        de:done_dry_run) fmt='Probelauf abgeschlossen. Würde entfernen:' ;;
        vi:done_dry_run) fmt='Chạy thử hoàn tất. Sẽ xóa:' ;;
        pl:done_dry_run) fmt='Próbne uruchomienie zakończone. Usunięto by:' ;;
        zh:done_dry_run) fmt='演练完成。将会移除：' ;;
        hi:done_dry_run) fmt='ड्राई रन पूरा हुआ। हटाया जाएगा:' ;;
        es:done_dry_run) fmt='Simulación completada. Se eliminaría:' ;;
        fr:done_dry_run) fmt='Simulation terminée. Serait supprimé :' ;;
        bn:done_dry_run) fmt='ড্রাই রান সম্পন্ন। মুছে ফেলা হতো:' ;;
        pt:done_dry_run) fmt='Simulação concluída. Seria removido:' ;;
        ru:done_dry_run) fmt='Пробный запуск завершён. Было бы удалено:' ;;
        en:done_removed) fmt='Uninstall complete. Removed:' ;;
        de:done_removed) fmt='Deinstallation abgeschlossen. Entfernt:' ;;
        vi:done_removed) fmt='Gỡ cài đặt hoàn tất. Đã xóa:' ;;
        pl:done_removed) fmt='Odinstalowanie zakończone. Usunięto:' ;;
        zh:done_removed) fmt='卸载完成。已移除：' ;;
        hi:done_removed) fmt='अनइंस्टॉल पूरा हुआ। हटाया गया:' ;;
        es:done_removed) fmt='Desinstalación completada. Eliminado:' ;;
        fr:done_removed) fmt='Désinstallation terminée. Supprimé :' ;;
        bn:done_removed) fmt='আনইনস্টল সম্পন্ন। মুছে ফেলা হয়েছে:' ;;
        pt:done_removed) fmt='Desinstalação concluída. Removido:' ;;
        ru:done_removed) fmt='Удаление завершено. Удалено:' ;;
        en:nothing_removed) fmt='  (nothing to remove — Rückgrat was not installed)' ;;
        de:nothing_removed) fmt='  (nichts zu entfernen — Rückgrat war nicht installiert)' ;;
        vi:nothing_removed) fmt='  (không có gì để xóa — Rückgrat chưa được cài đặt)' ;;
        pl:nothing_removed) fmt='  (nic do usunięcia — Rückgrat nie był zainstalowany)' ;;
        zh:nothing_removed) fmt='  （无可移除项 — 未安装 Rückgrat）' ;;
        hi:nothing_removed) fmt='  (हटाने के लिए कुछ नहीं — Rückgrat इंस्टॉल नहीं था)' ;;
        es:nothing_removed) fmt='  (nada que eliminar — Rückgrat no estaba instalado)' ;;
        fr:nothing_removed) fmt='  (rien à supprimer — Rückgrat n'\''était pas installé)' ;;
        bn:nothing_removed) fmt='  (মোছার কিছু নেই — Rückgrat ইনস্টল করা ছিল না)' ;;
        pt:nothing_removed) fmt='  (nada para remover — o Rückgrat não estava instalado)' ;;
        ru:nothing_removed) fmt='  (нечего удалять — Rückgrat не был установлен)' ;;
        en:kept_header) fmt='Kept:' ;;
        de:kept_header) fmt='Behalten:' ;;
        vi:kept_header) fmt='Đã giữ lại:' ;;
        pl:kept_header) fmt='Zachowano:' ;;
        zh:kept_header) fmt='已保留：' ;;
        hi:kept_header) fmt='रखा गया:' ;;
        es:kept_header) fmt='Conservado:' ;;
        fr:kept_header) fmt='Conservé :' ;;
        bn:kept_header) fmt='রাখা হয়েছে:' ;;
        pt:kept_header) fmt='Mantido:' ;;
        ru:kept_header) fmt='Сохранено:' ;;
        *) fmt="${key}" ;;
    esac
    # shellcheck disable=SC2059
    printf "${fmt}\n" "$@"
}

msg_inline() {
    local text
    text="$(msg "$@")"
    printf '%s' "${text}"
}

{
AGENT_BIN="/usr/local/bin/rueckgrat-agent"
UNINSTALL_BIN="/usr/local/bin/rueckgrat-agent-uninstall"
SERVICE_NAME="rueckgrat-agent"
SERVICE_FILE="/etc/systemd/system/rueckgrat-agent.service"
DATA_DIR="${RUECKGRAT_AGENT_DATA_DIR:-/var/lib/rueckgrat-agent}"
DEFAULT_MODELS_DIR="/var/lib/Rueckgrat/models"
SANDBOX_LABEL="rueckgrat.contact_files"
SANDBOX_IMAGE="rueckgrat-sandbox:latest"

is_true() {
    case "${1,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

KEEP_DATA=false
PURGE_MODELS=false
DRY_RUN=false
ASSUME_YES=false
is_true "${RUECKGRAT_KEEP_DATA:-}" && KEEP_DATA=true
is_true "${RUECKGRAT_PURGE_VOLUMES:-}" && KEEP_DATA=false
is_true "${RUECKGRAT_PURGE_MODELS:-}" && PURGE_MODELS=true
is_true "${RUECKGRAT_DRY_RUN:-}" && DRY_RUN=true
is_true "${RUECKGRAT_YES:-}" && ASSUME_YES=true
if is_true "${RUECKGRAT_PURGE_ALL:-}"; then
    KEEP_DATA=false
    PURGE_MODELS=true
fi

usage() {
    msg usage "${AGENT_BIN}" "${DATA_DIR}"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --keep-data) KEEP_DATA=true; shift ;;
        --purge-volumes) KEEP_DATA=false; shift ;;
        --purge-models) PURGE_MODELS=true; shift ;;
        --purge-all) KEEP_DATA=false; PURGE_MODELS=true; shift ;;
        -y|--yes) ASSUME_YES=true; shift ;;
        --dry-run) DRY_RUN=true; shift ;;
        --lang)
            [[ $# -ge 2 ]] || { msg unknown_opt "$1" >&2; usage >&2; exit 1; }
            _l="$(rg_normalize_lang "$2")"
            [[ -n "${_l}" ]] && RG_LANG="${_l}"
            shift 2
            ;;
        --lang=*)
            _l="$(rg_normalize_lang "${1#--lang=}")"
            [[ -n "${_l}" ]] && RG_LANG="${_l}"
            shift
            ;;
        -h|--help) usage; exit 0 ;;
        *)
            msg unknown_opt "$1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [[ "${DRY_RUN}" != true && "$(id -u)" -ne 0 ]]; then
    msg need_root >&2
    exit 1
fi

[[ "${DATA_DIR}" != / ]] && DATA_DIR="${DATA_DIR%/}"

REMOVED=()
KEPT=()
WARNINGS=()

run() {
    if [[ "${DRY_RUN}" == true ]]; then
        echo "   [dry-run] $*"
    else
        "$@"
    fi
}

# ---------------------------------------------------------------- models dir
MODELS_DIR="${DEFAULT_MODELS_DIR}"
_env_found=false
_env_unreadable=false
for _env_file in "${DATA_DIR}/node-stack/.env" "${DATA_DIR}/stack/.env" "${DATA_DIR}"/*/.env; do
    [[ -e "${_env_file}" ]] || continue
    if [[ -r "${_env_file}" ]]; then
        _env_found=true
        env_models="$(sed -n 's/^HOST_MODELS_DIR=//p' "${_env_file}" | tail -n1)"
        env_models="${env_models%\"}"; env_models="${env_models#\"}"
        env_models="${env_models%\'}"; env_models="${env_models#\'}"
        if [[ -n "${env_models}" ]]; then
            MODELS_DIR="${env_models}"
            break
        fi
    else
        _env_unreadable=true
    fi
done
if [[ "${_env_found}" != true && "${_env_unreadable}" == true ]]; then
    WARNINGS+=("Could not read .env under ${DATA_DIR} (run as root to read it); assuming models in ${DEFAULT_MODELS_DIR}.")
fi
[[ "${MODELS_DIR}" != / ]] && MODELS_DIR="${MODELS_DIR%/}"

# prints why a models directory must not be deleted, or nothing when it is safe
models_dir_refusal() {
    local dir="$1" d resolved
    if [[ "${dir}" != /* ]]; then
        echo "it is not an absolute path"; return 0
    fi
    if [[ "/${dir}/" == *"/../"* || "/${dir}/" == *"/./"* ]]; then
        echo "it contains . or .."; return 0
    fi
    resolved="$(realpath -m -- "${dir}" 2>/dev/null || echo "${dir}")"
    for d in "${dir}" "${resolved}"; do
        d="${d%/}"
        case "${d}" in
            ""|/|/home|/root|/var|/var/lib|/opt)
                echo "'${dir}' is a system or home folder"; return 0 ;;
            /home/*)
                [[ "${d#/home/}" != */* ]] && { echo "'${d}' is a home folder"; return 0; } ;;
            /usr*|/etc*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*)
                echo "'${d}' is inside a system folder"; return 0 ;;
        esac
        if [[ ! "${d}" =~ ^/[^/]+/.+ ]]; then
            echo "'${d}' is too close to /"; return 0
        fi
    done
    return 1
}

# the data dir is removed as a whole: never a system folder, and at least two segments deep
data_dir_refusal() {
    local d="${DATA_DIR}"
    if [[ "${d}" != /* || "/${d}/" == *"/../"* || "/${d}/" == *"/./"* ]]; then
        echo "it must be an absolute path without . or .."; return 0
    fi
    d="$(realpath -m -- "${d}" 2>/dev/null || echo "${d}")"
    case "${d}" in
        /|/home|/root|/var|/var/lib|/opt|/usr*|/etc*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*)
            echo "'${d}' is a system folder"; return 0 ;;
    esac
    if [[ ! "${d}" =~ ^/[^/]+/.+ ]]; then
        echo "'${d}' is too close to /"; return 0
    fi
    return 1
}

if refusal="$(data_dir_refusal)"; [[ -n "${refusal}" ]]; then
    echo "Refusing to use the agent data directory '${DATA_DIR}': ${refusal}. Nothing was changed." >&2
    exit 1
fi

if [[ "${PURGE_MODELS}" == true ]]; then
    refusal="$(models_dir_refusal "${MODELS_DIR}" || true)"
    if [[ -n "${refusal}" ]]; then
        echo "Refusing to delete the models directory '${MODELS_DIR}': ${refusal}. Nothing was changed." >&2
        exit 1
    fi
fi

# ---------------------------------------------------------------- interactive confirmation
TTY_IN=""
if [[ "${DRY_RUN}" != true && "${ASSUME_YES}" != true ]]; then
    if [[ -t 0 ]]; then
        TTY_IN="/dev/stdin"
    elif [[ -r /dev/tty && -w /dev/tty ]] && (exec </dev/tty) 2>/dev/null; then
        TTY_IN="/dev/tty"
    fi
fi

if [[ -n "${TTY_IN}" ]]; then
    msg confirm_header
    echo "  - systemd service ${SERVICE_NAME}"
    echo "  - ${AGENT_BIN} and ${UNINSTALL_BIN}"
    echo "  - ${DATA_DIR}"
    echo "  - all Rückgrat containers (Hub, Node, Caddy, SMB, Cloudflared, LLM, contact sandboxes)"
    if [[ "${KEEP_DATA}" != true ]]; then
        echo "  - all Rückgrat Docker volumes (Hub DB, users, chats, files, Caddy certs, contact files & backups) and locally built images"
    fi
    if [[ "${PURGE_MODELS}" == true ]]; then
        echo "  - downloaded models in ${MODELS_DIR}"
    fi
    msg confirm_kept_header
    if [[ "${PURGE_MODELS}" != true ]]; then
        echo "  - downloaded models in ${MODELS_DIR}"
    fi
    if [[ "${KEEP_DATA}" == true ]]; then
        echo "  - Rückgrat Docker data volumes and locally built images"
    fi
    echo "  - Docker (and gVisor, if installed)"
    echo ""
    if [[ "${KEEP_DATA}" == true ]]; then
        msg_inline confirm_prompt_keep_data
        IFS= read -r _reply < "${TTY_IN}" || _reply="n"
        case "${_reply}" in
            ""|y|Y) ;;
            *) msg aborted; exit 0 ;;
        esac
    else
        if [[ "${PURGE_MODELS}" == true ]]; then
            msg_inline confirm_prompt_purge_models
        else
            msg_inline confirm_prompt_default
        fi
        IFS= read -r _reply < "${TTY_IN}" || _reply="n"
        case "${_reply}" in
            ""|y|Y) ;;
            k|K) KEEP_DATA=true ;;
            *) msg aborted; exit 0 ;;
        esac
    fi
fi

[[ "${DRY_RUN}" == true ]] && msg dry_run_notice

# ---------------------------------------------------------------- systemd
service_present=false
if [[ -e "${SERVICE_FILE}" ]]; then
    service_present=true
elif command -v systemctl >/dev/null 2>&1 && systemctl cat "${SERVICE_NAME}.service" >/dev/null 2>&1; then
    service_present=true
fi
if [[ "${service_present}" == true ]]; then
    msg stopping_service "${SERVICE_NAME}"
    if command -v systemctl >/dev/null 2>&1; then
        run systemctl stop "${SERVICE_NAME}" || true
        run systemctl disable "${SERVICE_NAME}" || true
    fi
    if [[ -e "${SERVICE_FILE}" ]]; then
        run rm -f "${SERVICE_FILE}"
    fi
    if command -v systemctl >/dev/null 2>&1; then
        run systemctl daemon-reload || true
    fi
    REMOVED+=("systemd service ${SERVICE_NAME}")
else
    msg service_missing "${SERVICE_NAME}"
fi

# ---------------------------------------------------------------- docker
HAVE_DOCKER=false
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    HAVE_DOCKER=true
fi

FOUND_PROJECTS=()
add_project() {
    local p="$1" existing
    [[ -z "${p}" ]] && return
    for existing in "${FOUND_PROJECTS[@]}"; do
        [[ "${existing}" == "${p}" ]] && return
    done
    FOUND_PROJECTS+=("${p}")
}

if [[ "${HAVE_DOCKER}" == true ]]; then
    # 1. Run docker compose down on every compose.yml under DATA_DIR (stack, node-stack, legacy)
    if docker compose version >/dev/null 2>&1; then
        while IFS= read -r compose_file; do
            [[ -f "${compose_file}" ]] || continue
            proj_dir="$(dirname "${compose_file}")"
            # stack.prev / stack.staging are copies of the stack folder, not projects of their own:
            # compose would use their folder name as project and miss the real "stack" project.
            case "$(basename "${proj_dir}")" in
                *.prev|*.staging) continue ;;
            esac
            proj_name="$(basename "${proj_dir}")"
            add_project "${proj_name}"
            msg stopping_stack "${proj_name}"
            down_args=(docker compose -f "${compose_file}" down --remove-orphans)
            if [[ "${KEEP_DATA}" != true ]]; then
                down_args+=(-v --rmi local)
            fi
            run "${down_args[@]}" || WARNINGS+=("docker compose down (${proj_name}) reported an error.")
            REMOVED+=("Rückgrat stack containers (${proj_name})")
            [[ "${KEEP_DATA}" != true ]] && REMOVED+=("Docker volumes and local images (${proj_name})")
        done < <(find "${DATA_DIR}" -maxdepth 2 -name compose.yml -type f 2>/dev/null | sort || true)
    fi

    # 2. Remove any leftover Rückgrat containers (by working_dir under DATA_DIR, container name prefix, or sandbox label)
    leftover_cids=()
    while IFS=$'\t' read -r cid cname cdir cproj; do
        [[ -z "${cid}" ]] && continue
        matched=false
        if [[ -n "${cdir}" && ( "${cdir}" == "${DATA_DIR}" || "${cdir}" == "${DATA_DIR}/"* ) ]]; then
            matched=true
            [[ -n "${cproj}" ]] && add_project "${cproj}"
        elif [[ "${cname}" == rueckgrat_* || "${cname}" == rueckgrat-sandbox-* ]]; then
            matched=true
            [[ -n "${cproj}" ]] && add_project "${cproj}"
        fi
        if [[ "${matched}" == true ]]; then
            leftover_cids+=("${cid}")
        fi
    done < <(docker ps -a --format '{{.ID}}\t{{.Names}}\t{{.Label "com.docker.compose.project.working_dir"}}\t{{.Label "com.docker.compose.project"}}' 2>/dev/null || true)

    while IFS= read -r cid; do
        [[ -z "${cid}" ]] && continue
        seen=false
        for existing in "${leftover_cids[@]}"; do
            [[ "${existing}" == "${cid}" ]] && { seen=true; break; }
        done
        [[ "${seen}" == false ]] && leftover_cids+=("${cid}")
    done < <(docker ps -aq --filter "label=${SANDBOX_LABEL}" 2>/dev/null || true)

    if [[ ${#leftover_cids[@]} -gt 0 ]]; then
        echo "==> Removing leftover Rückgrat and contact sandbox containers..."
        run docker rm -f "${leftover_cids[@]}" || WARNINGS+=("Could not remove all leftover Rückgrat containers.")
        REMOVED+=("leftover Rückgrat / contact sandbox containers")
    fi

    # 3. Remove Docker volumes and locally built Rückgrat images (default unless --keep-data)
    if [[ "${KEEP_DATA}" != true ]]; then
        vols_to_remove=()
        add_vol() {
            local v="$1" existing
            [[ -z "${v}" ]] && return
            for existing in "${vols_to_remove[@]}"; do
                [[ "${existing}" == "${v}" ]] && return
            done
            vols_to_remove+=("${v}")
        }

        # Volumes from any compose project discovered under DATA_DIR
        for proj in "${FOUND_PROJECTS[@]}"; do
            while IFS= read -r v; do add_vol "${v}"; done < <(docker volume ls -q --filter "label=com.docker.compose.project=${proj}" 2>/dev/null || true)
        done

        # Standard Rückgrat stack & node-stack volumes (even if DATA_DIR was already deleted) and contact file/backup volumes
        while IFS= read -r v; do
            [[ -z "${v}" ]] && continue
            case "${v}" in
                stack_hub_db|stack_hub_files|stack_hub_images|stack_hub_voices|stack_hub_smb|stack_caddy_data|stack_caddy_config|stack_node_images|stack_node_voices|\
                node-stack_hub_db|node-stack_hub_files|node-stack_hub_images|node-stack_hub_voices|node-stack_hub_smb|node-stack_caddy_data|node-stack_caddy_config|node-stack_node_images|node-stack_node_voices|\
                rueckgrat-files-contact-*|rueckgrat-backup-contact-*)
                    add_vol "${v}" ;;
            esac
        done < <(docker volume ls -q 2>/dev/null || true)

        while IFS= read -r v; do add_vol "${v}"; done < <(docker volume ls -q --filter "label=${SANDBOX_LABEL}" 2>/dev/null || true)
        while IFS= read -r v; do add_vol "${v}"; done < <(docker volume ls -q --filter "label=${SANDBOX_LABEL}=backup" 2>/dev/null || true)

        if [[ ${#vols_to_remove[@]} -gt 0 ]]; then
            echo "==> Removing Rückgrat Docker volumes (${#vols_to_remove[@]})..."
            run docker volume rm "${vols_to_remove[@]}" || WARNINGS+=("Could not remove all Rückgrat Docker volumes.")
            REMOVED+=("Rückgrat Docker volumes (${#vols_to_remove[@]})")
        fi

        # Locally built Rückgrat images
        add_project "stack"
        add_project "node-stack"
        imgs_to_remove=()
        for proj in "${FOUND_PROJECTS[@]}"; do
            for svc in hub node smb; do
                img="${proj}-${svc}"
                if docker image inspect "${img}" >/dev/null 2>&1; then
                    imgs_to_remove+=("${img}")
                fi
            done
        done
        if docker image inspect "${SANDBOX_IMAGE}" >/dev/null 2>&1; then
            imgs_to_remove+=("${SANDBOX_IMAGE}")
        fi
        if [[ ${#imgs_to_remove[@]} -gt 0 ]]; then
            echo "==> Removing locally built Rückgrat images..."
            run docker rmi "${imgs_to_remove[@]}" || WARNINGS+=("Could not remove all locally built Rückgrat images (some may still be in use).")
            REMOVED+=("locally built Rückgrat images")
        fi
    fi
elif command -v docker >/dev/null 2>&1; then
    WARNINGS+=("Docker is installed but not reachable; Rückgrat containers and volumes were not touched.")
else
    echo "==> Docker not installed, skipping containers."
fi

# ---------------------------------------------------------------- files
if [[ -e "${UNINSTALL_BIN}" || -L "${UNINSTALL_BIN}" ]]; then
    msg removing_path "${UNINSTALL_BIN}"
    run rm -f "${UNINSTALL_BIN}"
    REMOVED+=("${UNINSTALL_BIN}")
fi
if [[ -e "${AGENT_BIN}" || -L "${AGENT_BIN}" ]]; then
    msg removing_path "${AGENT_BIN}"
    run rm -f "${AGENT_BIN}" "${AGENT_BIN}.bak"
    REMOVED+=("${AGENT_BIN}")
fi
if [[ -d "${DATA_DIR}" ]]; then
    msg removing_path "${DATA_DIR}"
    run rm -rf -- "${DATA_DIR}"
    REMOVED+=("${DATA_DIR}")
fi

if [[ "${PURGE_MODELS}" == true ]]; then
    if [[ -d "${MODELS_DIR}" ]]; then
        echo "==> Removing models in ${MODELS_DIR}..."
        run rm -rf -- "${MODELS_DIR}"
        REMOVED+=("models in ${MODELS_DIR}")
    else
        echo "==> Models directory ${MODELS_DIR} not found, skipping."
    fi
else
    KEPT+=("downloaded models in ${MODELS_DIR}")
fi

if [[ "${KEEP_DATA}" == true ]]; then
    KEPT+=("Rückgrat Docker data volumes (Hub DB, Caddy certs, files, contact files & backups)")
    KEPT+=("locally built Rückgrat Docker images")
fi
KEPT+=("Docker itself")

echo ""
if [[ "${DRY_RUN}" == true ]]; then
    msg done_dry_run
else
    msg done_removed
fi
if [[ ${#REMOVED[@]} -eq 0 ]]; then
    msg nothing_removed
else
    for item in "${REMOVED[@]}"; do echo "  - ${item}"; done
fi
msg kept_header
for item in "${KEPT[@]}"; do echo "  - ${item}"; done
if [[ ${#WARNINGS[@]} -gt 0 ]]; then
    for item in "${WARNINGS[@]}"; do echo "Warning: ${item}"; done
fi
exit 0
}
