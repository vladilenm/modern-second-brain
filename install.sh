#!/bin/sh
# Установка второго мозга одной командой:
#   curl -fsSL https://raw.githubusercontent.com/vladilenm/modern-second-brain/main/install.sh | sh
# Повторный запуск обновляет код; данные (data/, config.json, inbox/) не трогаются.
# Из распакованной папки с кодом (архив, своя копия): sh install.sh — ставит эту папку на месте, без скачивания.
# В конце собирает значок BrainBar и открывает в браузере экран «Настройка».
# BRAIN_HOME — куда ставить (~/brain), BRAIN_REF — ветка (main), BRAIN_NO_SETUP=1 — без значка и браузера.
set -eu

main() {

    REPO="${BRAIN_REPO:-https://github.com/vladilenm/modern-second-brain.git}"
    REF="${BRAIN_REF:-main}"
    TARGET="${BRAIN_HOME:-$HOME/brain}"
    BIN_DIR="${BRAIN_BIN_DIR:-$HOME/.local/bin}"
    # Запущен файлом из папки проекта, и место установки не задано — ставим эту папку на месте.
    # Через curl | sh пути к файлу нет ($0 — это sh), поэтому там всегда скачивание.
    LOCAL=""
    SELF="$0"
    while [ -L "$SELF" ]; do  # запущен через ссылку — идём до настоящего файла, как bin/brain
        LINK="$(readlink "$SELF")"
        case "$LINK" in
            /*) SELF="$LINK" ;;
            *) SELF="$(dirname "$SELF")/$LINK" ;;
        esac
    done
    case "$SELF" in
        */install.sh|install.sh)
            SELF_DIR="$(CDPATH='' cd -- "$(dirname "$SELF")" && pwd)"
            if [ -z "${BRAIN_HOME:-}" ] && [ -f "$SELF_DIR/brain/cli.py" ]; then
                LOCAL=1
                TARGET="$SELF_DIR"
            fi ;;
    esac

    say() { printf '%s\n' "$*"; }
    fail() { printf 'Ошибка: %s\n' "$*" >&2; exit 1; }
    # Скрипт приходит через pipe, поэтому вопросы задаём через /dev/tty.
    tty_ok() { [ -z "${BRAIN_NO_TTY:-}" ] && (: </dev/tty) 2>/dev/null; }
    ask_yes() {
        tty_ok || return 1
        printf '%s [Д/н] ' "$1" >/dev/tty
        read -r answer </dev/tty || answer=""
        case "$answer" in
            н*|Н*|n*|N*) return 1 ;;
            *) return 0 ;;
        esac
    }

    [ "$(uname -s)" = "Darwin" ] || fail "пока поддерживается только macOS"
    xcode-select -p >/dev/null 2>&1 || fail "нужны Command Line Tools: выполни xcode-select --install, дождись установки и запусти эту команду снова"
    /usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || fail "нужен Python 3.9 или новее в /usr/bin/python3 (идёт с Command Line Tools)"

    # Настоящий путь (без ссылок) и без учёта регистра: диск Mac не различает ~/Downloads и ~/downloads.
    real() {
        if [ -d "$1" ]; then (CDPATH='' cd -- "$1" && pwd -P)
        else printf '%s/%s\n' "$(real "$(dirname "$1")")" "$(basename "$1")"; fi  # папки ещё нет — от родителя
    }
    lower() { tr '[:upper:]' '[:lower:]'; }
    H="$(real "$HOME" | lower)"
    WHERE="$(real "$TARGET" | lower)"
    case "$WHERE" in
        "$H/documents"|"$H/documents/"*|"$H/desktop"|"$H/desktop/"*|"$H/downloads"|"$H/downloads/"*)
            if [ -n "$LOCAL" ]; then
                fail "папка лежит в Документах, на Рабочем столе или в Загрузках: macOS не пускает туда фоновую синхронизацию. Перенеси её, например в ~/brain, и запусти install.sh снова"
            fi
            fail "не ставь в Документы, Рабочий стол или Загрузки: macOS не пускает туда фоновую синхронизацию. Например: BRAIN_HOME=\$HOME/brain" ;;
    esac

    if [ -n "$LOCAL" ]; then
        say "Ставлю из этой папки: $TARGET"
        chmod +x "$TARGET/bin/brain" "$TARGET/menubar/build.sh" 2>/dev/null || true  # архив мог потерять права на запуск
    elif [ -d "$TARGET/.git" ] && [ -f "$TARGET/brain/cli.py" ]; then
        say "Обновляю $TARGET"
        git -C "$TARGET" pull --ff-only --quiet
    elif [ -e "$TARGET" ]; then
        fail "$TARGET уже есть и это не второй мозг — выбери другую папку: BRAIN_HOME=\$HOME/другая-папка"
    else
        say "Скачиваю в $TARGET"
        PARENT="$(dirname "$TARGET")"
        mkdir -p "$PARENT"
        TMP="$(mktemp -d "$PARENT/.brain-install.XXXXXX")"
        trap 'rm -rf "$TMP"' EXIT
        git clone --quiet --depth 1 --branch "$REF" "$REPO" "$TMP/brain"
        mv "$TMP/brain" "$TARGET"
        rmdir "$TMP"
        trap - EXIT
    fi

    mkdir -p "$BIN_DIR"
    ln -sf "$TARGET/bin/brain" "$BIN_DIR/brain"
    case ":$PATH:" in
        *":$BIN_DIR:"*) ;;
        *)
            LINE="export PATH=\"$BIN_DIR:\$PATH\""
            if ask_yes "Добавить $BIN_DIR в PATH (строка в ~/.zprofile), чтобы команда brain работала из любой папки?"; then
                printf '\n# второй мозг: команда brain\n%s\n' "$LINE" >>"$HOME/.zprofile"
                say "Добавлено. В новых окнах терминала команда brain доступна."
            else
                say "Чтобы команда brain работала из любой папки, добавь в ~/.zprofile строку:"
                say "  $LINE"
            fi ;;
    esac

    say "Установлено: $TARGET"
    if [ -n "${BRAIN_NO_SETUP:-}" ]; then
        say "Дальше: $TARGET/bin/brain serve --open — откроет настройку в браузере"
        exit 0
    fi

    # Значок в строке меню: из него панель открывается потом («Открыть базу»). Не собрался — установка идёт дальше.
    APP="$HOME/Applications/BrainBar.app"
    say "Собираю значок в строке меню (около минуты)…"
    if "$TARGET/menubar/build.sh" >/dev/null 2>&1; then
        [ -d "$APP" ] && open "$APP" 2>/dev/null || true
        say "Значок в строке меню готов: «Открыть базу» открывает панель."
    else
        say "Значок собрать не получилось — панель открывается командой: brain serve --open"
    fi

    # Сервер панели — в фоне, чтобы терминал (и агент, который ставит по SETUP.md) не ждал. Дальше — в браузере.
    LOG="$HOME/Library/Logs/brain-serve.log"
    mkdir -p "$(dirname "$LOG")"
    nohup "$TARGET/bin/brain" serve --open >>"$LOG" 2>&1 &
    say "Открываю настройку в браузере. Если не открылась: $TARGET/bin/brain serve --open"
}

main "$@"
