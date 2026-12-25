# AHOX (Anti Hoax) — Steganografi Teks ke Video untuk Verifikasi Video Berita

Menyembunyikan teks identitas berita (kode media, ID video, tanggal, judul) **di dalam piksel video**,
tahan kompresi ulang (lihat "Kekuatan Δ"). Teks dibaca kembali langsung dari video, lalu
dibandingkan dengan manifest bertanda tangan Ed25519 untuk membuktikan keaslian.

## Cara kerja singkat

1. **Pesan:** teks diubah ke byte + CRC32, dipecah per 8 byte, lalu ditambah potongan paritas Reed-Solomon.
2. **Per detik video (segmen):** 1 potongan disisipkan, berisi no. segmen + no. potongan + 8 byte data. Semua byte selain no. segmen di-XOR dengan keystream SHA-256, jadi bukan plaintext. Hasilnya 12 byte + 12 byte paritas RS = 192 bit.
3. **Penyisipan:** tiap bit diulang 5× per frame dengan QIM pada rata-rata kecerahan blok grid 40×24 (jendela Hann), dan diulang di semua frame dalam segmen.
4. **Ekstraksi:** voting antar-frame, koreksi Reed-Solomon, rakit ulang pesan (potongan hilang dipulihkan dari paritas), cek CRC32, lalu teks terbaca.
5. **Verifikasi:** teks dibandingkan dengan manifest bertanda tangan, dan pHash tiap segmen dicocokkan untuk mendeteksi bagian yang diedit.

Video minimal sepanjang jumlah potongan. Contoh: judul 38 karakter menjadi 11 potongan, jadi video minimal 11 detik.

## Menjalankan

```bash
cd cekasli
uv venv --python 3.14 .venv && uv pip install -p .venv -r requirements.txt   # sekali saja
.venv/bin/streamlit run app_instan.py   # versi instan: upload, langsung jadi (pengguna umum & perusahaan)
.venv/bin/streamlit run app.py          # versi step by step: tiap langkah algoritma ditampilkan
```

Butuh `ffmpeg` di PATH.

## Versi Windows (`dist/AHOX.exe`)

Satu file untuk Windows 10/11 64-bit, tanpa instalasi: klik dua kali, versi langsung jadi terbuka di jendelanya sendiri. Python, pustaka, dan ffmpeg sudah di dalam.

```bash
windows/build.sh
```

- Video KNUS yang manifestnya ada di `registry/manifests/` saat dirakit bisa dicek. Setelah menyegel video baru, rakit dan kirim ulang.
- Kunci privat tidak ikut dikemas. Saat pertama dibuka, aplikasi membuat sendiri kunci "Perusahaan uji coba" di laptop itu.
- Video yang disegel di laptop lain tidak dikenal di sini (dan sebaliknya), karena kunci publik dan manifest belum dibagikan lewat server.
- Data ada di `%LOCALAPPDATA%\AHOX`; hapus folder itu untuk mencopot.

## Kekuatan Δ

Bawaan Δ=4: PSNR sekitar 50 dB, pola tidak kasat mata. Target utamanya video WhatsApp: satu kiriman asli yang
diukur berukuran 478x850 di 1255 kbps, dan simulasi memakai angka itu. Teks utuh masih terbaca sampai sekitar 300 kbps
di 480p. Pada kompresi lebih berat (480p CRF 28, sekitar 100-150 kbps) segel hilang; naikkan Δ di versi
step by step bila itu penting, dengan risiko pola mulai terlihat. Video lama dengan Δ 10-18 tetap terbaca.

## Isi versi step by step (`app.py`)

1. **Sisipkan:** 7 langkah.
   1. Identitas dan pesan dalam bentuk byte.
   2. Pilih video.
   3. pHash per segmen.
   4. Pesan dipecah jadi potongan, diacak, ditambah RS, lalu menjadi bit.
   5. Lokasi blok dan diagram QIM.
   6. Proses penyisipan dan penandatanganan manifest.
   7. Evaluasi: MSE, RMSE, PSNR, SSIM, bpp, histogram.
2. **Simulasi:** kirim lewat WhatsApp, kompres berat/ekstrem, potong video, ganti isi, ganti isi + salin segel.
3. **Ekstraksi & verifikasi:** 7 langkah.
   1. Pilih video.
   2. Baca blok dan deteksi Δ.
   3. Bit mentah dikoreksi RS menjadi isi segmen.
   4. **Rakit ulang teks dari video.**
   5. Bandingkan dengan manifest dan cek tanda tangan.
   6. Cocokkan pHash.
   7. Putusan dan perbandingan data (BER).

## Uji otomatis

```bash
.venv/bin/python test_core.py      # Δ bawaan
.venv/bin/python test_core.py 14   # Δ kuat, wajib lulus kompresi sangat berat
```

Skenario uji: segel langsung, video tanpa segel, kiriman WhatsApp 1x dan 3x, 480p 500 kbps, 480p/720p/360p CRF tinggi, kompres ganda (pengukuran batas), dipotong, sebagian isi diganti, segel disalin ke konten palsu, dan segel buatan sendiri dengan judul palsu.

## Folder

- `keys/`: kunci privat penerbit (rahasia).
- `registry/`: kunci publik + manifest. Di dunia nyata ini server publik milik media.
- `work/`: video hasil proses.
- `samples/demo_berita.mp4`: video contoh 6,8 detik (terlalu pendek untuk judul bawaan yang butuh 11 detik).
