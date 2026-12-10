// Do two viewers of one channel show the same moment?
//
//   node tests/browser_sync.mjs <viewer page URL> [seconds=30] [skip URL]
//
// Opens the channel's viewer page in two separate headless browsers, the
// second a few seconds after the first, and compares the wall-clock stamp
// of the frame each is showing. If a skip URL is given (the console's
// /api/channels/<name>/signal/skip) it is called half-way, to include a
// file change. Needs a Chromium-family browser on PATH (TVVMAN_BROWSER to
// name one) and Node 22+.
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [url, seconds = '30', skipUrl] = process.argv.slice(2);
if (!url) { console.error('usage: node tests/browser_sync.mjs <viewer page URL> [seconds] [skip URL]'); process.exit(2); }
const browser = process.env.TVVMAN_BROWSER || 'brave';
const sleep = ms => new Promise(r => setTimeout(r, ms));

const launch = port => spawn(browser, ['--headless=new', '--disable-gpu', '--mute-audio', `--remote-debugging-port=${port}`,
  '--autoplay-policy=no-user-gesture-required', `--user-data-dir=${mkdtempSync(join(tmpdir(), 'tvv-sync-'))}`, 'about:blank'], { stdio: 'ignore' });
const browsers = [launch(9361), launch(9362)];
await sleep(3000);

async function open(port) {
  const t = await (await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' })).json();
  const ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.addEventListener('open', r));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', m => { const d = JSON.parse(m.data); if (pending.has(d.id)) { pending.get(d.id)(d.result); pending.delete(d.id); } });
  return expr => new Promise(r => { pending.set(++id, x => r(x.result?.value)); ws.send(JSON.stringify({ id, method: 'Runtime.evaluate', params: { expression: expr, returnByValue: true } })); });
}
// How far behind the server's clock this page is showing, and whether it has stalled.
const SAMPLE = `(() => { if (typeof playingDate !== 'function') return null; const v = document.getElementById('video');
  if (!window.__stalls) { window.__stalls = {n: 0}; v.addEventListener('waiting', () => window.__stalls.n++); }
  const at = playingDate(); return at === null ? null : JSON.stringify({behind: (Date.now() + clockOffset - at) / 1000, rate: v.playbackRate, stalls: window.__stalls.n}); })()`;

let worst = 0, sum = 0, n = 0, last = null, failed = false;
try {
  const a = await open(9361); await sleep(6000);
  const b = await open(9362); await sleep(10000);          // let both settle
  await a(SAMPLE); await b(SAMPLE);                        // start counting stalls from here
  for (let i = 0; i < +seconds; i++) {
    if (skipUrl && i === Math.floor(+seconds / 2)) { await fetch(skipUrl, { method: 'POST' }); console.log('  -- skip --'); }
    const [x, y] = (await Promise.all([a(SAMPLE), b(SAMPLE)])).map(s => s && JSON.parse(s));
    if (x && y) {
      const apart = Math.abs(x.behind - y.behind); worst = Math.max(worst, apart); sum += apart; n++; last = [x, y];
      if (i % 5 === 0) console.log(`  +${String(i).padStart(2)}s  A ${x.behind.toFixed(2)}s @${x.rate.toFixed(2)}x  B ${y.behind.toFixed(2)}s @${y.rate.toFixed(2)}x  apart ${apart.toFixed(3)}s`);
    }
    await sleep(1000);
  }
  if (!n) { console.log('FAIL: neither page reported a playing position'); failed = true; }
  else {
    const stalls = last[0].stalls + last[1].stalls;
    console.log(`samples ${n} | average apart ${(sum / n).toFixed(3)}s | worst ${worst.toFixed(3)}s | stalls ${stalls}`);
    failed = worst > 0.5 || stalls > 0;
    console.log(failed ? 'FAIL: more than 0.5s apart, or a stall' : 'PASS');
  }
} finally { browsers.forEach(b => b.kill()); }
process.exit(failed ? 1 : 0);
