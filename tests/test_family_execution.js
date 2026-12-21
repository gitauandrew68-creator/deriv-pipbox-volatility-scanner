const fs = require('node:fs');
const assert = require('node:assert/strict');

const html = fs.readFileSync('index.html', 'utf8');

function section(start, end) {
  const a = html.indexOf(start);
  const b = html.indexOf(end, a + start.length);
  assert.notEqual(a, -1, 'missing source section: ' + start);
  assert.notEqual(b, -1, 'missing source section end: ' + end);
  return html.slice(a, b);
}

assert.match(html, /data-page-view="RF,EO,OU,MT"/, 'all four dedicated family pages must expose the family workspace');
assert.match(html, /id="familyTradeWorkspace"/, 'each family page must include its own execution workspace');
assert.match(html, /id="familyAutoArmBtn"/, 'family page must expose explicit AUTO arm');
assert.match(html, /id="familyAutoStopBtn"/, 'family page must expose AUTO stop');
assert.doesNotMatch(html, /scannerFamilyTradeDesk|scannerTradeFamily/, 'remove Scanner-only family selector desk');

const trade = section('async function tradeFamilyCandidate(', 'function armFamilyAuto(');
assert.match(trade, /route!==family\|\|routeFamily!==family/, 'a trade click must be restricted to its matching family page');
assert.match(trade, /await executeSignal\(signal,'manual'\)/, 'TRADE NOW must call the authenticated Deriv manual order flow');
assert.doesNotMatch(trade, /executionStyle[^;]{0,80}manual/, 'one-shot trade should not be hidden just because global mode is AUTO');

const autoArm = section('function armFamilyAuto(', 'function renderFamilyTradeTable(');
assert.match(autoArm, /currentPageRoute\(\)!==family/, 'AUTO can only be armed from the matching family page');
assert.match(autoArm, /executionStyle[^;]*auto/, 'family AUTO requires AUTO execution mode');
assert.match(autoArm, /!tradeArmed/, 'family AUTO requires the Deriv account to be armed');
assert.match(autoArm, /tradeSocket\.readyState!==WebSocket\.OPEN/, 'family AUTO requires a ready authenticated trading socket');

const renderer = section('function renderFamilyTradeTable(', 'function renderTouchPage(');
assert.match(renderer, /row\.s\.family===family/, 'execution table must only show the selected page family');
assert.match(renderer, /TRADE NOW/, 'table must render a real trade action');
assert.match(renderer, /familyAutoActive===family/, 'table must show its own family AUTO state');

const auto = section('function maybeAutoExecute(', 'async function drainAutoOrderQueue(');
assert.match(auto, /familyActive=.*familyAutoActive===activeRoute/s, 'family-page AUTO must require its exact active family latch');
assert.match(auto, /aiActive=activeRoute==='ai'.*aiAutoFamily/s, 'AI-page AUTO must require its separate AI family latch');
assert.match(auto, /if\(!aiActive&&!familyActive\)return/, 'AUTO execution must remain blocked unless one page-specific family is armed');
assert.match(auto, /\['RF','EO','OU','MT'\]\.includes\(activeRoute\)/, 'family-page AUTO must be limited to the four family routes');

const route = section('function applyPageRoute(', 'window.addEventListener(\'hashchange\'');
assert.match(route, /familyAutoActive!==route/, 'leaving a family page must stop its AUTO latch');

const execute = section('async function executeSignal(', 'async function manualTrade(');
assert.match(execute, /Family signal changed while the proposal was open/, 'manual order must revalidate every family immediately before BUY');
assert.match(execute, /Native Over\/Under 10-second arm/, 'native Over/Under arm must be checked again before BUY');
assert.match(execute, /Bubble signal changed while the proposal was open/, 'Bubble order must be revalidated before BUY');

console.log('PASS: four family-specific Deriv execution tables, manual order route, one-family AUTO latch, navigation stop, and pre-BUY revalidation.');
