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
  'aiTradeMode','aiTradeAccount','aiExecutionStyle','aiConnectDerivBtn',
  'aiArmAccountBtn','aiDisarmAccountBtn','aiTradeFamily','aiArmAutoBtn',
  'aiStopAutoBtn','aiTradeTable','aiTradeHistory','aiExecutionError',
  'aiChalkboard','aiChalkboardFamily','aiChalkboardFamilyLeaders','aiChalkboardCandidates','aiChalkboardDetails',
  'bubbleHeatmapPanel','bubbleFamilySelect','bubbleMarketSelect','bubbleHeatmapDigits',
  'bubbleStrategyCandidates'
]) assert.match(ai, new RegExp('id="' + id + '"'), 'AI page missing ' + id);
assert.doesNotMatch(ai, /AI Digit Transition Mesh|aiMeshStats|aiMeshTable/, 'visible Digit Transition Mesh must stay on Matches page, separate from AI Bubbles');
assert.doesNotMatch(ai, /href="#bots"/, 'AI page actions must not navigate to Bots');
assert.ok(ai.includes('<select id="aiTradeFamily"><option value="ALL" selected>ALL · five families</option>'), 'AI execution must default to ALL five families');
assert.ok(html.includes('wss://api.derivws.com/trading/v1/options/ws/public'), 'live AI calculations must use Deriv public market data');
assert.ok(html.includes('ticks_history:symbol'), 'AI calculations must use Deriv public historical tick data');
assert.ok(ai.includes('id="aiChalkboard"') && ai.includes('id="aiChalkboardDetails"'), 'AI page must include its live calculation chalkboard');

const matches = section('<section id="matchesMeshPanel"', '<div class="layout" id="topLayout"');
assert.match(matches, /Digit Transition Mesh only/, 'Matches page must own the Digit Transition Mesh-only workspace');
assert.match(matches, /matchesMeshMatrix/, 'Matches page must render the Mesh transition table');
assert.doesNotMatch(ai, /matchesMeshMatrix/, 'Matches Mesh must not appear inside the AI Bubble page');

const aiRender = section('function renderAIPage(){', 'function renderQuantLab(){');
assert.doesNotMatch(aiRender, /renderAIDigitMesh\(\)/, 'AI page must not render the Matches Mesh a second time');
assert.match(aiRender, /renderAIExecutionControls\(\)/, 'AI page render must refresh account/arming status');
assert.match(aiRender, /renderAITradeTable\(\)/, 'AI page render must refresh AI execution candidates');
assert.match(aiRender, /renderAIChalkboard\(\)/, 'AI page must refresh the live calculation chalkboard');
const allRender = section('function renderAll(){', 'function maybeSchedulePaper(');
assert.match(allRender, /route==='MT'\)renderMatchesMeshOnly\(\)/, 'Matches route must render its own Mesh workspace');
assert.match(allRender, /route==='ai'\)renderBubbleStrategy\(\)/, 'AI route must render its separate Bubble Even/Odd and Over/Under workspace');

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
assert.match(renderTrade, /scope==='ALL'\|\|row\.s\.family===scope/, 'AI trade table must display ALL five families or one family');
assert.match(renderTrade, /strategy==='BUBBLE'/, 'AI trade table must distinguish Bubble strategy rows');
assert.match(renderTrade, /TRADE NOW/, 'AI trade table must expose its execute action');
assert.match(renderTrade, /aiManualArmedKey===key/, 'AI trade table must enforce candidate arming');

const autoArm = section('function armAIAutoForFamily(){', 'function stopAIAuto(){');
assert.match(autoArm, /\['ALL','RF','EO','OU','MT','DF'\]\.includes\(family\)/, 'AI AUTO must allow ALL five families or one family');
assert.match(autoArm, /aiAutoFamily=family/, 'AI AUTO must latch the chosen family');
const autoExec = section('function maybeAutoExecute(tickedSymbol){', 'async function drainAutoOrderQueue(');
assert.match(autoExec, /activeRoute==='ai'.*aiAutoFamily/s, 'AUTO dispatch must support the selected AI family');
assert.match(autoExec, /selectedAutoFamily==='ALL'\|\|x\.s\.family===selectedAutoFamily/, 'AI AUTO ALL must select across the separate five family engines');
const aiStop = section('function stopAIAuto(){', 'function aiCandidateKey(');
assert.ok(aiStop.includes('autoOrderQueue') && aiStop.includes('aiAutoTrade') && aiStop.includes('autoQueuedKeys.delete'), 'STOP AI AUTO must cancel queued AI orders before they can be sent');
const autoDrain = section('async function drainAutoOrderQueue(){', 'async function refreshAuth(){');
assert.ok(autoDrain.includes("signal.aiAutoTrade") && autoDrain.includes("currentPageRoute()!=='ai'") && autoDrain.includes("aiAutoFamily!==signal.family"), 'AI queue drain must recheck active route and selected family scope');
const executeAuto = section('async function executeSignal(', 'async function manualTrade(){');
assert.ok(executeAuto.includes('AI AUTO was stopped or its family scope changed before execution'), 'AI AUTO latch must be checked when execution starts');
assert.ok(executeAuto.includes('AI AUTO was stopped or its selected scope changed immediately before BUY'), 'AI AUTO latch must be checked at the direct BUY boundary');
const route = section('function applyPageRoute(){', 'window.addEventListener(\'hashchange\'');
assert.match(route, /aiAutoFamily&&route!=='ai'/, 'leaving AI must stop AI AUTO');

const pos = section('function scheduleMatchedLivePaper(', 'function updateLivePaperFromContract(');
assert.match(pos, /aiTrade:Boolean\(signal\.aiTrade\)/, 'AI orders must be tracked separately in the AI trade history');

const quantLab = section('<section class="panel section" id="quantLabPage"', '<section class="panel section" id="tradePanel"');
assert.match(quantLab, /id="quantAgentEnableToggle"[^>]*checked/, 'Quant Lab AI calculations must default ON');
assert.match(quantLab, /id="quantAgentArmAutoBtn"/, 'Quant Lab must have an explicit on-page AUTO ARM control');
assert.match(quantLab, /id="quantAgentStopAutoBtn"/, 'Quant Lab must have an AUTO STOP control');
assert.match(quantLab, /id="quantAgentAutoFamily"/, 'Quant Lab AUTO must offer ALL five families or an individual family');
assert.match(quantLab, /id="quantAgentArmAccountBtn"/, 'Quant Lab must retain an on-page manual account ARM control');
assert.match(quantLab, /id="quantAgentDisarmAccountBtn"/, 'Quant Lab must have an on-page account DISARM control');
assert.match(quantLab, /id="quantAgentTradeTable"/, 'Quant Lab must retain its own validated candidate trade table');
const quantExecution = section('async function armQuantLabManualAccount(){', 'function armQuantLabManualCandidate(');
assert.match(quantExecution, /style\.value='manual'/, 'Quant Lab account ARM must force MANUAL execution');
assert.match(quantExecution, /await armTrading\(\)/, 'Quant Lab account ARM must use the existing secured Deriv account-arm flow');
assert.doesNotMatch(quantExecution, /armAIAuto|familyAutoActive=/, 'Quant Lab must not arm AUTO execution');
const quantSweepUi = section('function renderQuantLabAgentResult(result){', 'async function pollQuantLabAgent(');
assert.match(quantSweepUi, /timeframe_results/, 'Quant Lab report must render the backend per-timeframe calculations');
for (const timeframe of ['1m','5m','15m','1h','4h','1d','1w']) assert.match(quantSweepUi, new RegExp(timeframe), 'Quant Lab report must show separate '+timeframe+' results');
assert.match(html, /quantAgentEnabled=localStorage\.getItem\('pipbox\.quantAgentEnabled\.v2'\)!=='false'/, 'Quant Lab calculations must default ON and persist the current user toggle');
assert.match(quantSweepUi, /only earlier ticks/, 'Quant Lab must state its point-in-time backward-only input rule');
assert.match(html, /async function quantAgentResearchCapture\(scope,liveRows,config\)/, 'Quant Lab must load exact history for a selected market');
assert.match(html, /function quantAgentResearchGate\(scope,capture,scannerLive,config=\{\}\)/, 'Quant Lab must use a dedicated current-live-data readiness gate');
assert.match(quantLab, /option value="1HZ10V" selected/, 'Full MTF research should default to one supported market instead of an oversized ALL payload');
assert.match(html, /last>=nowSeconds-60&&last<=nowSeconds\+5/, 'Research must require a fresh live tick tail, not 20 minutes of newly captured ticks');
assert.match(html, /config\.multi_timeframe!==false/, 'ALL plus seven-timeframe MTF must be blocked with guidance to select one market');
assert.match(html, /Fresh live ticks confirmed for '\+scope\+'\. Local cached history will be analysed immediately/, 'A selected-market run must use cached history immediately after fresh live ticks pass');
const quantCapture = section('async function quantAgentResearchCapture(scope,liveRows,config){', 'function quantAgentSidePick(');
assert.match(quantCapture, /loadWeeklyAIWindow\(requiredSeconds,\[scope\]\)/, 'Native research must load the full requested evaluation and timeframe history');
assert.match(quantCapture, /startWeeklyAIBackfill\(\[scope\],requiredSeconds\)/, 'Native research must request missing public Deriv ticks automatically');
assert.match(quantCapture, /periodSeconds\+maxTimeframeSeconds/, 'Native MTF research must calculate its real combined history requirement');
assert.match(quantCapture, /minimumUsableSpan/, 'Native research must refuse to generate an empty report when the shortest timeframe is uncovered');
assert.match(quantCapture, /unavailableTimeframes/, 'uncovered longer MTF windows must remain explicit while shorter covered splits are calculated');
assert.match(html, /\.slice\(-7200\)/, 'ALL market capture must retain a longer but bounded live sample');
assert.match(html, /cooldown_seconds_remaining/, 'Quant Lab must show the server cooldown before accepting another sweep');
assert.match(html, /research cooldown/i, 'Native research cooldown feedback must match the shorter server cooldown');
assert.match(html, /quantAgentCoverage/, 'Quant Lab must show actual selected-market data coverage');
assert.match(quantLab, /Direction \(Rise\/Fall filter only\)/, 'Direction control must explain that it only filters Rise/Fall');
assert.ok(quantLab.includes('PIPBOX::AGENT'), 'Quant Lab must show the developer-style agent status panel');
assert.ok(quantLab.includes('id="quantAgentChalkboard"'), 'Quant Lab must include the live agent Chalkboard');
assert.ok(quantLab.includes('id="quantAgentSurface3D"'), 'Quant Lab must include the live 3D Quant Surface');
assert.ok(quantLab.includes('id="quantAgentMarket"'), 'Quant Lab must expose a market selector');
assert.ok(quantLab.includes('id="quantAgentPeriod"'), 'Quant Lab must expose a research-period selector');

console.log('PASS: separate Matches Mesh and AI Bubble pages, public Deriv tick input, live family chalkboard and five-family AI AUTO.');
