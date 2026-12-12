# shellcheck shell=sh
# Nix for login shells: ~/.nix-profile/bin and the default profile in PATH
# (nix finds the daemon by its socket). Installed by the nix recipe of AI-native LFS.
if [ -e /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]; then
    . /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
fi
