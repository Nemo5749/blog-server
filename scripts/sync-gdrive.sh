#!/usr/bin/env bash
# Configure a Drive remote with rclone config as the user running this script.
set -euo pipefail
usage() { echo "Usage: $0 {assets|backup} [--dry-run]" >&2; exit 2; }
(( $# >= 1 && $# <= 2 )) || usage
flags=()
if (( $# == 2 )); then
    [[ $2 == --dry-run ]] || usage
    flags+=(--dry-run)
fi
case "$1" in
    assets)
        src=${GDRIVE_ASSETS_REMOTE:?Set the Drive remote and source folder}
        dest=${LOCAL_ASSETS_DIR:?Set the local draft/media staging folder}
        ;;
    backup)
        src=${LOCAL_BACKUP_DIR:?Set the local folder containing prepared backups}
        [[ -d $src ]] || { echo "Backup source directory does not exist." >&2; exit 1; }
        dest=${GDRIVE_BACKUP_REMOTE:?Set the Drive remote and backup folder}
        ;;
    *) usage ;;
esac
# copy transfers changed files and preserves destination-only files.
exec rclone copy --transfers 1 --checkers 2 ${flags[@]+"${flags[@]}"} -- "$src" "$dest"
