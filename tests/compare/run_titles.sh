#!/usr/bin/env bash
# Plain ARM code without newer instructions, as on the Snapdragon 680.
set -euo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q ffmpeg ninja-build > /dev/null
R=$PWD; W=$(mktemp -d); cd $W; HF=https://huggingface.co
O="-G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_CPU_ARM_ARCH=armv8-a"
git init -q l; git -C l fetch -q --depth 1 https://github.com/ggml-org/llama.cpp c5d32a1369bd50305e1371f745d0068dea36de29; git -C l checkout -q FETCH_HEAD
cmake -S l -B lb $O -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_APP=OFF > /dev/null; ninja -C lb llama-server | tail -1
curl -sfL -o q25.gguf $HF/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
curl -sfL -o q35.gguf $HF/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf
curl -sfL -o q35s.gguf $HF/unsloth/Qwen3.5-0.8B-GGUF/resolve/main/Qwen3.5-0.8B-Q4_K_M.gguf
cd $R; python3 tests/compare/titles.py $W/lb/bin/llama-server now=$W/q25.gguf new=$W/q35.gguf small=$W/q35s.gguf
