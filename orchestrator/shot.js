#!/usr/bin/env node
// @SHOT runner: renders pages in the VM's shared headless Chrome and saves webp frames + a text "layout digest".
// Usage: node shot.js '<json spec>'   spec = {url, out, width, height, steps: [[verb, ...args]], settle, wait_limit, tabs}
// Prints one JSON line: {frames: [{path,label}], digest: {...}} or {error}.
// Read-only: @SHOT is local-only; checked @FETCH may navigate public pages. No uploads or downloads. Every call has a browser
// context of its own, thrown away at the end (#350): no cookies, cache or history stay, and none are seen from other calls.
// A fetch is for text, so it loads no pictures, media or fonts, and stops at FETCH_LIMIT bytes.
const puppeteer = require('puppeteer-core');

const spec = JSON.parse(process.argv[2]);
const CDP = process.env.CHROME_DEBUG_URL || 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));

const WAIT_LIMIT_MS = Math.max(0, Math.min(+spec.wait_limit * 1000 || 30000, 30000));
const MAX_TABS = Math.max(1, Math.min(+spec.tabs || 8, 8));
const WAIT_DEFAULT_MS = 5000;
const FETCH_LIMIT = +spec.byte_limit || 25e6;
const NOT_TEXT = new Set(['image', 'media', 'font']);
const BLOCKED_PORTS = new Set([5700, 5762, 5763, 5764, 5765, 5766, 5767, 5768, 9222, 9223]);
const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '']);

function msCap(value, def) {
  const n = parseInt(value, 10);
  return Number.isFinite(n) ? Math.max(0, Math.min(n, WAIT_LIMIT_MS)) : def;
}

// Same policy as browser.check_url(None, allow_remote=False) on every main-frame navigation:
// file:/data:/about:blank stay local; http(s) is loopback-only and never on an orchestrator port.
function navAllowed(url) {
  if (!/^https?:/i.test(url)) return true;
  try {
    const u = new URL(url);
    const local = LOCAL_HOSTS.has(u.hostname.toLowerCase());
    const port = +u.port || (u.protocol === 'https:' ? 443 : 80);
    if (local) return !BLOCKED_PORTS.has(port);
    return !!spec.allow_remote;
  } catch { return false; }
}

function readProp(node, key) {
  const item = (node.properties || []).find(p => p.name === key);
  return item && item.value ? item.value.value : undefined;
}

(async () => {
  let browser, context, received = 0;
  const over = () => spec.mode === 'fetch' && received > FETCH_LIMIT;
  // The caller ends a call that takes too long with SIGTERM: the context goes with it.
  process.on('SIGTERM', () => Promise.race([context ? context.close().catch(() => {}) : null, sleep(3000)]).then(() => process.exit(1)));
  const pages = [], frames = [], consoleErrors = [], failed = [], waits = [];
  let activeTab = 0;
  const active = () => pages[activeTab] || null;

  try {
    browser = await puppeteer.connect({browserURL: CDP, defaultViewport: null});

    context = await browser.createBrowserContext({downloadBehavior: {policy: 'deny'}});

    const setupPage = async p => {
      if (spec.mode === 'fetch') {
        const net = await p.createCDPSession();
        await net.send('Network.enable');
        net.on('Network.dataReceived', d => {
          const was = over(); received += d.encodedDataLength || d.dataLength;
          if (over() && !was) { consoleErrors.push('stopped loading: the page is too big'); net.send('Page.stopLoading').catch(() => {}); }
        });
      }
      await p.setViewport({width: spec.width || 1280, height: spec.height || 800, deviceScaleFactor: 1});
      // 4xx/5xx are reported with their URL below, so skip the URL-less console copy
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
      p.on('requestfailed', r => failed.push(`${r.url().slice(0, 150)} (${r.failure() && r.failure().errorText})`));
      await p.setRequestInterception(true);
      p.on('request', req => {
        if (spec.mode === 'fetch' && (over() || NOT_TEXT.has(req.resourceType()))) {
          req.abort('blockedbyclient').catch(() => {});
        } else if (req.isNavigationRequest() && req.frame() === p.mainFrame() && !navAllowed(req.url())) {
          req.abort('blockedbyclient').catch(() => {});
        } else {
          req.continue().catch(() => {});
        }
      });
    };

    const newTab = async url => {
      if (pages.length >= MAX_TABS) return -1;
      const p = await context.newPage();
      await setupPage(p);
      pages.push(p);
      const idx = pages.length - 1;
      if (url && navAllowed(url)) {
        await p.goto(url, {waitUntil: 'load', timeout: 20000})
          .catch(e => consoleErrors.push(`load: ${e.message}`));
      } else {
        if (url) consoleErrors.push(`blocked navigation: ${url.slice(0, 150)}`);
        await p.goto('about:blank');
      }
      return idx;
    };

    const ensurePage = async () => {
      if (active()) {
        // input events never resolve on a background tab in headless Chrome
        await active().bringToFront().catch(() => {});
        return active();
      }
      activeTab = await newTab(null);
      return active();
    };

    const shot = async label => {
      const p = await ensurePage();
      const path = `${spec.out}-${frames.length}.webp`;
      await p.screenshot({path, type: 'webp', quality: 80, fullPage: !!spec.full});
      frames.push({path, label});
    };

    const runWait = async (kind, target, timeout, fn) => {
      const p = await ensurePage();
      const started = Date.now();
      let ok = true;
      try { await fn(p); }
      catch (e) {
        ok = false;
        consoleErrors.push(`step "${kind} ${target}" failed: ${e.message.split('\n')[0]}`.slice(0, 300));
      }
      waits.push({kind, target: String(target), ok, ms: Date.now() - started});
    };

    const INTERACTIVE = new Set(['button', 'link', 'textbox', 'checkbox', 'radio', 'combobox', 'listbox',
      'option', 'switch', 'slider', 'spinbutton', 'searchbox', 'tab', 'menuitem', 'menuitemcheckbox',
      'menuitemradio', 'treeitem', 'gridcell']);
    const AX_NOISE = new Set(['none', 'presentation', 'generic', 'RootWebArea', 'StaticText', 'InlineTextBox']);

    const captureA11y = async p => {
      const a11y = [];
      let focused = null;
      if (!p) return {a11y, focused};
      let focusedNode = null;
      try {
        const session = await p.target().createCDPSession();
        try {
          const {nodes} = await session.send('Accessibility.getFullAXTree');
          focusedNode = (nodes || []).find(node => readProp(node, 'focused') === true);
          const seen = new Map();
          const useful = (nodes || []).filter(node => {
            const role = node.role && node.role.value;
            return !node.ignored && role && !AX_NOISE.has(role);
          });
          // Controls first: a 60-row cap must never crowd out the elements a text-only model can act on.
          const candidates = [...useful.filter(n => INTERACTIVE.has(n.role.value)),
                              ...useful.filter(n => !INTERACTIVE.has(n.role.value))].slice(0, 60);
          for (const node of candidates) {
            const item = {role: node.role.value};
            const name = node.name && node.name.value;
            if (name) item.name = name;
            const value = node.value && node.value.value;
            if (value !== undefined && value !== '') item.value = value;
            const level = readProp(node, 'level');
            if (level !== undefined) item.level = level;
            for (const key of ['checked', 'selected', 'expanded', 'pressed', 'disabled', 'required']) {
              if (readProp(node, key) === true) item[key] = true;
            }
            if (readProp(node, 'focused') === true) { item.focused = true; focused = item; }
            if (node.backendDOMNodeId) {
              try {
                const {node: domNode} = await session.send('DOM.describeNode', {backendNodeId: node.backendDOMNodeId});
                const attrs = domNode.attributes || [];
                for (let i = 0; i < attrs.length; i += 2) {
                  if (attrs[i] === 'id' || attrs[i].startsWith('data-goober') || attrs[i] === 'data-action') {
                    if (attrs[i + 1]) {
                      item.id = attrs[i + 1];
                      item.gooberSelector = '#' + attrs[i + 1];
                      break;
                    }
                  }
                }
              } catch {}
            }
            if (!item.id) {
              const key = item.role;
              const n = (seen.get(key) || 0) + 1;
              seen.set(key, n);
              item.id = `goober-${item.role.replace(/[^a-z0-9_-]+/gi, '-')}-${n}`;
            }
            a11y.push(item);
          }
        } finally { await session.detach(); }
      } catch (e) { consoleErrors.push(`accessibility: ${e.message.split('\n')[0]}`); }
      return {a11y, focused: focused || (focusedNode ? {
        role: focusedNode.role && focusedNode.role.value,
        name: focusedNode.name && focusedNode.name.value
      } : null)};
    };

    await newTab(spec.url);
    await sleep(spec.settle ?? 700);  // let animations and fonts settle
    const page = active();

    if (spec.mode === 'fetch') {   // @FETCH: the rendered DOM as markdown (JS-heavy pages work too)
      const out = await page.evaluate(() => {
        const SKIP = /^(script|style|noscript|svg|nav|footer|aside|iframe|form|button|template)$/i;
        const root = document.querySelector('main, article, [role=main]') || document.body;
        const md = [], links = [];
        const inline = n => [...n.childNodes].map(c => {
          if (c.nodeType === 3) return c.textContent.replace(/\s+/g, ' ');
          if (c.nodeType !== 1 || SKIP.test(c.tagName)) return '';
          const t = c.tagName.toLowerCase(), s = getComputedStyle(c);
          if (s.display === 'none' || s.visibility === 'hidden') return '';
          if (t === 'a' && c.href && !c.href.startsWith('javascript')) { const x = inline(c).trim(); if (x) links.push([x, c.href]); return x ? `[${x}](${c.href})` : ''; }
          if (t === 'code') return '`' + c.textContent + '`';
          if (t === 'strong' || t === 'b') return `**${inline(c).trim()}**`;
          if (t === 'img') return c.alt ? `[image: ${c.alt}]` : '';
          if (t === 'br') return '\n';
          return inline(c);
        }).join('');
        const walk = n => { for (const c of n.children) {
          const t = c.tagName.toLowerCase(), s = getComputedStyle(c);
          if (SKIP.test(t) || s.display === 'none' || s.visibility === 'hidden') continue;
          if (/^h[1-6]$/.test(t)) md.push('#'.repeat(+t[1]) + ' ' + inline(c).trim());
          else if (t === 'pre') md.push('```\n' + c.innerText.replace(/\n$/, '') + '\n```');
          else if (t === 'li') md.push('- ' + inline(c).trim().replace(/\n+/g, ' '));
          else if (t === 'tr') md.push('| ' + [...c.children].map(x => x.innerText.trim().replace(/\s+/g, ' ')).join(' | ') + ' |');
          else if (['p', 'blockquote', 'dt', 'dd', 'figcaption'].includes(t)) { const x = inline(c).trim(); if (x) md.push((t === 'blockquote' ? '> ' : '') + x); }
          else if (c.children.length) walk(c);
          else { const x = inline(c).trim(); if (x) md.push(x); }
        } };
        walk(root);
        return {title: document.title, url: location.href, markdown: md.join('\n\n').replace(/\|\n\n\|/g, '|\n|').replace(/\n{3,}/g, '\n\n'), links: links.slice(0, 60)};
      });
      out.console = consoleErrors.slice(0, 5);
      console.log(JSON.stringify(out));
      return;
    }

    const steps = spec.steps || [];
    if (!steps.length || !['shot', 'record'].includes(steps[0][0])) await shot('loaded');
    for (const [verb, ...args] of steps) {
      try {
        const p = await ensurePage();
        if (verb === 'click') await p.click(args[0]);
        else if (verb === 'hover') await p.hover(args[0]);
        else if (verb === 'type') await p.type(args[0], args.slice(1).join(' '));
        else if (verb === 'press') await p.keyboard.press(args[0]);
        else if (verb === 'scroll') await p.evaluate(y => window.scrollBy(0, y), +args[0] || 600);
        else if (verb === 'wait') await runWait('wait', args[0] || 500, msCap(args[0], 500), () => sleep(msCap(args[0], 500)));
        else if (verb === 'mouse') await p.mouse.click(+args[0], +args[1]);
        else if (verb === 'shot') await shot(args.join(' ') || `after step ${frames.length}`);
        else if (verb === 'record') {   // a short "recording": N frames, MS apart (animations, transitions)
          const n = Math.min(+args[0] || 6, 12), ms = Math.min(Math.max(+args[1] || 250, 80), 2000);
          for (let i = 0; i < n; i++) { await shot(`frame ${i + 1}/${n} (+${i * ms}ms)`); await sleep(ms); }
        } else if (verb === 'waitfor') {
          const timeout = msCap(args[1], WAIT_DEFAULT_MS);
          await runWait('selector', args[0], timeout, q => q.waitForSelector(args[0], {timeout}));
        } else if (verb === 'waittext') {
          const timeout = msCap(args[1], WAIT_DEFAULT_MS);
          const text = args[0] || '';
          await runWait('text', text, timeout, q => q.waitForFunction(
            t => (document.body && document.body.innerText || '').includes(t), {timeout}, text));
        } else if (verb === 'idle') {
          const timeout = msCap(args[0], WAIT_DEFAULT_MS);
          await runWait('idle', timeout, timeout, q => q.waitForNetworkIdle({idleTime: 500, timeout}));
        } else if (verb === 'tab') {
          const sub = (args[0] || '').toLowerCase();
          const idx = parseInt(args[1], 10) - 1;   // 1-based tab numbers (browser.normalize_steps)
          if (sub === 'new' || sub === 'open') {
            const url = args[1] || '';
            const i = await newTab(url);
            if (i >= 0) activeTab = i; else consoleErrors.push('tab limit reached');
          } else if (sub === 'close') {
            const i = args.length > 1 ? idx : activeTab;
            if (i >= 0 && i < pages.length) {
              await pages[i].close().catch(() => {});
              pages.splice(i, 1);
              if (i < activeTab) activeTab--;
              activeTab = Math.max(0, Math.min(activeTab, pages.length - 1));
            } else consoleErrors.push(`tab close ${i + 1} is out of range`);
          } else if (sub === 'switch' || sub === 'select' || !isNaN(parseInt(sub, 10))) {
            const i = sub === 'switch' || sub === 'select' ? idx : parseInt(sub, 10) - 1;
            if (i >= 0 && i < pages.length) activeTab = i;
            else consoleErrors.push(`tab switch ${i + 1} is out of range`);
          } else consoleErrors.push(`unknown tab step: ${sub}`);
        } else { consoleErrors.push(`unknown step: ${verb}`); continue; }
        if (!['shot', 'record', 'wait', 'waitfor', 'waittext', 'idle', 'tab'].includes(verb)) await sleep(250);
      } catch (e) { consoleErrors.push(`step "${verb} ${args.join(' ')}" failed: ${e.message.split('\n')[0]}`); }
    }
    const lastVerb = steps.length ? steps[steps.length - 1][0] : 'shot';
    if (!['shot', 'record'].includes(lastVerb)) await shot('after steps');

    const {a11y, focused} = await captureA11y(active());
    const tabs = await Promise.all(pages.map(async (p, i) => ({
      title: await p.title().catch(() => ''),
      url: p.url(),
      active: i === activeTab
    })));
    const digest = await (active() || {evaluate: async fn => ({title: '', viewport: `${spec.width || 1280}x${spec.height || 800}`,
      page: '?', text: '', outline: [], issues: []})}).evaluate(() => {
      const W = innerWidth, H = innerHeight, issues = [];
      const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
      const name = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
        (typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
      const rgb = c => (c.match(/[\d.]+/g) || []).map(Number);
      const lum = ([r, g, b]) => { const f = v => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
      const bgOf = el => { for (let e = el; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor);
        if (c.length >= 3 && (c[3] === undefined || c[3] > 0.5)) return c; } return [255, 255, 255]; };
      const els = [...document.querySelectorAll('h1,h2,h3,p,button,a,input,select,textarea,canvas,img,svg,video,nav,header,footer,main,section,[role],li,label')]
        .filter(vis).slice(0, 400);
      const outline = els.slice(0, 40).map(el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        const t = (el.innerText || el.alt || el.value || el.placeholder || '').trim().replace(/\s+/g, ' ').slice(0, 50);
        return `${name(el)} @${Math.round(r.x)},${Math.round(r.y)} ${Math.round(r.width)}x${Math.round(r.height)}` +
          (t ? ` "${t}"` : '') + (/^(h\d|p|button|a|label|li)$/.test(el.tagName.toLowerCase()) ? ` ${s.fontSize} ${s.color}` : ''); });
      if (document.documentElement.scrollWidth > W + 2) issues.push(`horizontal overflow: page is ${document.documentElement.scrollWidth}px wide in a ${W}px viewport`);
      for (const el of els) {
        const r = el.getBoundingClientRect(), tag = el.tagName.toLowerCase();
        if (r.right > W + 2 && r.left < W) issues.push(`${name(el)} sticks out of the viewport on the right (${Math.round(r.right)}px > ${W}px)`);
        if (tag === 'img' && el.complete && !el.naturalWidth) issues.push(`broken image ${el.getAttribute('src')}`);
        if (['button', 'a', 'input', 'select'].includes(tag) && (r.width < 24 || r.height < 24)) issues.push(`small tap target ${name(el)} ${Math.round(r.width)}x${Math.round(r.height)}`);
        if (['p', 'a', 'button', 'h1', 'h2', 'h3', 'li', 'label'].includes(tag) && (el.innerText || '').trim()) {
          const fg = lum(rgb(getComputedStyle(el).color)), bg = lum(bgOf(el));
          const ratio = (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);
          if (ratio < 3) issues.push(`low contrast ${ratio.toFixed(1)}:1 on ${name(el)} "${el.innerText.trim().slice(0, 30)}"`);
        }
        if (tag === 'canvas') { try { const c = el.getContext('2d'); if (c) {
          const d = c.getImageData(0, 0, Math.min(el.width, 200), Math.min(el.height, 200)).data; let same = true;
          for (let i = 4; i < d.length; i += 64) if (d[i] !== d[0] || d[i + 1] !== d[1] || d[i + 2] !== d[2]) { same = false; break; }
          if (same) issues.push(`${name(el)} looks blank (one flat color in its top-left corner)`); } } catch (e) {} }
      }
      return {title: document.title, viewport: `${W}x${H}`, page: `${document.documentElement.scrollWidth}x${document.documentElement.scrollHeight}`,
              text: document.body ? document.body.innerText.trim().replace(/\s+\n/g, '\n').slice(0, 700) : '',
              outline, issues: [...new Set(issues)].slice(0, 25)};
    });
    digest.url = active() ? active().url() : '';
    digest.a11y = a11y;
    digest.focused = focused;
    digest.waits = waits;
    digest.tabs = tabs;
    digest.console = consoleErrors.slice(0, 15);
    digest.failed_requests = failed.slice(0, 10);
    console.log(JSON.stringify({frames, digest}));
  } catch (e) {
    console.log(JSON.stringify({error: e.message.split('\n')[0], frames}));
  } finally {
    for (const p of pages) { try { if (!p.isClosed()) await p.close().catch(() => {}); } catch {} }
    if (browser) browser.disconnect().catch(() => {});
  }
})();
