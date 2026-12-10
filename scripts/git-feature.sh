#!/usr/bin/env bash
#
# scripts/git-feature.sh
# Helper untuk commit dan push fitur LabelDrag dengan deskripsi terstruktur.
#
# Penggunaan:
#   bash scripts/git-feature.sh
#
# Skrip akan meminta:
#   1. Jenis commit (feat, fix, refactor, docs, test, chore)
#   2. Ringkasan singkat
#   3. Deskripsi rinci (boleh kosong, diakhiri dengan baris kosong)
#   4. Konfirmasi sebelum push ke GitHub
#

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== LabelDrag Git Feature Commit Helper ==="
echo ""

# Cek status git
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "ERROR: Bukan direktori git repository."
    exit 1
fi

# Pilih jenis commit
echo "Pilih jenis commit:"
echo "  1) feat      - Fitur baru"
echo "  2) fix       - Perbaikan bug"
echo "  3) refactor  - Restrukturisasi tanpa perubahan perilaku"
echo "  4) docs      - Dokumentasi"
echo "  5) test      - Tambahan/perbaikan tes"
echo "  6) chore     - Pemeliharaan (build, config, deps)"
echo ""
read -rp "Masukkan nomor [1-6]: " TYPE_NUM

case "$TYPE_NUM" in
    1) TYPE="feat" ;;
    2) TYPE="fix" ;;
    3) TYPE="refactor" ;;
    4) TYPE="docs" ;;
    5) TYPE="test" ;;
    6) TYPE="chore" ;;
    *) echo "Pilihan tidak valid."; exit 1 ;;
esac

# Ringkasan singkat
echo ""
read -rp "Ringkasan singkat (contoh: tambah batch AI Check): " SUMMARY
if [[ -z "$SUMMARY" ]]; then
    echo "ERROR: Ringkasan tidak boleh kosong."
    exit 1
fi

# Deskripsi rinci (multiline, diakhiri baris kosong)
echo ""
echo "Masukkan deskripsi rinci (tekan Enter dua kali untuk selesai):"
BODY=""
while IFS= read -r LINE; do
    if [[ -z "$LINE" ]]; then
        break
    fi
    BODY="${BODY}${LINE}"$'\n'
done

# Tampilkan pratinjau commit message
echo ""
echo "=== Pratinjau commit message ==="
echo "${TYPE}: ${SUMMARY}"
if [[ -n "$BODY" ]]; then
    echo ""
    echo "$BODY"
fi
echo "=================================="
echo ""

read -rp "Lanjutkan commit dan push? [y/N]: " CONFIRM
if [[ ! "$CONFIRM" =~ ^[Yy]$ ]]; then
    echo "Dibatalkan."
    exit 0
fi

# Stage semua perubahan
echo ""
echo "Stage semua perubahan (git add -A)..."
git add -A

# Commit
echo "Commit..."
if [[ -n "$BODY" ]]; then
    git commit -m "${TYPE}: ${SUMMARY}" -m "$BODY"
else
    git commit -m "${TYPE}: ${SUMMARY}"
fi

# Push
echo ""
echo "Push ke GitHub..."
git push

echo ""
echo "=== Selesai. Fitur sudah di-commit dan di-push ke GitHub. ==="
