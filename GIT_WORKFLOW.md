# Git Workflow — LabelDrag

Workflow ini menjamin setiap update fitur tercatat dengan deskripsi yang jelas, bukan sekadar upload file tanpa konteks.

## Aturan inti

1. **Satu commit = satu fitur/perbaikan logis.** Jangan menggabungkan banyak fitur berbeda dalam satu commit.
2. **Commit message harus deskriptif.** Sebutkan apa yang diubah, mengapa, dan dampaknya (jika ada).
3. **Push ke GitHub setelah setiap fitur selesai.** Jangan menunggu terlalu banyak perubahan menumpuk sebelum push.
4. **Jangan commit file sensitif** (token, kunci SSH, `.venv`, `__pycache__`). Mereka sudah diabaikan oleh `.gitignore`.

## Format pesan commit

Gunakan format berikut (contoh dalam Bahasa Indonesia):

```
<jenis>: <ringkasan singkat>

Deskripsi rinci tentang apa yang diubah dan mengapa.
Sebutkan file yang terkait dan dampak ke perilaku aplikasi (jika ada).

Co-Authored-By: AI Agent <ai@labeldrag.local>
```

Contoh jenis commit:
- `feat:` — fitur baru
- `fix:` — perbaikan bug
- `refactor:` — restrukturisasi kode tanpa mengubah perilaku
- `docs:` — dokumentasi
- `test:` — tambahan atau perbaikan tes
- `chore:` — pemeliharaan (build, config, dependencies)

## Contoh commit yang baik

```
feat: tambah batch AI Check untuk seluruh folder

Menambahkan menu AI > Run AI Check on Folder yang memindai semua
gambar di folder terbuka menggunakan ai_infer.py, menampilkan progres
di status bar, dan mendukung pembatalan saat ditutup.

Hasil inferensi disimpan cache per (path, mtime, model, kelas, device)
agar membuka ulang gambar yang sama tidak menjalankan subprocess ulang.

Teruji di tests/test_app.py dan tests/test_realdata.py tanpa regresi.
```

## Siklus kerja fitur (langkah-langkah)

```
1. Buat branch fitur (opsional, disarankan untuk fitur besar):
   git checkout -b fitur/nama-fitur

2. Lakukan perubahan kode.

3. Uji perubahan:
   QT_QPA_PLATFORM=offscreen python3 tests/test_app.py
   QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py

4. Stage dan commit dengan deskripsi:
   git add -A
   git commit -m "feat: ..." -m "Deskripsi rinci ..."

5. Push ke GitHub:
   git push

6. (Jika branch fitur) Gabungkan ke main dan hapus branch fitur:
   git checkout main
   git merge fitur/nama-fitur
   git branch -d fitur/nama-fitur
   git push
```

## Skrip pendukung

Gunakan `scripts/git-feature.sh` untuk commit dan push fitur dengan deskripsi terstruktur secara interaktif.

```
bash scripts/git-feature.sh
```

## Tidak ada "auto-push" otomatis tanpa CI/CD

Git tidak secara default push otomatis setiap ada commit. Untuk otomatisasi penuh diperlukan:
- GitHub Actions (CI/CD) yang dipicu saat push, atau
- Git hook `post-commit` yang menjalankan `git push` (tidak disarankan untuk repositori publik karena risiko meng-upload perubahan yang belum diuji).

Pendekatan yang disarankan di LabelDrag: **commit manual dengan deskripsi jelas, lalu `git push` setelah setiap fitur selesai dan lulus tes.**

## Rilis otomatis lewat tag (tanpa token pribadi)

Membuat GitHub Release tidak bisa lewat SSH (SSH hanya untuk operasi Git). Repo ini memakai workflow `.github/workflows/release.yml`: setiap tag `v*` yang di-push otomatis membuat GitHub Release memakai token bawaan Actions (`permissions: contents: write`).

```
git tag -a v1.5.1 -m "LabelDrag v1.5.1"
git push origin v1.5.1
```

Workflow bersifat idempotent: kalau release untuk tag itu sudah ada, catatannya diperbarui (bukan error). Isi catatan diambil dari bagian tag tersebut di `CHANGELOG.md` lewat `scripts/release_notes.py`; push ke `main` yang mengubah `CHANGELOG.md` juga menyinkronkan release terbaru. Tidak perlu PAT atau login perangkat berulang.
