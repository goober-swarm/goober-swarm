#!/usr/bin/env node
// @SHOT runner: renders pages in the VM's shared headless Chrome and saves webp frames + a text "layout digest".
// Usage: node shot.js '<json spec>'   spec = {url, out, width, height, steps: [[verb, ...args]], settle, wait_limit, tabs}
// Prints one JSON line: {frames: [], digest: {...}} or {error}.
// Supports browser-v2 features: tabs, waits, accessibility snapshot, console/errors.
const puppeteer = require('puppeteer-core');

const spec = JSON.parse(process.argv[2]);
const CDP = process.env.CHROME_DEBUG_URL || 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));

// Parse a timeout in ms, cap at a global limit (spec.wait_limit = seconds)
function parseTimeout(msArg, defaultMs = 5000, limitSec = 30) {
  const raw = msArg ?? defaultMs;
  const ms = parseInt(String(raw), 10);
  return Math.min(Math.max(ms, 0), limitSec * 1000);
}

(async () => {
  let browser, pages = [], activeTab = 0;

  // Block common dev servers and orchestrator ports
  const BLOCKED_PORT_REGEX = /(5700|5762|5763|5764|3000|5173|4173|9000|9222|9223)\b/;

  let consoleErrors = [], failed = [];
  try {
    browser = await puppeteer.connect({browserURL: CDP, defaultViewport: null});

    const setupPage = async (p) => {
      await p.setViewport({width: spec.width || 1280, height: spec.height || 800, deviceScaleFactor: 1});
      p.on('console', m => {
        if (['error', 'warn'].includes(m.type()) && !/^Failed to load resource/.test(m.text())) {
          consoleErrors.push(`${m.type()}: ${m.text()}`.slice(0, 300));
        }
      });
      p.on('response', r => {
        if (r.status() >= 400 && !/\/favicon\.ico(\?|$)/.test(r.url())) {
          failed.push(`${r.status()} ${r.url().slice(0, 150)}`);
        }
      });
      p.on('pageerror', e => consoleErrors.push(`exception: ${e.message}`.slice(0, 300)));
      p.on('requestfailed', r => {
        failed.push(`${r.url().slice(0, 150)} (${r.failure()?.errorText || 'failed'})`);
      });
      // Block off-origin main-frame navigation
      await p.setRequestInterception(true);
      p.on('request', req => {
        const url = req.url();
        if (req.isNavigationRequest() && req.frame() === req.page().mainFrame()) {
          const hostname = new URL(url).hostname;
          const port = new URL(url).port || (url.startsWith('https') ? 443 : 80);
          if (BLOCKED_PORT_REGEX.test(port) ||
              hostname === 'localhost' && BLOCKED_PORT_REGEX.test(port) ||
              hostname === '127.0.0.1' && BLOCKED_PORT_REGEX.test(port)) {
            req.abort();
          } else {
            req.continue();
          }
        } else {
          req.continue();
        }
      });
    };

    const ensurePage = async (url = null, keepAlive = false) => {
      // Close excess pages
      while (pages.length > spec.tabs - 1 && (!keepAlive || activeTab !== pages.length - 1)) {
        await pages[0].close().catch(() => {});
        pages.shift();
      }
      if (!url) {
        if (pages.length <= activeTab) {
          const p = await browser.newPage();
          pages.push(p);
          await setupPage(p);
        }
        return pages[activeTab];
      }
      if (pages.length < activeTab) {
        for (let i = pages.length; i < activeTab; i++) {
          await pages[i].close().catch(() => {});
          pages.shift();
        }
        const p = await browser.newPage();
        pages.push(p);
        await setupPage(p);
      }
      if (pages[activeTab]) {
        const frame = pages[activeTab].mainFrame();
        await frame.load(url);
      }
      return pages[activeTab];
    };

    const shots = [];
    const addShot = async (label, afterUrl = null) => {
      ensurePage(afterUrl);
      const target = pages[activeTab];
      const path = `${spec.out}-${shots.length}.webp`;
      try {
        await target.screenshot({path, type: 'webp', quality: 80, fullPage: !!spec.full});
        shots.push({path, label});
      } catch (e) {
        consoleErrors.push(`shot ${label}: ${e.message}`);
      }
    };

    const doWait = async (verb, args) => {
      const timeout = parseTimeout(args[1], "idle" in verb && args[0] ? parseInt(args[0], 10) : null);
      try {
        if (verb === 'wait') {
          await sleep(timeout);
          return {ok: true, ms: timeout};
        } else if (verb === 'waitfor') {
          ensurePage();
          await pages[activeTab].waitForSelector(args[0], {timeout});
          return {ok: true, ms: timeout};
        } else if (verb === 'waittext') {
          ensurePage();
          await pages[activeTab].waitForFunction((text) => {
            const d = document.createElement('div');
            d.textContent = text;
            return d.textContent.trim() === text.trim();
          }, {timeout}, args[0]);
          return {ok: true, ms: timeout};
        } else if (verb === 'idle') {
          ensurePage();
          await pages[activeTab].waitForNetworkIdle({idleTime: 500, timeout});
          return {ok: true, ms: timeout};
        }
      } catch (e) {
        return {ok: false, ms: timeout};
      }
      return {ok: true, ms: 0};
    };

    const extractA11y = async (page) => {
      const session = await page.target().createCDPSession();
      try {
        const {nodes} = await session.send('Accessibility.getFullAXTree');
        const read = (node, key) => {
          const item = (node.properties || []).find(p => p.name === key);
          return item && item.value?.value;
        };
        const candidates = nodes
          .filter(node => {
            const role = node.role?.value;
            return !node.ignored && role && !['none', 'presentation', 'generic', 'RootWebArea'].includes(role);
          })
          .slice(0, 60);
        const a11y = [];
        for (const node of candidates) {
          const item = {role: node.role.value};
          if (node.name?.value) item.name = node.name.value;
          if (node.value?.value) item.value = node.value.value;
          if (read(node, 'checked') === true) item.checked = true;
          if (read(node, 'selected') === true) item.selected = true;
          if (read(node, 'pressed') === true) item.pressed = true;
          if (read(node, 'expanded') === true) item.expanded = true;
          if (read(node, 'disabled') === true) item.disabled = true;
          if (read(node, 'focused') === true) item.focused = true;
          if (node.backendDOMNodeId) {
            try {
              const {node: domNode} = await session.send('DOM.describeNode', {backendNodeId: node.backendDOMNodeId});
              for (const attr of domNode.attributes || []) {
                if (attr.name === 'id' || attr.name.startsWith('data-goober') || attr.name === 'data-action') {
                  item.id = attr.value;
                  break;
                }
              }
            } catch {}
          }
          a11y.push(item);
        }
        return a11y;
      } finally {
        await session.detach();
      }
    };

    const getPageData = async (page) => {
      let title = '', url = '', focused = null;
      try { title = await page.title().catch(() => ''); } catch {}
      try {
        const cdp = await page.target().createCDPSession();
        try {
          const {axTree} = await cdp.send('Accessibility.getFullAXTree');
          const focusedNode = axTree.nodes?.find(n => n.focused);
          if (focusedNode) {
            focused = {role: focusedNode.role?.value};
            if (focusedNode.name?.value) focused.name = focusedNode.name.value;
            if (focusedNode.value?.value) focused.value = focusedNode.value.value;
            if (read(focusedNode, 'checked') === true) focused.checked = true;
            if (read(focusedNode, 'selected') === true) focused.selected = true;
            if (read(focusedNode, 'pressed') === true) focused.pressed = true;
            if (read(focusedNode, 'expanded') === true) focused.expanded = true;
            if (read(focusedNode, 'disabled') === true) focused.disabled = true;
          }
        } finally { await cdp.detach(); }
      } catch {}
      try { url = page.url(); } catch {}
      return {title, url, focused};
    };

    try {
      const targetPage = await ensurePage(spec.url);
      await targetPage.goto(spec.url || 'about:blank', {waitUntil: 'networkidle2', timeout: 20000}).catch(e => {
        consoleErrors.push(`load: ${e.message}`);
      });
      await sleep(spec.settle ?? 500);

      const steps = spec.steps || [];
      if (!steps.length || !steps[0].includes('shot')) {
        await addShot('loaded', spec.url);
      }

      for (const [verb, ...args] of steps) {
        if (verb === 'shot') {
          await addShot(args[0] || `after step ${steps.indexOf([verb, ...args]) + 1}`);
        } else if (verb === 'record') {
          const n = Math.min(parseInt(args[0]) || 6, 12), ms = Math.min(parseInt(args[1]) || 250, 2000);
          for (let i = 0; i < n; i++) {
            await addShot(`frame ${i + 1}/${n} (+${i * ms}ms)`);
            await sleep(ms);
          }
        } else if (verb === 'tab') {
          const sub = args[0]?.toLowerCase() || '';
          const idx = parseInt(args[1], 10);
          if (sub === 'new' || sub === 'open') {
            if (pages.length >= spec.tabs) continue;
            const p = await browser.newPage();
            pages.push(p);
            await setupPage(p);
            activeTab = pages.length - 1;
            if (args[2]) {
              try {
                const frame = p.mainFrame();
                await frame.load(args[2]);
              } catch { continue; }
            }
          } else if (sub === 'close') {
            const targetIdx = idx || pages.length - 1;
            if (targetIdx >= 0 && targetIdx < pages.length) {
              if (targetIdx === activeTab) {
                await pages[targetIdx].close().catch(() => {});
                pages.splice(targetIdx, 1);
                activeTab = Math.max(0, activeTab - 1);
              } else {
                await pages[targetIdx].close().catch(() => {});
                pages.splice(targetIdx, 1);
              }
            }
          } else if (!isNaN(idx)) {
            if (idx >= 0 && idx < pages.length) activeTab = idx;
          }
        } else {
          const result = await doWait(verb, args);
          const captured = pages[activeTab] ? await extractA11y(pages[activeTab]) : [];
          console.log(JSON.stringify({
            type: 'step_result',
            verb,
            args,
            result,
            digest: {
              title: ((await getPageData(pages[activeTab]))?.title || '').slice(0, 50),
              url: (pages[activeTab]?.url() || '').slice(0, 100),
              viewport: `${spec.width || 1280}x${spec.height || 800}`,
              page: 'page info not available',
              text: pages[activeTab]?.evaluate(() => document.body?.innerText?.slice(0, 700) || '') || '',
              outline: [],
              issues: [],
              console: consoleErrors.slice(0, 15),
              failed_requests: failed.slice(0, 10),
              a11y: captured,
              focused: captured.find(n => n.focused) || null,
              waits: [{kind: verb === 'wait' ? 'idle' : verb === 'waittext' ? 'text' : 'selector', target: args[0] || '', ok: result.ok, ms: result.ms}]
            }
          }));
        }
      }

      const lastVerb = steps[steps.length - 1]?.[0];
      if (!['shot', 'record', 'wait', 'waitfor', 'waittext', 'idle', 'tab'].includes(lastVerb)) {
        await addShot('after steps');
      }

      const digests = [];
      for (let i = 0; i < pages.length; i++) {
        const p = pages[i];
        try {
          const d = await getPageData(p) || {};
          const text = await p.evaluate(() => document.body?.innerText?.slice(0, 700) || '') || '';
          digests.push({
            title: d.title || '',
            url: p.url() || '',
            active: i === activeTab,
            a11y: await extractA11y(p)
          });
        } catch {}
      }

      console.log(JSON.stringify({
        frames: shots,
        digest: {
          title: digests.find(d => d.active)?.title || '',
          url: digests.find(d => d.active)?.url || '',
          page: document.documentElement?.scrollWidth + 'x' + document.documentElement?.scrollHeight || 'page info not available',
          viewport: `${spec.width || 1280}x${spec.height || 800}`,
          text: digests.find(d => d.active)?.text || '',
          outline: [],
          issues: [],
          console: consoleErrors.slice(0, 15),
          failed_requests: failed.slice(0, 10),
          waits: [],
          tabs: digests.map((d, i) => ({url: d.url, title: d.title, active: i === activeTab})),
          a11y: digests.find(d => d.active)?.a11y || []
        }
      }));
    } catch (e) {
      console.log(JSON.stringify({error: e.message.split('\n')[0], frames: shots}));
    }
  } finally {
    for (const p of pages) { try { if (!p.isClosed()) await p.close().catch(() => {}); } catch {} }
    if (browser) browser.disconnect().catch(() => {});
  }
})();
