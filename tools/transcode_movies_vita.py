#!/usr/bin/env python3
"""
Extract and transcode Drakengard (USA, SLUS-20732) PS2 FMV cutscenes from
MOVIE0UC.BIN and MOVIE1UC.BIN into PS Vita SceAvPlayer-compatible H.264/AAC MP4s.

Output filenames match the runtime's deterministic lookup keys in:
    ux0:data/drakengard/movies/<movie_key>.mp4   (mv00eng.mp4 .. mv31eng.mp4)

Examples:
    # List all 32 movies & their FPK sector offsets (no ffmpeg needed):
    python tools/transcode_movies_vita.py --iso "path\\to\\Drakengard (USA).iso" --list

    # Transcode all 32 movies + generate compact (~300 KiB) subtitle-preserving archives:
    python tools/transcode_movies_vita.py --iso "path\\to\\Drakengard (USA).iso" ^
        --out "vita_movies" --compact-archives

    # Transcode only the opening (mv00eng) and title-screen loops (mv27eng..mv30eng):
    python tools/transcode_movies_vita.py --iso "path\\to\\Drakengard (USA).iso" ^
        --out "vita_movies" --only mv00eng,mv27eng,mv28eng,mv29eng,mv30eng
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, List, Optional, Tuple

SECTOR_SIZE = 2048


@dataclass
class FpkEntry:
    index: int
    name: str
    stem: str
    tag: str
    rel_off: int
    abs_off: int
    sector_off: int
    size: int


@dataclass
class FpkArchive:
    name: str
    base_offset_in_file: int
    total_size: int
    align: int
    tbl_off: int
    tbl_sz: int
    data_off: int
    raw_header: bytes
    entries: List[FpkEntry]


def find_iso_file(fp: BinaryIO, target_name: str) -> Optional[Tuple[int, int]]:
    """Locate a top-level file in an ISO9660 image and return (byte_offset, size)."""
    fp.seek(16 * SECTOR_SIZE)
    pvd = fp.read(SECTOR_SIZE)
    if len(pvd) < 200 or pvd[1:6] != b"CD001":
        raise ValueError("Input file is not a valid ISO9660 image")
    root_lba = struct.unpack_from("<I", pvd, 156 + 2)[0]
    root_sz = struct.unpack_from("<I", pvd, 156 + 10)[0]
    fp.seek(root_lba * SECTOR_SIZE)
    dir_data = fp.read(root_sz)

    want = target_name.upper()
    pos = 0
    while pos < len(dir_data):
        rec_len = dir_data[pos]
        if rec_len == 0:
            pos = ((pos // SECTOR_SIZE) + 1) * SECTOR_SIZE
            continue
        lba = struct.unpack_from("<I", dir_data, pos + 2)[0]
        sz = struct.unpack_from("<I", dir_data, pos + 10)[0]
        name_len = dir_data[pos + 32]
        raw_name = dir_data[pos + 33 : pos + 33 + name_len].decode("ascii", errors="replace")
        clean_name = raw_name.split(";")[0].upper()
        if clean_name == want:
            return lba * SECTOR_SIZE, sz
        pos += rec_len
    return None


def parse_fpk(fp: BinaryIO, name: str, base_offset: int, total_size: int) -> FpkArchive:
    fp.seek(base_offset)
    hdr = fp.read(0x1000)
    if len(hdr) < 0x40 or hdr[:4] != b"fpk\x00":
        raise ValueError(f"{name}: missing fpk magic")

    _, _, count, align, tbl_off, _, tbl_sz, _, _, _, data_off, _ = struct.unpack_from("<12I", hdr, 0)

    # Read entry 0 (.lst) to map entry index -> canonical filename
    _, lst_rel, lst_sz, _ = struct.unpack_from("<4I", hdr, tbl_off)
    fp.seek(base_offset + data_off + lst_rel)
    lst_lines = [
        ln.strip()
        for ln in fp.read(lst_sz).decode("ascii", errors="replace").splitlines()
        if ln.strip()
    ]

    entries: List[FpkEntry] = []
    for i in range(count):
        _, rel_off, sz, tag_u32 = struct.unpack_from("<4I", hdr, tbl_off + i * 16)
        tag = struct.pack(">I", tag_u32).decode("ascii", errors="replace").strip("\x00")
        entry_name = lst_lines[i] if i < len(lst_lines) else f"entry_{i:03d}.{tag or 'bin'}"
        stem = Path(entry_name).stem.lower()
        abs_off = data_off + rel_off
        entries.append(
            FpkEntry(
                index=i,
                name=entry_name,
                stem=stem,
                tag=tag,
                rel_off=rel_off,
                abs_off=abs_off,
                sector_off=abs_off // SECTOR_SIZE,
                size=sz,
            )
        )

    return FpkArchive(
        name=name,
        base_offset_in_file=base_offset,
        total_size=total_size,
        align=align,
        tbl_off=tbl_off,
        tbl_sz=tbl_sz,
        data_off=data_off,
        raw_header=hdr,
        entries=entries,
    )


def demux_pss_to_m2v_and_wav(
    fp: BinaryIO,
    pss_offset: int,
    pss_size: int,
    m2v_path: Path,
    wav_path: Path,
) -> Tuple[bool, int, int]:
    """
    Demux a PS2 .PSS stream into:
      - MPEG-2 elementary video stream (stream 0xE0) -> m2v_path
      - PS2 SShd/SSbd PCM16 audio stream (stream 0xBD, substream 0x00/0xA0) -> wav_path
    Returns (has_audio, sample_rate, channels).
    """
    fp.seek(pss_offset)
    remaining = pss_size
    buf = bytearray()

    audio_raw = bytearray()
    pcm_rate = 48000
    pcm_channels = 2
    pcm_interleave = 512
    pcm_type = 1  # 1 = 16-bit LE PCM
    pcm_data_bytes_expected = 0
    sshd_parsed = False

    def feed_audio_substream(payload: bytes) -> None:
        nonlocal sshd_parsed, pcm_rate, pcm_channels, pcm_interleave, pcm_type, pcm_data_bytes_expected
        if len(payload) <= 4:
            return
        # PS2 private_stream_1 carries a 4-byte substream header before SShd/SSbd/PCM payload
        data = payload[4:]
        if not sshd_parsed:
            idx = data.find(b"SShd")
            if idx >= 0 and idx + 32 <= len(data):
                _, hsz, pcm_type, pcm_rate, pcm_channels, pcm_interleave = struct.unpack_from(
                    "<4s5I", data, idx
                )
                bd_idx = data.find(b"SSbd", idx + 8 + hsz)
                if bd_idx < 0:
                    bd_idx = data.find(b"SSbd", idx)
                if bd_idx >= 0 and bd_idx + 8 <= len(data):
                    pcm_data_bytes_expected = struct.unpack_from("<I", data, bd_idx + 4)[0]
                    audio_raw.extend(data[bd_idx + 8 :])
                    sshd_parsed = True
                    return
                sshd_parsed = True
                return
        else:
            audio_raw.extend(data)

    with open(m2v_path, "wb") as m2v_out:
        CHUNK = 4 * 1024 * 1024
        pos = 0
        while remaining > 0 or pos < len(buf):
            if len(buf) - pos < 131072 and remaining > 0:
                if pos > 0:
                    del buf[:pos]
                    pos = 0
                to_read = min(CHUNK, remaining)
                chunk = fp.read(to_read)
                if not chunk:
                    remaining = 0
                else:
                    buf.extend(chunk)
                    remaining -= len(chunk)

            start = buf.find(b"\x00\x00\x01", pos)
            if start < 0:
                if remaining > 0:
                    pos = max(0, len(buf) - 3)
                    continue
                break
            pos = start
            if pos + 4 > len(buf):
                if remaining > 0:
                    continue
                break

            sc = buf[pos + 3]
            if sc == 0xB9:  # MPEG program end
                pos += 4
                break
            if sc == 0xBA:  # Pack header
                if pos + 14 > len(buf):
                    if remaining > 0:
                        continue
                    break
                if (buf[pos + 4] & 0xC0) == 0x40:
                    pack_len = 14 + (buf[pos + 13] & 0x07)
                else:
                    pack_len = 12
                if pos + pack_len > len(buf):
                    if remaining > 0:
                        continue
                    break
                pos += pack_len
                continue

            if pos + 6 > len(buf):
                if remaining > 0:
                    continue
                break
            pes_len = (buf[pos + 4] << 8) | buf[pos + 5]
            pkt_end = pos + 6 + pes_len
            if pkt_end > len(buf):
                if remaining > 0:
                    continue
                pkt_end = len(buf)

            if sc == 0xE0 or sc == 0xBD:
                # Parse MPEG-2 PES header
                hdr_off = pos + 6
                if hdr_off + 3 <= pkt_end and (buf[hdr_off] & 0xC0) == 0x80:
                    pes_hdr_data_len = buf[hdr_off + 2]
                    payload_off = hdr_off + 3 + pes_hdr_data_len
                else:
                    payload_off = hdr_off
                if payload_off < pkt_end:
                    if sc == 0xE0:
                        m2v_out.write(memoryview(buf)[payload_off:pkt_end])
                    elif sc == 0xBD:
                        feed_audio_substream(bytes(buf[payload_off:pkt_end]))

            pos = pkt_end

    if not sshd_parsed or not audio_raw or pcm_type not in (0, 1):
        return False, pcm_rate, pcm_channels

    if pcm_data_bytes_expected > 0 and len(audio_raw) > pcm_data_bytes_expected:
        del audio_raw[pcm_data_bytes_expected:]

    # De-interleave PS2 block-interleaved stereo PCM (e.g. 512B L / 512B R) -> sample-interleaved WAV
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(pcm_channels)
        wf.setsampwidth(2)
        wf.setframerate(pcm_rate)
        if pcm_channels == 2 and pcm_interleave >= 2:
            block_pair = pcm_interleave * 2
            full_pairs = len(audio_raw) // block_pair
            out_pcm = bytearray(full_pairs * block_pair)
            mv_in = memoryview(audio_raw)
            mv_out = memoryview(out_pcm)
            fmt = ">H" if pcm_type == 0 else "<H"
            samples_per_blk = pcm_interleave // 2
            out_pos = 0
            for b in range(full_pairs):
                base = b * block_pair
                l_blk = mv_in[base : base + pcm_interleave]
                r_blk = mv_in[base + pcm_interleave : base + block_pair]
                if pcm_type == 1:
                    for s in range(samples_per_blk):
                        o = s * 2
                        mv_out[out_pos : out_pos + 2] = l_blk[o : o + 2]
                        mv_out[out_pos + 2 : out_pos + 4] = r_blk[o : o + 2]
                        out_pos += 4
                else:
                    for s in range(samples_per_blk):
                        lv = struct.unpack_from(fmt, l_blk, s * 2)[0]
                        rv = struct.unpack_from(fmt, r_blk, s * 2)[0]
                        struct.pack_into("<HH", mv_out, out_pos, lv, rv)
                        out_pos += 4
            wf.writeframes(out_pcm)
        else:
            wf.writeframes(audio_raw)

    return True, pcm_rate, pcm_channels


def write_compact_fpk(fp: BinaryIO, archive: FpkArchive, dest_path: Path) -> None:
    """
    Repack MOVIE0UC.BIN / MOVIE1UC.BIN preserving the exact FPK header, .lst index,
    and all .0eng subtitle entries while replacing giant .pss payloads with 4 KiB
    minimal MPEG-PS placeholders so the Vita only needs ~300 KiB per archive
    alongside ux0:data/drakengard/movies/*.mp4.
    """
    hdr = bytearray(archive.raw_header)
    data_blobs = bytearray()
    stub_pss = (
        b"\x00\x00\x01\xba\x44\x00\x04\x00\x04\x01\x01\x89\xc3\xf8"
        b"\x00\x00\x01\xb9"
        + b"\x00" * (4096 - 18)
    )

    # Deduplicate identical original (rel_off, size) non-pss entries (e.g. 9 identical .0eng refs)
    placed_map: dict[Tuple[int, int], int] = {}

    for ent in archive.entries:
        if ent.tag == "pss":
            new_rel = len(data_blobs)
            new_sz = len(stub_pss)
            data_blobs.extend(stub_pss)
        else:
            key = (ent.rel_off, ent.size)
            if key in placed_map:
                new_rel = placed_map[key]
                new_sz = ent.size
            else:
                new_rel = len(data_blobs)
                new_sz = ent.size
                fp.seek(archive.base_offset_in_file + ent.abs_off)
                payload = fp.read(ent.size)
                data_blobs.extend(payload)
                pad = (-len(data_blobs)) % SECTOR_SIZE
                if pad:
                    data_blobs.extend(b"\x00" * pad)
                placed_map[key] = new_rel

        struct.pack_into("<II", hdr, archive.tbl_off + ent.index * 16 + 4, new_rel, new_sz)

    # Update total data size in FPK header (+0x2C)
    struct.pack_into("<I", hdr, 0x2C, len(data_blobs))

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with open(dest_path, "wb") as out:
        out.write(hdr)
        out.write(data_blobs)


def transcode_one(
    ffmpeg_bin: str,
    fp: BinaryIO,
    archive: FpkArchive,
    entry: FpkEntry,
    out_mp4: Path,
    scale: Optional[str],
    crf: int,
    audio_bitrate: str,
    overwrite: bool,
) -> None:
    if out_mp4.exists() and not overwrite:
        print(f"  [skip] {out_mp4.name} already exists")
        return

    with tempfile.TemporaryDirectory(prefix=f"drkg_{entry.stem}_") as tmp:
        tmp_dir = Path(tmp)
        m2v_path = tmp_dir / f"{entry.stem}.m2v"
        wav_path = tmp_dir / f"{entry.stem}.wav"
        has_audio, rate, ch = demux_pss_to_m2v_and_wav(
            fp,
            archive.base_offset_in_file + entry.abs_off,
            entry.size,
            m2v_path,
            wav_path,
        )

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-r",
            "30000/1001",
            "-i",
            str(m2v_path),
        ]
        if has_audio:
            cmd += ["-i", str(wav_path)]

        # Vita SceAvPlayer requires H.264 Main Profile <= Level 3.1, yuv420p, 0 B-frames, faststart.
        vf_parts: List[str] = []
        if scale:
            w_s, h_s = scale.lower().split("x")
            vf_parts.append(f"scale={int(w_s)}:{int(h_s)}:flags=lanczos")
        if vf_parts:
            cmd += ["-vf", ",".join(vf_parts)]

        cmd += [
            "-c:v",
            "libx264",
            "-profile:v",
            "main",
            "-level",
            "3.1",
            "-pix_fmt",
            "yuv420p",
            "-bf",
            "0",
            "-crf",
            str(crf),
            "-preset",
            "medium",
            "-r",
            "30000/1001",
        ]
        if has_audio:
            cmd += [
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-b:a",
                audio_bitrate,
            ]
        else:
            cmd += ["-an"]

        cmd += ["-movflags", "+faststart", str(out_mp4)]

        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        print(
            f"  [encode] {archive.name} sec=0x{entry.sector_off:06x} -> {out_mp4.name} "
            f"({entry.size / 1048576:.1f} MiB PSS, audio={'WAV 48k/2ch' if has_audio else 'none'})"
        )
        subprocess.run(cmd, check=True)
        print(f"    -> {out_mp4} ({out_mp4.stat().st_size / 1048576:.2f} MiB)")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Extract & transcode Drakengard PS2 FMVs into PS Vita SceAvPlayer H.264/AAC MP4s."
    )
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--iso", type=Path, help="Path to Drakengard (USA) ISO (SLUS-20732)")
    src.add_argument("--dir", type=Path, help="Directory containing extracted MOVIE0UC.BIN / MOVIE1UC.BIN")
    ap.add_argument("--out", type=Path, default=Path("vita_movies"), help="Output root (writes <out>/movies/*.mp4)")
    ap.add_argument("--ffmpeg", default="ffmpeg", help="Path to ffmpeg executable (default: ffmpeg on PATH)")
    ap.add_argument(
        "--scale",
        default=None,
        help="Optional target WxH (must be multiples of 16, e.g. 480x272). Default keeps native 640x352 / 640x448.",
    )
    ap.add_argument("--crf", type=int, default=20, help="x264 CRF quality (default: 20)")
    ap.add_argument("--audio-bitrate", default="128k", help="AAC bitrate (default: 128k)")
    ap.add_argument("--only", default="", help="Comma-separated movie stems to transcode (e.g. mv00eng,mv27eng)")
    ap.add_argument(
        "--compact-archives",
        action="store_true",
        help="Also emit ~300 KiB subtitle-preserving MOVIE0UC.BIN / MOVIE1UC.BIN stubs in <out>/ (saves 2.3 GB on Vita).",
    )
    ap.add_argument("--overwrite", action="store_true", help="Re-encode existing MP4 files")
    ap.add_argument("--list", action="store_true", help="List all 32 movies and exit without transcoding")
    args = ap.parse_args()

    only_set = {s.strip().lower() for s in args.only.split(",") if s.strip()}

    archives: List[Tuple[FpkArchive, BinaryIO]] = []
    open_handles: List[BinaryIO] = []
    try:
        if args.iso:
            iso_fp = open(args.iso, "rb")
            open_handles.append(iso_fp)
            for arch_name in ("MOVIE0UC.BIN", "MOVIE1UC.BIN"):
                found = find_iso_file(iso_fp, arch_name)
                if found:
                    archives.append((parse_fpk(iso_fp, arch_name, found[0], found[1]), iso_fp))
        else:
            for arch_name in ("MOVIE0UC.BIN", "MOVIE1UC.BIN"):
                p = args.dir / arch_name
                if p.is_file():
                    fp = open(p, "rb")
                    open_handles.append(fp)
                    archives.append((parse_fpk(fp, arch_name, 0, p.stat().st_size), fp))

        if not archives:
            print("ERROR: Neither MOVIE0UC.BIN nor MOVIE1UC.BIN was found.", file=sys.stderr)
            return 1

        if args.list:
            for arch, _ in archives:
                pss_entries = [e for e in arch.entries if e.tag == "pss"]
                print(f"{arch.name}: {len(pss_entries)} movies")
                for e in pss_entries:
                    print(
                        f"  {e.stem:10s} -> movies/{e.stem}.mp4  "
                        f"(fallback: {Path(arch.name).stem.lower()}_{e.sector_off:06x}.mp4)  "
                        f"idx={e.index:3d}  sec=0x{e.sector_off:06x}  {e.size / 1048576:6.2f} MiB"
                    )
            return 0

        if args.compact_archives:
            for arch, fp in archives:
                dest = args.out / arch.name
                write_compact_fpk(fp, arch, dest)
                print(f"[compact] wrote {dest} ({dest.stat().st_size / 1024:.1f} KiB)")

        ffmpeg_bin = shutil.which(args.ffmpeg) or (args.ffmpeg if Path(args.ffmpeg).is_file() else None)
        if not ffmpeg_bin and args.ffmpeg == "ffmpeg" and os.name == "nt":
            for cand in (
                Path(r"C:\Program Files\Shutter Encoder\Library\ffmpeg.exe"),
                Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "convt" / "ffmpeg.exe",
            ):
                if cand.is_file():
                    ffmpeg_bin = str(cand)
                    break
        if not ffmpeg_bin:
            print(
                f"ERROR: ffmpeg not found ('{args.ffmpeg}'). Install ffmpeg or pass --ffmpeg <path>.",
                file=sys.stderr,
            )
            return 1

        movies_dir = args.out / "movies"
        movies_dir.mkdir(parents=True, exist_ok=True)

        total_done = 0
        for arch, fp in archives:
            for ent in arch.entries:
                if ent.tag != "pss":
                    continue
                if only_set and ent.stem not in only_set:
                    continue
                transcode_one(
                    ffmpeg_bin=ffmpeg_bin,
                    fp=fp,
                    archive=arch,
                    entry=ent,
                    out_mp4=movies_dir / f"{ent.stem}.mp4",
                    scale=args.scale,
                    crf=args.crf,
                    audio_bitrate=args.audio_bitrate,
                    overwrite=args.overwrite,
                )
                total_done += 1

        print(f"Done: processed {total_done} movie(s) into {movies_dir}")
        return 0
    finally:
        for h in open_handles:
            h.close()


if __name__ == "__main__":
    raise SystemExit(main())
