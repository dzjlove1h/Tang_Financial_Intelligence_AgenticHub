#!/bin/sh
# Use the same locally approved public trust anchor for urllib and headless Chromium.
set -eu
if [ -n "${DP_FLASH_CA_FILE:-}" ]; then
    umask 077
    bundle="$(mktemp)"
    cat /etc/ssl/certs/ca-certificates.crt "$DP_FLASH_CA_FILE" > "$bundle"
    export SSL_CERT_FILE="$bundle"
    for path in "$HOME/.pki/nssdb" "$HOME/.local/share/pki/nssdb"; do
        mkdir -p "$path"
        if [ ! -f "$path/cert9.db" ]; then
            certutil -N -d "sql:$path" --empty-password
        fi
        if certutil -L -d "sql:$path" -n local-flash-ca >/dev/null 2>&1; then
            certutil -D -d "sql:$path" -n local-flash-ca
        fi
        certutil -A -d "sql:$path" -n local-flash-ca -t 'C,,' -i "$DP_FLASH_CA_FILE"
    done
fi
exec python -m app.flash.worker "$@"
