# Drakengard-VITA

A work-in-progress native **PlayStation Vita** port of **Drakengard** (PS2, USA, `SLUS-20732`),
forked from [Berry-Wilson/Drakengard-PC](https://github.com/Berry-Wilson/Drakengard-PC) and built on
[PS2Recomp](https://github.com/ran-j/PS2Recomp) with native PS Vita hardware backends:

- **[VitaGXM](https://github.com/hypnomalice/VitaGXM)** (MIT) — native `SceGxm` graphics backend
- **[VitaGS](https://github.com/hypnomalice/VitaGS)** (MIT) — PlayStation 2 GS rasterizer on `VitaGXM`
- **[VitaAudio](https://github.com/hypnomalice/VitaAudio)** (MIT) — NEON-mixed `SceAudioOut` streaming audio
- **[VitaInput](https://github.com/hypnomalice/VitaInput)** (MIT) — native PS Vita pad / rear-touch L2/R2 input
- **[VitaMedia](https://github.com/hypnomalice/VitaMedia)** (MIT) — zero-copy hardware `SceAvPlayer` H.264/AAC FMV playback

> **No game data is included in this repository.** You must supply your own legally dumped copy of
> **Drakengard (USA, `SLUS-20732`)**. All disc files, transcoded movies, and statically recompiled
> ELF outputs are excluded from Git and generated locally from your own disc image.

## Current Status (WIP)

- Boots on real PlayStation Vita hardware (`DRKG00001`).
- Hardware-accelerated FMV playback (`VitaMedia` / `SceAvPlayer`) with zero-copy `VGXM_TEX_YUV420P2_BT601`
  GPU color conversion (`59.99 Hz` presentation, `29.97 fps` video cadence) and synced 48 kHz stereo
  AAC audio through `VitaAudio`.
- Clean `START`-to-skip transition from the opening FMV into the Title Screen (`PHYCONT` released cleanly).
- Title Screen and in-game 3D `VitaGS` rendering / performance optimization is actively in progress.

## Layout

| Path | What it is |
| --- | --- |
| `build-vita.sh` | VitaSDK CMake/Ninja build script producing `DrakengardVitaGXM.vpk` |
| `tools/` | Disc extraction, ELF analysis, recompilation (`setup_game.py`), VU translation, and Vita FMV transcoding (`transcode_movies_vita.py`) |
| `recomp/` | Recompilation configuration (`recompile.txt`); generated C++ output stays local and gitignored |
| `src/` | Game-specific runtime overrides (generated VU programs stay local and gitignored) |
| `external/PS2Recomp` | Submodule ([hypnomalice/PS2Recomp-Vita](https://github.com/hypnomalice/PS2Recomp-Vita), branch `vita-gxm`): `PS2Recomp` runtime with VitaGXM/VitaGS/VitaAudio/VitaInput/VitaMedia backends |

## Building for PS Vita

### Prerequisites

- A legally dumped **Drakengard (USA, `SLUS-20732`)** ISO
- [VitaSDK](https://vitasdk.org/) (`VITASDK` environment variable set), CMake, Ninja, Python 3, and `ffmpeg` (for FMVs)
- Sibling checkouts of the MIT Vita libraries next to this repo (or override via `VITAGXM_DIR`, `VITAGS_DIR`, `VITAAUDIO_DIR`, `VITAINPUT_DIR`, `VITAMEDIA_DIR`):
  - `VitaGXM`, `VitaGS`, `VitaAudio`, `VitaInput`, `VitaMedia`

### Steps

1. Clone with submodules:
   ```bash
   git clone --recursive https://github.com/hypnomalice/Drakengard-VITA.git
   cd Drakengard-VITA
   ```

2. Extract your ISO and generate the recompiled C++ sources under `recomp/batched/` and `src/vu*_programs_*.cpp`:
   ```bash
   python tools/setup_game.py run --iso "path/to/Drakengard (USA).iso"
   ```
   *(If you only need the Vita build, you only need extraction + recompilation + VU translation to finish.)*

3. Transcode FMV cutscenes into `SceAvPlayer`-compatible H.264/AAC `.mp4` files and compact subtitle-preserving `MOVIE0UC.BIN`/`MOVIE1UC.BIN` archives:
   ```bash
   python tools/transcode_movies_vita.py \
       --iso "path/to/Drakengard (USA).iso" \
       --out vita_movies \
       --compact-archives
   ```

4. Build `DrakengardVitaGXM.vpk`:
   ```bash
   export VITASDK=/path/to/vitasdk
   bash build-vita.sh
   ```
   The VPK is written to `build-vita/ps2xRuntime/DrakengardVitaGXM.vpk`.

5. Install `DrakengardVitaGXM.vpk` on your PS Vita and copy your extracted game data to `ux0:data/drakengard/`:
   - From `iso_extracted/`: `SLUS_207.32`, `SYSTEM.CNF`, `MODULES/`, `IMAGE.BIN`, `SNDIMGUC.BIN`, `FACEUC.BIN`, `VOICEUC.BIN`
   - From `vita_movies/`: compact `MOVIE0UC.BIN`, `MOVIE1UC.BIN`, and `movies/*.mp4` → `ux0:data/drakengard/movies/`

## Controls (PS Vita)

- Standard PS2 controller mapping via `VitaInput` (rear touch top-left/top-right mapped to `L2`/`R2`).
- Hold **`L1 + R1 + START + SELECT`** simultaneously to exit cleanly to LiveArea.

## Credits

- **Berry-Wilson** — upstream [Drakengard-PC](https://github.com/Berry-Wilson/Drakengard-PC) author and Drakengard runtime fixes.
- **ran-j & contributors** — [PS2Recomp](https://github.com/ran-j/PS2Recomp).
- **hypnomalice** — PS Vita port, `VitaGXM`, `VitaGS`, `VitaAudio`, `VitaInput`, and `VitaMedia`.

## License

This repository and its `PS2Recomp-Vita` submodule are licensed under the **GNU General Public License v3.0 (GPL-3.0)**, inherited from upstream `Drakengard-PC` and `PS2Recomp`. See [LICENSE](LICENSE).

The external PS Vita libraries (`VitaGXM`, `VitaGS`, `VitaAudio`, `VitaInput`, `VitaMedia`) are independently licensed under the **MIT License** (GPL-3.0 compatible).
