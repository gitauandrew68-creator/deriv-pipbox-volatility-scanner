const fs = require('node:fs');
const assert = require('node:assert/strict');

const html = fs.readFileSync('index.html', 'utf8');
const scriptStart = html.indexOf('<script>');
const scriptEnd = html.indexOf('</script>', scriptStart + 8);
assert.notEqual(scriptStart, -1, 'scanner inline script must exist');
assert.notEqual(scriptEnd, -1, 'scanner inline script must close');
const script = html.slice(scriptStart + 8, scriptEnd);

function section(start, end) {
  const a = script.indexOf(start);
  const b = script.indexOf(end, a + start.length);
  assert.notEqual(a, -1, 'missing scanner section: ' + start);
  assert.notEqual(b, -1, 'missing scanner section end: ' + end);
  return script.slice(a, b);
}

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
const renderAll = section('function renderAll(){', 'function maybeSchedulePaper(');
assert.match(renderAll, /if\(route==='quant-lab'\)\{\s*renderQuantLab\(\);\s*renderWeeklyAIBoardStatus\(\);\s*\}/,
  'Quant Lab route must render its live diagnostics, agent status, and Writing Board');
assert.doesNotMatch(renderAll, /if\(route==='ai'\)renderQuantLab\(\)/,
  'Quant Lab must not be hidden behind the AI route');

const weeklyStatus = section('function renderWeeklyAIBoardStatus(){', 'function weeklySnapshot(');
assert.match(weeklyStatus, /currentPageRoute\(\)==='quant-lab'/,
  'Writing Board auto-run must operate on its actual Quant Lab route');
assert.doesNotMatch(weeklyStatus, /currentPageRoute\(\)==='ai'/,
  'Writing Board auto-run must not depend on the separate AI page');
const weeklyBackfill = section('function finishWeeklyAIBackfillIfDone(){', 'function requestNextWeeklyAIHistoryPage(');
assert.match(weeklyBackfill, /currentPageRoute\(\)==='quant-lab'/,
  'automatic sweep must resume on the Quant Lab page after history backfill');
assert.match(html, /quantAgentEnabled=localStorage\.getItem\('pipbox\.quantAgentEnabled\.v2'\)!=='false'/,
  'fresh release must default Quant Lab AI ON while retaining the new explicit OFF setting');
assert.match(html, /localStorage\.setItem\('pipbox\.quantAgentEnabled\.v2'/,
  'Quant Lab ON/OFF selection must persist under its current version key');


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
  const pattern = new RegExp(`\\$\\([\'"]${escaped}[\'"]\\)\\??\\.addEventListener\\s*\\(`);
  assert.match(script, pattern, 'button ' + id + ' must have a click handler');
}
assert.match(script, /host\.addEventListener\('click',[\s\S]*?\[data-family-action\]/, 'family trade desk buttons must use delegated click handling');
assert.match(script, /\[data-bubble-arm\]/, 'Bubble ARM actions must be wired');
assert.match(script, /\[data-ai-arm\]/, 'AI candidate ARM actions must be wired');
assert.match(script, /\[data-ai-chalkboard-select\]/, 'AI Chalkboard selection buttons must be wired');
assert.match(script, /\[data-quant-arm\]/, 'Quant Lab candidate ARM actions must be wired');


const quantAutoPanel = section('async function armQuantLabAuto()', 'async function armQuantLabManualAccount()');
assert.match(html, /id="quantAgentAutoFamily"/, 'Quant Lab must expose a family scope for AUTO execution');
assert.match(html, /id="quantAgentArmAutoBtn"/, 'Quant Lab must expose an explicit AUTO ARM button');
assert.match(html, /id="quantAgentStopAutoBtn"/, 'Quant Lab must expose an AUTO STOP button');
assert.match(quantAutoPanel, /await armTrading\(\)/, 'Quant Lab AUTO must use the existing explicit account arming flow');
assert.match(quantAutoPanel, /tradeSocketKey!==mode\+':'\+account\.account_id/, 'Quant Lab AUTO must verify the pre-opened authenticated account socket');
assert.match(quantAutoPanel, /TRADE REAL/, 'REAL account phrase confirmation must remain required');
const quantAutoScope = section('function maybeAutoExecute(tickedSymbol){', 'async function drainAutoOrderQueue(){');
assert.match(quantAutoScope, /quantLabActive=activeRoute==='quant-lab'/, 'Quant Lab route must activate its own AUTO scope');
assert.match(quantAutoScope, /quantLabAutoTrade:Boolean\(quantLabActive\)/, 'Quant Lab candidates must be tagged for last-moment execution checks');
assert.match(quantAutoScope, /minScore:75/, 'Quant Lab AUTO must retain the minimum score 75 floor');
const execution = section('async function executeSignal(signal,source=\'manual\'){', 'async function refreshAuth(){');
assert.match(execution, /signal\?\.quantLabAutoTrade/, 'Quant Lab AUTO must be rechecked immediately before execution');
const queueDrain = section('async function drainAutoOrderQueue(){', 'async function refreshAuth(){');
assert.match(queueDrain, /signal\.quantLabAutoTrade/, 'stopping Quant Lab AUTO must cancel queued Quant Lab orders');
assert.match(script, /quantLabAutoFamily&&route!=='quant-lab'[\s\S]*?stopQuantLabAuto/,
  'leaving Quant Lab must stop its AUTO scope');
assert.match(script, /function disarmTrading\([\s\S]*?quantLabAutoFamily=''/,
  'disarming the account must stop Quant Lab AUTO');
const capture = section('async function quantAgentResearchCapture(', 'function quantAgentSidePick(');
assert.match(capture, /loadWeeklyAIWindow\(requiredSeconds,\[scope\]\)/, 'Native MTF research must load the complete requested period plus longest timeframe history');
assert.match(capture, /startWeeklyAIBackfill\(\[scope\],requiredSeconds\)/, 'the Native agent must automatically fetch missing public history for the selected market');
assert.match(capture, /WEEKLY_AI_RETENTION_SECONDS/, 'Native research backfill must stay inside the explicit 14-day retention limit');
assert.match(capture, /minimumUsableSpan/, 'Native research must not submit a period when even its shortest timeframe lacks coverage');
assert.match(capture, /unavailableTimeframes/, 'missing longer windows must be reported separately while covered shorter windows can still be calculated');
const runAgent = section('async function runQuantLabAgent(){', 'function renderTopBalance()');
assert.match(runAgent, /renderQuantAgentLivePreview\(\)/,
  'Quant Lab must show an immediate live calculation preview before deep research');
assert.ok(runAgent.indexOf('renderQuantAgentLivePreview()') < runAgent.indexOf('quantAgentResearchCapture('),
  'the fast live preview must render before the historical research capture starts');

console.log('PASS: all workspace routes, unique element IDs, and every static/dynamic workspace button have wired actions.');
