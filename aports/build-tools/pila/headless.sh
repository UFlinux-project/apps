#!/bin/sh
# Source only in a disposable, private XDG_RUNTIME_DIR. The caller reaps $compositor.
pila_headless_start() {
    : "${XDG_RUNTIME_DIR:?}"
    export XDG_STATE_HOME="$XDG_RUNTIME_DIR/state"
    unset UFLINUX_RDS_SESSION
    export PILA_HEADLESS_DEVICE=software LP_NUM_THREADS="${LP_NUM_THREADS:-2}"
    export XDG_CURRENT_DESKTOP=pila XDG_SESSION_TYPE=wayland
    unset WAYLAND_DISPLAY DISPLAY WAYLAND_SOCKET PILA_SOCKET
    # BusyBox ash supports function-local variables.
    # shellcheck disable=SC3043
    local config="${1:-$XDG_RUNTIME_DIR/pila.toml}" log="${2:-$XDG_RUNTIME_DIR/pila.log}" n socket
    if [ -z "${1:-}" ]; then
        unset UFLINUX_PILA_DEFAULTS
        printf '%s\n' 'autostart=[]' 'tool-configs=false' 'mod="super"' \
            '[xwayland]' 'enabled=false' '[animations]' 'enabled=false' '[shadow]' 'enabled=false' >"$config"
    fi
    pila --backend headless --headless-outputs HEADLESS-1:1920x1080@60 --config "$config" --command : >"$log" 2>&1 &
    compositor=$!
    n=0
    while kill -0 "$compositor" 2>/dev/null && [ "$n" -lt 600 ]; do
        for socket in "$XDG_RUNTIME_DIR"/wayland-*.control; do
            [ -S "$socket" ] && [ -S "${socket%.control}" ] || continue
            WAYLAND_DISPLAY=${socket##*/}
            WAYLAND_DISPLAY=${WAYLAND_DISPLAY%.control}
            export WAYLAND_DISPLAY UFLINUX_COMPOSITOR_PID="$compositor"
            export PILA_SOCKET="$XDG_RUNTIME_DIR/pila-$WAYLAND_DISPLAY.sock"
            return 0
        done
        n=$((n + 1))
        sleep .1
    done
    cat "$log" >&2
    return 1
}
