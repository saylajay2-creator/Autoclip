#!/usr/bin/env bash
# Builds ffmpeg, ffprobe, whisper-cli and llama-server for Android.
# Usage: native/build.sh arm64-v8a|x86_64   (needs ANDROID_NDK_HOME, meson, ninja, nasm)
set -euo pipefail
ABI=$1; API=29
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$ROOT/native/work/$ABI; PFX=$WORK/prefix; OUT=$ROOT/app/src/main/jniLibs/$ABI
TC=$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin
JOBS=$(nproc)
case $ABI in
  arm64-v8a) TRIPLE=aarch64-linux-android; CPU=aarch64; ASS_ASM= ;;
  x86_64)    TRIPLE=x86_64-linux-android;  CPU=x86_64; ASS_ASM=-Dasm=disabled ;;   # its nasm check rejects PIE
  *) echo "unknown ABI $ABI"; exit 1 ;;
esac
export CC=$TC/$TRIPLE$API-clang CXX=$TC/$TRIPLE$API-clang++ AR=$TC/llvm-ar RANLIB=$TC/llvm-ranlib STRIP=$TC/llvm-strip NM=$TC/llvm-nm
export PKG_CONFIG_LIBDIR=$PFX/lib/pkgconfig PKG_CONFIG_PATH=
mkdir -p "$WORK" "$PFX" "$OUT"; cd "$WORK"

get() { # folder repo ref
  [ -d "$1" ] || git clone -q --depth 1 --branch "$3" "https://github.com/$2" "$1"
}
step() { echo "::group::$ABI $1"; }
done_() { echo "::endgroup::"; }

cat > cross.ini <<INI
[binaries]
c = '$CC'
cpp = '$CXX'
ar = '$AR'
strip = '$STRIP'
nasm = 'nasm'
pkg-config = 'pkg-config'
[built-in options]
c_args = ['-fPIC']
cpp_args = ['-fPIC']
[properties]
pkg_config_libdir = '$PFX/lib/pkgconfig'
[host_machine]
system = 'android'
cpu_family = '$CPU'
cpu = '$CPU'
endian = 'little'
INI
mes() { # folder options...
  local d=$1; shift
  # the NDK compiler is only for the target; meson finds its own for the build machine
  env -u CC -u CXX -u AR -u RANLIB -u STRIP -u NM meson setup "$d/_b" "$d" --cross-file cross.ini \
    --prefix "$PFX" --libdir lib --buildtype release --default-library static --wrap-mode nofallback "$@"
  ninja -C "$d/_b" -j "$JOBS" install
}

step x264
[ -d x264 ] || { git init -q x264; git -C x264 fetch -q --depth 1 https://github.com/mirror/x264 31e19f92f00c7003fa115047ce50978bc98c3a0d; git -C x264 checkout -q FETCH_HEAD; }
( cd x264
  [ "$CPU" = x86_64 ] && export AS=nasm
  ./configure --prefix="$PFX" --host=$CPU-linux-android --enable-static --enable-pic --disable-cli --disable-opencl
  make -j"$JOBS" install-lib-static )
done_

step "text and video libraries"
get freetype freetype/freetype VER-2-13-3
mes freetype -Dharfbuzz=disabled -Dpng=disabled -Dbzip2=disabled -Dbrotli=disabled -Dzlib=internal
get fribidi fribidi/fribidi v1.0.16
mes fribidi -Ddocs=false -Dtests=false -Dbin=false
get harfbuzz harfbuzz/harfbuzz 10.4.0
mes harfbuzz -Dauto_features=disabled -Dfreetype=enabled -Dtests=disabled -Ddocs=disabled -Dutilities=disabled
get libass libass/libass 0.17.4
mes libass -Dfontconfig=disabled -Drequire-system-font-provider=false -Dlibunibreak=disabled $ASS_ASM
get dav1d videolan/dav1d 1.5.1
mes dav1d -Denable_tools=false -Denable_tests=false
done_

step ffmpeg
get ffmpeg FFmpeg/FFmpeg n7.1.1
( cd ffmpeg
  ./configure --prefix="$PFX" --target-os=android --arch=$CPU --enable-cross-compile \
    --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --strip="$STRIP" --nm="$NM" \
    --pkg-config=pkg-config --pkg-config-flags=--static \
    --enable-gpl --enable-libx264 --enable-libass --enable-libfreetype --enable-libharfbuzz --enable-libfribidi --enable-libdav1d \
    --enable-pic --enable-small --disable-doc --disable-ffplay --disable-debug --disable-vulkan \
    --disable-network --enable-jni --enable-mediacodec --disable-indevs --disable-outdevs \
    --disable-encoders --enable-encoder=libx264,h264_mediacodec,aac,pcm_s16le,wrapped_avframe,mjpeg,png \
    --disable-decoder=h264_mediacodec,hevc_mediacodec,mpeg2_mediacodec,mpeg4_mediacodec,vp8_mediacodec,vp9_mediacodec,av1_mediacodec,aac_mediacodec,mp3_mediacodec,amrnb_mediacodec,amrwb_mediacodec \
    --disable-muxers --enable-muxer=mp4,mov,wav,null,image2 \
    --extra-ldflags="-Wl,-z,max-page-size=16384" --extra-libs="-lc++_static -lc++abi -lm" \
    || { tail -40 ffbuild/config.log; exit 1; }
  make -j"$JOBS" ffmpeg ffprobe )
done_

cm() { # folder target options...
  local d=$1 t=$2; shift 2
  env -u CC -u CXX -u AR -u RANLIB -u STRIP -u NM cmake -S "$d" -B "$d/$B" -G Ninja \
    -DCMAKE_TOOLCHAIN_FILE="$ANDROID_NDK_HOME/build/cmake/android.toolchain.cmake" \
    -DANDROID_ABI=$ABI -DANDROID_PLATFORM=android-$API -DANDROID_STL=c++_static \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF $GG "$@"
  ninja -C "$d/$B" -j "$JOBS" "$t"
}
B=_b
if [ $ABI = arm64-v8a ]; then
  GG="-DGGML_CPU_ARM_ARCH=armv8-a"                        # runs on every 64-bit phone
  FAST="-DGGML_CPU_ARM_ARCH=armv8.2-a+dotprod+fp16"       # quicker, for chips that have it
else
  # only used on the test emulator, which may not offer AVX
  GG="-DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DGGML_BMI2=OFF"; FAST=$GG
fi
both() { # the same program twice: plain and fast
  local plain=$GG
  B=_b cm "$@"
  GG=$FAST; B=_fast; cm "$@"; GG=$plain; B=_b
}
step whisper
get whisper ggml-org/whisper.cpp v1.9.6
# silence detection is tiny; several threads fight each other and make it crawl
sed -i 's/vctx->n_threads = params.n_threads;/vctx->n_threads = 1;/' whisper/src/whisper.cpp
grep -q 'vctx->n_threads = 1;' whisper/src/whisper.cpp
both whisper whisper-cli -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF
mkdir -p "$ROOT/app/src/main/assets"
cp whisper/models/for-tests-silero-v6.2.0-ggml.bin "$ROOT/app/src/main/assets/silero-vad.bin"
done_

step llama
[ -d llama ] || { git init -q llama; git -C llama fetch -q --depth 1 https://github.com/ggml-org/llama.cpp c5d32a1369bd50305e1371f745d0068dea36de29; git -C llama checkout -q FETCH_HEAD; }
both llama llama-server -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF \
  -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_APP=OFF
done_

# Android only lets an app run programs that are packed as lib*.so
pack() { "$STRIP" -o "$OUT/lib$2.so" "$1"; }
pack ffmpeg/ffmpeg ffmpeg
pack ffmpeg/ffprobe ffprobe
for v in _b: _fast:_fast; do
  pack "$(find whisper/${v%%:*} -name whisper-cli -type f | head -1)" "whisper${v#*:}"
  pack "$(find llama/${v%%:*} -name llama-server -type f | head -1)" "llama${v#*:}"
done
if [ $ABI = arm64-v8a ]; then
  # newer instructions must be in the fast programs only
  for f in whisper llama; do
    n=$("$TC/llvm-objdump" -d --mattr=+dotprod "$OUT/lib$f.so" | grep -cE '[[:space:]](sdot|udot)[[:space:]]' || true)
    m=$("$TC/llvm-objdump" -d --mattr=+dotprod "$OUT/lib${f}_fast.so" | grep -cE '[[:space:]](sdot|udot)[[:space:]]' || true)
    echo "$f: $n in plain, $m in fast"; [ "$n" = 0 ] && [ "$m" -gt 0 ]
  done
  # the same code linked so it can run on an imitation of an older phone chip (tests/old_chip.sh)
  mkdir -p "$ROOT/native/static"
  for v in _b _fast; do
    for x in "whisper whisper-cli" "llama llama-server"; do set -- $x
      cmake "$1/$v" -DCMAKE_EXE_LINKER_FLAGS=-static > /dev/null; ninja -C "$1/$v" "$2" | tail -1
      cp "$(find $1/$v -name $2 -type f | head -1)" "$ROOT/native/static/$1$v"
    done
  done
fi
ls -la "$OUT"
