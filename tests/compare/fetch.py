import json, os, sys
from huggingface_hub import snapshot_download, model_info
repo, to = sys.argv[1:]
i = model_info(repo); print("MODEL", repo, "license:", (i.card_data or {}).get("license"), "files:", [f.rfilename for f in i.siblings][:20], flush=True)
snapshot_download(repo, local_dir=to, ignore_patterns=["*.pt", "optimizer*", "checkpoint*", "runs/*"])
from transformers import WhisperForConditionalGeneration, WhisperTokenizer, WhisperConfig
m = WhisperForConditionalGeneration.from_pretrained(to).float(); m.save_pretrained(to)
base = "openai/whisper-" + ("base" if "base" in to else "small")
snapshot_download(base, local_dir="tok", allow_patterns=["vocab.json", "added_tokens.json"])
for f in ("vocab.json", "added_tokens.json"):
    if not os.path.exists(to + "/" + f): os.system("cp tok/%s %s/" % (f, to))
c = json.load(open(to + "/config.json")); c.setdefault("max_length", 448); c["max_length"] = c["max_length"] or 448; json.dump(c, open(to + "/config.json", "w"))
