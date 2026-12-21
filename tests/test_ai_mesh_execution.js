const fs = require('node:fs');
const assert = require('node:assert/strict');
const html = fs.readFileSync('index.html', 'utf8');

function section(start, end) {
  const a = html.indexOf(start);
  const b = html.indexOf(end, a + start.length);
  assert.notEqual(a, -1, 'missing section: ' + start);
  assert.notEqual(b, -1, 'missing end: ' + end);
  return html.slice(a, b);
}

const ai = section('<section class="panel section" id="aiPage"', '<section class="panel section" id="quantLabPage"');
for (const id of [
  'aiMeshStats','aiMeshHotCold','aiMeshTable','aiMeshWindows',
  'aiTradeMode','aiTradeAccount','aiExecutionStyle','aiConnectDerivBtn',
  'aiArmAccountBtn','aiDisarmAccountBtn','aiTradeFamily','aiArmAutoBtn',
  'aiStopAutoBtn','aiTradeTable','aiTradeHistory','aiExecutionError'
]) assert.match(ai, new RegExp('id="' + id + '"'), 'AI page missing ' + id);
assert.doesNotMatch(ai, /href="#bots"/, 'AI page actions must not navigate to Bots');

const mesh = section('function renderAIDigitMesh(){', 'function renderAIPage(){');
assert.match(mesh, /pooledMeshStats\(\)/, 'AI mesh must reuse the live shared digit mesh');
assert.match(mesh, /pooledMeshWindowStats\(\)/, 'AI mesh must expose five chronological windows');
assert.match(mesh, /Array\.from\(\{length:10\}/, 'AI mesh must render all ten digit rows/columns');
assert.match(mesh, /mesh\.cond\[from\]\[to\]/, 'AI mesh must show all source-to-destination transition counts');
assert.match(mesh, /n\/samples\*100/, 'AI mesh must show conditional transition percentages');
assert.match(mesh, /mesh\.destinationCount/, 'AI mesh must include digit-frequency HOT/COLD bubbles');

const aiRender = section('function renderAIPage(){', 'function renderQuantLab(){');
assert.match(aiRender, /renderAIDigitMesh\(\)/, 'AI page render must refresh the mesh');
assert.match(aiRender, /renderAIExecutionControls\(\)/, 'AI page render must refresh account/arming status');
assert.match(aiRender, /renderAITradeTable\(\)/, 'AI page render must refresh execution candidates');

const account = section('function renderAIExecutionControls(){', 'function armAIAutoForFamily(){');
assert.match(account, /tradeAccounts/, 'AI account selector must be populated from authorized accounts');
assert.match(account, /function syncAIExecutionToGlobal/, 'AI page must synchronize shared risk/account state');
assert.match(account, /return armTrading\(\)/, 'AI account ARM must call account authorization without navigating away');

const trade = section('async function tradeAICandidate(', 'function renderAITradeTable(){');
assert.match(trade, /currentPageRoute\(\)!=='ai'/, 'manual AI order must stay on the AI route');
assert.match(trade, /aiManualArmedKey!==key/, 'manual AI order must require candidate ARM');
assert.match(trade, /await executeSignal\(signal,'manual'\)/, 'AI TRADE NOW must call the live Deriv proposal/confirmation execution flow');
assert.match(trade, /_signalTickEpoch/, 'AI manual order must retain the exact signal tick for revalidation');
assert.doesNotMatch(trade, /location\.hash|location\.assign|openUrl/, 'AI manual execution must not navigate elsewhere');

const renderTrade = section('function renderAITradeTable(){', 'function renderAIDigitMesh(){');
assert.match(renderTrade, /row\.s\.family===family/, 'AI trade table must be restricted to one selected family');
assert.match(renderTrade, /TRADE NOW/, 'AI trade table must expose its execute action');
assert.match(renderTrade, /aiManualArmedKey===key/, 'AI trade table must enforce candidate arming');

const autoArm = section('function armAIAutoForFamily(){', 'function stopAIAuto(){');
assert.match(autoArm, /\['RF','EO','OU','MT'\]\.includes\(family\)/, 'AI AUTO must be restricted to one of the four families');
assert.match(autoArm, /aiAutoFamily=family/, 'AI AUTO must latch the chosen family');
const autoExec = section('function maybeAutoExecute(tickedSymbol){', 'async function drainAutoOrderQueue(');
assert.match(autoExec, /activeRoute==='ai'.*aiAutoFamily/s, 'AUTO dispatch must support the selected AI family');
assert.match(autoExec, /x\.s\.family===selectedAutoFamily/, 'AI AUTO must never mix family candidates');
const route = section('function applyPageRoute(){', 'window.addEventListener(\'hashchange\'');
assert.match(route, /aiAutoFamily&&route!=='ai'/, 'leaving AI must stop AI AUTO');

const pos = section('function scheduleMatchedLivePaper(', 'function updateLivePaperFromContract(');
assert.match(pos, /aiTrade:Boolean\(signal\.aiTrade\)/, 'AI orders must be tracked separately in the AI trade history');

console.log('PASS: AI page full digit mesh, five-window summary, on-page Deriv account controls, manual execute, and one-family AUTO.');
