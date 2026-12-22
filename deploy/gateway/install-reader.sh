#!/bin/sh
# Run with sudo on the existing HTTPS gateway after copying this directory there.
set -eu
cd "$(dirname "$0")"
root=/opt/industrial-intel
conf=$root/nginx-public.conf
backup=$root/nginx-public.before-reader.conf
container=industrial-intel-https
reload() {
    docker exec "$container" nginx -t && docker exec "$container" nginx -s reload
}
case "${1:-}" in
    stage)
        test -r reader_search.py || { echo "部署目录缺少 reader_search.py" >&2; exit 1; }
        if ! getent passwd intel-reader >/dev/null; then
            useradd --system --user-group --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin intel-reader
        fi
        install -o root -g root -m 0644 reader_search.py "$root/reader_search.py"
        install -o root -g root -m 0644 reader_replica.py "$root/reader_replica.py"
        install -o root -g root -m 0644 industrial-intel-reader*.service industrial-intel-reader-refresh.timer /etc/systemd/system/
        systemctl daemon-reload
        systemctl enable industrial-intel-reader.service industrial-intel-reader-refresh.timer
        systemctl restart industrial-intel-reader.service
        ;;
    activate)
        systemctl start industrial-intel-reader-refresh.service
        curl --fail --silent --show-error --max-time 5 http://127.0.0.1:18772/api/reader/overview >/dev/null
        if ! cmp -s "$conf" nginx-public.conf; then
            # A previously configured origin is the rollback target. Preserve local customizations.
            if [ -f "$backup" ]; then
                cmp -s "$conf" "$backup" || { echo "网关配置有其他修改" >&2; exit 1; }
            else
                printf '%s  %s\n' 97c8d5ce8da7b12ac44095032b41aa16d6092f55b1dc3578015f36e8f66caebc "$conf" | sha256sum -c -
                cp -p "$conf" "$backup"
            fi
            # The container bind-mount refers to the original inode.
            cat nginx-public.conf > "$conf"
            if ! reload; then
                cat "$backup" > "$conf"
                reload
                exit 1
            fi
        fi
        systemctl start industrial-intel-reader-refresh.timer
        ;;
    rollback)
        test -s "$backup"
        cmp -s "$conf" nginx-public.conf || { echo "当前运行配置与本版本不符" >&2; exit 1; }
        cat "$backup" > "$conf"
        reload
        systemctl disable --now industrial-intel-reader-refresh.timer industrial-intel-reader.service
        ;;
    *)
        echo "Usage: $0 stage|activate|rollback" >&2
        exit 2
        ;;
esac
