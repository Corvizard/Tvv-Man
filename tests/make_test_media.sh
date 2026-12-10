#!/bin/bash
# Build a small synthetic media library for testing, so tests need no real
# media: three shows of short episodes (different sizes and frame rates, each
# labelled on screen), intermissions in two types, a file with an awkward
# name carrying a subtitle track, and a hidden-style group folder.
#
#   tests/make_test_media.sh /path/to/put/it
set -euo pipefail
OUT=${1:?usage: make_test_media.sh <folder>}
mkdir -p "$OUT"/{ShowA,ShowB,ShowC,"Odd Names"} "$OUT"/intermissions/short/{bumps,promos,".NEED TO CUT"} "$OUT"/intermissions/long/specials

clip() {  # clip <file> <size> <fps> <tone Hz> <seconds> <label>
    [ -f "$1" ] && return
    ffmpeg -v error -y -f lavfi -i "testsrc2=size=$2:rate=$3" -f lavfi -i "sine=frequency=$4:sample_rate=48000" -t "$5" \
        -vf "drawtext=text='$6':fontsize=80:fontcolor=white:x=40:y=40:box=1:boxcolor=black" \
        -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac "$1"
}
for i in 1 2 3 4; do
    clip "$OUT/ShowA/A - 1x0$i.mkv" 640x480  30000/1001 440 12 "A$i"
    clip "$OUT/ShowB/B - 1x0$i.mkv" 1920x1080 24        550 9  "B$i"
    clip "$OUT/ShowC/C - 1x0$i.mkv" 720x576  25         660 8  "C$i"
done
for i in 1 2 3; do clip "$OUT/intermissions/short/bumps/bump$i.mkv" 720x576 25 880 4 "BUMP$i"; done
clip "$OUT/intermissions/short/promos/promo1.mkv" 1280x720 30 990 5 "PROMO1"
clip "$OUT/intermissions/short/promos/promo2.mkv" 1280x720 30 990 5 "PROMO2"
clip "$OUT/intermissions/long/specials/special1.mkv" 1280x720 30 770 7 "SPECIAL"
# A dot-folder group must never be listed (the console and the broadcaster agree on that);
# it is here so a manual run can show it is ignored.
clip "$OUT/intermissions/short/.NEED TO CUT/cut1.mkv" 720x576 25 880 3 "CUT"

# An apostrophe, brackets and a semicolon in the name, with a subtitle track.
if [ ! -f "$OUT/Odd Names/it's [odd]; name.mkv" ]; then
    printf '1\n00:00:00,500 --> 00:00:06,000\nSubtitle test\n' > "$OUT/sub.srt"
    ffmpeg -v error -y -i "$OUT/ShowA/A - 1x01.mkv" -i "$OUT/sub.srt" -map 0 -map 1 -c copy -c:s srt -t 8 "$OUT/Odd Names/it's [odd]; name.mkv"
    rm "$OUT/sub.srt"
fi
echo "Test media ready in $OUT"
