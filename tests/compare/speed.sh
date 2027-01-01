set -euo pipefail
sudo apt-get update -q > /dev/null; sudo apt-get install -y -q ffmpeg ninja-build clang > /dev/null
R=$PWD; W=$(mktemp -d); cd $W; HF=https://huggingface.co
git clone -q --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp w
sed -i 's/vctx->n_threads = params.n_threads;/vctx->n_threads = 1;/' w/src/whisper.cpp
bld() { cmake -S w -B $1 -G Ninja -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_CPU_ARM_ARCH=$2 -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF > /dev/null; ninja -C $1 whisper-cli whisper-quantize | tail -1; }
bld plain armv8-a
curl -sfL -o turbo-q5_0.bin $HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
curl -sfL -o base-tl.bin https://github.com/saylajay2-creator/Autoclip/releases/download/tagalog-models/ggml-base-tl-q5_1.bin
curl -sfL $HF/datasets/google/fleurs/resolve/main/data/fil_ph/audio/test.tar.gz | tar xz
python3 -c "import glob; print('\\n'.join(sorted(glob.glob('test/*.wav'))[4:60:5]))" > l; i=0; A=""; F=""; while read f; do A="$A -i $f"; F="$F[$i]aresample=16000,apad=pad_dur=0.9[a$i];"; i=$((i+1)); done < l
ffmpeg -v error -y $A -filter_complex "$F$(seq -f '[a%g]' 0 $((i-1)) | tr -d '\n')concat=n=$i:v=0:a=1" -ac 1 -ar 16000 j.wav; ffprobe -v error -show_entries format=duration -of csv=p=0 j.wav
ffmpeg -v error -y -i j.wav -t 88 -c copy s.wav
t() { local a=$(date +%s.%N); "${@:2}" > /dev/null 2>&1; echo "TIME $1 $(echo "$(date +%s.%N) - $a" | bc)"; }
V=w/models/for-tests-silero-v6.2.0-ggml.bin
W1="plain/bin/whisper-cli -f j.wav -t 4 -np -bs 1 -bo 1 -l tl -ojf"
t vad $W1 -m base-tl.bin -mc 0 -of vad --vad -vm $V
t vad_dtw $W1 -m base-tl.bin -mc 0 -of vad_dtw --vad -vm $V -dtw base -nfa
t novad $W1 -m base-tl.bin -mc 0 -of novad
t novad_dtw $W1 -m base-tl.bin -mc 0 -of novad_dtw -dtw base -nfa
t ref $W1 -m turbo-q5_0.bin -of ref -dtw large.v3.turbo -nfa
python3 - $R <<'PY'
import sys, json, difflib
sys.path.insert(0, sys.argv[1] + "/app/src/main/python"); import clipper as c
def load(n, dtw, fit):
    raw = json.load(open(n + ".json", errors="replace"))["transcription"]
    if dtw:
        for s in raw:
            for t in s["tokens"]:
                if t.get("t_dtw", -1) >= 0: t["offsets"]["from"] = t["t_dtw"] * 10; t["offsets"]["to"] = max(t["offsets"]["from"] + 50, t["offsets"]["from"])
    if fit:
        for s in raw:
            k = [t for t in s["tokens"] if not t["text"].startswith("[_")]
            if not k: continue
            a, b = k[0]["offsets"]["from"], max(t["offsets"]["to"] for t in k); A, B = s["offsets"]["from"], s["offsets"]["to"]
            for t in k:
                for e in ("from", "to"): t["offsets"][e] = int(A + (t["offsets"][e] - a) * (B - A) / max(1, b - a))
    return c.words_from(raw)
K = lambda w: [(c.bare(x[2]) or [""])[0] for x in w]
for refdtw in (True, False):
    ref = load("ref", refdtw, False)
    for n, d, f in (("vad", 0, 1), ("vad_dtw", 1, 1), ("novad", 0, 0), ("novad_dtw", 1, 0), ("ref", not refdtw, 0)):
        w = load(n, d, f)
        e = sorted(w[j + k][0] - ref[i + k][0] for i, j, m in difflib.SequenceMatcher(None, K(ref), K(w), False).get_matching_blocks() for k in range(m))
        a = sorted(map(abs, e)); print("WORDTIME ref-dtw", refdtw, n, "n", len(a), "middle %+.2f median %.2f p90 %.2f" % (e[len(e) // 2], a[len(a) // 2], a[int(len(a) * .9)]))
# which one is true? distance of the first word after each joined pause from the real start of sound
PY
ffmpeg -hide_banner -nostats -i j.wav -af silencedetect=n=-38dB:d=0.75 -f null - 2>&1 | grep silence_end | awk '{print "SOUND", $5}' | tr '\n' ' '; echo
python3 - $R <<'PY'
import sys, json
sys.path.insert(0, sys.argv[1] + "/app/src/main/python"); import clipper as c
for n in ("ref", "novad_dtw"):
    raw = json.load(open(n + ".json", errors="replace"))["transcription"]
    print("LIST", n, [(t["text"], round(t["offsets"]["from"] / 1000, 2), t.get("t_dtw", -1) / 100) for s in raw for t in s["tokens"] if not t["text"].startswith("[_")][:70])
PY
