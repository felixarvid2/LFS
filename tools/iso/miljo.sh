# shellcheck shell=bash
# Miljön för byggskripten. Läses in med `source`.
#   ISO_ARBETE   arbetskatalog på byggdatorn (minst 60 GB ledigt)
#   LFS          där avbilden monteras, som i boken
export ISO_ARBETE=${ISO_ARBETE:-$HOME/lfs-iso}
export LFS=${LFS:-/mnt/lfs}
export BOK=$ISO_ARBETE/bok/lfs/13.1 BLFS_BOK=$ISO_ARBETE/bok/blfs BLFS_DEV=$ISO_ARBETE/bok/dev LOGG=$ISO_ARBETE/logg
export KALLOR=$ISO_ARBETE/kallor
