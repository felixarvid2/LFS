# shellcheck shell=sh
# Nix for login shells: ~/.nix-profile/bin and the default profile in PATH
# (nix finds the daemon by its socket). Installed by the nix recipe of AI-native LFS.
# Nix's file runs once per session, but /etc/profile, which sets PATH anew, can
# run again: greetd reads it, and start-cosmic starts a login shell of its own.
# Without this no program on the desktop finds nix.
case ":$PATH:" in
    *:/nix/var/nix/profiles/default/bin:*) ;;
    *) unset __ETC_PROFILE_NIX_SOURCED ;;
esac
if [ -e /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]; then
    . /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
fi
