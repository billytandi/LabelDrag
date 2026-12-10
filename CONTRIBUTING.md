# Contributing ke LabelDrag

Terima kasih! Proyek ini kecil, jadi prosesnya sengaja ringkas tetapi tetap
disiplin.

## Sebelum mulai

- Cari issue yang sudah ada, atau buka **Feature request** / **Bug report**.
- Untuk perubahan besar, diskusikan dulu lewat issue agar tidak terbuang.

## Setup lokal

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Butuh Qt runtime. Di Debian/Ubuntu tanpa `libxcb-cursor0`:

```bash
sudo apt install libxcb-cursor0
```

## Sebelum membuka PR

```bash
python3 -m py_compile main.py canvas.py annotation.py ai_infer.py ai_model.py tests/test_app.py
QT_QPA_PLATFORM=offscreen python3 tests/test_app.py        # 73/73
QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py   # bila menyentuh I/O dataset
```

Untuk perubahan UI, jalankan aplikasi dan cek manual:

```bash
python3 main.py
```

## Aturan PR

1. Satu PR = satu tujuan. Pecah perubahan besar.
2. Branch pendek dari `main` (`feat/...`, `fix/...`, `docs/...`).
3. Commit mengikuti Conventional Commits (`feat:`, `fix:`, `docs:`, …).
4. Isi template PR: ringkasan, cara menguji, checklist.
5. Jangan commit token, kunci, dataset pelanggan, atau file `.env`.
6. Tunggu CI hijau dan minimal satu approval sebelum merge.
7. Perubahan yang memengaruhi pengguna wajib menambah entri di `CHANGELOG.md`
   (bagian `## [Unreleased]` bila belum ada versi).

## Format data

Jangan mengubah format JSON LabelMe tanpa diskusi. `shapes`, `points`, dan
metadata per shape harus tetap kompatibel; lihat `AGENTS.md` dan
`README.md` bagian JSON format.

## Rilis

Rilis dilakukan oleh maintainer dengan tag `vX.Y.Z` setelah `APP_VERSION` dan
`CHANGELOG.md` diperbarui. Detail lengkap ada di
[`GIT_WORKFLOW.md`](GIT_WORKFLOW.md).
