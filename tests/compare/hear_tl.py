import json, os, re, subprocess, sys, time, csv, wave
exe = sys.argv[1]
def bare(t): return re.findall(r"[a-z0-9ñ]+", t.lower().replace("-", " ").replace("'", ""))
def wrong(a, b):
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        p, d[0] = d[0], i
        for j, y in enumerate(b, 1): p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (x != y))
    return d[-1]
rows = [l.rstrip("\n").split("\t") for l in open("t.tsv", encoding="utf-8")]
picks, seen = [], set()
for r in rows:
    if r[0] not in seen and os.path.exists("test/" + r[1]): seen.add(r[0]); picks.append(r)
picks = picks[::max(1, len(picks) // 40)][:40]
files, secs = [], 0
for r in picks:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", "test/" + r[1], "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", r[1]], check=True)
    w = wave.open(r[1]); secs += w.getnframes() / 16000; files.append(r[1])
print("%d clips, %.0f s" % (len(files), secs))
# timing: eight clips joined with one second of silence; where are their first and last words heard?
join, edges, at = [], [], 0.0
for f in files[:8]:
    d = wave.open(f).getnframes() / 16000; edges.append((at, at + d)); at += d + 1; join += ["-i", f]
subprocess.run(["ffmpeg", "-v", "error", "-y"] + join + ["-filter_complex", "".join("[%d]apad=pad_dur=1[a%d];" % (i, i) for i in range(8)) + "".join("[a%d]" % i for i in range(8)) + "concat=n=8:v=0:a=1", "join.wav"], check=True)
MODELS = [m for m in ("base-q5_1", "whisper-base-tl-1", "small-q5_1", "whisper-small-tl-1", "whisper-small-fsc", "medium-q5_0", "large-v3-turbo-q5_0") if os.path.exists(m + ".bin")]
print("clip edges", ["%.1f-%.1f" % e for e in edges])
for m in MODELS:
    subprocess.run([exe, "-m", m + ".bin", "-f", "join.wav", "-t", "4", "-l", "tl", "-of", "o", "-np", "-ojf"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    segs = json.load(open("o.json", errors="replace"))["transcription"]
    print("TIMING", m, ["%.1f-%.1f" % (x["offsets"]["from"] / 1000, x["offsets"]["to"] / 1000) for x in segs][:24])
    print("   words", ["%s@%.1f" % (t["text"], t["offsets"]["from"] / 1000) for x in segs[:2] for t in x["tokens"]][:26], flush=True)
for m in MODELS:
    for lang in ["tl"]:
        bad = n = 0; t = time.time(); show = []
        for r, f in zip(picks, files):
            subprocess.run([exe, "-m", m + ".bin", "-f", f, "-t", "4", "-l", lang, "-of", "o", "-np", "-oj", "-bs", "1", "-bo", "1"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            got = " ".join(s["text"] for s in json.load(open("o.json", errors="replace"))["transcription"])
            a = bare(r[2]); bad += wrong(a, bare(got)); n += len(a); show.append((r[2], got))
        print("RESULT %s %s: %.1f%% wrong, %.1f s for each 30 s window" % (m, lang, 100 * bad / n, (time.time() - t) / len(files)), flush=True)
        for a, b in show[:3]: print("  said ", a[:150], "\n  heard", b[:150])
