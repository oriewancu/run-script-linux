#!/bin/bash

read_clipboard_image() {
  if [ -n "${WAYLAND_DISPLAY:-}" ] && command -v wl-paste &>/dev/null; then
    wl-paste --no-newline --type image/png
  elif command -v xclip &>/dev/null; then
    xclip -selection clipboard -t image/png -o
  elif command -v wl-paste &>/dev/null; then
    wl-paste --no-newline --type image/png
  else
    echo "❌ Tidak ditemukan wl-paste atau xclip untuk membaca clipboard OS." >&2
    return 1
  fi
}

saveclipimg() {
  # Prompt untuk nama file
  read -r -p "Masukkan nama file (tanpa ekstensi, tekan Enter untuk default): " fname

  # Jika kosong → buat nama default
  if [ -z "$fname" ]; then
    fname="clipboard_$(date +%Y%m%d_%H%M%S)"
  fi

  # Lokasi folder dan nama file lengkap
  outdir=~/Pictures
  if ! mkdir -p "$outdir"; then
    echo "❌ Gagal membuat folder: $outdir"
    return 1
  fi
  outfile="${outdir}/${fname}.png"
  tmpfile=$(mktemp "${outdir}/.clipboard-image.XXXXXX") || {
    echo "❌ Gagal membuat file sementara."
    return 1
  }

  # Baca gambar langsung dari clipboard OS
  if ! read_clipboard_image > "$tmpfile" || [ ! -s "$tmpfile" ]; then
    rm -f -- "$tmpfile"
    echo "❌ Gagal membaca gambar PNG dari clipboard OS."
    return 1
  fi

  if ! mv -f -- "$tmpfile" "$outfile"; then
    rm -f -- "$tmpfile"
    echo "❌ Gagal menyimpan gambar ke: $outfile"
    return 1
  fi

  echo "✅ Gambar disimpan ke: $outfile"
}

# Panggil fungsi
saveclipimg

