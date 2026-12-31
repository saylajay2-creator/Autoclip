"""The planted good moments must be found, cut cleanly, and the dull parts left out."""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "../app/src/main/python"))
import clipper
sents = clipper.to_sentences(json.load(open(os.path.join(here, "talk_transcript.json"))))
got = clipper.candidates(sents, [0.0] * 400, 25, 60, 9)[:3]
starts = sorted(round(c["a"]) for c in got)
assert starts == [17, 63, 101], starts
assert all(c["b"] - c["a"] < 32 for c in got), got
assert not any("parking" in c["text"] or "shelves" in c["text"] for c in got)
assert any("saved my whole business" in c["text"] for c in got), "the story lost its ending"
print("ok")
