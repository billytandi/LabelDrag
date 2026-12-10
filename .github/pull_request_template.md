## Ringkasan

<!-- Apa yang berubah dan mengapa? Tautkan issue terkait. -->

Closes #

## Jenis perubahan

- [ ] `feat` — fitur baru
- [ ] `fix` — perbaikan bug
- [ ] `refactor` — restrukturisasi tanpa mengubah perilaku
- [ ] `docs` — dokumentasi
- [ ] `test` — tes
- [ ] `ci` / `chore` — infrastruktur

## Cara menguji

<!-- Langkah reproduksi / perintah yang dijalankan. -->

```bash
QT_QPA_PLATFORM=offscreen python3 tests/test_app.py
QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py
```

## Checklist

- [ ] Perubahan kecil dan fokus pada satu tujuan
- [ ] `py_compile` dan suite regresi lulus (73/73)
- [ ] Tes dataset nyata lulus bila menyentuh I/O dataset
- [ ] `CHANGELOG.md` diperbarui untuk perubahan yang akan dirilis
- [ ] Dokumentasi (README/AGENTS/GIT_WORKFLOW) diperbarui bila perlu
- [ ] Tidak ada token, kunci, atau data pelanggan yang ikut ter-commit
- [ ] UI dicek manual bila tampilan/perilaku berubah
- [ ] Tidak ada perubahan yang merusak kompatibilitas JSON LabelMe
