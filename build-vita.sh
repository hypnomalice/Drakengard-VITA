#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT="$(cd "$ROOT/.." && pwd)"

: "${VITASDK:?Set VITASDK to your VitaSDK installation path (e.g. /usr/local/vitasdk)}"
export PATH="$VITASDK/bin:$PATH"

SRC="$ROOT/external/PS2Recomp"
BUILD="${BUILD_DIR:-$ROOT/build-vita}"

VITAGXM_DIR="${VITAGXM_DIR:-$PARENT/VitaGXM}"
VITAGS_DIR="${VITAGS_DIR:-$PARENT/VitaGS}"
VITAAUDIO_DIR="${VITAAUDIO_DIR:-$PARENT/VitaAudio}"
VITAINPUT_DIR="${VITAINPUT_DIR:-$PARENT/VitaInput}"
VITAMEDIA_DIR="${VITAMEDIA_DIR:-$PARENT/VitaMedia}"

cmake -S "$SRC" -B "$BUILD" -G Ninja \
    -DCMAKE_TOOLCHAIN_FILE="$VITASDK/share/vita.toolchain.cmake" \
    -DCMAKE_BUILD_TYPE=Release \
    -DPS2X_BUILD_RECOMP=OFF \
    -DPS2X_BUILD_ANALYZER=OFF \
    -DPS2X_BUILD_TEST=OFF \
    -DPS2X_BUILD_STUDIO=OFF \
    -DPS2X_BUILD_RUNTIME=ON \
    -DPS2X_VITA_NATIVE_GXM=ON \
    -DPS2X_ENABLE_FFMPEG=OFF \
    -DPS2X_ENABLE_DEBUG_UI=OFF \
    -DPS2X_ENABLE_RUNNER_UNITY_BUILD=OFF \
    -DPS2X_ENABLE_RUNNER_PCH=ON \
    -DPS2X_VITA_TITLEID=DRKG00001 \
    -DPS2X_VITA_APP_NAME="Drakengard VitaGXM" \
    -DPS2X_DEFAULT_BOOT_ELF="ux0:data/drakengard/SLUS_207.32" \
    -DPS2X_GAME_RECOMP_DIR="$ROOT/recomp/batched" \
    -DPS2X_GAME_SRC_DIR="$ROOT/src" \
    -DPS2X_VITAGXM_DIR="$VITAGXM_DIR" \
    -DPS2X_VITAGS_DIR="$VITAGS_DIR" \
    -DPS2X_VITAAUDIO_DIR="$VITAAUDIO_DIR" \
    -DPS2X_VITAINPUT_DIR="$VITAINPUT_DIR" \
    -DPS2X_VITAMEDIA_DIR="$VITAMEDIA_DIR"

cmake --build "$BUILD" --target DrakengardVitaGXM.vpk-vpk --parallel "$(nproc)"
ls -lh "$BUILD/ps2xRuntime/DrakengardVitaGXM.vpk" "$BUILD/ps2xRuntime/ps2EntryRunner"
arm-vita-eabi-size "$BUILD/ps2xRuntime/ps2EntryRunner" || true
