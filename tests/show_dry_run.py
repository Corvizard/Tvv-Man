"""
Print a dry run from a running console, for a quick look from a terminal.

    python tests/show_dry_run.py <console URL> <channel> [picks] [fresh] [seed] [form.json]

e.g.  python tests/show_dry_run.py http://127.0.0.1:9090 my_channel 20 fresh
"""
import json, sys, urllib.request
base, channel = sys.argv[1].rstrip("/"), sys.argv[2]
rest = sys.argv[3:]
body = {"picks": int(rest[0]) if rest else 20, "fresh": "fresh" in rest}
for arg in rest[1:]:
    if arg.isdigit(): body["seed"] = int(arg)
    elif arg.endswith(".json"): body["form"] = json.load(open(arg, encoding="utf-8")).get("form")
request = urllib.request.Request(f"{base}/api/channels/{channel}/schedule/dry-run", json.dumps(body).encode(), {"Content-Type": "application/json"})
try:
    result = json.load(urllib.request.urlopen(request))
except urllib.error.HTTPError as e:
    sys.exit(f"refused: {json.load(e).get('error')}")
print(f"starts at step {result.get('starts_at_step')}; {len(result['picks'])} picks" + (f"; stopped: {result['error']}" if result.get("error") else ""))
for n, pick in enumerate(result["picks"], 1):
    for skipped in pick["skipped"]:
        print(f"      step {skipped['step']} skipped: " + "; ".join(f"{c['name']}: {c['status']}" for c in skipped["candidates"]))
    waiting = "; ".join(f"{c['name']}: {c['status']}" for c in pick["candidates"] if not c["eligible"])
    print(f"{n:>3}. step {pick['step']}: {pick['chosen']} — {pick['detail']}" + (f"   [{waiting}]" if waiting else "") + "".join(f"   ({note})" for note in pick["notes"]))
