#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"

# macOS：若未显式设置代理环境变量，自动继承系统 HTTP/HTTPS 代理，
# 避免 curl_cffi/httpx 在无代理 shell 中直连超时或断连，并始终保护本机回环流量不走代理。
if [ "$(uname -s)" = "Darwin" ] && [ -z "${HTTP_PROXY:-}" ] && [ -z "${HTTPS_PROXY:-}" ] && [ -z "${http_proxy:-}" ] && [ -z "${https_proxy:-}" ] && command -v scutil >/dev/null 2>&1; then
    _proxy_info="$(scutil --proxy 2>/dev/null || true)"
    _http_en="$(printf '%s\n' "$_proxy_info" | awk '/^[[:space:]]*HTTPEnable[[:space:]]*:/ {print $3; exit}')"
    _http_host="$(printf '%s\n' "$_proxy_info" | awk '/^[[:space:]]*HTTPProxy[[:space:]]*:/ {print $3; exit}')"
    _http_port="$(printf '%s\n' "$_proxy_info" | awk '/^[[:space:]]*HTTPPort[[:space:]]*:/ {print $3; exit}')"
    _https_en="$(printf '%s\n' "$_proxy_info" | awk '/^[[:space:]]*HTTPSEnable[[:space:]]*:/ {print $3; exit}')"
    _https_host="$(printf '%s\n' "$_proxy_info" | awk '/^[[:space:]]*HTTPSProxy[[:space:]]*:/ {print $3; exit}')"
    _https_port="$(printf '%s\n' "$_proxy_info" | awk '/^[[:space:]]*HTTPSPort[[:space:]]*:/ {print $3; exit}')"
    if [ "$_http_en" = "1" ] && [ -n "$_http_host" ] && [ -n "$_http_port" ]; then
        export HTTP_PROXY="http://${_http_host}:${_http_port}"
        export http_proxy="$HTTP_PROXY"
    fi
    if [ "$_https_en" = "1" ] && [ -n "$_https_host" ] && [ -n "$_https_port" ]; then
        export HTTPS_PROXY="http://${_https_host}:${_https_port}"
        export https_proxy="$HTTPS_PROXY"
    elif [ -n "${HTTP_PROXY:-}" ]; then
        export HTTPS_PROXY="$HTTP_PROXY"
        export https_proxy="$HTTP_PROXY"
    fi
    if [ -n "${HTTP_PROXY:-}" ] || [ -n "${HTTPS_PROXY:-}" ]; then
        _merged_no_proxy="${NO_PROXY:-${no_proxy:-}}"
        for _loop in 127.0.0.1 localhost ::1; do
            case ",${_merged_no_proxy}," in
                *",${_loop},"*) ;;
                *)
                    if [ -n "${_merged_no_proxy}" ]; then
                        _merged_no_proxy="${_merged_no_proxy},${_loop}"
                    else
                        _merged_no_proxy="${_loop}"
                    fi
                    ;;
            esac
        done
        export NO_PROXY="${_merged_no_proxy}"
        export no_proxy="${_merged_no_proxy}"
    fi
fi

if command -v python3 >/dev/null 2>&1; then
    exec python3 creatorhub.py "$@"
fi

if command -v python >/dev/null 2>&1; then
    exec python creatorhub.py "$@"
fi

if [ -x ".venv/bin/python" ]; then
    exec .venv/bin/python creatorhub.py "$@"
fi

echo "[CreatorHub] 需要先安装 Python 3.10+。" >&2
exit 1
