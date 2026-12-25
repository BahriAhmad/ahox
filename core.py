"""AHOX (Anti Hoax) - inti algoritma steganografi teks-ke-video yang tahan kompresi (WhatsApp/YouTube).

Ringkasan metode:
  * PESAN RAHASIA (teks) = kode media + ID video + tanggal + judul berita + CRC32. Pesan dipecah menjadi
    potongan 8 byte, ditambah potongan paritas Reed-Solomon (potongan yang hilang bisa dipulihkan).
    Segmen ke-s (1 detik) membawa potongan ke-(s mod total), jadi pesan dirakit ulang dari video saja.
  * Per segmen disisipkan 12 byte: no. segmen + no. potongan + total potongan + 8 byte potongan pesan.
    Semua byte selain no. segmen di-XOR dengan keystream SHA-256 (whitening) -> tidak tersimpan sebagai
    plaintext dan polanya acak. Lalu ditambah 12 byte paritas Reed-Solomon = 192 bit.
  * Setiap frame dibagi grid blok (relatif terhadap ukuran frame -> tetap cocok walau di-resize).
    1 bit disisipkan ke RATA-RATA BERBOBOT kecerahan blok (bobot jendela Hann: besar di tengah, nol di
    tepi) dengan QIM (Quantization Index Modulation): rata-rata digeser ke kisi k*DELTA (bit 0) atau
    k*DELTA + DELTA/2 (bit 1). Tiap bit diulang 5x per frame dan di semua frame segmen (voting).
  * Keaslian: penerbit juga mempublikasikan MANIFEST bertanda tangan digital (Ed25519) berisi pesan yang
    sama + sidik jari visual (pHash) tiap segmen. Pemverifikasi membandingkan teks hasil ekstraksi dengan
    manifest dan mencocokkan pHash -> teks palsu, bagian yang diedit, atau segel yang disalin ketahuan.
"""
from __future__ import annotations

import hashlib
import json
import re
import zlib
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import os
import struct
import subprocess
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import reedsolo
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

# ---------------------------------------------------------------- parameter
GRID_W, GRID_H = 40, 24  # dipilih dari eksperimen: blok cukup besar agar tahan video 360p-480p
N_BLOCKS = GRID_W * GRID_H  # 960 blok per frame
SEG_SEC = 1.0  # panjang 1 segmen (detik)
CHUNK = 8  # byte pesan per segmen
MAX_CHUNKS = 64  # pesan maksimal 512 byte
PAYLOAD_FMT = ">HBB8s"  # no. segmen, no. potongan, total potongan, potongan pesan
PAYLOAD_LEN = struct.calcsize(PAYLOAD_FMT)  # 12 byte
MSG_HEAD = ">B4s6sIB"  # versi, kode media, ID video, tanggal (YYYYMMDD), panjang judul
MSG_VERSION = 1
RS_NSYM = 12  # byte paritas Reed-Solomon
CODE_LEN = PAYLOAD_LEN + RS_NSYM  # 24 byte
CODE_BITS = CODE_LEN * 8  # 192 bit
REPEATS = N_BLOCKS // CODE_BITS  # 5 salinan tiap bit per frame
DELTA_CHOICES = [4, 5, 6, 8, 10, 12, 14, 16, 18]
DEFAULT_DELTA = 4  # pola tidak kasat mata; tahan kiriman WhatsApp, tidak tahan kompresi jauh di bawah itu (< ~300 kbps)
ERASURE_STEPS = (0, 4, 8)  # jumlah byte paling ragu yang dicoba dihapus (erasure) saat decode
HASH_MAX_DIST = 12  # ambang jarak Hamming pHash (dari 64 bit) agar segmen dianggap sama
VOTE_WINDOWS = (("1 frame", 0), ("voting 5 frame", 2), ("voting 15 frame", 7), ("voting 29 frame", 14))
GAP_FILL_SEC = 0.5  # celah tanpa decode <= ini (di batas segmen) diisi dari frame tetangga
MIN_SUPPORT = 3  # payload harus terbaca di >= 3 frame; miskoreksi RS acak hampir tidak pernah berulang
ID_RE = re.compile(r"^[A-Z0-9]{1,6}$")
MEDIA_RE = re.compile(r"^[A-Z]{4}$")
# Seed publik: pemverifikasi harus tahu posisi blok. Keamanan datang dari manifest bertanda tangan.
PERM = np.random.default_rng(20261212).permutation(N_BLOCKS)
SLOTS = PERM[: CODE_BITS * REPEATS].reshape(REPEATS, CODE_BITS)  # SLOTS[r, i] = blok untuk bit i salinan r

BASE = Path(__file__).parent
KEY_DIR = BASE / "keys"  # kunci privat penerbit (rahasia)
REG_DIR = BASE / "registry"  # registri publik: kunci publik + manifest (di dunia nyata: server media)
_rs = reedsolo.RSCodec(RS_NSYM)


# ---------------------------------------------------------------- pesan (teks rahasia)
def build_message(media: str, video_id: str, day: str, title: str) -> bytes:
    """Teks identitas berita -> byte pesan (dipadding ke kelipatan 8 byte)."""
    t = title.encode("utf-8")
    body = struct.pack(MSG_HEAD, MSG_VERSION, media.encode(), video_id.encode().ljust(6, b"-"),
                       int(day.replace("-", "")), len(t)) + t
    body += struct.pack(">I", zlib.crc32(body))
    return body + b"\0" * (-len(body) % CHUNK)


def parity_chunks(k: int) -> int:
    """Jumlah potongan paritas (Reed-Solomon tingkat pesan) untuk k potongan data."""
    return max(2, -(-k // 3))


def data_chunks(total: int) -> int | None:
    for k in range(1, total):
        if k + parity_chunks(k) == total:
            return k
    return None


def max_title_bytes(segments: int) -> int:
    k = max((k for k in range(1, MAX_CHUNKS) if k + parity_chunks(k) <= min(segments, MAX_CHUNKS)), default=0)
    return max(0, k * CHUNK - struct.calcsize(MSG_HEAD) - 4)


def parse_message(m: bytes) -> dict | None:
    """Byte pesan -> dict teks, atau None bila rusak (CRC tidak cocok)."""
    hl = struct.calcsize(MSG_HEAD)
    if len(m) < hl + 4:
        return None
    v, media, vid, d, n = struct.unpack(MSG_HEAD, m[:hl])
    end = hl + n
    if v != MSG_VERSION or len(m) < end + 4 or zlib.crc32(m[:end]) != struct.unpack(">I", m[end:end + 4])[0]:
        return None
    try:
        ds = str(d)
        return {"media": media.decode(), "video_id": vid.decode().rstrip("-"),
                "date": f"{ds[:4]}-{ds[4:6]}-{ds[6:8]}", "title": m[hl:end].decode("utf-8")}
    except UnicodeDecodeError:
        return None


def message_fields(m: bytes) -> list[dict]:
    """Rincian byte pesan untuk ditampilkan."""
    hl = struct.calcsize(MSG_HEAD)
    n = m[hl - 1]
    parts = [("Versi", 0, 1), ("Kode media", 1, 5), ("ID video", 5, 11), ("Tanggal (YYYYMMDD)", 11, 15),
             ("Panjang judul", 15, 16), ("Judul (UTF-8)", hl, hl + n), ("CRC32", hl + n, hl + n + 4),
             ("Padding", hl + n + 4, len(m))]
    p = parse_message(m) or {}
    val = {"Kode media": p.get("media"), "ID video": p.get("video_id"), "Tanggal (YYYYMMDD)": p.get("date"),
           "Panjang judul": str(n), "Judul (UTF-8)": p.get("title"), "Versi": str(m[0])}
    return [{"Field": f, "Nilai": val.get(f, ""), "Byte": b - a, "Hex": m[a:b].hex(" ")} for f, a, b in parts if b > a]


def chunks_of(m: bytes) -> list[bytes]:
    """Pesan -> potongan data + potongan paritas. Paritas = RS per kolom byte, jadi potongan yang hilang
    (segmen tak terbaca / video dipotong) bisa dipulihkan."""
    data = [m[i:i + CHUNK] for i in range(0, len(m), CHUNK)]
    rs = reedsolo.RSCodec(parity_chunks(len(data)))
    cols = [bytes(rs.encode(bytes(c[j] for c in data))) for j in range(CHUNK)]
    return [bytes(col[i] for col in cols) for i in range(len(cols[0]))]


def recover_message(chunks: list[bytes | None]) -> tuple[bytes | None, int]:
    """Potongan (None = hilang) -> (pesan, jumlah potongan yang dipulihkan paritas)."""
    total = len(chunks)
    k = data_chunks(total)
    if k is None:
        return None, 0
    miss = [i for i, c in enumerate(chunks) if c is None]
    if not miss:
        out = b"".join(chunks[:k])
        if parse_message(out):
            return out, 0
    rs = reedsolo.RSCodec(total - k)
    cols = []
    try:
        for j in range(CHUNK):
            col = bytes(0 if c is None else c[j] for c in chunks)
            cols.append(bytes(rs.decode(col, erase_pos=miss or None)[0]))
    except reedsolo.ReedSolomonError:
        return None, 0
    return bytes(cols[j][i] for i in range(k) for j in range(CHUNK)), len(miss)


def _keystream(seg: int) -> bytes:
    """Whitening: 10 byte acak dari SHA-256 nomor segmen (publik, bukan enkripsi)."""
    # nama lama sengaja dipertahankan: kalau diganti, video yang sudah disegel tidak terbaca lagi
    return hashlib.sha256(b"CekAsli-v1" + seg.to_bytes(2, "big")).digest()[:PAYLOAD_LEN - 2]


def _xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def pack_payload(seg: int, idx: int, total: int, data: bytes) -> bytes:
    plain = bytes([idx, total]) + data
    return struct.pack(">H", seg) + _xor(plain, _keystream(seg))


def unpack_payload(b: bytes) -> tuple[int, int, int, bytes] | None:
    """12 byte -> (segmen, no. potongan, total potongan, data) atau None bila tidak konsisten."""
    seg = struct.unpack(">H", b[:2])[0]
    plain = _xor(b[2:], _keystream(seg))
    idx, total, data = plain[0], plain[1], plain[2:]
    if not 1 <= total <= MAX_CHUNKS or idx != seg % total:
        return None
    return seg, idx, total, data


def payload_for(message: bytes, seg: int) -> bytes:
    ch = chunks_of(message)
    return pack_payload(seg, seg % len(ch), len(ch), ch[seg % len(ch)])


def payload_text(p: tuple) -> str:
    seg, idx, total, data = p
    return f"segmen {seg} · potongan {idx + 1}/{total} · \"{data.decode('latin-1').translate(_PRINTABLE)}\""


_PRINTABLE = {i: "·" for i in range(256) if not (32 <= i < 127)}


def payload_fields(message: bytes, seg: int) -> list[dict]:
    raw = payload_for(message, seg)
    seg_, idx, total, data = unpack_payload(raw)
    plain = bytes([idx, total]) + data
    return [
        {"Field": "No. segmen", "Nilai": str(seg), "Byte": 2, "Isi asli (hex)": raw[0:2].hex(" "),
         "Disisipkan (hex)": raw[0:2].hex(" ")},
        {"Field": "No. potongan", "Nilai": str(idx), "Byte": 1, "Isi asli (hex)": plain[0:1].hex(),
         "Disisipkan (hex)": raw[2:3].hex()},
        {"Field": "Total potongan", "Nilai": str(total), "Byte": 1, "Isi asli (hex)": plain[1:2].hex(),
         "Disisipkan (hex)": raw[3:4].hex()},
        {"Field": "Potongan pesan", "Nilai": data.decode("latin-1").translate(_PRINTABLE), "Byte": CHUNK,
         "Isi asli (hex)": data.hex(" "), "Disisipkan (hex)": raw[4:].hex(" ")},
    ]


def assemble(payloads: dict[tuple, int]) -> dict:
    """Rakit pesan dari potongan-potongan yang terbaca. payloads: {(seg, idx, total, data): jumlah frame}."""
    if not payloads:
        return {"total": 0, "chunks": [], "message": None, "parsed": None}
    totals = Counter()
    for (seg, idx, total, data), w in payloads.items():
        totals[total] += w
    total = totals.most_common(1)[0][0]
    votes = [Counter() for _ in range(total)]
    for (seg, idx, t, data), w in payloads.items():
        if t == total:
            votes[idx][data] += w
    chunks = [v.most_common(1)[0][0] if v else None for v in votes]
    message, recovered = recover_message(chunks)
    parsed = parse_message(message) if message else None
    return {"total": total, "data_chunks": data_chunks(total), "chunks": chunks, "recovered": recovered,
            "message": message if parsed else None, "parsed": parsed}


def _bitstr(b: bytes) -> str:
    return " ".join(f"{x:08b}" for x in b)


def bytes_to_bits(b: bytes) -> np.ndarray:
    return np.unpackbits(np.frombuffer(bytes(b), dtype=np.uint8))


def bits_to_bytes(bits: np.ndarray) -> bytes:
    return np.packbits(bits.astype(np.uint8)).tobytes()


def encode_payload(payload: bytes) -> tuple[bytes, np.ndarray]:
    """payload 12 byte -> (codeword RS 24 byte, 192 bit)."""
    code = bytes(_rs.encode(payload))
    return code, bytes_to_bits(code)


def decode_codeword(soft: np.ndarray, accept=None) -> tuple[bytes | None, int]:
    """Nilai soft per bit (positif = bit 0) -> (payload 12 byte atau None, jumlah byte dikoreksi).

    Soft-decision: byte yang bit-nya paling 'ragu' (|soft| kecil) ditandai sebagai erasure;
    RS bisa memperbaiki 2*error + erasure <= 12. accept(payload) menolak hasil yang tidak masuk akal."""
    order = np.argsort(np.abs(soft).reshape(CODE_LEN, 8).min(1))
    # polaritas terbalik: terjadi bila kecerahan seluruh frame bergeser sekitar DELTA/2
    for code in (bits_to_bytes(soft < 0), bits_to_bytes(soft >= 0)):
        for k in ERASURE_STEPS:
            try:
                msg, _, errata = _rs.decode(code, erase_pos=order[:k].tolist() if k else None)
            except reedsolo.ReedSolomonError:
                continue
            msg = bytes(msg)
            if unpack_payload(msg) is None or (accept and not accept(msg)):
                continue
            return msg, len(errata)
    return None, -1


# ---------------------------------------------------------------- kunci, registri, manifest
def registry() -> dict:
    p = REG_DIR / "public_keys.json"
    return json.loads(p.read_text()) if p.exists() else {}


def create_media_key(code: str, name: str) -> None:
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    (REG_DIR / "manifests").mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    (KEY_DIR / f"{code}.private").write_text(key.private_bytes_raw().hex())
    reg = registry()
    reg[code] = {"name": name, "public_key": key.public_key().public_bytes_raw().hex()}
    (REG_DIR / "public_keys.json").write_text(json.dumps(reg, indent=2))


def private_key(code: str) -> Ed25519PrivateKey | None:
    p = KEY_DIR / f"{code}.private"
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(p.read_text())) if p.exists() else None


def _canonical(manifest: dict) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign_manifest(manifest: dict, key: Ed25519PrivateKey) -> dict:
    manifest = dict(manifest)
    manifest["signature"] = key.sign(_canonical(manifest)).hex()
    return manifest


def manifest_path(media: str, video_id: str) -> Path:
    return REG_DIR / "manifests" / f"{media}-{video_id}.json"


def publish_manifest(manifest: dict) -> Path:
    p = manifest_path(manifest["media"], manifest["video_id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=2))
    return p


def load_manifest(media: str, video_id: str) -> dict | None:
    p = manifest_path(media, video_id)
    m = json.loads(p.read_text()) if p.exists() else None
    return m if m and "message" in m else None  # manifest format lama (tanpa pesan) diabaikan


def verify_manifest(manifest: dict, reg: dict) -> str:
    """-> 'valid' | 'unknown' (media tak terdaftar) | 'invalid' (manifest dipalsukan)."""
    entry = reg.get(manifest.get("media", ""))
    if not entry:
        return "unknown"
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(entry["public_key"]))
    try:
        pub.verify(bytes.fromhex(manifest.get("signature", "")), _canonical(manifest))
        return "valid"
    except (InvalidSignature, ValueError):
        return "invalid"


def find_manifest(asm: dict) -> dict | None:
    """Cari manifest: langsung dari ID di pesan, atau (pesan tak lengkap) dari potongan yang cocok."""
    if asm["parsed"]:
        return load_manifest(asm["parsed"]["media"], asm["parsed"]["video_id"])
    known = [(i, c) for i, c in enumerate(asm["chunks"]) if c is not None]
    if not known:
        return None
    for p in sorted((REG_DIR / "manifests").glob("*.json")):
        m = json.loads(p.read_text())
        ch = chunks_of(bytes.fromhex(m.get("message", "")))
        if len(ch) == asm["total"] and all(ch[i] == c for i, c in known):
            return m
    return None


# ---------------------------------------------------------------- grid & QIM
def block_edges(h: int, w: int) -> tuple[np.ndarray, np.ndarray]:
    """Batas blok penuh (untuk menggambar grid)."""
    ys = np.round(np.linspace(0, h, GRID_H + 1)).astype(int)
    xs = np.round(np.linspace(0, w, GRID_W + 1)).astype(int)
    return ys, xs


@lru_cache(maxsize=8)
def _maps(h: int, w: int):
    """Indeks blok dan bobot jendela Hann untuk setiap baris & kolom piksel.

    Posisi dihitung relatif terhadap ukuran frame (0..1), jadi jendela yang sama berlaku untuk
    video 1080p maupun 480p hasil resize WhatsApp."""

    def axis(n, cells):
        t = (np.arange(n) + 0.5) / n * cells  # posisi kontinu dalam satuan blok
        idx = np.minimum(t.astype(int), cells - 1)
        win = np.sin(np.pi * (t - idx)) ** 2  # Hann: 0 di tepi blok, 1 di tengah
        s1 = np.bincount(idx, win, cells)
        s2 = np.bincount(idx, win**2, cells)
        return idx, win.astype(np.float32), s1, s2

    ri, rw, rs1, rs2 = axis(h, GRID_H)
    ci, cw, cs1, cs2 = axis(w, GRID_W)
    norm = np.outer(rs1, cs1).ravel()  # sum bobot per blok
    gain = (np.outer(rs2, cs2).ravel() / norm)  # kenaikan rata-rata berbobot per 1 satuan amplitudo
    return ri, rw, ci, cw, norm, gain


def luma(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame.astype(np.float32), cv2.COLOR_BGR2GRAY)


def block_means(gray: np.ndarray) -> np.ndarray:
    """Rata-rata luma tiap blok, DIBOBOTI jendela Hann (tepi blok hampir tidak ikut dihitung), flat (N_BLOCKS,)."""
    ri, rw, ci, cw, norm, _ = _maps(*gray.shape)
    starts_r = np.flatnonzero(np.r_[True, ri[1:] != ri[:-1]])
    starts_c = np.flatnonzero(np.r_[True, ci[1:] != ci[:-1]])
    r = np.add.reduceat(gray * rw[:, None], starts_r, axis=0)
    s = np.add.reduceat(r * cw[None, :], starts_c, axis=1)
    return s.ravel() / norm


def upsample(d: np.ndarray, h: int, w: int) -> np.ndarray:
    """Geseran per blok (N_BLOCKS,) -> peta piksel berbentuk gundukan Hann yang halus.
    Amplitudo diskalakan agar rata-rata berbobot blok naik tepat sebesar d."""
    ri, rw, ci, cw, _, gain = _maps(h, w)
    amp = (d / gain).reshape(GRID_H, GRID_W)
    return amp[ri][:, ci] * rw[:, None] * cw[None, :]


def block_bits_for(code_bits: np.ndarray) -> np.ndarray:
    """192 bit codeword -> bit per blok (N_BLOCKS,), tiap bit muncul REPEATS kali."""
    bb = np.full(N_BLOCKS, -1, dtype=np.int8)
    for r in range(REPEATS):
        bb[SLOTS[r]] = code_bits
    return bb


def qim_targets(means: np.ndarray, block_bits: np.ndarray, delta: float) -> np.ndarray:
    off = np.where(block_bits == 1, delta / 2, 0.0)
    t = np.round((means - off) / delta) * delta + off
    t = np.where(t > 255, t - delta, t)
    t = np.where(t < 0, t + delta, t)
    return np.where(block_bits >= 0, t, means)


def embed_frame(frame: np.ndarray, block_bits: np.ndarray, delta: float) -> np.ndarray:
    """Geser rata-rata tiap blok ke kisi QIM. Nilai yang sama ditambahkan ke B, G, R
    sehingga hanya kecerahan yang berubah, warna (chroma) tetap."""
    h, w = frame.shape[:2]
    out = frame.astype(np.float32)
    m = block_means(luma(out))
    target = qim_targets(m, block_bits, delta)
    for _ in range(3):  # 3 putaran untuk mengoreksi efek clipping 0..255 dan pembulatan
        out = np.round(np.clip(out + upsample(target - m, h, w)[..., None], 0, 255))
        m = block_means(luma(out))
    return out.astype(np.uint8)


def frame_means(frame: np.ndarray) -> np.ndarray:
    return block_means(luma(frame)).astype(np.float32)


def _phase_mean(means: np.ndarray, delta: float) -> complex:
    """Rata-rata exp(4j*pi*means/delta). Lewat cos/sin: np.exp kompleks butuh cexpf, yang tidak ada di Wine."""
    a = 4 * np.pi * means / delta
    return complex(np.cos(a).mean(), np.sin(a).mean())



def luma_shift(means: np.ndarray, delta: float) -> float:
    """Geseran kecerahan seragam (level) akibat video disimpan ulang oleh editor/aplikasi lain; fatal untuk DELTA kecil.
    Kisi bit 0 dan 1 berjarak DELTA/2, jadi geseran terbaca dari fase m mod DELTA/2."""
    s = float(np.angle(_phase_mean(means, delta)) * delta / (4 * np.pi))
    return s if abs(s) <= 2 else 0.0  # pembulatan warna tidak pernah sebesar itu: hasil > 2 cuma noise


def soft_blocks(means: np.ndarray, delta: float) -> np.ndarray:
    """cos(2*pi*m/DELTA): +1 tepat di kisi bit 0, -1 tepat di kisi bit 1, ~0 = ragu."""
    return np.cos(2 * np.pi * (means - luma_shift(means, delta)) / delta)


def soft_code(means: np.ndarray, delta: float) -> np.ndarray:
    """(..., N_BLOCKS) rata-rata blok -> (..., 192) nilai soft per bit (salinan dijumlahkan)."""
    return soft_blocks(means, delta)[..., SLOTS].sum(axis=-2)


# ---------------------------------------------------------------- sidik jari (pHash)
def small_gray(frame: np.ndarray) -> np.ndarray:
    return cv2.resize(luma(frame), (32, 32), interpolation=cv2.INTER_AREA)


def phash(gray32: np.ndarray) -> str:
    """pHash 64 bit dari gambar abu-abu 32x32 (rata-rata frame satu segmen)."""
    d = cv2.dct(gray32.astype(np.float32))[:8, :8].ravel()
    return np.packbits(d > np.median(d[1:])).tobytes().hex()


def hamming(a: str, b: str) -> int:
    x = np.frombuffer(bytes.fromhex(a), np.uint8) ^ np.frombuffer(bytes.fromhex(b), np.uint8)
    return int(np.unpackbits(x).sum())


def phash_bits(h: str) -> np.ndarray:
    return np.unpackbits(np.frombuffer(bytes.fromhex(h), np.uint8)).reshape(8, 8)


# ---------------------------------------------------------------- I/O video
def video_info(path: str) -> dict:
    cap = cv2.VideoCapture(str(path))
    info = {"fps": cap.get(cv2.CAP_PROP_FPS) or 30.0, "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), "frames_meta": int(cap.get(cv2.CAP_PROP_FRAME_COUNT))}
    cap.release()
    return info


SWS = "accurate_rnd+full_chroma_int+bitexact"  # tanpa ini konversi warna menggeser kecerahan 1-3 level dan merusak bit QIM


def iter_frames(path: str):
    """Frame BGR lewat ffmpeg, bukan cv2.VideoCapture: pembulatan warna OpenCV menggeser luma ~1.4 level."""
    info = video_info(path)
    h, w = info["height"], info["width"]
    size = w * h * 3
    if not size:
        return
    p = subprocess.Popen(["ffmpeg", "-loglevel", "fatal", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-sws_flags", SWS, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    try:
        while len(buf := p.stdout.read(size)) == size:
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        p.kill()
        p.stdout.close()
        p.wait()


def seg_of(frame_idx: int, fps: float) -> int:
    return int(frame_idx / fps / SEG_SEC)


class VideoWriter:
    """Tulis frame BGR ke MP4 H.264 lewat ffmpeg; audio diambil dari video sumber (jika ada)."""

    def __init__(self, out: str, w: int, h: int, fps: float, audio_from: str | None = None, crf: int = 18):
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{w}x{h}", "-r", f"{fps}", "-i", "-"]
        if audio_from:
            cmd += ["-i", str(audio_from), "-map", "0:v:0", "-map", "1:a:0?", "-c:a", "aac", "-af", "apad", "-shortest"]  # apad: audio pendek tidak memotong video
        cmd += ["-sws_flags", SWS, "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-c:v", "libx264", "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p", str(out)]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def write(self, frame: np.ndarray) -> None:
        self.p.stdin.write(np.ascontiguousarray(frame).tobytes())

    def close(self) -> None:
        self.p.stdin.close()
        if self.p.wait() != 0:
            raise RuntimeError("ffmpeg gagal menulis video")


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


# ---------------------------------------------------------------- SEGEL (penyisipan)
def analyze(path: str, progress=None) -> dict:
    """Hitung jumlah frame, segmen, dan pHash tiap segmen (dari video ASLI, sebelum disisipi)."""
    info = video_info(path)
    fps = info["fps"]
    acc: dict[int, list] = {}
    thumbs = {}
    n = 0
    for i, f in enumerate(iter_frames(path)):
        s = seg_of(i, fps)
        a = acc.setdefault(s, [np.zeros((32, 32), np.float64), 0])
        a[0] += small_gray(f)
        a[1] += 1
        if s not in thumbs:
            thumbs[s] = cv2.resize(f, (320, int(320 * f.shape[0] / f.shape[1])))
        n += 1
        if progress and info["frames_meta"]:
            progress(min(i / info["frames_meta"], 1.0))
    info["frames"] = n
    info["segments"] = len(acc)
    info["duration"] = n / fps
    info["seg_mean"] = {s: (a[0] / a[1]).astype(np.float32) for s, a in acc.items()}
    info["seg_phash"] = {s: phash(m) for s, m in info["seg_mean"].items()}
    info["seg_thumb"] = thumbs
    return info


def build_manifest(info: dict, media: str, media_name: str, video_id: str, title: str, day: str,
                   delta: float, key: Ed25519PrivateKey) -> dict:
    m = {"media": media, "media_name": media_name, "video_id": video_id, "title": title, "date": day,
         "message": build_message(media, video_id, day, title).hex(),
         "delta": delta, "fps": round(info["fps"], 3), "frames": info["frames"],
         "total_segments": info["segments"],
         "segments": [{"seg": s, "phash": info["seg_phash"][s]} for s in range(info["segments"])]}
    return sign_manifest(m, key)


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return float("inf") if mse == 0 else float(10 * np.log10(255**2 / mse))


def _embed_parallel(frames, bits_of, delta: float):
    """embed_frame di beberapa thread (numpy/OpenCV melepas GIL), urutan frame tetap. Hasil: (i, asli, tersegel)."""
    workers = min(8, os.cpu_count() or 1)
    with ThreadPoolExecutor(workers) as ex:
        queue = deque()
        for i, f in enumerate(frames):
            queue.append((i, f, ex.submit(embed_frame, f, bits_of(i), delta)))
            if len(queue) > workers * 2:  # batasi frame yang menumpuk di memori
                i, f, g = queue.popleft()
                yield i, f, g.result()
        for i, f, g in queue:
            yield i, f, g.result()


def embed_video(path: str, out: str, message: bytes, delta: float, progress=None,
                metric_every: int = 5) -> dict:
    """Sisipkan pesan (dipecah per segmen) ke semua frame, tulis video, hitung metrik distorsi (metric_every=0: tanpa metrik)."""
    if metric_every:
        from skimage.metrics import structural_similarity

    info = video_info(path)
    fps = info["fps"]
    writer = None
    metrics, hist_o, hist_s = [], np.zeros(256), np.zeros(256)
    example = None
    bits_for_seg = lru_cache(maxsize=2)(lambda s: block_bits_for(encode_payload(payload_for(message, s))[1]))
    total = max(info["frames_meta"], 1)
    for i, f, g in _embed_parallel(iter_frames(path), lambda i: bits_for_seg(seg_of(i, fps)), delta):
        if writer is None:
            writer = VideoWriter(out, f.shape[1], f.shape[0], fps, audio_from=path)
        writer.write(g)
        if metric_every and i % metric_every == 0:
            mse = float(np.mean((f.astype(np.float64) - g) ** 2))
            metrics.append({"frame": i, "MSE": mse, "RMSE": mse**0.5, "PSNR": psnr(f, g),
                            "SSIM": float(structural_similarity(luma(f), luma(g), data_range=255))})
            hist_o += np.bincount(luma(f).astype(np.uint8).ravel(), minlength=256)
            hist_s += np.bincount(luma(g).astype(np.uint8).ravel(), minlength=256)
        if example is None and i >= int(fps * 0.5):
            example = (f.copy(), g.copy(), i)
        if progress:
            progress(min(i / total, 1.0))
    if example is None:
        example = (f.copy(), g.copy(), i)
    writer.close()
    return {"metrics": metrics, "hist_orig": hist_o, "hist_stego": hist_s, "example": example,
            "bpp": CODE_BITS / (info["width"] * info["height"]), "net_bpp": PAYLOAD_LEN * 8 / (info["width"] * info["height"])}


# ---------------------------------------------------------------- VERIFIKASI (ekstraksi)
def read_video(path: str, progress=None) -> dict:
    """Baca rata-rata blok tiap frame (+ frame kecil 32x32 untuk pHash)."""
    info = video_info(path)
    means, smalls = [], []
    sample = None
    total = max(info["frames_meta"], 1)
    f = None
    for i, f in enumerate(iter_frames(path)):
        means.append(frame_means(f))
        smalls.append(small_gray(f))
        if sample is None and i >= int(info["fps"] * 0.5):
            sample = f.copy()
        if progress:
            progress(min(i / total, 1.0))
    info["frames"] = len(means)
    info["means"] = np.array(means, np.float32).reshape(-1, N_BLOCKS)
    info["smalls"] = np.array(smalls, np.float32).reshape(-1, 32, 32)
    info["sample"] = sample if sample is not None else f
    return info


def detect_delta(means: np.ndarray, accept=None) -> int | None:
    """Coba semua kekuatan DELTA pada beberapa frame; pilih yang paling banyak berhasil di-decode.
    Seri (mis. segel DELTA 12 juga terbaca sebagai 4) -> yang kisinya paling pas, lalu yang terbesar."""
    idx = np.linspace(0, len(means) - 1, min(len(means), 10)).astype(int)
    best, best_score = None, (0, 0.0)
    for d in reversed(DELTA_CHOICES):
        sc = soft_code(means, d)
        ok = sum(decode_codeword(sc[max(0, i - 14): i + 15].sum(0), accept)[0] is not None for i in idx)
        score = (ok, round(float(np.abs(_phase_mean(means[idx], d))), 2))
        if ok and score > best_score:
            best, best_score = d, score
    return best


def decode_frames(means: np.ndarray, delta: float, fps: float, accept=None, progress=None) -> list[dict]:
    """Decode tiap frame. Kalau 1 frame gagal, jumlahkan nilai soft frame tetangga (voting): 5, 15, 29 frame.
    Kompresi merusak bit secara acak per frame, jadi voting antar-frame memulihkannya."""
    sc = soft_code(means, delta)
    out = []
    n = len(sc)
    for i in range(n):
        res = {"frame": i, "payload": None, "method": "gagal", "corrected": -1, "corr": 0.0}
        for name, r in VOTE_WINDOWS:
            p, k = decode_codeword(sc[max(0, i - r): i + r + 1].sum(0), accept)
            if p is not None:
                res.update(payload=p, method=name, corrected=k)
                break
        res["raw_bits"] = (sc[i] < 0).astype(np.uint8)
        out.append(res)
        if progress:
            progress((i + 1) / n)
    count = Counter(r["payload"] for r in out if r["payload"] is not None)
    for r in out:
        if r["payload"] is not None and count[r["payload"]] < MIN_SUPPORT:
            r.update(payload=None, method="ditolak (hanya muncul di < 3 frame)", corrected=-1)
    # celah pendek (biasanya di batas segmen, jendela voting mencampur 2 segmen) -> ikut frame terdekat
    has = np.array([r["payload"] is not None for r in out])
    for a, b in runs(~has):
        if b - a <= GAP_FILL_SEC * fps and has.any():
            for i in range(a, b):
                left = a - 1 if a > 0 else None
                right = b if b < n else None
                j = left if right is None or (left is not None and i - left <= right - i) else right
                out[i].update(payload=out[j]["payload"], method="diisi dari frame tetangga")
    for r in out:
        if r["payload"] is not None:
            sign = 1.0 - 2.0 * encode_payload(r["payload"])[1]
            r["corr"] = float(np.mean(sc[r["frame"]] * sign) / REPEATS)  # kekuatan segel frame ini sendiri
    return out


def verify(info: dict, frames: list[dict], reg: dict) -> dict:
    """Rakit pesan dari video, cek manifest & tanda tangan, bandingkan teks, cocokkan pHash, beri putusan."""
    fps = info["fps"]
    n = len(frames)
    groups: dict[tuple, list[int]] = {}
    for r in frames:
        if r["payload"] is not None:
            groups.setdefault(unpack_payload(r["payload"]), []).append(r["frame"])
    asm = assemble({k: len(v) for k, v in groups.items()})
    res = {"groups": groups, "assembled": asm, "segments": [], "status": np.zeros(n, np.int8), "issues": [],
           "notes": [], "manifest": None, "manifest_status": None, "id": None, "text_check": []}
    if not groups:
        res["verdict"] = "palsu"
        res["issues"].append("Tidak ditemukan teks segel di video ini.")
        return res
    if asm["parsed"]:
        res["id"] = (asm["parsed"]["media"], asm["parsed"]["video_id"])
        if asm["recovered"]:
            res["notes"].append(f"{asm['recovered']} potongan pesan tidak terbaca, tetapi berhasil dipulihkan dari "
                                f"potongan paritas.")
    else:
        got = sum(c is not None for c in asm["chunks"])
        res["notes"].append(f"Pesan hanya terbaca sebagian ({got}/{asm['total']} potongan, perlu minimal "
                            f"{asm['data_chunks']}): video terlalu pendek, terpotong, atau kompresi terlalu berat. "
                            f"Manifest dicari dari potongan yang ada.")
    man = find_manifest(asm)
    res["manifest"] = man
    if man is None:
        res["verdict"] = "palsu"
        who = f"ID {res['id'][0]}-{res['id'][1]}" if res["id"] else "Potongan pesan"
        res["issues"].append(f"{who} tidak cocok dengan manifest mana pun di registri penerbit.")
        return res
    res["id"] = res["id"] or (man["media"], man["video_id"])
    res["manifest_status"] = verify_manifest(man, reg)
    if res["manifest_status"] != "valid":
        res["verdict"] = "palsu"
        res["issues"].append("Tanda tangan manifest TIDAK valid (manifest dipalsukan / media tak dikenal).")
        return res

    # bandingkan teks hasil ekstraksi dengan manifest bertanda tangan
    p = asm["parsed"] or {}
    for f, label in (("media", "Kode media"), ("video_id", "ID video"), ("date", "Tanggal"), ("title", "Judul")):
        got = p.get(f)
        res["text_check"].append({"Field": label, "Dari video": got if got is not None else "(belum lengkap)",
                                  "Manifest": man[f], "Sama?": "✅" if got == man[f] else ("—" if got is None else "❌")})
        if got is not None and got != man[f]:
            res["issues"].append(f"{label} di dalam video ('{got}') BERBEDA dengan manifest resmi ('{man[f]}').")
    if res["issues"]:
        res["verdict"] = "palsu"
        res["issues"].append("Teks segel di video tidak sama dengan yang diterbitkan media: segel dipalsukan.")
        return res

    ref_msg = bytes.fromhex(man["message"])
    ref = {s["seg"]: s["phash"] for s in man["segments"]}
    status = res["status"]  # 0 tanpa segel & isi beda, 1 diubah, 2 asli, 3 segel tak terbaca tapi isi cocok
    seg_of_frame = np.full(n, -1)
    foreign = np.zeros(n, bool)
    good_groups = {}
    for key, idxs in sorted(groups.items(), key=lambda kv: min(kv[1])):
        seg = key[0]
        t0, t1 = min(idxs) / fps, (max(idxs) + 1) / fps
        if seg >= man["total_segments"] or pack_payload(*key) != payload_for(ref_msg, seg):
            status[idxs] = 1
            foreign[idxs] = True
            continue
        good_groups[seg] = good_groups.get(seg, []) + idxs
        seg_of_frame[idxs] = seg

    for a, b in runs(foreign):
        res["issues"].append(f"Detik {a / fps:.1f}-{b / fps:.1f}: segel tidak sesuai video ini (dari video lain/dipalsukan).")

    # Frame yang segelnya tidak terbaca: cocokkan ISI-nya dengan pHash manifest segmen di sekitarnya.
    # Cocok -> kompresi terlalu berat (bukan edit). Tidak cocok -> konten sisipan.
    inferred = {}
    for a, b in runs((seg_of_frame < 0) & (status == 0)):
        left = seg_of_frame[a - 1] if a > 0 and seg_of_frame[a - 1] >= 0 else None
        right = seg_of_frame[b] if b < n and seg_of_frame[b] >= 0 else None
        span = int(np.ceil((b - a) / fps / SEG_SEC)) + 1
        if left is None and right is None:
            cands = range(man["total_segments"])
        else:
            lo = left if left is not None else max(0, right - span)
            hi = right if right is not None else min(man["total_segments"] - 1, left + span)
            cands = range(min(lo, hi), max(lo, hi) + 1)
        for j in range(a, b):
            ph = phash(info["smalls"][max(a, j - 2): min(b, j + 3)].mean(0))
            c = min(cands, key=lambda c: hamming(ref[c], ph))
            if hamming(ref[c], ph) <= HASH_MAX_DIST:
                inferred[j] = c

    # Kompresi sangat berat bisa menahan pola detik sebelumnya di area diam. Segelnya basi, tetapi gambarnya resmi:
    # jangan dituduh diubah kalau isinya cocok dengan segmen tetangga.
    for seg, idxs in list(good_groups.items()):
        now = phash(info["smalls"][idxs].mean(0))
        if hamming(ref[seg], now) > HASH_MAX_DIST:
            c = min(range(max(0, seg - 2), min(man["total_segments"], seg + 3)), key=lambda c: hamming(ref[c], now))
            if hamming(ref[c], now) <= HASH_MAX_DIST:
                del good_groups[seg]
                inferred.update(dict.fromkeys(idxs, c))
    res["inferred"] = inferred

    for seg, idxs in sorted(good_groups.items(), key=lambda kv: min(kv[1])):
        t0, t1 = min(idxs) / fps, (max(idxs) + 1) / fps
        now = phash(info["smalls"][idxs].mean(0))
        dist = hamming(ref[seg], now)
        ok = dist <= HASH_MAX_DIST
        res["segments"].append({"seg": seg, "frames": idxs, "phash_manifest": ref[seg], "phash_now": now,
                                "distance": dist, "ok": ok, "t0": t0, "t1": t1, "source": "segel terbaca"})
        status[idxs] = 2 if ok else 1
        if not ok:
            res["issues"].append(f"Detik {t0:.1f}-{t1:.1f} (segmen {seg}): gambar BERBEDA dari aslinya "
                                 f"(jarak pHash {dist}/64 > {HASH_MAX_DIST}).")
    for j in inferred:
        status[j] = 3
    for c in sorted(set(inferred.values()) - set(good_groups)):
        idxs = [j for j, s in inferred.items() if s == c]
        now = phash(info["smalls"][idxs].mean(0))
        res["segments"].append({"seg": c, "frames": idxs, "phash_manifest": ref[c], "phash_now": now,
                                "distance": hamming(ref[c], now), "ok": True, "t0": min(idxs) / fps,
                                "t1": (max(idxs) + 1) / fps, "source": "dicocokkan dari isi gambar"})
    res["segments"].sort(key=lambda s: s["t0"])
    res["notes"] += [f"Detik {a / fps:.1f}-{b / fps:.1f}: segel tidak terbaca (kompresi terlalu berat), "
                     f"tetapi isi gambarnya cocok dengan manifest." for a, b in runs(status == 3)]
    for a, b in runs(status == 0):
        res["issues"].append(f"Detik {a / fps:.1f}-{b / fps:.1f}: tidak ada segel dan isinya tidak cocok dengan "
                             f"video asli (bagian sisipan).")
    seen = [s["seg"] for s in res["segments"]]
    # Segmen hasil tebakan pHash bisa tertukar dengan segmen lain yang gambarnya mirip (adegan diam/berulang),
    # jadi tidak boleh dipakai untuk menuduh video dipotong atau ditukar.
    guessed = {ref[c] for c in inferred.values()}
    missing = [c for c in range(man["total_segments"]) if c not in seen
               and not any(hamming(ref[c], g) <= HASH_MAX_DIST for g in guessed)]
    tail = man["frames"] / man["fps"] - (man["total_segments"] - 1) * SEG_SEC
    if missing and missing[-1] == man["total_segments"] - 1 and tail < GAP_FILL_SEC:
        missing.pop()  # segmen ekor < 0.5 detik terlalu pendek untuk dibaca; bukan tanda dipotong
    if missing:
        res["issues"].append(f"Segmen hilang (video dipotong): {fmt_ranges(missing)} "
                             f"dari {man['total_segments']} segmen (~{len(missing) * SEG_SEC:.0f} detik).")
    read = [s["seg"] for s in res["segments"] if s["source"] == "segel terbaca"]
    if read != sorted(read):
        res["issues"].append("Urutan segmen berubah (bagian video ditukar).")
    res["verdict"] = "asli" if not res["issues"] else "diubah"
    return res


def runs(mask) -> list[tuple[int, int]]:
    """Rentang [a, b) di mana mask True."""
    out, start = [], None
    for i, v in enumerate(list(mask) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    return out


def fmt_ranges(xs: list[int]) -> str:
    out = []
    for a, b in runs(np.isin(np.arange(max(xs) + 1), xs)):
        out.append(str(a) if b - a == 1 else f"{a}-{b - 1}")
    return ", ".join(out)


def ber_per_frame(frames: list[dict], message: bytes, fps: float) -> list[dict]:
    """BER mentah (sebelum koreksi RS) tiap frame dibanding codeword yang seharusnya."""
    out = []
    for r in frames:
        seg = unpack_payload(r["payload"])[0] if r["payload"] else seg_of(r["frame"], fps)
        expect = encode_payload(payload_for(message, seg))[1]
        out.append({"frame": r["frame"], "BER": float(np.mean(r["raw_bits"] != expect))})
    return out


# ---------------------------------------------------------------- SIMULASI SERANGAN
WA_KBPS = 1250  # diukur dari 1 video kiriman WhatsApp asli (478x850, 1255 kbps)


def attack_whatsapp(src: str, out: str, height: int = 480, kbps: int = WA_KBPS, crf: int | None = None) -> None:
    """Kirim lewat WhatsApp: resize ke 480p + H.264. crf (mis. 28) = kompresi jauh lebih berat dari WhatsApp (~100-300 kbps)."""
    rate = ["-crf", str(crf)] if crf else ["-b:v", f"{kbps}k", "-maxrate", f"{kbps * 3 // 2}k", "-bufsize", f"{kbps * 2}k"]
    ffmpeg("-i", src, "-vf", f"scale=-2:{height}", "-c:v", "libx264", "-preset", "veryfast",
           *rate, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", out)


def attack_trim(src: str, out: str, start: float, end: float) -> None:
    ffmpeg("-ss", str(start), "-to", str(end), "-i", src, "-c:v", "libx264", "-crf", "18",
           "-pix_fmt", "yuv420p", "-c:a", "aac", out)


def attack_replace(src: str, out: str, start: float, end: float, copy_seal: bool, delta: float | None = None) -> None:
    """Ganti isi detik start..end dengan gambar lain (simulasi: frame dicerminkan + warna digeser).
    copy_seal=True: pelaku hoaks MENYALIN teks segel asli ke gambar palsu itu (Δ dideteksi otomatis)."""
    fps = video_info(src)["fps"]
    if copy_seal and delta is None:
        head = np.array([frame_means(f) for f, _ in zip(iter_frames(src), range(30))])
        delta = detect_delta(head, None) or DEFAULT_DELTA
    w = None
    for i, f in enumerate(iter_frames(src)):
        if w is None:
            w = VideoWriter(out, f.shape[1], f.shape[0], fps, audio_from=src)
        if start <= i / fps < end:
            fake = cv2.convertScaleAbs(cv2.flip(f, 1), alpha=0.9, beta=15)
            if copy_seal:
                p, _ = decode_codeword(soft_code(frame_means(f), delta))
                if p is not None:
                    fake = embed_frame(fake, block_bits_for(encode_payload(p)[1]), delta)
            f = fake
        w.write(f)
    w.close()


# ---------------------------------------------------------------- visualisasi
BLUE, ORANGE = (30, 120, 230), (255, 140, 20)  # RGB: bit 0, bit 1


def draw_grid(frame: np.ndarray, block_bits: np.ndarray | None = None, alpha: float = 0.5) -> np.ndarray:
    """Frame (BGR) + grid blok -> RGB. Area tengah blok diwarnai: biru = bit 0, oranye = bit 1."""
    h, w = frame.shape[:2]
    img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    if block_bits is not None:
        color = np.zeros((N_BLOCKS, 3), np.uint8)
        color[block_bits == 0] = BLUE
        color[block_bits == 1] = ORANGE
        ri, rw, ci, cw, _, _ = _maps(h, w)
        cmap = color.reshape(GRID_H, GRID_W, 3)[ri][:, ci]
        used = (block_bits >= 0).reshape(GRID_H, GRID_W)[ri][:, ci]
        a = (alpha * rw[:, None] * cw[None, :] * used)[..., None]  # pekat di tengah blok = bobot terbesar
        img = (img * (1 - a) + cmap * a).astype(np.uint8)
    ys, xs = block_edges(h, w)
    for y in ys:
        cv2.line(img, (0, min(y, h - 1)), (w - 1, min(y, h - 1)), (255, 255, 255), 1)
    for x in xs:
        cv2.line(img, (min(x, w - 1), 0), (min(x, w - 1), h - 1), (255, 255, 255), 1)
    return img


def crop_zoom(img: np.ndarray, rows: int = 6, cols: int = 10, scale: int = 4) -> np.ndarray:
    """Perbesar pojok kiri-atas (rows x cols blok) agar penyisipan terlihat jelas."""
    h, w = img.shape[:2]
    ys, xs = block_edges(h, w)
    c = img[: ys[rows], : xs[cols]]
    return cv2.resize(c, (c.shape[1] * scale, c.shape[0] * scale), interpolation=cv2.INTER_NEAREST)


def bits_map(block_bits: np.ndarray, scale: int = 10) -> np.ndarray:
    c = np.full((N_BLOCKS, 3), 60, np.uint8)
    c[block_bits == 0] = BLUE
    c[block_bits == 1] = ORANGE
    return cv2.resize(c.reshape(GRID_H, GRID_W, 3), (GRID_W * scale, GRID_H * scale), interpolation=cv2.INTER_NEAREST)


def soft_map(soft: np.ndarray, scale: int = 10) -> np.ndarray:
    """Nilai soft per blok (-1..1) -> gambar: biru = terbaca 0, oranye = terbaca 1, gelap = ragu."""
    s = soft.reshape(GRID_H, GRID_W, 1)
    img = np.where(s >= 0, np.array(BLUE) * s, np.array(ORANGE) * -s)
    return cv2.resize(img.astype(np.uint8), (GRID_W * scale, GRID_H * scale), interpolation=cv2.INTER_NEAREST)


def diff_heatmap(a: np.ndarray, b: np.ndarray, gain: float = 20) -> np.ndarray:
    d = np.clip(np.abs(luma(a) - luma(b)) * gain, 0, 255).astype(np.uint8)
    return cv2.cvtColor(cv2.applyColorMap(d, cv2.COLORMAP_INFERNO), cv2.COLOR_BGR2RGB)


TIMELINE_COLORS = np.array([[220, 50, 50], [240, 180, 30], [40, 170, 80], [150, 210, 170]], np.uint8)
# merah = tanpa segel & isi beda, kuning = diubah, hijau = asli, hijau muda = segel tak terbaca tapi isi cocok


def timeline(status: np.ndarray, width: int = 900, height: int = 36) -> np.ndarray:
    return cv2.resize(TIMELINE_COLORS[status][None], (width, height), interpolation=cv2.INTER_NEAREST)


def qim_diagram(m: float, bit: int, delta: float, width: int = 700, height: int = 130) -> np.ndarray:
    """Garis bilangan QIM: titik biru = kisi bit 0 (k*DELTA), oranye = kisi bit 1 (k*DELTA + DELTA/2).
    Lingkaran abu = rata-rata blok asli, panah = digeser ke titik kisi terdekat sesuai bit."""
    target = float(qim_targets(np.array([m]), np.array([bit]), delta)[0])
    lo = np.floor(min(m, target) / delta) * delta - delta
    hi = lo + 4 * delta
    img = np.full((height, width, 3), 255, np.uint8)
    X = lambda v: int(30 + (v - lo) / (hi - lo) * (width - 60))
    y = height // 2
    cv2.line(img, (X(lo), y), (X(hi), y), (90, 90, 90), 2)
    v, k = lo, 0
    while v <= hi + 1e-6:
        col = BLUE if k % 2 == 0 else ORANGE
        cv2.circle(img, (X(v), y), 7, col, -1)
        cv2.putText(img, f"{v:g}", (X(v) - 14, y + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (60, 60, 60), 1, cv2.LINE_AA)
        v += delta / 2
        k += 1
    cv2.circle(img, (X(m), y - 28), 7, (120, 120, 120), -1)
    cv2.putText(img, f"asli {m:.1f}", (X(m) - 30, y - 42), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (60, 60, 60), 1, cv2.LINE_AA)
    cv2.arrowedLine(img, (X(m), y - 28), (X(target), y - 9), (0, 0, 0), 2, tipLength=0.25)
    return img


def phash_img(h: str, scale: int = 16) -> np.ndarray:
    return cv2.resize((phash_bits(h) * 255).astype(np.uint8), (8 * scale, 8 * scale), interpolation=cv2.INTER_NEAREST)


def rgb(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
