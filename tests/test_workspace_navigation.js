const fs = require('node:fs');
const assert = require('node:assert/strict');

const html = fs.readFileSync('index.html', 'utf8');
const scriptStart = html.indexOf('<script>');
const scriptEnd = html.indexOf('</script>', scriptStart + 8);
assert.notEqual(scriptStart, -1, 'scanner inline script must exist');
assert.notEqual(scriptEnd, -1, 'scanner inline script must close');
const script = html.slice(scriptStart + 8, scriptEnd);

const navMatch = html.match(/<nav class="pipnav"[^>]*>[\s\S]*?<\/nav>/);
assert.ok(navMatch, 'main workspace navigation must exist');
const nav = navMatch[0];
const routes = ['home', 'RF', 'EO', 'OU', 'MT', 'DF', 'touch', 'threads', 'scanner', 'bots', 'ai', 'quant-lab'];
for (const route of routes) {
  assert.ok(nav.includes('data-route="' + route + '"'), 'navigation must expose ' + route);
  assert.ok(nav.includes('href="#' + route + '"'), 'navigation link must route to ' + route);
}

const pageInfoStart = script.indexOf('const PAGE_INFO={');
const pageInfoEnd = script.indexOf('\n};', pageInfoStart);
assert.notEqual(pageInfoStart, -1, 'PAGE_INFO must exist');
assert.notEqual(pageInfoEnd, -1, 'PAGE_INFO must close');
const pageInfo = script.slice(pageInfoStart, pageInfoEnd);
for (const route of routes) {
  const key = route === 'quant-lab' ? "'quant-lab'" : route;
  assert.ok(pageInfo.includes(key + ':{'), 'PAGE_INFO must define route ' + route);
}
const pageViews = [...html.matchAll(/data-page-view="([^"]+)"/g)].map(m => m[1].split(',').map(x => x.trim()));
for (const route of routes) {
  assert.ok(pageViews.some(views => views.includes(route)), 'a page section must exist for route ' + route);
}
assert.match(script, /location\.hash\|\|'#home'/, 'opening the site without a hash must show Home');
assert.match(html, /id="aiPage" data-page-view="ai"/, 'AI must have its own route section');
assert.match(html, /id="quantLabPage" data-page-view="quant-lab"/, 'Quant Lab must have its own route section');

const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(m => m[1]);
const seen = new Set();
for (const id of ids) {
  assert.ok(!seen.has(id), 'duplicate HTML id found: ' + id);
  seen.add(id);
}

const buttonIds = [...html.matchAll(/<button\b([^>]*)>/gi)]
  .map(m => (m[1].match(/\bid=["']([^"']+)["']/i) || [])[1])
  .filter(Boolean);
for (const id of buttonIds) {
  const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const pattern = new RegExp("\\$\\(['\\"]" + escaped + "['\\"]\\)\\??\\.addEventListener\\s*\\(");
  assert.match(script, pattern, 'button ' + id + ' must have a click handler');
}
assert.match(script, /host\.addEventListener\('click',[\s\S]*?\[data-family-action\]/, 'family trade desk buttons must use delegated click handling');
assert.match(script, /\[data-bubble-arm\]/, 'Bubble ARM actions must be wired');
assert.match(script, /\[data-ai-arm\]/, 'AI candidate ARM actions must be wired');
assert.match(script, /\[data-ai-chalkboard-select\]/, 'AI Chalkboard selection buttons must be wired');
assert.match(script, /\[data-quant-arm\]/, 'Quant Lab candidate ARM actions must be wired');

console.log('PASS: all workspace routes, unique element IDs, and every static/dynamic workspace button have wired actions.');
