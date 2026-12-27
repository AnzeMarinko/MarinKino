#!/usr/bin/env bash
# Encrypt private data; retain ordinary project files on the existing Drive mirror.
set -Eeuo pipefail
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
config=/etc/marinkino-security/rclone.conf
dry_run=false
while (($#)); do
    case "$1" in
        --project) project=$2; shift 2 ;;
        --config) config=$2; shift 2 ;;
        --dry-run) dry_run=true; shift ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done
[[ $EUID == 0 ]] || { echo 'Run with sudo so certificates and private data can be read.' >&2; exit 2; }
project=$(realpath -- "$project")
[[ -f "$project/.env" && -f "$project/scripts/rclone/rclone-ignore.txt" && -s "$project/scripts/rclone/rclone-sensitive.txt" && -s "$config" ]] || {
    echo 'Project .env, both rclone filters and configured rclone.conf are required.' >&2; exit 2;
}
config=$(realpath -- "$config")
case "$config" in
    "$project"/*) echo 'Keep the decryption config outside the backup source.' >&2; exit 2 ;;
esac
command -v rclone >/dev/null || { echo 'Install rclone first.' >&2; exit 2; }
helper_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
helper="$helper_dir/secure_backup.py"
[[ -f "$helper" ]] || helper="$helper_dir/../secure_backup.py"
[[ -f "$helper" ]] || { echo 'Encrypted backup validator is missing; run setup.sh.' >&2; exit 2; }
# Environment overrides must never bypass the validated crypt configuration.
for variable in ${!RCLONE_*}; do unset "$variable"; done
cache=/var/cache/marinkino-rclone
logs="$project/cache/logs/rclone"
install -d -m 700 "$cache" "$logs"
exec 9>"$cache/sync.lock"
flock -n 9 || { echo 'Rclone backup already running'; exit 0; }
stamp=$(date -u +%Y-%m-%d_%H-%M-%S)
log="$logs/rclone_sync_$stamp.log"
printf 'Dnevnik: %s\n' "$log"
exec >>"$log" 2>&1
redis_stage=''
config_snapshot=''
filter_stage=''
finish() {
    result=$?
    trap - EXIT
    if [[ -n "$redis_stage" ]]; then rm -rf -- "$redis_stage"; fi
    if [[ -n "$config_snapshot" ]]; then rm -f -- "$config_snapshot"; fi
    if [[ -n "$filter_stage" ]]; then rm -rf -- "$filter_stage"; fi
    printf '[%s] Rclone finished; exit=%s\n' "$(date -Is)" "$result"
    exit "$result"
}
trap finish EXIT
printf '[%s] Rclone started\n' "$(date -Is)"
config_snapshot=$(mktemp "$cache/rclone.XXXXXXXX.conf")
python3 "$helper" snapshot --config "$config" --output "$config_snapshot"
config="$config_snapshot"
# One manifest selects encrypted files and excludes the SAME files from plaintext.
# Use ordered filter rules instead of mixing include/exclude flags.
filter_stage=$(mktemp -d "$cache/filters.XXXXXXXX")
private_filter="$filter_stage/private.filter"
ordinary_filter="$filter_stage/ordinary.filter"
while IFS= read -r pattern || [[ -n "$pattern" ]]; do
    case "$pattern" in ''|'#'*) continue ;; esac
    printf -- '- %s\n' "$pattern" >>"$private_filter"
    printf -- '- %s\n' "$pattern" >>"$ordinary_filter"
done < "$project/scripts/rclone/rclone-ignore.txt"
while IFS= read -r pattern || [[ -n "$pattern" ]]; do
    case "$pattern" in ''|'#'*) continue ;; esac
    printf -- '+ %s\n' "$pattern" >>"$private_filter"
    printf -- '- %s\n' "$pattern" >>"$ordinary_filter"
done < "$project/scripts/rclone/rclone-sensitive.txt"
printf -- '- **\n' >>"$private_filter"
printf -- '+ **\n' >>"$ordinary_filter"
remote=marinkino_secure
common=(--config "$config" --cache-dir "$cache" --log-file "$log"
    --log-level NOTICE --stats 5m --stats-one-line --stats-log-level NOTICE
    --checkers 4 --transfers 2 --drive-chunk-size 32M --ask-password=false "--dry-run=$dry_run")
archives="/var/backups/marinkino"
check_sources() {
    python3 "$helper" check-sources --project "$project" --archives "$archives"
}
check_sources
# Stage the mandatory Redis snapshot before uploading anything. A preview
# checks availability without issuing SAVE or copying a live database.
if ! running=$(docker inspect --format '{{.State.Running}}' marinkino-redis) || [[ "$running" != true ]]; then
    echo 'Backup stopped. Main Redis is unavailable.'
    exit 1
fi
if [[ "$dry_run" == false ]]; then
    redis_stage=$(mktemp -d "$cache/redis.XXXXXXXX")
    timeout 60 docker exec marinkino-redis redis-cli -e SAVE
    docker cp marinkino-redis:/data/dump.rdb "$redis_stage/redis.rdb"
    if [[ ! -s "$redis_stage/redis.rdb" || -L "$redis_stage/redis.rdb" ]]; then
        echo 'Backup stopped. Missing Redis snapshot.'
        exit 1
    fi
fi
# Publish dated copies first and retain older remote versions.
rclone copy "$archives" "$remote:archives" --include '*.tar.age' "${common[@]}"
if [[ "$dry_run" == false ]]; then
    rclone copyto "$redis_stage/redis.rdb" "$remote:redis/$stamp.rdb" "${common[@]}"
    rm -rf -- "$redis_stage"
    redis_stage=''
fi
# Preserve replaced/deleted destination files outside the mirror itself.
# --links stores certificate symlinks without following them.
check_sources
rclone sync "$project" "$remote:project" \
    --filter-from "$private_filter" \
    --links --backup-dir "$remote:history/$stamp" \
    --max-delete 500 --modify-window 5s "${common[@]}"
# Excluded private files already present in the old mirror/history are NOT deleted.
# Keep existing excluded objects and history in place per owner policy.
check_sources
rclone sync "$project" 'gdrive:MarinKino' \
    --filter-from "$ordinary_filter" \
    --links --backup-dir "gdrive:MarinKino-history/$stamp" \
    --max-delete 500 --modify-window 5s "${common[@]}"
find "$logs" -maxdepth 1 -type f -name 'rclone_sync_*.log' -mtime +14 -delete
