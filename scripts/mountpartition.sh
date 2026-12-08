#!/usr/bin/env bash

set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  mountpartition.sh [--persist] <partition> <mount-point> <symlink>
  mountpartition.sh

Mount a partition and create a symlink to its mount point.
With --persist, add a UUID-based entry to /etc/fstab for boot-time mounting.
Run without arguments for the six-step setup wizard.

Example:
  mountpartition.sh --persist /dev/nvme1n1p2 /mnt/lexarmedia "$HOME/LexarMedia"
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
    command -v lsblk >/dev/null 2>&1 || error "lsblk is required for the setup wizard."

    local disk_rows partition_rows candidate_rows row disk type size model fstype
    local candidate candidate_type candidate_fstype has_partition
    local selected_disk selected_partition default_mount_point answer index
    local -a disks=() disk_descriptions=() partitions=() partition_descriptions=()

    printf '1. Choose Disk\n'
    disk_rows=$(lsblk -dnpo NAME,TYPE,SIZE,MODEL) ||
        error "Could not list disks with lsblk."
    while IFS= read -r row; do
        [[ -n "$row" ]] || continue
        read -r disk type size model <<< "$row"
        [[ "$type" == disk ]] || continue
        candidate_rows=$(lsblk -nrpo NAME,TYPE,FSTYPE "$disk") ||
            error "Could not inspect $disk with lsblk."
        has_partition=0
        while IFS= read -r row; do
            read -r candidate candidate_type candidate_fstype <<< "$row"
            if [[ "$candidate_type" == part && "$candidate_fstype" != swap ]]; then
                has_partition=1
                break
            fi
        done <<< "$candidate_rows"
        ((has_partition)) || continue
        disks+=("$disk")
        disk_descriptions+=("$disk ($size${model:+, $model})")
    done <<< "$disk_rows"
    ((${#disks[@]} > 0)) || error "No disks were found."
    for index in "${!disks[@]}"; do
        printf '  %d) %s\n' "$((index + 1))" "${disk_descriptions[$index]}"
    done
    choose_number "Select a disk" "${#disks[@]}"
    selected_disk=${disks[$((choice_result - 1))]}

    printf '\n2. Choose Partition\n'
    partition_rows=$(lsblk -nrpo NAME,TYPE,SIZE,FSTYPE "$selected_disk") ||
        error "Could not list partitions on $selected_disk."
    while IFS= read -r row; do
        [[ -n "$row" ]] || continue
        read -r disk type size fstype <<< "$row"
        [[ "$type" == part && "$fstype" != swap ]] || continue
        partitions+=("$disk")
        partition_descriptions+=("$disk ($size, ${fstype:-filesystem unknown})")
    done <<< "$partition_rows"
    ((${#partitions[@]} > 0)) || error "No mountable partitions were found on $selected_disk."
    for index in "${!partitions[@]}"; do
        printf '  %d) %s\n' "$((index + 1))" "${partition_descriptions[$index]}"
    done
    choose_number "Select a partition" "${#partitions[@]}"
    selected_partition=${partitions[$((choice_result - 1))]}

    printf '\n3. Destination Mount Partition\n'
    default_mount_point="/mnt/${selected_partition##*/}"
    read -r -p "Destination mount point [$default_mount_point]: " mount_point ||
        error "Input ended while waiting for the mount point."
    mount_point=${mount_point:-$default_mount_point}

    printf '\n4. Symlink Access Partition (Optional)\n'
    read -r -p "Symlink path (leave empty to skip, e.g. $HOME/Storage): " link_path ||
        error "Input ended while waiting for the symlink path."

    printf '\n5. Auto Mount\n'
    if ((persist)); then
        read -r -p "Add an /etc/fstab entry to mount at boot? [Y/n]: " answer ||
            error "Input ended while waiting for the auto-mount choice."
        [[ "$answer" =~ ^[Nn]([Oo])?$ ]] && persist=0
    else
        read -r -p "Add an /etc/fstab entry to mount at boot? [y/N]: " answer ||
            error "Input ended while waiting for the auto-mount choice."
        [[ "$answer" =~ ^[Yy]([Ee][Ss])?$ ]] && persist=1
    fi

    printf '\n6. Confirmation\n'
    printf 'Disk: %s\n' "$selected_disk"
    printf 'Partition: %s\n' "$selected_partition"
    printf 'Mount point: %s\n' "$mount_point"
    printf 'Symlink: %s\n' "${link_path:-Not configured}"
    printf 'Auto mount at boot: %s\n' "$([[ "$persist" == 1 ]] && printf Yes || printf No)"
    read -r -p "Proceed with these settings? [y/N]: " answer ||
        error "Input ended while waiting for confirmation."
    if [[ ! "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
        printf 'Cancelled. No changes were made.\n'
        exit 0
    fi

    device=$selected_partition
}

persist=0
if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    usage
    exit 0
elif [[ "${1:-}" == "--persist" ]]; then
    persist=1
    shift
fi

if (($# == 0)); then
    run_wizard
elif (($# == 3)); then
    device=$1
    mount_point=$2
    link_path=$3
else
    usage >&2
    exit 2
fi

[[ "$device" == /dev/* ]] || error "Partition path must start with /dev/."
[[ "$mount_point" == /* ]] || error "Mount point must be an absolute path."
if [[ -n "$link_path" ]]; then
    [[ "$link_path" == /* ]] || error "Symlink path must be an absolute path."
fi
[[ -b "$device" ]] || error "Block device not found: $device"

command -v sudo >/dev/null 2>&1 || error "sudo is required to mount partitions."
command -v findmnt >/dev/null 2>&1 || error "findmnt is required to check mount status."

fstype=$(sudo blkid -o value -s TYPE -- "$device") ||
    error "Could not detect the filesystem on $device; ensure util-linux (blkid) is available to sudo."
[[ -n "$fstype" ]] || error "No filesystem type detected on $device."

uuid=""
if ((persist)); then
    uuid=$(sudo blkid -o value -s UUID -- "$device") ||
        error "Could not read the UUID of $device."
    [[ -n "$uuid" ]] || error "A UUID is required to add an /etc/fstab entry."
    if [[ "$mount_point" =~ [[:space:]] || "$mount_point" == *\\* ]]; then
        error "Mount point cannot contain whitespace or backslashes when using --persist."
    fi
    fstab_match=$(sudo awk -v uuid="UUID=$uuid" -v target="$mount_point" \
        '$1 == uuid || $2 == target { found = 1 } END { print found ? "yes" : "no" }' /etc/fstab) ||
        error "Could not check /etc/fstab for an existing entry."
    if [[ "$fstab_match" == yes ]]; then
        error "An /etc/fstab entry already uses this UUID or mount point; review /etc/fstab manually."
    fi
fi

if [[ -n "$link_path" && ( -e "$link_path" || -L "$link_path" ) ]]; then
    if [[ -L "$link_path" && "$(readlink -- "$link_path")" == "$mount_point" ]]; then
        :
    else
        error "Symlink destination already exists: $link_path"
    fi
fi

if [[ -e "$mount_point" && ! -d "$mount_point" ]]; then
    error "Mount point exists but is not a directory: $mount_point"
fi
if [[ -L "$mount_point" ]]; then
    error "Mount point must not be a symlink: $mount_point"
fi
sudo mkdir -p -- "$mount_point" || error "Could not create mount point: $mount_point"

mounted_source=$(findmnt --evaluate --noheadings --output SOURCE --mountpoint "$mount_point" 2>/dev/null || true)
if [[ -n "$mounted_source" ]]; then
    if [[ "$(readlink -f -- "$mounted_source")" != "$(readlink -f -- "$device")" ]]; then
        error "A different device is already mounted at $mount_point: $mounted_source"
    fi
    mounted_type=$(findmnt --noheadings --output FSTYPE --mountpoint "$mount_point")
    if [[ "$fstype" == ntfs || "$fstype" == ntfs3 ]] && [[ "$mounted_type" == fuseblk ]]; then
        mounted_type=ntfs-3g
    fi
else
    device_mount=$(findmnt --evaluate --noheadings --output TARGET --source "$device" 2>/dev/null || true)
    if [[ -n "$device_mount" ]]; then
        error "$device is already mounted at $device_mount."
    fi

    contents=$(sudo find "$mount_point" -mindepth 1 -maxdepth 1 -print -quit) ||
        error "Could not inspect mount point: $mount_point"
    [[ -z "$contents" ]] || error "Mount point is not empty: $mount_point"

    case "$fstype" in
        ntfs|ntfs3|ntfs-3g)
            mounted_type=ntfs3
            ntfs_options="uid=$(id -u),gid=$(id -g),umask=022"
            if ! sudo mount -t ntfs3 -o "$ntfs_options" -- "$device" "$mount_point"; then
                if command -v mount.ntfs-3g >/dev/null 2>&1 || command -v ntfs-3g >/dev/null 2>&1; then
                    mounted_type=ntfs-3g
                    sudo mount -t ntfs-3g -o "$ntfs_options" -- "$device" "$mount_point" ||
                        error "Could not mount $device with ntfs3 or ntfs-3g."
                else
                    error "ntfs3 mount failed and ntfs-3g is not installed."
                fi
            fi
            ;;
        *)
            mounted_type=$fstype
            sudo mount -t "$fstype" -- "$device" "$mount_point" ||
                error "Could not mount $device ($fstype) at $mount_point."
            ;;
    esac
fi

if ((persist)); then
    fstab_type=${mounted_type:-$fstype}
    fstab_options=defaults,nofail
    fsck_pass=0
    case "$fstab_type" in
        ntfs|ntfs3|ntfs-3g)
            fstab_options="defaults,nofail,uid=$(id -u),gid=$(id -g),umask=022"
            ;;
        ext2|ext3|ext4)
            fsck_pass=2
            ;;
    esac
    printf 'UUID=%s\t%s\t%s\t%s\t0\t%s\n' \
        "$uuid" "$mount_point" "$fstab_type" "$fstab_options" "$fsck_pass" |
        sudo tee -a /etc/fstab >/dev/null ||
        error "Mounted successfully, but failed to update /etc/fstab."
fi

if [[ -n "$link_path" && ! -L "$link_path" ]]; then
    link_parent=$(dirname -- "$link_path")
    mkdir -p -- "$link_parent" || error "Could not create symlink parent directory: $link_parent"
    ln -s -- "$mount_point" "$link_path" || error "Could not create symlink: $link_path"
fi

printf 'Mounted %s at %s\n' "$device" "$mount_point"
if [[ -n "$link_path" ]]; then
    printf 'Symlink: %s -> %s\n' "$link_path" "$mount_point"
fi
if ((persist)); then
    printf 'Added UUID=%s to /etc/fstab for boot-time mounting.\n' "$uuid"
fi
