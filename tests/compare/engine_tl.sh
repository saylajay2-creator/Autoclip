set -euo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q ffmpeg ninja-build > /dev/null
R=$PWD; W=$(mktemp -d); cd $W; HF=https://huggingface.co
O="-G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_CPU_ARM_ARCH=armv8-a"
git clone -q --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp w
sed -i 's/vctx->n_threads = params.n_threads;/vctx->n_threads = 1;/' w/src/whisper.cpp
cmake -S w -B wb $O -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF > /dev/null; ninja -C wb whisper-cli | tail -1
git init -q l; git -C l fetch -q --depth 1 https://github.com/ggml-org/llama.cpp c5d32a1369bd50305e1371f745d0068dea36de29; git -C l checkout -q FETCH_HEAD
cmake -S l -B lb $O -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_APP=OFF > /dev/null; ninja -C lb llama-server | tail -1
mkdir -p h/models h/fonts; cp $R/app/src/main/assets/*.ttf h/fonts; cp w/models/for-tests-silero-v6.2.0-ggml.bin h/models/silero-vad.bin
curl -sfL -o h/models/ggml-base-tl-q5_1.bin https://github.com/saylajay2-creator/Autoclip/releases/download/tagalog-models/ggml-base-tl-q5_1.bin
curl -sfL -o h/models/ggml-large-v3-turbo-q5_0.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
curl -sfL -o h/models/qwen2.5-1.5b-instruct-q4_k_m.gguf $HF/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
curl -sfL -o t.tsv $HF/datasets/google/fleurs/resolve/main/data/fil_ph/test.tsv
curl -sfL $HF/datasets/google/fleurs/resolve/main/data/fil_ph/audio/test.tar.gz | tar xz
python3 - <<'PY'
import subprocess, os
seen, use = set(), []
for l in open("t.tsv", encoding="utf-8"):
    r = l.rstrip("\n").split("\t")
    if r[0] not in seen and os.path.exists("test/" + r[1]): seen.add(r[0]); use.append(r)
use = use[::9][:16]
for r in use: print("SAID", r[2])
a = [x for r in use for x in ("-i", "test/" + r[1])]
n = len(use)
subprocess.run(["ffmpeg", "-v", "error", "-y"] + a + ["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30", "-filter_complex", "".join("[%d]aresample=16000,apad=pad_dur=0.8[a%d];" % (i, i) for i in range(n)) + "".join("[a%d]" % i for i in range(n)) + "concat=n=%d:v=0:a=1[a]" % n, "-map", "%d:v" % n, "-map", "[a]", "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "talk.mp4"], check=True)
PY
for i in $(seq 40); do curl -sfL -o h/models/ggml-base-tl-q8_0.bin https://github.com/saylajay2-creator/Autoclip/releases/download/tagalog-models/ggml-base-tl-q8_0.bin && break; sleep 15; done; ls -la h/models
ffmpeg -hide_banner -nostats -i talk.mp4 -af silencedetect=n=-38dB:d=0.7 -f null - 2>&1 | grep -E "silence_(start|end)" | awk '{print $4, $5}' | tr '\n' ' ' | sed 's/^/SOUND /'; echo
cd $R; for m in fast best; do rm -rf $W/h/work $W/h/out
MODE=$m SPEAK=tl LOOK=pop python3 -u tests/run_local.py $W/talk.mp4 $W/h $(which ffmpeg) $(which ffprobe) $W/wb/bin/whisper-cli $W/lb/bin/llama-server fd small > log 2>&1 || tail -20 log
sed "s/^/ENG $m /" log | grep -E '"(title|start|duration|caption|tune|heard)"|seconds|rror'
awk '{print $1}' log | uniq -c | head -0
python3 - $W/h $m <<'PY'
import json, glob, sys
for f in glob.glob(sys.argv[1] + "/work/*/exact-*.json"): print("WORDS", sys.argv[2], " ".join("%s@%.1f" % (w[2], w[0]) for w in json.load(open(f))))
PY
done
