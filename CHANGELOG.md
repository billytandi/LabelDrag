# Changelog

Semua perubahan penting LabelDrag dicatat di file ini.
Format mengikuti [Keep a Changelog](https://keepachangelog.com/) dan proyek menggunakan [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.6.1] - 2026-12-10

### Diperbaiki

- Teks label shape selalu putih tanpa latar sehingga tidak terbaca di gambar
  terang (termasuk shape AI yang berpalet terang); kini label memakai chip
  berlatar warna shape dan warna teks dipilih dari rasio kontras WCAG tertinggi
  (minimal 4.5:1), dan ditambahkan tes render headless agar regresi ini
  tertangkap otomatis.

## [1.6.0] - 2026-12-10

### Ditambahkan

- Shape hasil AI kini digambar dengan palet warna terang terpisah + garis
  putus-putus sehingga mudah dibedakan dari anotasi manual; warna diambil dari
  `flags.ai` sehingga bertahan setelah reload dan tidak mengubah format JSON.

### Diubah

- Proses kontribusi dirapikan ke standar tim: `main` selalu siap rilis,
  perubahan lewat PR + review + CI wajib, rilis hanya dari tag, dan tag yang
  sudah terbit tidak pernah dipindahkan.
- CI kini berjalan di Python 3.11 dan 3.12, bisa dipanggil ulang oleh workflow
  rilis, dan memeriksa `APP_VERSION` terhadap tag.
- Ditambahkan template PR/issue, Dependabot, CODEOWNERS, `CONTRIBUTING.md`,
  serta panduan alur kerja lengkap di `GIT_WORKFLOW.md`.

## [1.5.1] - 2026-12-10

### Diubah

- **Threshold AI hot reload**: backend sekarang selalu mengembalikan kandidat
  sampai floor rendah tetap (0.05, default Detectron2), lalu floor per kelas
  diterapkan di aplikasi. Mengubah **AI → Per-class Thresholds…** langsung
  menyaring ulang shape AI pada gambar aktif dari cache — tanpa menjalankan
  model lagi, dan tetap satu langkah undo. Menurunkan floor pada gambar yang
  belum pernah dipindai tetap butuh satu AI Check.
- Cache AI tidak lagi memasukkan threshold ke kuncinya, sehingga perubahan
  threshold tidak membuang hasil inference.
- Suite tes headless bertambah menjadi 73 pemeriksaan.

## [1.5.0] - 2026-12-10

### Ditambahkan

- **Threshold AI per kelas** (**AI → Per-class Thresholds…**): satu confidence
  floor untuk tiap kelas (`ERASED`, `SCRATCH`, `STAIN`, …), disimpan di
  QSettings. Backend tetap memakai floor terendah; aplikasi memfilter tiap
  instance sesuai kelasnya. Fallback OK-sample tetap memakai sigma.
- **AI Check Folder** (`Ctrl+Shift+I`): memindai seluruh folder satu per satu di
  thread terpisah, mengganti hanya shape ber-flag `ai=true`, dan menyimpan JSON
  tiap gambar secara atomik. Hasil di-cache per `(gambar, mtime, model, kelas,
  device, floor)` sehingga pemindaian ulang tidak menjalankan model lagi.
- **AI non-blocking + bisa dibatalkan**: backend berjalan di `QThread` lewat
  `Popen`, jadi jendela tetap responsif dan Cancel benar-benar menghentikan
  proses anak (timeout 300 s tidak lagi membekukan UI).
- **Zoom to Selection** (`F`): zoom/pan agar shape terpilih memenuhi layar.
- **Validasi lebih kuat**: deteksi shape duplikat, poligon dengan luas ~nol, dan
  poligon berpotongan sendiri (selain cek yang sudah ada). Tersedia lewat
  **File → Validate Folder…** di aplikasi, bukan hanya CLI.
- **Dark Mode** (View menu, persisten di QSettings).
- **Reopen Last Folder** (File menu).
- **Ekspor YOLO segmentation** (`--export yolo-seg` atau menu File): satu baris
  poligon ternormalisasi per shape + `classes.txt`.

### Diubah

- Penulis JSON diparameterkan (`_write_annotations_to`) agar AI batch dapat
  menulis ke gambar mana pun dengan merge lossless yang sama.
- Suite tes headless bertambah menjadi 72 pemeriksaan.

## [1.4.0] - 2026-12-10

Rilis pertama yang dipublikasikan ke GitHub.

### Fitur

- **AI Check**: menjalankan checkpoint Mask R-CNN (Detectron2) yang sudah dilatih sebagai subprocess di lingkungan Python eksternal (`ai_infer.py`), sehingga aplikasi tetap hanya bergantung pada PyQt6. Interpreter dan checkpoint terdeteksi otomatis dari folder `../AI`.
- **Fallback AI tanpa dependensi**: model anomali per-pixel dari folder contoh OK (`ai_model.py`) sebagai alternatif ketika checkpoint tidak tersedia.
- Gambar kotak dengan drag (tersimpan sebagai poligon 4 titik) dan gambar poligon bebas dengan klik.
- Edit anotasi: pindah, resize dengan handle sudut/tengah sisi, geser vertex, hapus vertex (Alt+klik), multi-select, copy/cut/paste/duplicate.
- **Shape Properties** (`Ctrl+E`): edit description, group_id, dan flags satu atau banyak shape sekaligus.
- Mode folder: sortir alami, panel daftar gambar dengan pencarian dan filter, penghitung progres anotasi, lompat ke gambar belum teranotasi (`N`).
- Zoom/pan: pinch, Ctrl+wheel, scroll untuk pan, lock zoom antar gambar.
- Penyesuaian tampilan per gambar: kecerahan (`]`/`[`) dan kontras (`}`/`{`), tidak pernah disimpan ke file.
- Warna label kanonis per sesi — label sama selalu berwarna sama.
- Ekspor dataset ke COCO dan YOLO (CLI `--export` dan menu File).
- Validasi dataset lewat CLI (`--validate`) dengan exit code non-zero bila ada error.

### Keamanan data

- Auto-save saat berpindah gambar (dapat dimatikan), penulisan JSON atomik (temp file + rename) sehingga file tidak pernah terpotong di tengah jalan.
- Save lossless: hanya `shapes`, `imageWidth`, dan `imageHeight` yang ditimpa; `version`, flags tingkat atas, `imageData` tertanam, `group_id`, `description`, `flags`, dan `mask` per shape tetap utuh.
- Undo/redo per gambar (200 langkah).

### Lainnya

- Dokumentasi workflow Git (`GIT_WORKFLOW.md`) dan skrip bantu commit fitur (`scripts/git-feature.sh`).
- Suite tes headless: 66 pemeriksaan regresi (`tests/test_app.py`) + tes integrasi dataset nyata (`tests/test_realdata.py`).

[Unreleased]: https://github.com/billytandi/LabelDrag/compare/v1.6.1...HEAD
[1.6.1]: https://github.com/billytandi/LabelDrag/compare/v1.6.0...v1.6.1
[1.6.0]: https://github.com/billytandi/LabelDrag/compare/v1.5.1...v1.6.0
[1.5.1]: https://github.com/billytandi/LabelDrag/releases/tag/v1.5.1
[1.5.0]: https://github.com/billytandi/LabelDrag/releases/tag/v1.5.0
[1.4.0]: https://github.com/billytandi/LabelDrag/releases/tag/v1.4.0
