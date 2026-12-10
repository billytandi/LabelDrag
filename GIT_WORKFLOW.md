# Alur Kerja Git & Rilis — LabelDrag

Dokumen ini menjelaskan cara kerja yang dipakai tim profesional (termasuk di
perusahaan besar), lalu bagaimana cara itu diterapkan secara proporsional di
LabelDrag. Prinsipnya: **proses harus mengurangi risiko, bukan menambah
birokrasi tanpa nilai.**

## 1. Prinsip inti

1. **`main` selalu siap rilis.** Setiap commit di `main` harus lulus tes dan
   dapat di-tag kapan saja.
2. **Tidak ada push langsung ke `main`.** Perubahan masuk lewat Pull Request
   (PR) yang direview dan lulus CI. Admin bisa bypass saat darurat, tetapi
   itu pengecualian yang harus dicatat.
3. **Branch pendek dan fokus.** Satu branch = satu perubahan logis; umur
   branch idealnya < 1–2 hari. Hindari branch besar yang hidup berminggu-minggu.
4. **Commit kecil dan deskriptif.** Commit menceritakan *mengapa*, bukan hanya
   *apa*. Gunakan Conventional Commits (`feat:`, `fix:`, `docs:`, …).
5. **CI adalah gerbang, bukan hiasan.** PR tidak boleh di-merge bila test gagal.
6. **Rilis dari tag, bukan dari branch.** Tag `vX.Y.Z` menunjuk commit yang
   sudah lulus CI. Release yang sudah terbit bersifat **immutable**.
7. **Keamanan data pelanggan dan kredensial adalah prioritas.** Tidak ada
   token, kunci, atau dataset asli di repo.

## 2. Alur harian (trunk-based development)

```
1. Ambil issue / tulis masalahnya
   Issue menjelaskan kebutuhan dan kriteria selesai.

2. Sinkronkan main dan buat branch pendek
   git switch main
   git pull --ff-only
   git switch -c feat/ai-hot-reload

3. Kerjakan perubahan + tes lokal
   QT_QPA_PLATFORM=offscreen python3 tests/test_app.py
   QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py

4. Commit dalam unit kecil
   git add main.py tests/test_app.py
   git commit -m "feat(ai): hot reload threshold dari cache" -m "..."

5. Push branch dan buka PR
   git push -u origin feat/ai-hot-reload
   Buka PR ke main, isi template, tautkan issue.

6. Review + CI
   Minimal 1 approval, semua check hijau, komentar diselesaikan.

7. Merge (Squash and merge) lalu hapus branch
   Satu PR = satu commit bersih di main (atau merge commit, pilih satu
   kebijakan dan konsisten).

8. Rilis bila perlu
   Bump APP_VERSION + CHANGELOG, merge, lalu push tag vX.Y.Z.
```

### Penamaan branch

| Pola | Contoh |
|------|--------|
| `feat/<singkat>` | `feat/per-class-thresholds` |
| `fix/<singkat>` | `fix/ai-cancel-progress` |
| `docs/<singkat>` | `docs/workflow` |
| `ci/<singkat>` | `ci/release-notes` |
| `hotfix/<versi>` | `hotfix/1.5.2` |

### Format commit (Conventional Commits)

```
<tipe>(<scope>): <ringkasan imperatif>

Mengapa perubahan ini dibuat, dampaknya, dan hal yang perlu diketahui
reviewer. Baris kosong sebelum paragraf.

Refs #123
```

Tipe: `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `build`, `ci`,
`chore`, `revert`. Breaking change ditandai `!` atau footer
`BREAKING CHANGE:`.

## 3. Pull Request & code review

Ukuran PR yang sehat: **< 400 baris** perubahan efektif. PR besar dipecah.

Reviewer memeriksa:

- **Kebenaran**: kasus normal, edge case, error path.
- **Kontrak data**: JSON LabelMe tetap kompatibel; tidak ada kehilangan field.
- **Keamanan**: path traversal, file yang tidak sengaja ditimpa, subprocess.
- **Performa**: tidak menambah decode/repaint di jalur panas.
- **Tes**: ada tes regresi untuk bug yang diperbaiki.
- **Dokumentasi**: README/AGENTS/CHANGELOG bila perilaku berubah.

Penulis PR wajib:

- Menjelaskan cara menguji dan hasilnya.
- Menjawab komentar atau menandainya resolved.
- Tidak meminta review ulang sebelum CI hijau.

## 4. CI: apa yang dijalankan

Workflow `.github/workflows/ci.yml` berjalan pada setiap PR dan push ke
`main`, dengan Python 3.11 dan 3.12:

1. Install dependensi (PyQt6).
2. `py_compile` seluruh modul.
3. Suite regresi headless `tests/test_app.py` (73 pemeriksaan).
4. Tes integrasi dataset nyata dijalankan terpisah/manual karena membutuhkan
   dataset eksternal (read-only; hanya menulis di salinan temp).

**Check `test` wajib dijadikan required status check** di branch protection.
Tanpa itu, PR tetap bisa di-merge meski merah.

## 5. Branch protection yang disarankan

Atur sekali di **GitHub → Settings → Branches / Rulesets** (tidak bisa
di-commit sebagai file):

- Require a pull request before merging.
- Require approvals: **1** (tambah bila tim bertambah).
- Require status checks: **`test`** dan **`test (3.11)` / `test (3.12)`**.
- Require branches to be up to date before merging.
- Require conversation resolution before merging.
- Require linear history.
- Do not allow force pushes.
- Do not allow deletions.
- Restrict who can push to matching branches (manusia); Actions boleh push
  lewat token bila diperlukan.
- Aktifkan **auto-delete head branches** setelah merge.

Untuk repo solo, minimal: PR + CI required + larangan force-push ke `main`.
Admin bypass tetap mungkin, tetapi jangan dijadikan kebiasaan.

## 6. Rilis & versioning

LabelDrag memakai **Semantic Versioning** (`MAJOR.MINOR.PATCH`) dan satu
sumber kebenaran versi: `APP_VERSION` di `main.py`.

- `PATCH` — perbaikan bug, tanpa perubahan format/perilaku besar.
- `MINOR` — fitur baru yang kompatibel.
- `MAJOR` — perubahan yang tidak kompatibel (mis. format JSON berubah).

### Langkah rilis

```
1. Pastikan main hijau dan semua PR sudah merge.
2. Bump APP_VERSION di main.py.
3. Tambahkan bagian ## [x.y.z] - YYYY-MM-DD di CHANGELOG.md.
4. Commit: "chore(release): vX.Y.Z" lalu merge lewat PR.
5. Buat tag annotated dari commit main yang sudah lulus CI:
   git switch main && git pull --ff-only
   git tag -a vX.Y.Z -m "LabelDrag vX.Y.Z"
   git push origin vX.Y.Z
6. Workflow Release otomatis:
   - menjalankan ulang seluruh CI (rilis tidak boleh dari commit merah),
   - memeriksa tag == APP_VERSION,
   - mengambil catatan dari CHANGELOG.md,
   - membuat GitHub Release.
```

### Aturan rilis

- **Jangan pernah memindahkan atau menghapus tag yang sudah terbit.**
  Kesalahan rilis diperbaiki dengan tag patch baru (`v1.5.2`), bukan dengan
  menulis ulang sejarah.
- Release yang sudah ada tidak ditimpa workflow (immutable).
- Catatan rilis berasal dari `CHANGELOG.md`, bukan dari ringkasan commit acak.
- Simpan urutan rilis di `CHANGELOG.md`; jangan mengandalkan memori.

### Hotfix produksi

```
git switch -c hotfix/1.5.2 v1.5.1
# perbaiki bug + tambah tes regresi
# buka PR ke main (bukan langsung ke tag)
# setelah merge: bump patch, changelog, tag v1.5.2
```

Jika versi lama masih dipakai pelanggan, buat branch `release/1.5.x` dan
cherry-pick hotfix ke sana. Untuk aplikasi desktop satu versi, biasanya cukup
merilis patch terbaru.

## 7. Strategi tes

| Lapisan | Isi | Kapan |
|---------|-----|-------|
| Unit | geometri, parsing flags, signature, helper murni | setiap commit |
| Regresi headless | `tests/test_app.py` — Qt offscreen, dialog dimock | setiap PR (CI) |
| Integrasi data nyata | `tests/test_realdata.py` — 652 gambar, read-only | sebelum rilis / perubahan I/O |
| Manual GUI | gambar, zoom, drag, dialog, HiDPI, X11/Wayland | sebelum rilis |

Aturan: **setiap bug yang diperbaiki mendapat tes yang gagal sebelum fix dan
lulus sesudahnya.** Jangan mengejar coverage angka; kejar skenario berisiko.

## 8. Dokumentasi & keputusan

- `README.md` — cara pakai untuk pengguna.
- `AGENTS.md` — pengetahuan teknis yang tidak boleh hilang (gotcha Qt, format
  JSON, jalur performa).
- `CHANGELOG.md` — riwayat yang dibaca manusia.
- `GIT_WORKFLOW.md` — proses tim.
- Untuk keputusan arsitektur besar, tambahkan ADR singkat di
  `docs/adr/NNNN-judul.md` (konteks → keputusan → konsekuensi). Tidak perlu
  untuk perubahan kecil.

## 9. Keamanan & dependensi

- Jangan commit token, kunci SSH, dataset pelanggan, atau file `.env`.
- Gunakan secret GitHub Actions, bukan hardcode.
- Dependabot (`.github/dependabot.yml`) membuka PR mingguan untuk pip dan
  GitHub Actions; PR tetap harus lulus CI dan direview.
- Release workflow memakai `${{ github.token }}` dengan `contents: write`
  hanya pada job rilis — tidak ada PAT pribadi yang disimpan.
- Subprocess AI dijalankan dengan interpreter yang dikonfigurasi pengguna;
  jangan pernah mengeksekusi path dari file dataset tanpa validasi.

## 10. Yang dilakukan perusahaan besar tetapi tidak perlu di sini

- **Feature flags / canary / blue-green**: tidak relevan untuk aplikasi
  desktop tanpa backend.
- **On-call & observability terpusat**: tidak ada server produksi; cukup log
  lokal dan laporan bug.
- **Rilis mingguan dengan release manager**: berlebihan untuk satu aplikasi
  dan satu pengelola. Rilis sesuai kebutuhan setelah CI hijau.
- **Microservices / monorepo tooling**: tidak ada manfaatnya pada codebase ini.
- **Review berlapis 3–5 orang**: tambah 1 reviewer saat tim bertambah; jangan
  menambah lapisan tanpa orangnya.

## 11. Definition of Done

Sebuah perubahan dianggap selesai bila:

- [ ] Kode dan tesnya ada, CI hijau.
- [ ] Tidak ada regresi pada JSON LabelMe / dataset nyata.
- [ ] Dokumentasi dan CHANGELOG diperbarui bila perlu.
- [ ] Tidak ada rahasia atau data pelanggan yang bocor.
- [ ] PR sudah direview dan di-merge ke `main`.
- [ ] Bila dirilis: `APP_VERSION` == tag, release terbit, catatan rilis jelas.

## 12. Otomatisasi yang sudah ada di repo ini

| File | Fungsi |
|------|--------|
| `.github/workflows/ci.yml` | py_compile + suite headless (Python 3.11/3.12), bisa dipanggil workflow lain |
| `.github/workflows/release.yml` | tag `v*` → tes ulang → cek versi → buat GitHub Release dari CHANGELOG |
| `scripts/check_version.py` | memastikan tag == `APP_VERSION` |
| `scripts/release_notes.py` | mengekstrak bagian changelog untuk tag |
| `.github/pull_request_template.md` | checklist PR |
| `.github/ISSUE_TEMPLATE/` | template bug & feature request |
| `.github/dependabot.yml` | update dependensi mingguan lewat PR |
| `.github/CODEOWNERS` | pemilik review default |
| `scripts/git-feature.sh` | pembantu commit/push lokal (opsional) |
