set -euo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q ffmpeg ninja-build clang > /dev/null
R=$PWD; W=$(mktemp -d); cd $W; HF=https://huggingface.co
git clone -q --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp w
sed -i 's/vctx->n_threads = params.n_threads;/vctx->n_threads = 1;/' w/src/whisper.cpp
bld() { cmake -S w -B $1 -G Ninja -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_CPU_ARM_ARCH=$2 -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF > /dev/null; ninja -C $1 whisper-cli whisper-quantize | tail -1; }
bld plain armv8-a
curl -sfL -o turbo-q5_0.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
curl -sfL -o turbo-f16.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin
curl -sfL -o base-f16.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-base.bin
curl -sfL -o base-tl.bin https://github.com/saylajay2-creator/Autoclip/releases/download/tagalog-models/ggml-base-tl-q5_1.bin
for q in q8_0 q4_0; do plain/bin/whisper-quantize turbo-f16.bin turbo-$q.bin $q > /dev/null; done
for q in q8_0 q5_1 q4_0; do plain/bin/whisper-quantize base-f16.bin base-$q.bin $q > /dev/null; done
curl -sfL $HF/datasets/google/fleurs/resolve/main/data/fil_ph/audio/test.tar.gz | tar xz
python3 -c "import glob; print('\\n'.join(sorted(glob.glob('test/*.wav'))[4:60:5]))" > l; i=0; A=""; F=""; while read f; do A="$A -i $f"; F="$F[$i]aresample=16000,apad=pad_dur=0.9[a$i];"; i=$((i+1)); done < l
ffmpeg -v error -y $A -filter_complex "$F$(seq -f '[a%g]' 0 $((i-1)) | tr -d '\n')concat=n=$i:v=0:a=1" -ac 1 -ar 16000 j.wav; ffprobe -v error -show_entries format=duration -of csv=p=0 j.wav
ffmpeg -v error -y -i j.wav -t 88 -c copy s.wav
t() { local a=$(date +%s.%N); "${@:2}" > /dev/null 2>&1; echo "TIME $1 $(echo "$(date +%s.%N) - $a" | bc)"; }
ls -la *.bin | awk '{print "SIZE",$5,$9}'
for m in base-f16 base-q8_0 base-q5_1 base-q4_0 turbo-q5_0 turbo-q8_0 turbo-q4_0 turbo-f16; do t "$m 88s" plain/bin/whisper-cli -m $m.bin -f s.wav -t 4 -l tl -np -bs 1 -bo 1; done
V=w/models/for-tests-silero-v6.2.0-ggml.bin
plain/bin/whisper-cli -m base-tl.bin -f j.wav -t 4 -l tl -np -bs 1 -bo 1 -mc 0 -ojf -of vad --vad -vm $V > /dev/null 2>&1
plain/bin/whisper-cli -m base-tl.bin -f j.wav -t 4 -l tl -np -bs 1 -bo 1 -mc 0 -ojf -of novad > /dev/null 2>&1
plain/bin/whisper-cli -m turbo-q5_0.bin -f j.wav -t 4 -l tl -np -bs 1 -bo 1 -ojf -of ref > /dev/null 2>&1
python3 - $R <<'PY'
import sys, json, difflib, statistics
sys.path.insert(0, sys.argv[1] + "/app/src/main/python"); import clipper as c
def words(n, fit):
    raw = json.load(open(n + ".json", errors="replace"))["transcription"]
    if fit:
        for s in raw:
            k = [t for t in s["tokens"] if not t["text"].startswith("[_")]
            if not k: continue
            a, b = k[0]["offsets"]["from"], max(t["offsets"]["to"] for t in k); A, B = s["offsets"]["from"], s["offsets"]["to"]
            for t in k:
                for e in ("from", "to"): t["offsets"][e] = int(A + (t["offsets"][e] - a) * (B - A) / max(1, b - a))
    return c.words_from(raw)
ref = words("ref", False); rw = [(c.bare(w[2]) or [""])[0] for w in ref]
for n, fit in (("vad", True), ("vad", False), ("novad", False)):
    w = words(n, fit); ww = [(c.bare(x[2]) or [""])[0] for x in w]
    d = [abs(w[j + k][0] - ref[i + k][0]) for i, j, m in difflib.SequenceMatcher(None, rw, ww, False).get_matching_blocks() for k in range(m)]
    d.sort(); print("WORDTIME", n, fit, "n", len(d), "median %.2f p90 %.2f" % (d[len(d) // 2], d[int(len(d) * .9)]))
PY
