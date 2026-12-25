"""Uji ujung-ke-ujung: segel -> serangan -> verifikasi.
Jalankan:  .venv/bin/python test_core.py [delta] [video.mp4]   (default: Δ bawaan, samples/demo_berita.mp4)
Kompresi sangat berat (CRF 26-28) hanya diwajibkan lulus untuk Δ >= 14."""
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

import core

tmp = Path(tempfile.mkdtemp())
core.KEY_DIR, core.REG_DIR = tmp / "keys", tmp / "registry"  # jangan sentuh kunci/registri asli
core.create_media_key("KNUS", "Kabar Nusantara (demo)")
D = int(sys.argv[1]) if len(sys.argv) > 1 else core.DEFAULT_DELTA
STRONG = D >= 14
src = str(tmp / "src.mp4")  # diulang sampai 14 detik: pesan uji butuh minimal 11 detik
core.ffmpeg("-stream_loop", "-1", "-i", sys.argv[2] if len(sys.argv) > 2 else
            str(Path(__file__).parent / "samples" / "demo_berita.mp4"), "-t", "14", "-crf", "14", src)

# --- unit: payload & RS
MSG = core.build_message("KNUS", "A7F3K2", "2026-12-12", "Banjir di Kota Contoh, warga mengungsi")
assert core.parse_message(MSG)["title"] == "Banjir di Kota Contoh, warga mengungsi"
assert core.parse_message(MSG[:-9] + bytes([MSG[-9] ^ 1]) + MSG[-8:]) is None  # CRC menangkap 1 bit rusak
p = core.payload_for(MSG, 7)
assert core.unpack_payload(p)[:3] == (7, 7, 11) and core.chunks_of(MSG)[7] not in p  # tidak plaintext
code, bits = core.encode_payload(p)
noisy = 1.0 - 2.0 * bits
noisy[:20] *= -1  # 20 bit salah
assert core.decode_codeword(noisy)[0] == p

# --- unit: koreksi geseran kecerahan & deteksi Δ (Δ 12 tidak boleh dikira 4)
for d in core.DELTA_CHOICES:
    m = core.qim_targets(np.random.default_rng(1).uniform(20, 235, (10, core.N_BLOCKS)), core.block_bits_for(bits), d)
    assert core.detect_delta(m) == d and core.detect_delta(m - 1.4) == d, d

t = time.time()
info = core.analyze(src)
man = core.build_manifest(info, "KNUS", "Kabar Nusantara (demo)", "A7F3K2",
                          "Banjir di Kota Contoh, warga mengungsi", "2026-12-12", D, core.private_key("KNUS"))
core.publish_manifest(man)
sealed = str(tmp / "sealed.mp4")
st = core.embed_video(src, sealed, MSG, D)
print(f"segel: {info['frames']} frame, {info['segments']} segmen, "
      f"PSNR {np.mean([m['PSNR'] for m in st['metrics']]):.2f} dB, "
      f"SSIM {np.mean([m['SSIM'] for m in st['metrics']]):.4f}, {time.time() - t:.1f}s")


def check(path, expect, label, hard=True):
    t = time.time()
    v = core.read_video(path)
    d = core.detect_delta(v["means"])
    fr = core.decode_frames(v["means"], d or D, v["fps"])
    res = core.verify(v, fr, core.registry())
    ok = sum(r["payload"] is not None for r in fr)
    one = {m: sum(r["method"] == m for r in fr) for m in {r["method"] for r in fr}}
    ber = np.mean([b["BER"] for b in core.ber_per_frame(fr, MSG, v["fps"])])
    dist = [s["distance"] for s in res["segments"]]
    print(f"[{label}] delta={d} decode {ok}/{len(fr)} {one}, BER mentah {ber:.3f}, "
          f"pHash {dist}, putusan={res['verdict']} ({time.time() - t:.1f}s)")
    for i in res["issues"]:
        print("    -", i)
    for i in res.get("notes", []):
        print("    (catatan)", i)
    if not hard:
        assert expect != "asli" or res["verdict"] != "diubah", (label, "video asli dituduh diubah")
        return
    asm = res.get("assembled", {})
    print(f"    teks dari video: {asm.get('parsed')}")
    assert res["verdict"] == expect, (label, res["verdict"])
    if expect != "palsu":
        assert res["id"] == ("KNUS", "A7F3K2")
    if expect == "asli":
        assert asm["parsed"]["title"] == "Banjir di Kota Contoh, warga mengungsi", "teks harus utuh dari video"


check(sealed, "asli", "segel langsung")
check(src, "palsu", "video asli tanpa segel")
prev = sealed
for n in (1, 2, 3):  # diunduh lalu dikirim ulang sebagai video baru, 3 kali
    core.attack_whatsapp(prev, prev := str(tmp / f"kirim{n}.mp4"))
    if n != 2:
        check(prev, "asli", f"dikirim lewat WhatsApp {n}x")
mid = str(tmp / "mid.mp4")
core.attack_whatsapp(sealed, mid, kbps=500)
check(mid, "asli", "480p 500 kbps")
wa = str(tmp / "wa.mp4")
core.attack_whatsapp(sealed, wa, crf=28)
check(wa, "asli", "480p crf28", hard=STRONG)
hd = str(tmp / "hd.mp4")
core.attack_whatsapp(sealed, hd, height=720, crf=26)
check(hd, "asli", "720p crf26", hard=STRONG)
yt = str(tmp / "yt360.mp4")
core.attack_whatsapp(sealed, yt, height=360, crf=30)
check(yt, "asli", "BATAS: 360p crf30 - tidak diwajibkan lulus", hard=False)
wa2 = str(tmp / "wa2.mp4")
core.attack_whatsapp(wa, wa2, height=360, crf=30)
check(wa2, "asli", "BATAS: kompres 2x (480p lalu 360p) - tidak diwajibkan lulus", hard=False)
tr = str(tmp / "trim.mp4")
core.attack_trim(sealed, tr, 2.0, 13.0)
check(tr, "diubah", "dipotong")
rp = str(tmp / "rep.mp4")
core.attack_replace(sealed, rp, 3.0, 5.0, copy_seal=False, delta=D)
rpw = str(tmp / "rep_wa.mp4")
core.attack_whatsapp(rp, rpw)
check(rpw, "diubah", "detik 3-5 diganti + WhatsApp")
cp = str(tmp / "copy.mp4")
core.attack_replace(sealed, cp, 3.0, 5.0, copy_seal=True, delta=D)
cpw = str(tmp / "copy_wa.mp4")
core.attack_whatsapp(cp, cpw)
check(cpw, "diubah", "detik 3-5 diganti + segel disalin + WhatsApp")
fk = str(tmp / "fake_text.mp4")
core.embed_video(src, fk, core.build_message("KNUS", "A7F3K2", "2026-12-12", "Judul palsu buatan hoaks"), D)
check(fk, "palsu", "segel buatan sendiri dengan judul palsu")
print("SEMUA UJI LULUS")
