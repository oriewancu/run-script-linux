#!/usr/bin/env bash

set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  unmountpartition.sh [--remove-fstab] <mount-point> [symlink]
  unmountpartition.sh

Unmount a mounted block device.
Run without arguments for the interactive wizard.
Use --remove-fstab to also remove this device's matching /etc/fstab entry.
EOF
}

error() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

choose_number() {
    local prompt=$1
    local maximum=$2
    local answer

    while true; do
        read -r -p "$prompt [1-$maximum]: " answer ||
            error "Input ended while waiting for a selection."
        if [[ "$answer" =~ ^[0-9]+$ ]] &&
            ((10#$answer >= 1 && 10#$answer <= maximum)); then
            choice_result=$((10#$answer))
            return
        fi
        printf 'Please enter a number from 1 to %s.\n' "$maximum" >&2
    done
}

run_wizard() {
    local mount_rows row source filesystem target answer index
    local fstab_targets
    local -a sources=() filesystems=() targets=() descriptions=()

    printf '1. Choose Mounted Partition\n'
    mount_rows=$(findmnt --list --noheadings --output SOURCE,FSTYPE,TARGET) ||
        error "Could not list mounted filesystems with findmnt."
    while IFS= read -r row; do
        [[ -n "$row" ]] || continue
        read -r source filesystem target <<< "$row"
        [[ "$source" == /dev/* && -b "$source" && "$target" == /* ]] || continue
        case "$target" in
            /|/boot|/boot/*|/etc|/etc/*|/home|/home/*|/run|/run/*|/tmp|/tmp/*|/usr|/usr/*|/var|/var/*)
                continue
                ;;
        esac
        sources+=("$source")
        filesystems+=("$filesystem")
        targets+=("$target")
        descriptions+=("$source ($filesystem) at $target")
    done <<< "$mount_rows"
    ((${#sources[@]} > 0)) || error "No mounted block-device filesystems were found."
    for index in "${!sources[@]}"; do
        printf '  %d) %s\n' "$((index + 1))" "${descriptions[$index]}"
    done
    choose_number "Select a mounted partition" "${#sources[@]}"
    source=${sources[$((choice_result - 1))]}
    filesystem=${filesystems[$((choice_result - 1))]}
    mount_point=${targets[$((choice_result - 1))]}

    printf '\n2. Symlink Access Partition (Optional)\n'
    read -r -p "Symlink path to remove (leave empty to keep it): " link_path ||
        error "Input ended while waiting for the symlink path."

    printf '\n3. Remove Auto Mount\n'
    fstab_targets=$(awk -v target="$mount_point" \
        '$1 !~ /^#/ && $2 == target { print $1 }' /etc/fstab) ||
        error "Could not inspect /etc/fstab."
    remove_fstab=0
    if [[ -n "$fstab_targets" ]]; then
        printf 'Matching /etc/fstab source(s): %s\n' "${fstab_targets//$'\n'/, }"
        read -r -p "Remove the matching /etc/fstab entry? [y/N]: " answer ||
            error "Input ended while waiting for the auto-mount choice."
        [[ "$answer" =~ ^[Yy]([Ee][Ss])?$ ]] && remove_fstab=1
    else
        printf 'No /etc/fstab entry was found for this mount point.\n'
    fi

    printf '\n4. Confirmation\n'
    printf 'Partition: %s (%s)\n' "$source" "$filesystem"
    printf 'Mount point: %s\n' "$mount_point"
    printf 'Symlink to remove: %s\n' "${link_path:-Not configured}"
    printf 'Remove auto-mount entry: %s\n' "$([[ "$remove_fstab" == 1 ]] && printf Yes || printf No)"
    read -r -p "Proceed with unmount? [y/N]: " answer ||
        error "Input ended while waiting for confirmation."
    if [[ ! "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
        printf 'Cancelled. No changes were made.\n'
        exit 0
    fi
    confirmed=1
}

remove_fstab_entry() {
    local device=$1
    local target=$2
    local uuid=$3

    sudo python3 - "$device" "$target" "$uuid" <<'PY'
import os
import stat
import sys
import tempfile
from pathlib import Path

device, target, uuid = sys.argv[1:]
fstab = Path("/etc/fstab")
original_stat = fstab.stat()
sources = {device, os.path.realpath(device)}
if uuid:
    sources.add(f"UUID={uuid}")

with fstab.open(encoding="utf-8") as file:
    lines = file.readlines()

kept = []
removed = 0
for line in lines:
    fields = line.split()
    if len(fields) >= 2 and not fields[0].startswith("#") and fields[0] in sources and fields[1] == target:
        removed += 1
    else:
        kept.append(line)

if not removed:
    raise SystemExit("No matching /etc/fstab entry was found; leaving the file unchanged.")

temporary_path = None
try:
    descriptor, temporary_name = tempfile.mkstemp(prefix=".fstab.", dir=fstab.parent)
    temporary_path = Path(temporary_name)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.writelines(kept)
        file.flush()
        os.fsync(file.fileno())
    os.chmod(temporary_path, stat.S_IMODE(original_stat.st_mode))
    os.chown(temporary_path, original_stat.st_uid, original_stat.st_gid)
    os.replace(temporary_path, fstab)
    print(f"Removed {removed} matching /etc/fstab entr{'y' if removed == 1 else 'ies'}.")
finally:
    if temporary_path is not None and temporary_path.exists():
        temporary_path.unlink()
PY
}

check_mount_is_idle() {
    local status

    command -v fuser >/dev/null 2>&1 ||
        error "fuser is required for the in-use check; install the psmisc package."

    if sudo fuser -mM "$mount_point" >/dev/null 2>&1; then
        printf 'Error: processes are using %s:\n' "$mount_point" >&2
        sudo fuser -vmM "$mount_point" >&2 ||
            error "Could not list processes using $mount_point."
        error "Unmount cancelled. Finish file transfers and close applications using this partition."
    else
        status=$?
        ((status == 1)) ||
            error "Could not check whether $mount_point is in use."
    fi
}

remove_fstab=0
confirmed=0
if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    usage
    exit 0
elif [[ "${1:-}" == "--remove-fstab" ]]; then
    remove_fstab=1
    shift
fi

if (($# == 0)); then
    run_wizard
elif (($# == 1 || $# == 2)); then
    mount_point=$1
    link_path=${2:-}
else
    usage >&2
    exit 2
fi

[[ "$mount_point" == /* ]] || error "Mount point must be an absolute path."
if [[ -n "$link_path" ]]; then
    [[ "$link_path" == /* ]] || error "Symlink path must be an absolute path."
    [[ -L "$link_path" ]] || error "Symlink path is not a symlink: $link_path"
fi

command -v sudo >/dev/null 2>&1 || error "sudo is required to unmount partitions."
command -v findmnt >/dev/null 2>&1 || error "findmnt is required to check mount status."

mounted_info=$(findmnt --evaluate --noheadings --output SOURCE,FSTYPE --mountpoint "$mount_point" 2>/dev/null) ||
    error "Nothing is mounted at $mount_point."
read -r device filesystem <<< "$mounted_info"
[[ "$device" == /dev/* && -b "$device" ]] ||
    error "The mount at $mount_point is not backed by a block device."

if [[ -n "$link_path" ]]; then
    link_target=$(readlink -- "$link_path") ||
        error "Could not read symlink: $link_path"
    [[ "$link_target" == "$mount_point" ]] ||
        error "Symlink does not point to the selected mount point: $link_path"
fi

uuid=""
if ((remove_fstab)); then
    uuid=$(sudo blkid -o value -s UUID -- "$device") ||
        error "Could not read the UUID of $device."
    fstab_sources=$(awk -v target="$mount_point" \
        '$1 !~ /^#/ && $2 == target { print $1 }' /etc/fstab) ||
        error "Could not inspect /etc/fstab."
    fstab_match=0
    while IFS= read -r fstab_source; do
        if [[ "$fstab_source" == "UUID=$uuid" ||
            "$fstab_source" == "$device" ||
            "$fstab_source" == "$(readlink -f -- "$device")" ]]; then
            fstab_match=1
            break
        fi
    done <<< "$fstab_sources"
    ((fstab_match)) ||
        error "No /etc/fstab entry matching this device and mount point was found."
fi

if ((!confirmed)); then
    printf 'Partition: %s (%s)\n' "$device" "$filesystem"
    printf 'Mount point: %s\n' "$mount_point"
    printf 'Symlink to remove: %s\n' "${link_path:-Not configured}"
    printf 'Remove auto-mount entry: %s\n' "$([[ "$remove_fstab" == 1 ]] && printf Yes || printf No)"
    read -r -p "Proceed with unmount? [y/N]: " answer ||
        error "Input ended while waiting for confirmation."
    if [[ ! "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
        printf 'Cancelled. No changes were made.\n'
        exit 0
    fi
fi

check_mount_is_idle

sudo umount -- "$mount_point" ||
    error "Could not unmount $mount_point. Close files and applications using it, then try again."

if ((remove_fstab)); then
    remove_fstab_entry "$device" "$mount_point" "$uuid" ||
        error "Unmounted, but could not remove the /etc/fstab entry."
fi

if [[ -n "$link_path" ]]; then
    rm -- "$link_path" || error "Unmounted, but could not remove symlink: $link_path"
fi

printf 'Unmounted %s from %s\n' "$device" "$mount_point"
if [[ -z "$link_path" ]]; then
    printf 'No symlink was removed.\n'
fi
if ((!remove_fstab)); then
    printf 'Auto-mount configuration was left unchanged.\n'
fi
