"""AHOX (Anti Hoax), versi instan - upload video, langsung jadi. Untuk pengguna umum & perusahaan.

Jalankan:  .venv/bin/streamlit run app_instan.py
Versi yang menampilkan tiap langkah algoritma: app.py
"""
import secrets
import string
import tempfile
from datetime import date
from pathlib import Path

import streamlit as st

import core

WORK = Path(__file__).parent / "work"
WORK.mkdir(exist_ok=True)
VIDEO_TYPES = ["mp4", "mov", "mkv", "avi", "webm", "3gp"]
S = st.session_state

st.set_page_config(page_title="AHOX - Anti Hoax", page_icon="🔏")

if not any(core.private_key(k) for k in core.registry()):  # laptop baru: belum punya kunci penerbit sendiri
    core.create_media_key("COBA", "Perusahaan uji coba")


def new_video_id(media: str) -> str:
    """ID acak yang belum dipakai, supaya manifest lama tidak tertimpa."""
    while True:
        vid = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
        if not core.manifest_path(media, vid).exists():
            return vid


def upload_to(folder: str, up) -> str:
    p = Path(folder) / ("video" + Path(up.name).suffix.lower())
    p.write_bytes(up.getbuffer())
    return str(p)


def check(up) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        bar = st.progress(0.0, "Membaca video…")
        info = core.read_video(upload_to(tmp, up), progress=lambda p: bar.progress(p * 0.7, "Membaca video…"))
        if not info["frames"]:
            raise ValueError("Video tidak bisa dibaca.")
        delta = core.detect_delta(info["means"]) or core.DEFAULT_DELTA
        frames = core.decode_frames(info["means"], delta, info["fps"],
                                    progress=lambda p: bar.progress(0.7 + p * 0.3, "Mencari teks tersembunyi…"))
        bar.empty()
        return core.verify(info, frames, core.registry())


def seal(up, media: str, title: str) -> Path:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src = upload_to(tmp, up)
        info = core.video_info(src)
        seconds = int(info["frames_meta"] / info["fps"])
        room = min(255, core.max_title_bytes(seconds))  # 255 = batas field panjang judul
        size = len(title.encode("utf-8"))
        if size > room:
            raise ValueError(f"Teks terlalu panjang untuk video {seconds} detik: {size} byte, maksimal {room} byte. "
                             "Pendekkan teks atau pakai video lebih panjang.")
        bar = st.progress(0.0, "Menganalisis video…")
        info = core.analyze(src, progress=lambda p: bar.progress(p * 0.2, "Menganalisis video…"))
        vid, day = new_video_id(media), date.today().isoformat()
        out = WORK / f"tersegel_{media}-{vid}.mp4"
        core.embed_video(src, str(out), core.build_message(media, vid, day, title), core.DEFAULT_DELTA,
                         progress=lambda p: bar.progress(0.2 + p * 0.8, "Menyisipkan teks…"),
                         metric_every=0)  # metrik kualitas hanya dipakai versi step by step
        core.publish_manifest(core.build_manifest(info, media, core.registry()[media]["name"], vid, title, day,
                                                  core.DEFAULT_DELTA, core.private_key(media)))
        bar.empty()
        return out


st.title("🔏 AHOX")
st.caption("Anti Hoax: cek keaslian video berita yang kamu terima di WhatsApp.")
tab_check, tab_seal = st.tabs(["🔍 Cek video", "🏢 Untuk perusahaan"])

with tab_check:
    up = st.file_uploader("Upload video dari WhatsApp", type=VIDEO_TYPES, key="cek_up")
    if up:
        if S.get("cek_id") != up.file_id:
            try:
                S["cek_res"] = check(up)
                S["cek_id"] = up.file_id
            except ValueError as e:
                st.error(str(e))
                st.stop()
        res = S["cek_res"]
        man = res["manifest"]
        if res["verdict"] == "asli":
            st.success(f"## ✅ Asli\nVideo ini dirilis **{man['media_name']}** pada {man['date']} dan isinya cocok "
                       "dengan versi resmi.")
        elif res["verdict"] == "diubah":
            st.warning(f"## ⚠️ Sudah diubah\nVideo ini berasal dari **{man['media_name']}** ({man['date']}), tetapi "
                       "tidak sama dengan versi resminya.")
        else:
            st.error("## ❌ Tidak terverifikasi\nTidak ada segel resmi yang sah di video ini. Belum tentu hoaks, "
                     "tetapi sumbernya tidak bisa dipastikan.")
        if res["verdict"] != "palsu":
            st.markdown(f"**Teks dari penerbit:** {man['title']}")
            st.image(core.timeline(res["status"]), caption="Garis waktu video: hijau = asli, kuning = diubah, "
                                                           "merah = bagian asing")
        if res["issues"] or res["notes"]:
            with st.expander("Detail"):
                for i in res["issues"] + res["notes"]:
                    st.markdown(f"- {i}")
        st.caption("Edit yang sangat kecil mungkin tidak terdeteksi.")

with tab_seal:
    reg = core.registry()
    own = [k for k in reg if core.private_key(k) is not None]
    with st.form("segel"):
        media = st.selectbox("Perusahaan", own, format_func=lambda k: reg[k]["name"])
        title = st.text_input("Teks yang disembunyikan di video (mis. judul berita)", max_chars=120).strip()
        up = st.file_uploader("Video asli", type=VIDEO_TYPES)
        go = st.form_submit_button("Segel video", type="primary")
    if go:
        S.pop("segel_out", None)
        if not title or not up:
            st.error("Isi teks dan pilih video dulu.")
        else:
            try:
                S["segel_out"] = str(seal(up, media, title))
            except ValueError as e:
                st.error(str(e))
    if S.get("segel_out"):
        out = Path(S["segel_out"])
        st.success("Selesai. Sebarkan video di bawah ini, bukan video aslinya.")
        st.video(str(out))
        st.download_button("⬇️ Unduh video tersegel", out.read_bytes(), file_name=out.name, mime="video/mp4",
                           type="primary")
