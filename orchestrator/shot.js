#!/usr/bin/env node
// @SHOT runner: renders a page in the VM's shared headless Chrome and saves webp frames + a text "layout digest".
// Usage: node shot.js '<json spec>'   spec = {url, out, width, height, steps: [[verb, ...args]], settle}
// Prints one JSON line: {frames: [path...], digest: {...}} or {error}.
// The digest lets Goobers without vision "see" the page too; Goobers with vision also get the frames.
const puppeteer = require('puppeteer-core');

const spec = JSON.parse(process.argv[2]);
const CDP = process.env.CHROME_DEBUG_URL || 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  let browser, page;
  const frames = [], consoleErrors = [], failed = [];
  try {
    browser = await puppeteer.connect({browserURL: CDP, defaultViewport: null});
    page = await browser.newPage();
    await page.setViewport({width: spec.width || 1280, height: spec.height || 800, deviceScaleFactor: 1});
    page.on('console', m => {   // 4xx/5xx are reported with their URL below, so skip the URL-less console copy
      if (['error', 'warn'].includes(m.type()) && !/^Failed to load resource/.test(m.text())) consoleErrors.push(`${m.type()}: ${m.text()}`.slice(0, 300)); });
    page.on('response', r => { if (r.status() >= 400 && !/\/favicon\.ico(\?|$)/.test(r.url())) failed.push(`${r.status()} ${r.url().slice(0, 150)}`); });
    page.on('pageerror', e => consoleErrors.push(`exception: ${e.message}`.slice(0, 300)));
    page.on('requestfailed', r => failed.push(`${r.url().slice(0, 150)} (${r.failure() && r.failure().errorText})`));
    await page.goto(spec.url, {waitUntil: 'networkidle2', timeout: 20000}).catch(e => consoleErrors.push(`load: ${e.message}`));
    await sleep(spec.settle ?? 700);  // let animations and fonts settle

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
    const shot = async label => {
      const path = `${spec.out}-${frames.length}.webp`;
      await page.screenshot({path, type: 'webp', quality: 80, fullPage: !!spec.full});
      frames.push({path, label});
    };
    const steps = spec.steps || [];
    if (!steps.length || !['shot', 'record'].includes(steps[0][0])) await shot('loaded');
    for (const [verb, ...args] of steps) {
      try {
        if (verb === 'click') await page.click(args[0]);
        else if (verb === 'hover') await page.hover(args[0]);
        else if (verb === 'type') await page.type(args[0], args.slice(1).join(' '));
        else if (verb === 'press') await page.keyboard.press(args[0]);
        else if (verb === 'scroll') await page.evaluate(y => window.scrollBy(0, y), +args[0] || 600);
        else if (verb === 'wait') await sleep(Math.min(+args[0] || 500, 10000));
        else if (verb === 'mouse') await page.mouse.click(+args[0], +args[1]);
        else if (verb === 'shot') await shot(args.join(' ') || `after step ${frames.length}`);
        else if (verb === 'record') {   // a short "recording": N frames, MS apart (animations, transitions)
          const n = Math.min(+args[0] || 6, 12), ms = Math.min(Math.max(+args[1] || 250, 80), 2000);
          for (let i = 0; i < n; i++) { await shot(`frame ${i + 1}/${n} (+${i * ms}ms)`); await sleep(ms); }
        } else { consoleErrors.push(`unknown step: ${verb}`); continue; }
        if (!['shot', 'record', 'wait'].includes(verb)) await sleep(250);
      } catch (e) { consoleErrors.push(`step "${verb} ${args.join(' ')}" failed: ${e.message.split('\n')[0]}`); }
    }
    const lastVerb = steps.length ? steps[steps.length - 1][0] : 'shot';
    if (!['shot', 'record'].includes(lastVerb)) await shot('after steps');

    let a11y = [], focused = null;
    try {
      const session = await page.target().createCDPSession();
      try {
        const {nodes} = await session.send('Accessibility.getFullAXTree');
        const read = (node, key) => {
          const item = (node.properties || []).find(p => p.name === key);
          return item && item.value ? item.value.value : undefined;
        };
        const candidates = nodes.filter(node => {
          const role = node.role && node.role.value;
          return !node.ignored && role && !['none', 'presentation', 'generic', 'RootWebArea'].includes(role);
        }).slice(0, 60);
        for (const node of candidates) {
          const item = {role: node.role.value};
          const name = node.name && node.name.value;
          if (name) item.name = name;
          const value = node.value && node.value.value;
          if (value !== undefined && value !== '') item.value = value;
          const level = read(node, 'level');
          if (level !== undefined) item.level = level;
          for (const key of ['checked', 'selected', 'expanded', 'pressed', 'disabled', 'required']) {
            const state = read(node, key);
            if (state === true) item[key] = true;
          }
          if (read(node, 'focused') === true) focused = item;
          if (node.backendDOMNodeId) {
            try {
              const {node: domNode} = await session.send('DOM.describeNode', {backendNodeId: node.backendDOMNodeId});
              const idIndex = (domNode.attributes || []).indexOf('id');
              if (idIndex >= 0) item.id = domNode.attributes[idIndex + 1];
            } catch {}
          }
          a11y.push(item);
        }
      } finally { await session.detach(); }
    } catch (e) { consoleErrors.push(`accessibility: ${e.message.split('\\n')[0]}`); }
    const tabs = await Promise.all(pages.map(async (p, i) => ({
      title: await p.title().catch(() => ''),
      url: p.url(),
      active: i === activeTab
    })));

    const digest = await page.evaluate(() => {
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
    digest.console = consoleErrors.slice(0, 15);
    digest.failed_requests = failed.slice(0, 10);
    console.log(JSON.stringify({frames, digest}));
  } catch (e) {
    console.log(JSON.stringify({error: e.message.split('\n')[0], frames}));
  } finally {
    for (const p of pages) if (!p.isClosed()) await p.close().catch(() => {});
    if (browser) browser.disconnect();
  }
})();
