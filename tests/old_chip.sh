#!/usr/bin/env bash
# Older phone chips (Cortex-A73/A53 and the like) lack newer instructions. Run the real AI on an imitation of one.
set -uo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q qemu-user-static > /dev/null
S=native/static; D=$(mktemp -d); HF=https://huggingface.co
curl -sfL -o $D/w.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-base.en-q5_1.bin
curl -sfL -o $D/q.gguf $HF/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf
curl -sfL -o $D/a.wav https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.6/samples/jfk.wav
old="qemu-aarch64-static -cpu cortex-a72"
hear() { $old $S/$1 -m $D/w.bin -f $D/a.wav -t 4 -np -bs 1 -bo 1 --vad -vm app/src/main/assets/silero-vad.bin; }
hear whisper_fast > /dev/null 2>&1; echo "fast build on an old chip ends with code $? (132 is the crash we saw)"
hear whisper_b | tee $D/heard; grep -qi "ask not" $D/heard || { echo "plain build failed"; exit 1; }
$old $S/llama_b -m $D/q.gguf -c 512 -np 1 -t 4 --host 127.0.0.1 --port 8799 > $D/log 2>&1 &
for i in $(seq 200); do curl -sf 127.0.0.1:8799/health > /dev/null && break; sleep 2; done
curl -s -m 500 127.0.0.1:8799/v1/chat/completions -d '{"messages":[{"role":"user","content":"Say hello"}],"max_tokens":6}' | tee $D/said
grep -q '"content"' $D/said || { tail -20 $D/log; exit 1; }
kill %1; echo; echo "old chip ok"
