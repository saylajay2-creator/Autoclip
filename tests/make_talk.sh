#!/usr/bin/env bash
# Makes a talk video with a natural computer voice, to test with: make_talk.sh out.mp4
set -euo pipefail
OUT=$1; D=$(mktemp -d)
pip install -q piper-tts
python -m piper_tts.download_voices --download-dir "$D" en_US-lessac-medium
cat > "$D/talk.txt" <<'TXT'
Hello everyone, and welcome back to the show. Before we start, a quick note about the schedule. Next week we record on Tuesday, not on Monday, and the notes will be on the website as usual. The room was a bit cold today, so we moved the chairs closer to the window.
Anyway, let me tell you about the worst mistake I ever made. I quit my job with no savings, because I was sure my little bakery would be full on the first day. Do you know how many people came? Nobody. Not one person. I sat there with two hundred fresh bread rolls, and I cried in the kitchen. And then an old man knocked on the window and asked if I was closed. He bought one roll. The next day he came back with twelve friends. That one roll saved my whole business!
So after that we painted the walls. We used a light gray color. Then we ordered some shelves, and the shelves arrived in three boxes. We put the boxes near the door. Later we moved them to the back of the store, and we made a list of the things we still needed.
Here's the secret that nobody tells you about money. The month I stopped counting every sale, I almost lost everything. I was scared to open the bank letters. So I made one simple rule. Every Friday at five, I open every letter, no matter how bad it is. It takes ten minutes, and it changed my life. If you are afraid of a number, that is the number you need to look at first.
The parking behind the store is shared with the bank. You can use it after six. There is also a bus stop at the corner. The bus comes every fifteen minutes, or every twenty minutes on the weekend. We have a map on the wall for visitors.
What if I told you that the best customer I ever had never paid me a single dollar? She was seven years old. She came in every morning and told everyone in line which cake was the best. Sales of that cake went up five times! I asked her why she did it. She said, because you look sad when people don't buy it. I honestly could not speak. So now there is a cake with her name on it, and it is still our number one.
That is all for today. Thank you for listening, and please check the notes for the links. We will be back next week with another episode. Goodbye.
TXT
python -m piper_tts --data-dir "$D" -m en_US-lessac-medium -i "$D/talk.txt" -f "$D/talk.wav" --sentence-silence 0.35
LEN=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$D/talk.wav")
# a person (public domain photo by NASA) who changes sides every 8 seconds, to follow
ffmpeg -v error -nostdin -y -i "$D/talk.wav" -f lavfi -i "gradients=s=1280x720:r=30:c0=0x23395B:c1=0xB56576:c2=0x355070:n=3:speed=0.01" -loop 1 -framerate 30 -i "$(dirname "$0")/face.jpg" \
  -filter_complex "[0:a]asplit[a][w];[w]showwaves=s=900x260:mode=cline:colors=white:r=30[s];[1:v][s]overlay=(W-w)/2:(H-h)/2:shortest=1[t];[t][2:v]overlay='if(lt(mod(t,16),8),W-w-10,10)':100:shortest=1[v]" \
  -map "[v]" -map "[a]" -t "$LEN" -c:v libx264 -preset veryfast -crf 26 -pix_fmt yuv420p -c:a aac "$OUT"
ffprobe -v error -show_entries format=duration,size -of default=nw=1 "$OUT"
# a game with the streamer in the corner, and two loud moments at 40 and 75 seconds
ffmpeg -v error -nostdin -y -f lavfi -i "mandelbrot=s=1280x720:r=30:start_scale=2:end_scale=0.01:end_pts=900" -loop 1 -framerate 30 -i "$(dirname "$0")/face.jpg" \
  -i "$D/talk.wav" -f lavfi -i "anoisesrc=a=0.5:c=pink:r=44100" \
  -filter_complex "[1:v]crop=480:340:0:0,scale=320:226[c];[0:v][c]overlay='950+2*sin(t*3)':10[v];[2:a]aresample=44100,volume=0.15[t];[3:a]volume='if(between(t,40,43)+between(t,75,76.5),1,0)':eval=frame[n];[t][n]amix=inputs=2:normalize=0[a]" \
  -map "[v]" -map "[a]" -t 90 -c:v libx264 -preset veryfast -crf 26 -pix_fmt yuv420p -c:a aac "$(dirname "$OUT")/game.mp4"
[ -z "${2:-}" ] || cp "$D/talk.txt" "$2"
