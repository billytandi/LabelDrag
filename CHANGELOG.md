# Changelog

Semua perubahan penting LabelDrag dicatat di file ini.
Format mengikuti [Keep a Changelog](https://keepachangelog.com/) dan proyek menggunakan [Semantic Versioning](https://semver.org/).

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

[1.4.0]: https://github.com/billytandi/LabelDrag/releases/tag/v1.4.0
