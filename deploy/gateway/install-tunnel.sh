#!/usr/bin/env bash
set -eu
# Run on the cloud gateway as root, with the dedicated tunnel public key file.
key_file=${1:?Provide the tunnel public key file}
account=intel-tunnel
getent passwd "$account" >/dev/null || useradd --system --create-home --shell /usr/sbin/nologin "$account"
install -d -m 700 -o "$account" -g "$account" /home/"$account"/.ssh
key=$(cat "$key_file")
case "$key" in ssh-ed25519\ *) ;; *) echo 'Expected an Ed25519 public key' >&2; exit 1;; esac
printf 'restrict,port-forwarding,permitlisten="127.0.0.1:18769" %s\n' "$key" > /home/"$account"/.ssh/authorized_keys
chown "$account:$account" /home/"$account"/.ssh/authorized_keys
chmod 600 /home/"$account"/.ssh/authorized_keys
cat > /etc/ssh/sshd_config.d/60-industrial-intel-tunnel.conf <<'CONFIG'
Match User intel-tunnel
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    AllowTcpForwarding remote
    GatewayPorts no
    PermitListen 127.0.0.1:18769
    PermitOpen none
    PermitTTY no
    X11Forwarding no
    AllowAgentForwarding no
    MaxSessions 0
Match all
CONFIG
sshd -t
systemctl reload ssh
