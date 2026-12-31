#!/usr/bin/env bash
# Plain ARM code without newer instructions, as on the Snapdragon 680.
set -euo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q ffmpeg ninja-build > /dev/null
R=$PWD; W=$(mktemp -d); cd $W; HF=https://huggingface.co
O="-G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_CPU_ARM_ARCH=armv8-a"
git clone -q --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp w
sed -i 's/vctx->n_threads = params.n_threads;/vctx->n_threads = 1;/' w/src/whisper.cpp
cmake -S w -B wb $O -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF > /dev/null; ninja -C wb whisper-cli | tail -1
git init -q l; git -C l fetch -q --depth 1 https://github.com/ggml-org/llama.cpp c5d32a1369bd50305e1371f745d0068dea36de29; git -C l checkout -q FETCH_HEAD
cmake -S l -B lb $O -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_APP=OFF > /dev/null; ninja -C lb llama-server | tail -1
for m in tiny.en-q5_1 base.en-q5_1 small.en-q5_1; do curl -sfL -o $m.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-$m.bin; done
bash $R/tests/make_talk.sh $W/talk.mp4 $W/said.txt
ffmpeg -v error -y -i talk.mp4 -ac 1 -ar 16000 clean.wav
# the same talk with music-like chords and noise behind it
ffmpeg -v error -y -i clean.wav -f lavfi -i "aevalsrc='0.10*sin(2*PI*220*t)*(0.6+0.4*sin(2*PI*2*t))+0.08*sin(2*PI*277*t)+0.08*sin(2*PI*330*t)*(0.5+0.5*sin(2*PI*1*t))':s=16000" -f lavfi -i "anoisesrc=c=pink:a=0.12:r=16000" -filter_complex "[0][1][2]amix=inputs=3:duration=first:normalize=0" -ar 16000 noisy.wav
python3 $R/tests/compare/hear.py wb/bin/whisper-cli w/models/for-tests-silero-v6.2.0-ggml.bin said.txt clean.wav noisy.wav
curl -sfL -o q25.gguf $HF/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
curl -sfL -o q35.gguf $HF/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf
cd $R; python3 tests/compare/titles.py $W/lb/bin/llama-server now=$W/q25.gguf new=$W/q35.gguf
