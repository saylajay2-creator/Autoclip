#!/usr/bin/env bash
set -euo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q ffmpeg ninja-build time > /dev/null
R=$PWD; W=$(mktemp -d); cd $W; HF=https://huggingface.co
O="-G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_CPU_ARM_ARCH=armv8-a"
if [ $1 = hear ]; then
  git clone -q --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp w
  cmake -S w -B wb $O -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF > /dev/null; ninja -C wb whisper-cli whisper-quantize | tail -1
  for m in base-q5_1 small-q5_1 medium-q5_0 large-v3-turbo-q5_0; do curl -sfL -o $m.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-$m.bin; done
  pip install -q --break-system-packages torch --index-url https://download.pytorch.org/whl/cpu; pip install -q --break-system-packages transformers safetensors huggingface_hub numpy
  git clone -q --depth 1 https://github.com/openai/whisper oai
  for r in sapinsapin/whisper-small-fsc arun100/whisper-base-tl-1 arun100/whisper-small-tl-1; do
    n=$(basename $r); python3 $R/tests/compare/fetch.py $r $n || continue
    mkdir -p g-$n; python3 w/models/convert-h5-to-ggml.py $n oai g-$n > conv.log 2>&1 || { tail -5 conv.log; continue; }
    wb/bin/whisper-quantize g-$n/ggml-model.bin $n.bin q5_1 | tail -1; ls -la $n.bin
  done
  curl -sfL -o t.tsv $HF/datasets/google/fleurs/resolve/main/data/fil_ph/test.tsv
  curl -sfL $HF/datasets/google/fleurs/resolve/main/data/fil_ph/audio/test.tar.gz | tar xz
  python3 $R/tests/compare/hear_tl.py wb/bin/whisper-cli
else
  git init -q l; git -C l fetch -q --depth 1 https://github.com/ggml-org/llama.cpp c5d32a1369bd50305e1371f745d0068dea36de29; git -C l checkout -q FETCH_HEAD
  cmake -S l -B lb $O -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_APP=OFF > /dev/null; ninja -C lb llama-server | tail -1
  get() { curl -sfL -o $1.gguf $HF/$2 && ls -la $1.gguf || echo "no $1"; }
  get qwen25 Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
  get qwen35 unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf
  get gemma3 unsloth/gemma-3-1b-it-GGUF/resolve/main/gemma-3-1b-it-Q4_K_M.gguf
  get gemma4 unsloth/gemma-4-E2B-it-GGUF/resolve/main/gemma-4-E2B-it-Q4_K_M.gguf
  get sailor sail/Sailor2-1B-Chat-GGUF/resolve/main/sailor2-1b-chat-q4_k_m.gguf
  cd $R; for m in $W/*.gguf; do python3 tests/compare/titles.py $W/lb/bin/llama-server $(basename $m .gguf)=$m || true; done
fi
