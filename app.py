"""AHOX (Anti Hoax), versi step by step - aplikasi Streamlit: segel & verifikasi keaslian video berita (steganografi teks -> video).

Jalankan:  .venv/bin/streamlit run app.py
"""
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

import core

WORK = Path(__file__).parent / "work"
WORK.mkdir(exist_ok=True)
SAMPLE = Path(__file__).parent / "samples" / "demo_berita.mp4"
S = st.session_state

st.set_page_config(page_title="AHOX - Step by Step", page_icon="🔏", layout="wide")

if not core.registry():
    core.create_media_key("KNUS", "Kabar Nusantara (demo)")


# ---------------------------------------------------------------- helper langkah
def step(key: str, n: int, title: str) -> bool:
    """Tampilkan judul langkah n jika sudah dibuka."""
    if S.get(key, 1) < n:
        return False
    st.divider()
    st.subheader(f"Langkah {n} — {title}")
    return True


def next_button(key: str, n: int, label: str = "Lanjut ▶") -> bool:
    """Tombol menuju langkah berikutnya; hanya muncul di langkah terakhir yang terbuka."""
    if S.get(key, 1) == n and st.button(label, key=f"{key}-next-{n}", type="primary"):
        S[key] = n + 1
        st.rerun()
    return False


def reset(key: str, keep: int = 1, drop: tuple = ()) -> None:
    S[key] = keep
    for k in drop:
        S.pop(k, None)


def save_upload(up, prefix: str) -> str:
    p = WORK / f"{prefix}_{up.name}"
    p.write_bytes(up.getbuffer())
    return str(p)


def psnr_label(p: float) -> str:
    return "sangat baik (> 40 dB)" if p > 40 else "baik/dapat diterima (30–40 dB)" if p >= 30 else "tidak dapat diterima (< 30 dB)"


def fmt_bits(bits: np.ndarray, group: int = 8) -> str:
    s = "".join(map(str, bits.astype(int)))
    return " ".join(s[i:i + group] for i in range(0, len(s), group))


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("🔏 AHOX")
    st.caption("**Anti Hoax**, versi step by step. Steganografi **teks → video** untuk verifikasi keaslian video berita yang beredar di "
               "WhatsApp / YouTube.")
    st.markdown("**Alur:** penerbit menyegel video → video beredar & dikompres → warga mengecek keasliannya.")
    with st.expander("🔑 Kunci & registri media"):
        reg = core.registry()
        st.dataframe(pd.DataFrame([{"Kode": k, "Nama": v["name"], "Kunci publik": v["public_key"][:16] + "…",
                                    "Punya kunci privat": core.private_key(k) is not None} for k, v in reg.items()]),
                     hide_index=True)
        with st.form("newkey"):
            code = st.text_input("Kode media baru (4 huruf kapital)", max_chars=4).upper()
            name = st.text_input("Nama media")
            if st.form_submit_button("Buat pasangan kunci"):
                if not core.MEDIA_RE.match(code) or not name:
                    st.error("Kode harus 4 huruf A–Z dan nama wajib diisi.")
                elif code in reg:
                    st.error("Kode sudah terdaftar.")
                else:
                    core.create_media_key(code, name)
                    st.success(f"Kunci {code} dibuat.")
                    st.rerun()
        st.caption("Kunci privat: folder `keys/` (rahasia penerbit). Kunci publik + manifest: folder "
                   "`registry/` (di dunia nyata: server publik milik media).")

tab_seal, tab_attack, tab_verify, tab_about = st.tabs(
    ["🔏 1. Sisipkan (Segel)", "🧪 2. Simulasi Penyebaran/Serangan", "🔍 3. Ekstraksi & Verifikasi", "📖 Cara kerja"])

# ================================================================ TAB 1: SEGEL
with tab_seal:
    K = "seal_step"
    st.header("Sisipkan segel ke video")
    st.caption("Penerbit (media berita) menyisipkan teks rahasia berisi identitas video ke setiap frame.")

    # ---- Langkah 1: identitas
    st.subheader("Langkah 1 — Masukkan identitas video")
    reg = core.registry()
    own = [k for k in reg if core.private_key(k) is not None]
    c1, c2, c3 = st.columns(3)
    media = c1.selectbox("Media penerbit", own, format_func=lambda k: f"{k} — {reg[k]['name']}")
    vid = c2.text_input("ID video (1–6 huruf/angka)", value=S.get("seal_vid", "A7F3K2"), max_chars=6).upper()
    day = c3.date_input("Tanggal rilis", value=date.today())
    title = st.text_input("Judul berita (ikut disembunyikan di dalam video)",
                          value="Banjir di Kota Contoh, warga mengungsi", max_chars=120)
    delta = st.select_slider("Kekuatan penyisipan Δ (lebih besar = lebih tahan kompresi, tapi polanya makin terlihat)",
                             options=core.DELTA_CHOICES, value=core.DEFAULT_DELTA)
    valid_id = bool(core.ID_RE.match(vid)) and bool(title.strip())
    if not core.ID_RE.match(vid):
        st.error("ID video hanya boleh huruf A–Z dan angka 0–9, maksimal 6 karakter.")
    elif not title.strip():
        st.error("Judul berita wajib diisi.")
    elif core.load_manifest(media, vid) is not None and "seal_stats" not in S:
        st.warning(f"ID {media}-{vid} sudah pernah disegel; manifest lama akan ditimpa.")
    message = core.build_message(media, vid, day.isoformat(), title) if valid_id else b""
    if valid_id:
        n_chunks = len(core.chunks_of(message))
        k_data = len(message) // core.CHUNK
        st.markdown("**Pesan rahasia yang akan disembunyikan di video** (diubah ke byte, bukan disimpan sebagai teks biasa):")
        st.dataframe(pd.DataFrame(core.message_fields(message)), hide_index=True, width="stretch")
        st.info(f"Pesan = **{len(message)} byte** → dipecah jadi **{k_data} potongan data** @ {core.CHUNK} byte + "
                f"**{n_chunks - k_data} potongan paritas** Reed-Solomon = **{n_chunks} potongan**. Setiap detik video "
                f"membawa 1 potongan, jadi video minimal **{n_chunks} detik** agar pesan lengkap. Paritas membuat "
                f"pesan tetap bisa dirakit walau {n_chunks - k_data} potongan hilang.")
    S["seal_vid"] = vid
    if valid_id:
        next_button(K, 1)

    # ---- Langkah 2: upload video
    if step(K, 2, "Pilih video"):
        up = st.file_uploader("Upload video (MP4/MOV/MKV, disarankan ≤ 30 detik)", type=["mp4", "mov", "mkv", "avi", "webm"],
                              key="seal_up")
        use_sample = st.checkbox("Pakai video contoh (samples/demo_berita.mp4)", value=up is None)
        src = save_upload(up, "src") if up and not use_sample else str(SAMPLE)
        if S.get("seal_src") != src:
            S["seal_src"] = src
            reset(K, 2, ("seal_info", "seal_stats", "seal_out", "seal_manifest"))
        info = core.video_info(src)
        c1, c2 = st.columns([2, 1])
        c1.video(src)
        dur = info["frames_meta"] / info["fps"] if info["fps"] else 0
        c2.metric("Resolusi", f"{info['width']}×{info['height']}")
        c2.metric("FPS", f"{info['fps']:.2f}")
        c2.metric("Durasi (perkiraan)", f"{dur:.1f} s")
        if dur > 60:
            st.warning("Video panjang akan lama diproses. Untuk demo, potong ke ≤ 30 detik.")
        need = len(core.chunks_of(message))
        fits = dur >= need
        if not fits:
            st.error(f"Video terlalu pendek: perlu minimal {need} detik untuk pesan ini (sekarang {dur:.1f} detik). "
                     f"Perpendek judul (maks ±{core.max_title_bytes(int(dur))} byte untuk video ini) atau pakai video "
                     "lebih panjang.")
        if S.get(K) == 2 and fits and st.button("Analisis video ▶", type="primary"):
            bar = st.progress(0.0, "Membaca frame & menghitung sidik jari…")
            S["seal_info"] = core.analyze(src, progress=lambda p: bar.progress(p))
            S[K] = 3
            st.rerun()

    # ---- Langkah 3: segmen & pHash
    if step(K, 3, "Pembagian segmen & sidik jari visual (pHash)"):
        info = S["seal_info"]
        st.markdown(
            f"Video berisi **{info['frames']} frame** ({info['duration']:.1f} detik) → dibagi menjadi "
            f"**{info['segments']} segmen** @ {core.SEG_SEC:.0f} detik. Untuk tiap segmen, semua frame dirata-rata, "
            "diperkecil ke 32×32, lalu dihitung **pHash** (DCT, ambil 8×8 frekuensi rendah, bandingkan dengan median "
            "→ 64 bit). pHash ini disimpan di manifest dan nanti dipakai untuk mendeteksi gambar yang diedit.")
        segs = list(range(info["segments"]))
        for row in range(0, len(segs), 5):
            cols = st.columns(5)
            for c, s in zip(cols, segs[row:row + 5]):
                c.image(core.rgb(info["seg_thumb"][s]), caption=f"Segmen {s} ({s:.0f}–{s + 1:.0f} s)")
                c.image(core.phash_img(info["seg_phash"][s], 8), caption=f"pHash {info['seg_phash'][s]}")
        next_button(K, 3)

    # ---- Langkah 4: teks -> bit
    if step(K, 4, "Pesan → potongan per detik → diacak → Reed-Solomon → bit"):
        info = S["seal_info"]
        chunks = core.chunks_of(message)
        k_data = len(message) // core.CHUNK
        st.markdown("**a. Pesan dipecah menjadi potongan.** Segmen ke-*s* membawa potongan ke-(*s* mod "
                    f"{len(chunks)}), jadi video {info['segments']} detik membawa pesan ini "
                    f"{info['segments'] / len(chunks):.1f}× (makin panjang video, makin banyak cadangan).")
        st.dataframe(pd.DataFrame([{
            "Potongan": i, "Jenis": "data" if i < k_data else "paritas RS",
            "Isi (hex)": c.hex(" "), "Isi (teks)": c.decode("latin-1").translate(core._PRINTABLE),
            "Dibawa segmen": ", ".join(str(s) for s in range(i, info["segments"], len(chunks)))}
            for i, c in enumerate(chunks)]), hide_index=True, width="stretch")
        sseg = st.number_input("b. Lihat isi segmen ke-", 0, info["segments"] - 1, 0)
        payload = core.payload_for(message, sseg)
        code, bits = core.encode_payload(payload)
        _, pidx, ptot, pdata = core.unpack_payload(payload)
        st.markdown(f"Segmen {sseg} membawa **potongan {pidx + 1}/{ptot}** "
                    f"(“{pdata.decode('latin-1').translate(core._PRINTABLE)}”). Semua byte selain "
                    "no. segmen di-XOR dengan keystream SHA-256 (*whitening*), jadi yang disisipkan bukan teks "
                    "terbaca dan polanya acak:")
        st.dataframe(pd.DataFrame(core.payload_fields(message, sseg)), hide_index=True, width="stretch")
        c1, c2, c3 = st.columns(3)
        c1.metric("Data", f"{core.PAYLOAD_LEN} byte")
        c2.metric("Paritas Reed-Solomon", f"{core.RS_NSYM} byte", help="Bisa memperbaiki hingga 6 byte rusak, "
                  "atau 12 byte yang ditandai ragu (erasure).")
        c3.metric("Codeword", f"{core.CODE_LEN} byte = {core.CODE_BITS} bit")
        st.markdown("**Codeword (hex)** — 12 byte data (sudah diacak) | 12 byte paritas:")
        st.code(f"{code[:core.PAYLOAD_LEN].hex(' ')}  |  {code[core.PAYLOAD_LEN:].hex(' ')}")
        st.markdown(f"**{core.CODE_BITS} bit yang akan disisipkan:**")
        st.code(fmt_bits(bits))
        st.caption(f"Setiap bit ditulis **{core.REPEATS}×** di blok berbeda dalam satu frame "
                   f"({core.CODE_BITS} × {core.REPEATS} = {core.CODE_BITS * core.REPEATS} blok), dan diulang di "
                   "semua frame segmen itu (±30 frame). Pengulangan inilah yang membuat segel tahan kompresi.")
        next_button(K, 4)

    # ---- Langkah 5: lokasi penyisipan
    if step(K, 5, "Lokasi penyisipan di dalam frame"):
        info = S["seal_info"]
        frame = next(core.iter_frames(S["seal_src"]))
        bits = core.encode_payload(core.payload_for(message, 0))[1]
        bb = core.block_bits_for(bits)
        st.markdown(
            f"Frame dibagi grid **{core.GRID_W}×{core.GRID_H} = {core.N_BLOCKS} blok**. Warna = bit yang disisipkan "
            "di blok itu (🟦 biru = 0, 🟧 oranye = 1). Warna paling pekat di tengah blok karena bobot "
            "jendela Hann paling besar di tengah dan nol di tepi.")
        c1, c2 = st.columns([3, 2])
        c1.image(core.draw_grid(frame, bb), caption="Frame 0 + peta bit per blok")
        c2.image(core.crop_zoom(core.draw_grid(frame, bb)), caption="Perbesaran pojok kiri-atas (6×10 blok)")
        c2.image(core.bits_map(bb, 8), caption=f"Peta bit {core.GRID_W}×{core.GRID_H} (urutan blok diacak, seed publik)")

        st.markdown("**Cara 1 bit disisipkan — QIM (Quantization Index Modulation)**  \n"
                    "Hitung rata-rata kecerahan berbobot blok *m*, lalu geser ke titik kisi terdekat: "
                    f"kelipatan Δ={delta} untuk bit 0, atau kelipatan Δ + Δ/2 untuk bit 1. "
                    "Saat ekstraksi cukup dilihat: *m* lebih dekat ke kisi biru atau oranye?")
        means = core.frame_means(frame)
        targets = core.qim_targets(means, bb, delta)
        rows = []
        for b in core.SLOTS[:, 0].tolist() + core.SLOTS[0, 1:6].tolist():
            rows.append({"Blok": b, "Baris, kolom": f"{b // core.GRID_W}, {b % core.GRID_W}",
                         "Bit": int(bb[b]), "Rata-rata asli m": round(float(means[b]), 2),
                         "Target": round(float(targets[b]), 2), "Geser": round(float(targets[b] - means[b]), 2)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption(f"5 baris pertama = bit ke-0 yang ditulis di 5 blok berbeda (salinan).")
        pick = st.selectbox("Gambarkan QIM untuk blok", [r["Blok"] for r in rows])
        st.image(core.qim_diagram(float(means[pick]), int(bb[pick]), delta),
                 caption="Titik biru = kisi bit 0, oranye = kisi bit 1, panah = pergeseran rata-rata blok")
        next_button(K, 5)

    # ---- Langkah 6: proses penyisipan
    if step(K, 6, "Proses penyisipan & penandatanganan manifest"):
        info = S["seal_info"]
        if "seal_stats" not in S:
            if st.button("🔏 Sisipkan ke semua frame sekarang", type="primary"):
                out = str(WORK / f"tersegel_{media}-{vid}.mp4")
                bar = st.progress(0.0, "Menyisipkan & menulis video (H.264)…")
                S["seal_stats"] = core.embed_video(S["seal_src"], out, message, delta,
                                                   progress=lambda p: bar.progress(p))
                man = core.build_manifest(info, media, reg[media]["name"], vid, title, day.isoformat(), delta,
                                          core.private_key(media))
                core.publish_manifest(man)
                S["seal_out"], S["seal_manifest"] = out, man
                S["verify_src"] = out
                st.rerun()
        else:
            stt = S["seal_stats"]
            orig, steg, fi = stt["example"]
            st.success(f"Selesai. Video tersegel: `{S['seal_out']}`")
            c1, c2, c3 = st.columns(3)
            c1.image(core.rgb(orig), caption=f"Asli (frame {fi})")
            c2.image(core.rgb(steg), caption="Tersegel — terlihat sama")
            c3.image(core.diff_heatmap(orig, steg), caption="Selisih ×20 — gundukan halus di tiap blok")
            st.markdown("**Manifest** (ditandatangani kunci privat media dengan Ed25519, lalu dipublikasikan ke registri):")
            st.json(S["seal_manifest"], expanded=False)
            next_button(K, 6, "Lihat hasil & evaluasi ▶")

    # ---- Langkah 7: hasil & evaluasi
    if step(K, 7, "Hasil & evaluasi (kapasitas, distorsi, keamanan)"):
        stt = S["seal_stats"]
        mdf = pd.DataFrame(stt["metrics"])
        ps = float(mdf["PSNR"].replace(np.inf, np.nan).mean())
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("MSE rata-rata", f"{mdf['MSE'].mean():.3f}")
        c2.metric("RMSE rata-rata", f"{mdf['RMSE'].mean():.3f}")
        c3.metric("PSNR rata-rata", f"{ps:.2f} dB", help=psnr_label(ps))
        c4.metric("SSIM rata-rata", f"{mdf['SSIM'].mean():.4f}")
        st.markdown(f"Kategori PSNR: **{psnr_label(ps)}**")
        st.markdown("**Distorsi per frame**")
        st.line_chart(mdf.set_index("frame")[["PSNR"]], height=200)
        st.line_chart(mdf.set_index("frame")[["SSIM"]], height=200)
        st.markdown("**Kapasitas**")
        info = S["seal_info"]
        st.dataframe(pd.DataFrame([
            {"Ukuran": "Bit tertanam per frame (termasuk paritas)", "Nilai": f"{core.CODE_BITS} bit"},
            {"Ukuran": "Isi per segmen (1 detik)", "Nilai": f"{core.PAYLOAD_LEN} byte = 2 no. segmen + 2 no. potongan + {core.CHUNK} pesan"},
            {"Ukuran": "Kapasitas (bpp, termasuk paritas)", "Nilai": f"{stt['bpp']:.2e} bit/piksel"},
            {"Ukuran": "Kapasitas bersih (bpp)", "Nilai": f"{stt['net_bpp']:.2e} bit/piksel"},
            {"Ukuran": "Laju pesan", "Nilai": f"{core.CHUNK} byte pesan per detik video"},
            {"Ukuran": "Pesan video ini", "Nilai": f"{len(message)} byte → {len(core.chunks_of(message))} potongan (termasuk paritas), "
                                                   f"tersimpan {info['segments'] / len(core.chunks_of(message)):.1f}× di video"},
        ]), hide_index=True, width="stretch")
        st.caption("Kapasitas sengaja kecil: setiap bit diulang ±150× per detik (5 blok × 30 frame) demi ketahanan.")
        st.markdown("**Keamanan statistik — histogram luminansi asli vs tersegel**")
        h = pd.DataFrame({"Asli": stt["hist_orig"], "Tersegel": stt["hist_stego"]})
        st.line_chart(h, height=220)
        ho, hs = stt["hist_orig"] / stt["hist_orig"].sum(), stt["hist_stego"] / stt["hist_stego"].sum()
        st.caption(f"Korelasi histogram: {np.corrcoef(ho, hs)[0, 1]:.5f} · Jarak Bhattacharyya: "
                   f"{-np.log(np.sum(np.sqrt(ho * hs)) + 1e-12):.6f} (mendekati 0 = sulit dibedakan).")
        c1, c2 = st.columns(2)
        c1.download_button("⬇️ Unduh video tersegel", Path(S["seal_out"]).read_bytes(),
                           file_name=Path(S["seal_out"]).name, mime="video/mp4")
        import json
        c2.download_button("⬇️ Unduh manifest (JSON)", json.dumps(S["seal_manifest"], indent=2),
                           file_name=f"{media}-{vid}.json", mime="application/json")
        st.info("Lanjut ke tab **🧪 2** untuk mensimulasikan kompresi WhatsApp/YouTube atau edit hoaks, "
                "atau langsung ke tab **🔍 3** untuk verifikasi.")

# ================================================================ TAB 2: SERANGAN
with tab_attack:
    st.header("Simulasi penyebaran & manipulasi")
    st.caption("Uji ketahanan: kirim lewat WhatsApp, kompres lebih berat, atau edit seperti pembuat hoaks.")
    sealed_files = sorted(WORK.glob("tersegel_*.mp4"))
    up = st.file_uploader("Video sumber (atau pilih video tersegel di bawah)", type=["mp4", "mov", "mkv"], key="atk_up")
    if up:
        a_src = save_upload(up, "atk")
    elif sealed_files:
        a_src = str(st.selectbox("Video tersegel", sealed_files, format_func=lambda p: p.name))
    else:
        a_src = None
        st.info("Belum ada video tersegel. Buat dulu di tab 1.")
    if a_src:
        dur = (lambda i: i["frames_meta"] / i["fps"])(core.video_info(a_src))
        kind = st.radio("Jenis serangan", [
            "Kirim lewat WhatsApp (480p, ±1250 kbps)", "Kompres sangat berat (480p, CRF 28)", "Kompres berat HD (720p, CRF 26)",
            "Kompres ekstrem (360p, CRF 30)", "Potong video (trim)",
            "Ganti sebagian isi (hoaks, tanpa segel)", "Ganti sebagian isi + SALIN segel asli (hoaks canggih)"])
        a, b = 0.0, dur
        if kind.startswith(("Potong", "Ganti")):
            a, b = st.slider("Rentang detik", 0.0, float(dur), (min(2.0, dur / 3), min(4.0, dur * 2 / 3)), 0.1)
        wa_after = kind.startswith("Ganti") and st.checkbox("Lalu kirim lewat WhatsApp (realistis: hoaks disebar lewat WA)",
                                                            value=True)
        if st.button("▶ Jalankan simulasi", type="primary"):
            name = Path(a_src).stem
            with st.spinner("Memproses video…"):
                if kind.startswith("Kirim lewat WhatsApp"):
                    out = WORK / f"{name}__wa.mp4"
                    core.attack_whatsapp(a_src, str(out))
                elif kind.startswith("Kompres sangat berat"):
                    out = WORK / f"{name}__480p_berat.mp4"
                    core.attack_whatsapp(a_src, str(out), crf=28)
                elif kind.startswith("Kompres berat HD"):
                    out = WORK / f"{name}__720p_berat.mp4"
                    core.attack_whatsapp(a_src, str(out), height=720, crf=26)
                elif kind.startswith("Kompres ekstrem"):
                    out = WORK / f"{name}__360p.mp4"
                    core.attack_whatsapp(a_src, str(out), height=360, crf=30)
                elif kind.startswith("Potong"):
                    out = WORK / f"{name}__potong_{a:.1f}-{b:.1f}.mp4"
                    core.attack_trim(a_src, str(out), a, b)
                else:
                    copy = "SALIN" in kind
                    out = WORK / f"{name}__ganti{'_salin' if copy else ''}_{a:.1f}-{b:.1f}.mp4"
                    core.attack_replace(a_src, str(out), a, b, copy_seal=copy)
                    if wa_after:
                        out2 = out.with_name(out.stem + "__wa.mp4")
                        core.attack_whatsapp(str(out), str(out2))
                        out = out2
            S["atk_out"] = str(out)
            S["verify_src"] = str(out)
        if S.get("atk_out"):
            c1, c2 = st.columns(2)
            c1.markdown("**Sebelum**")
            c1.video(a_src)
            c2.markdown(f"**Sesudah** — `{Path(S['atk_out']).name}` "
                        f"({Path(S['atk_out']).stat().st_size / 1e6:.2f} MB, "
                        f"{core.video_info(S['atk_out'])['height']}p)")
            c2.video(S["atk_out"])
            st.success("Video hasil simulasi sudah dipilih otomatis di tab 🔍 3.")
            st.download_button("⬇️ Unduh hasil", Path(S["atk_out"]).read_bytes(), file_name=Path(S["atk_out"]).name)
    st.caption("Catatan: simulasi memakai ffmpeg (H.264 + resize) sebagai perkiraan; untuk laporan, uji juga dengan "
               "mengirim video sungguhan lewat WhatsApp lalu mengunduhnya kembali.")

# ================================================================ TAB 3: VERIFIKASI
with tab_verify:
    K = "ver_step"
    st.header("Ekstraksi teks & verifikasi keaslian")
    st.caption("Sisi warga/pemeriksa fakta: upload video yang beredar, aplikasi membaca segel dan mencocokkan isinya.")

    st.subheader("Langkah 1 — Pilih video yang akan dicek")
    up = st.file_uploader("Upload video yang beredar", type=["mp4", "mov", "mkv", "avi", "webm", "3gp"], key="ver_up")
    files = sorted(WORK.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    if up:
        v_src = save_upload(up, "cek")
    elif files:
        names = [str(p) for p in files] + [str(SAMPLE)]
        default = names.index(S["verify_src"]) if S.get("verify_src") in names else 0
        v_src = st.selectbox("…atau pilih file yang ada", names, index=default, format_func=lambda p: Path(p).name)
    else:
        v_src = str(SAMPLE)
        st.caption("Memakai video contoh (belum disegel).")
    if S.get("ver_src") != v_src:
        S["ver_src"] = v_src
        reset(K, 1, ("ver_info", "ver_frames", "ver_delta", "ver_res", "ver_dscan"))
    c1, c2 = st.columns([2, 1])
    c1.video(v_src)
    vi = core.video_info(v_src)
    c2.metric("Resolusi", f"{vi['width']}×{vi['height']}")
    c2.metric("FPS", f"{vi['fps']:.2f}")
    c2.metric("Ukuran file", f"{Path(v_src).stat().st_size / 1e6:.2f} MB")
    if S.get(K) == 1 and st.button("Baca video ▶", type="primary"):
        bar = st.progress(0.0, "Menghitung rata-rata berbobot tiap blok di setiap frame…")
        S["ver_info"] = core.read_video(v_src, progress=lambda p: bar.progress(p))
        S[K] = 2
        st.rerun()

    # ---- Langkah 2: baca blok & deteksi kekuatan
    if step(K, 2, "Baca rata-rata blok & deteksi kekuatan Δ"):
        info = S["ver_info"]
        if "ver_dscan" not in S:
            with st.spinner("Mencoba setiap nilai Δ…"):
                idx = np.linspace(0, len(info["means"]) - 1, min(len(info["means"]), 10)).astype(int)
                scan = []
                for d in core.DELTA_CHOICES:
                    sc = core.soft_code(info["means"], d)
                    ok = sum(core.decode_codeword(sc[max(0, i - 14): i + 15].sum(0))[0] is not None for i in idx)
                    scan.append({"Δ": d, "Sampel berhasil di-decode": f"{ok}/{len(idx)}", "_ok": ok})
                S["ver_dscan"] = scan
                S["ver_delta"] = core.detect_delta(info["means"])
        st.markdown(f"Video dibaca: **{info['frames']} frame**. Setiap frame → {core.N_BLOCKS} nilai rata-rata blok "
                    "(grid relatif, jadi tetap cocok walau video sudah di-resize).")
        st.dataframe(pd.DataFrame(S["ver_dscan"]).drop(columns="_ok"), hide_index=True)
        d = S["ver_delta"]
        if d is None:
            st.error("Tidak ada Δ yang menghasilkan data valid. Kemungkinan video ini tidak tersegel, atau segel "
                     "rusak total. Ekstraksi tetap dilanjutkan dengan Δ bawaan.")
            d = core.DEFAULT_DELTA
        else:
            st.success(f"Kekuatan terdeteksi: **Δ = {d}**")
        fi = st.slider("Lihat frame", 0, info["frames"] - 1, min(15, info["frames"] - 1), key="ver_f2")
        soft = core.soft_blocks(info["means"][fi], d)
        c1, c2 = st.columns(2)
        c1.image(core.draw_grid(info["sample"]), caption="Grid blok di video yang diperiksa")
        c2.image(core.soft_map(soft, 12), caption=f"Bit terbaca per blok, frame {fi}: biru = 0, oranye = 1, gelap = ragu")
        st.caption("Nilai soft = cos(2π·m/Δ): +1 tepat di kisi bit 0, −1 tepat di kisi bit 1. Blok yang rusak oleh "
                   "kompresi bernilai mendekati 0 (gelap).")
        if S.get(K) == 2 and st.button("Decode ▶", type="primary"):
            bar = st.progress(0.0, "Decode Reed-Solomon tiap frame (dengan voting antar-frame)…")
            S["ver_frames"] = core.decode_frames(info["means"], d, info["fps"], progress=lambda p: bar.progress(p))
            S["ver_d_used"] = d
            S["ver_res"] = core.verify(info, S["ver_frames"], core.registry())
            S[K] = 3
            st.rerun()

    # ---- Langkah 3: bit mentah -> koreksi
    if step(K, 3, "Bit mentah → koreksi Reed-Solomon → isi segmen"):
        info, frames = S["ver_info"], S["ver_frames"]
        meth = pd.Series([f["method"] for f in frames]).value_counts().rename_axis("Cara decode").reset_index(name="Jumlah frame")
        c1, c2 = st.columns([1, 2])
        c1.dataframe(meth, hide_index=True)
        c2.markdown("- **1 frame**: frame itu sendiri cukup.\n- **voting N frame**: nilai soft N frame tetangga "
                    "dijumlahkan dulu (isi sama dalam 1 segmen), lalu di-decode.\n- **diisi dari frame tetangga**: "
                    "celah pendek di batas segmen.\n- **ditolak**: hasil decode yang hanya muncul di < 3 frame "
                    "(kemungkinan miskoreksi).\n- **gagal**: tidak ada data valid.")
        fi = st.slider("Detail frame", 0, info["frames"] - 1, min(15, info["frames"] - 1), key="ver_f3")
        r = frames[fi]
        st.markdown(f"**Frame {fi}** — cara: *{r['method']}*")
        raw = r["raw_bits"]
        if r["payload"] is not None:
            good = core.encode_payload(r["payload"])[1]
            diff = raw != good
            st.markdown(f"Bit mentah frame ini (sebelum koreksi), **{int(diff.sum())} dari {core.CODE_BITS} bit salah** "
                        f"(BER {diff.mean():.3f}). Bit yang salah ditandai `_`:")
            st.code(fmt_bits(np.where(diff, 9, raw)).replace("9", "_"))
            st.markdown("Setelah koreksi (codeword benar):")
            st.code(fmt_bits(good))
            p = core.unpack_payload(r["payload"])
            st.markdown(f"12 byte data yang disisipkan (masih teracak): `{r['payload'].hex(' ')}` → setelah XOR "
                        f"keystream segmen {p[0]}:")
            st.success(f"**{core.payload_text(p)}**" + (f" · byte dikoreksi RS: {r['corrected']}" if r["corrected"] >= 0 else ""))
        else:
            st.code(fmt_bits(raw))
            st.error("Frame ini tidak menghasilkan data valid.")
        next_button(K, 3)

    # ---- Langkah 4: rakit pesan
    if step(K, 4, "Rakit ulang pesan rahasia dari potongan-potongan"):
        info, res = S["ver_info"], S["ver_res"]
        asm = res["assembled"]
        if not asm["total"]:
            st.error("Tidak ada potongan pesan yang terbaca di video ini.")
        else:
            fps = info["fps"]
            rows = []
            for i, c in enumerate(asm["chunks"]):
                segs = sorted({k[0] for k in res["groups"] if k[1] == i and k[2] == asm["total"]})
                rows.append({"Potongan": i, "Jenis": "data" if i < (asm["data_chunks"] or 0) else "paritas RS",
                             "Dari segmen": ", ".join(map(str, segs)) or "-",
                             "Isi (hex)": c.hex(" ") if c else "—",
                             "Status": "terbaca" if c else "HILANG"})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            miss = sum(c is None for c in asm["chunks"])
            par = asm["total"] - (asm["data_chunks"] or 0)
            st.caption(f"{asm['total'] - miss}/{asm['total']} potongan terbaca. Paritas Reed-Solomon tingkat pesan "
                       f"bisa memulihkan hingga {par} potongan yang hilang.")
            if asm["parsed"]:
                if asm["recovered"]:
                    st.info(f"{asm['recovered']} potongan yang hilang dipulihkan dari paritas.")
                st.markdown("**Pesan hasil rakitan (byte):**")
                st.dataframe(pd.DataFrame(core.message_fields(asm["message"])), hide_index=True, width="stretch")
                p = asm["parsed"]
                st.success("### 📜 Teks tersembunyi yang terbaca dari video\n"
                           f"- **Media:** {p['media']}\n- **ID video:** {p['video_id']}\n"
                           f"- **Tanggal:** {p['date']}\n- **Judul:** {p['title']}\n\n"
                           "CRC32 cocok: pesan utuh, tidak ada bit yang rusak.")
            else:
                st.warning("Pesan belum bisa dirakit utuh (terlalu banyak potongan hilang). Video mungkin terlalu "
                           "pendek, terpotong, atau dikompres sangat berat.")
        next_button(K, 4)

    # ---- Langkah 5: manifest & tanda tangan
    if step(K, 5, "Bandingkan dengan manifest resmi & cek tanda tangan digital"):
        res = S["ver_res"]
        man = res["manifest"]
        if man is None:
            st.error("Manifest TIDAK ditemukan: teks di video ini tidak pernah diterbitkan oleh media terdaftar.")
        else:
            media_, vid_ = man["media"], man["video_id"]
            st.markdown(f"Manifest: `registry/manifests/{media_}-{vid_}.json`")
            ent = core.registry().get(media_, {})
            st.markdown(f"Kunci publik **{ent.get('name', '?')}**: `{ent.get('public_key', '-')}`")
            st.markdown(f"Tanda tangan manifest: `{man['signature'][:64]}…`")
            if res["manifest_status"] == "valid":
                st.success("✅ Tanda tangan VALID — manifest benar diterbitkan oleh media ini dan tidak diubah.")
            else:
                st.error(f"❌ Tanda tangan {str(res['manifest_status']).upper()}.")
            if res["text_check"]:
                st.markdown("**Teks dari video vs teks di manifest bertanda tangan:**")
                st.dataframe(pd.DataFrame(res["text_check"]), hide_index=True, width="stretch")
            st.json(man, expanded=False)
        next_button(K, 5)

    # ---- Langkah 6: pHash
    if step(K, 6, "Cocokkan sidik jari visual tiap segmen"):
        res = S["ver_res"]
        if not res["segments"]:
            st.warning("Tidak ada segmen yang bisa dicocokkan.")
        else:
            st.markdown(f"pHash dihitung ulang dari video yang diperiksa, lalu dibandingkan dengan manifest. "
                        f"Jarak Hamming ≤ {core.HASH_MAX_DIST}/64 = gambar sama (kompresi wajar mengubah beberapa bit).")
            st.dataframe(pd.DataFrame([{"Segmen": s["seg"], "Detik": f"{s['t0']:.1f}–{s['t1']:.1f}",
                                        "Sumber": s["source"], "pHash manifest": s["phash_manifest"],
                                        "pHash sekarang": s["phash_now"], "Jarak": s["distance"],
                                        "Cocok": "✅" if s["ok"] else "❌"} for s in res["segments"]]),
                         hide_index=True, width="stretch")
            pick = st.selectbox("Bandingkan visual segmen", range(len(res["segments"])),
                                format_func=lambda i: f"Segmen {res['segments'][i]['seg']}")
            s = res["segments"][pick]
            c1, c2, c3 = st.columns(3)
            c1.image(core.phash_img(s["phash_manifest"]), caption="pHash di manifest")
            c2.image(core.phash_img(s["phash_now"]), caption="pHash video ini")
            xor = core.phash_bits(s["phash_manifest"]) ^ core.phash_bits(s["phash_now"])
            c3.image(np.kron(xor * 255, np.ones((16, 16))).astype(np.uint8), caption=f"Bit berbeda: {int(xor.sum())}")
        next_button(K, 6, "Lihat putusan ▶")

    # ---- Langkah 7: putusan
    if step(K, 7, "Putusan & perbandingan data"):
        res, info = S["ver_res"], S["ver_info"]
        man = res["manifest"]
        p = res["assembled"]["parsed"]
        if res["verdict"] == "asli":
            st.success(f"## ✅ ASLI\nVideo ini benar dari **{man['media_name']}**, dirilis {man['date']}, "
                       f"berjudul “{man['title']}”, dan isinya tidak diubah.")
        elif res["verdict"] == "diubah":
            st.warning(f"## ⚠️ DIUBAH\nVideo berasal dari **{man['media_name']}** ({man['date']}), "
                       "tetapi ada bagian yang dimanipulasi.")
        else:
            st.error("## ❌ TIDAK TERVERIFIKASI / PALSU\nTidak ada segel yang sah. Sumber video tidak bisa dipastikan.")
        st.image(core.timeline(res["status"]), caption="Garis waktu video (kiri = awal)")
        st.markdown("🟩 asli · 🟢 segel tak terbaca (kompresi berat) tapi isi cocok · 🟨 diubah · 🟥 tanpa segel & isi beda")
        for i in res["issues"]:
            st.markdown(f"- ⚠️ {i}")
        for i in res.get("notes", []):
            st.markdown(f"- ℹ️ {i}")

        st.markdown("### Apakah data hasil ekstraksi sama dengan data asli?")
        if res["text_check"]:
            st.dataframe(pd.DataFrame(res["text_check"]), hide_index=True, width="stretch")
        ref = bytes.fromhex(man["message"]) if man else res["assembled"]["message"]
        if ref:
            ber = pd.DataFrame(core.ber_per_frame(S["ver_frames"], ref, info["fps"]))
            exact = sum(f["payload"] is not None and f["payload"] == core.payload_for(ref, core.unpack_payload(f["payload"])[0])
                        for f in S["ver_frames"])
            c1, c2, c3 = st.columns(3)
            c1.metric("BER mentah rata-rata (sebelum koreksi)", f"{ber['BER'].mean():.3f}")
            c2.metric("Frame yang datanya persis sama", f"{exact}/{len(S['ver_frames'])}")
            c3.metric("Pesan utuh sama persis?", "Ya ✅" if p and res["assembled"]["message"] == ref else "Tidak ❌")
            st.line_chart(ber.set_index("frame"), height=200)
            st.caption("BER mentah = proporsi bit salah per frame sebelum koreksi (dibanding isi yang seharusnya "
                       "menurut manifest). Setelah voting antar-frame dan Reed-Solomon, pesan yang dirakit identik "
                       "byte-per-byte dengan pesan asli (dicek CRC32 dan dibandingkan dengan manifest).")

# ================================================================ TAB 4: CARA KERJA
with tab_about:
    st.header("Cara kerja AHOX")
    st.markdown(f"""
**Masalah:** video hoaks sering memakai potongan video berita asli yang diedit, lalu disebar lewat WhatsApp.
Watermark yang terlihat mudah dipotong; metadata hilang saat video dikompres ulang.

**Solusi:** steganografi **teks → video** yang **tahan kompresi**. Identitas berita (media, ID, tanggal, judul)
disembunyikan di dalam piksel video, ditambah **tanda tangan digital** untuk membuktikan keasliannya.

| Tahap | Penerbit (sisipkan) | Pemeriksa (ekstraksi) |
|---|---|---|
| 1 | Teks (media, ID, tanggal, judul) → byte + CRC32 → potongan {core.CHUNK} byte + potongan paritas RS | Baca rata-rata blok tiap frame |
| 2 | Tiap detik (segmen) membawa 1 potongan: no. segmen + no. potongan + data, diacak XOR SHA-256 | Decode QIM → bit, voting antar-frame |
| 3 | 12 byte + 12 byte Reed-Solomon = {core.CODE_BITS} bit, tiap bit {core.REPEATS}× per frame (QIM, blok {core.GRID_W}×{core.GRID_H}) | Koreksi Reed-Solomon → isi segmen |
| 4 | Hitung pHash tiap segmen, tanda tangani manifest (teks + pHash) dengan Ed25519 | Rakit ulang pesan dari potongan → teks |
| 5 | Publikasikan manifest ke registri | Bandingkan teks & pHash dengan manifest → putusan per detik |

**Kenapa tahan WhatsApp/YouTube?**
- Bit disimpan di **rata-rata kecerahan blok besar** (frekuensi rendah), bagian yang paling dipertahankan oleh kompresi H.264.
- Grid **relatif terhadap ukuran frame**, jadi resize 1080p → 480p tidak menggeser posisi blok.
- Geseran berbentuk **gundukan Hann** (nol di tepi blok): tidak tampak kotak-kotak dan tidak bocor ke blok tetangga saat di-blur atau di-resize.
- Setiap bit diulang {core.REPEATS}× per frame dan ±30× antar-frame, lalu dikoreksi **Reed-Solomon** dengan *erasure* (soft-decision).
- Pesan juga dilindungi **Reed-Solomon tingkat pesan**: potongan yang hilang dipulihkan dari potongan paritas, dan pesan diulang bila video lebih panjang.

**Kenapa sulit dipalsukan?**
- Siapa pun bisa membaca teks di video (algoritmanya publik), tapi hanya media pemilik kunci privat yang bisa membuat **manifest bertanda tangan** yang cocok.
- Teks palsu yang disisipkan sendiri → tidak sama dengan manifest → ❌ palsu.
- Segel asli yang disalin ke gambar lain → pHash tidak cocok → ⚠️ diubah (diuji di tab 2).

**Keterbatasan (cantumkan di laporan):**
- Kapasitas kecil ({core.CHUNK} byte pesan per detik video), karena kapasitas ditukar dengan ketahanan. Video harus cukup panjang untuk memuat pesan.
- Whitening (XOR SHA-256) hanya menyamarkan pola, **bukan enkripsi**: siapa pun yang tahu algoritmanya bisa membaca teks.
- Edit kecil (mis. mengganti wajah atau teks kecil) belum tentu mengubah pHash global segmen.
- Crop, zoom, rotasi, atau merekam layar menggeser grid, sehingga segel bisa hilang.
- Δ={core.DEFAULT_DELTA} (bawaan) tidak kasat mata dan tahan kiriman WhatsApp (±1250 kbps di 480p), tetapi segelnya hilang pada kompresi jauh lebih berat (di bawah ±300 kbps). Δ lebih besar lebih tahan, tetapi polanya mulai terlihat.
- Kompresi ganda yang sangat berat (mis. 480p lalu 360p) membuat segel sebagian besar tak terbaca. Aplikasi lalu jatuh ke pencocokan isi (pHash).
- Posisi blok publik: penyerang yang paham algoritma bisa *menghapus* segel. Hasilnya video jadi "tidak terverifikasi", bukan "asli palsu".
""")
