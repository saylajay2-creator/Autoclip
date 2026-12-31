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
for m in ("base-q5_1", "small-q5_1", "medium-q5_0", "large-v3-turbo-q5_0"):
    for lang in (["tl", "auto"] if m.startswith("small") else ["tl"]):
        bad = n = 0; t = time.time(); show = []
        for r, f in zip(picks, files):
            subprocess.run([exe, "-m", m + ".bin", "-f", f, "-t", "4", "-l", lang, "-of", "o", "-np", "-oj", "-bs", "1", "-bo", "1"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            got = " ".join(s["text"] for s in json.load(open("o.json", errors="replace"))["transcription"])
            a = bare(r[2]); bad += wrong(a, bare(got)); n += len(a); show.append((r[2], got))
        print("RESULT %s %s: %.1f%% wrong, %.1f s for each 30 s window" % (m, lang, 100 * bad / n, (time.time() - t) / len(files)), flush=True)
        for a, b in show[:3]: print("  said ", a[:150], "\n  heard", b[:150])
