"""
Sample a channel's live playlist while it runs and report on it.

    python tests/watch_playlist.py <url or path to stream.m3u8> <seconds>

Checks the things viewers depend on: timestamps continue exactly from one
segment to the next, segments are listed on time, the numbering never goes
backwards, and the playlist is always readable.
"""
import re, sys, time, datetime, urllib.request

source, seconds = sys.argv[1], float(sys.argv[2])

def read():
    if source.startswith("http"):
        with urllib.request.urlopen(source, timeout=5) as r:
            return r.read().decode("utf-8")
    return open(source, encoding="utf-8").read()

seen, order, first_seq, last_seq, bad = {}, [], None, None, 0
end = time.time() + seconds
while time.time() < end:
    try:
        text = read()
    except Exception:
        bad += 1; time.sleep(0.1); continue
    if not text.startswith("#EXTM3U") or "#EXTINF" not in text:
        bad += 1; time.sleep(0.1); continue
    seq = int(re.search(r"MEDIA-SEQUENCE:(\d+)", text).group(1))
    first_seq = seq if first_seq is None else first_seq
    assert last_seq is None or seq >= last_seq, "media sequence went backwards"
    last_seq, disc = seq, False
    for line in text.splitlines():
        if line == "#EXT-X-DISCONTINUITY": disc = True
        elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            stamp = datetime.datetime.strptime(line.split(":", 1)[1].replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S.%f%z").timestamp()
        elif line.startswith("#EXTINF:"): dur = float(line[8:].split(",")[0])
        elif line and not line.startswith("#"):
            if line not in seen:
                seen[line] = dict(stamp=stamp, dur=dur, disc=disc, listed=time.time()); order.append(line)
            disc = False
    time.sleep(0.05)

segs = [seen[n] for n in order]
if len(segs) < 2:
    sys.exit(f"only {len(segs)} segment(s) seen, {bad} unreadable reads — is the channel running?")
gaps = [b["stamp"] - (a["stamp"] + a["dur"]) for a, b in zip(segs, segs[1:])]
late = [(n[-14:], round(seen[n]["listed"] - seen[n]["stamp"], 2)) for n in order[3:] if seen[n]["listed"] - seen[n]["stamp"] > 0.5]
print(f"segments seen: {len(segs)} | file changes: {sum(s['disc'] for s in segs)} | media sequence {first_seq}->{last_seq} | unreadable reads: {bad}")
print(f"largest timestamp gap between consecutive segments: {max(map(abs, gaps)) * 1000:.0f} ms")
print(f"segments listed more than 0.5s after their air time: {late or 'none'}")
