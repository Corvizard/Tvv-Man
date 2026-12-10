// A very small helper for driving a headless Chromium-family browser from
// test scripts, over its DevTools protocol. No packages needed (Node 22+).
//
//   import { openBrowser } from './cdp.mjs';
//   const browser = await openBrowser({ width: 1300, height: 1500 });
//   const page = await browser.page('http://127.0.0.1:9090/');
//   await page.run(`openScheduleEditor('my_channel')`);
//   await page.shot('/tmp/editor.png');
//   console.log(page.errors);       // uncaught errors on the page
//   browser.close();
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const sleep = ms => new Promise(r => setTimeout(r, ms));

export async function openBrowser({ width = 1300, height = 1000, port = 9370 } = {}) {
  const proc = spawn(process.env.TVVMAN_BROWSER || 'brave', ['--headless=new', '--disable-gpu', '--mute-audio',
    `--remote-debugging-port=${port}`, '--autoplay-policy=no-user-gesture-required',
    `--user-data-dir=${mkdtempSync(join(tmpdir(), 'tvv-cdp-'))}`, `--window-size=${width},${height}`, 'about:blank'], { stdio: 'ignore' });
  await sleep(3000);
  return {
    close: () => proc.kill(),
    async page(url) {
      const target = await (await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' })).json();
      const ws = new WebSocket(target.webSocketDebuggerUrl);
      await new Promise(r => ws.addEventListener('open', r));
      let id = 0; const pending = new Map(); const errors = [];
      ws.addEventListener('message', m => {
        const d = JSON.parse(m.data);
        if (d.method === 'Runtime.exceptionThrown') errors.push(d.params.exceptionDetails.exception?.description?.slice(0, 200) || d.params.exceptionDetails.text);
        if (pending.has(d.id)) { pending.get(d.id)(d.result); pending.delete(d.id); }
      });
      const send = (method, params = {}) => new Promise(r => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
      await send('Runtime.enable');
      await sleep(2500);
      return {
        errors, send,
        // Evaluate an expression in the page and return its value.
        async run(expression) {
          const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture: true });
          if (r.exceptionDetails) errors.push(r.exceptionDetails.exception?.description?.slice(0, 200) || r.exceptionDetails.text);
          return r.result?.value;
        },
        async shot(file) {
          const s = await send('Page.captureScreenshot', { format: 'png' });
          writeFileSync(file, Buffer.from(s.data, 'base64'));
        },
      };
    },
  };
}
