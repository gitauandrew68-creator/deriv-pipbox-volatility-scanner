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

const familyShell = section('<section id="familyIntro"', '<section id="matchesMeshPanel"');
for (const family of ['RF', 'EO', 'OU', 'MT', 'DF']) {
  assert.match(familyShell, new RegExp('id="familyTradeDesk' + family + '"[^>]*data-page-view="' + family + '"'),
    family + ' must have its own family trade desk mount');
}
assert.doesNotMatch(familyShell, /href="#bots"|in Bots|from Bots/i,
  'family trade desk and Bubble help must not send users to Bots');
assert.doesNotMatch(html, /id="familyTradeWorkspace"|id="familyTradeTable"/,
  'remove the former shared family execution workspace');
assert.match(html, /data-page-view="home,scanner,touch,threads"/,
  'global Quick Trade bar must not appear on family pages');
assert.doesNotMatch(html, /scannerFamilyTradeDesk|scannerTradeFamily/,
  'remove Scanner-only family selector desk');

const template = section('function familyDeskTemplate(', 'function initFamilyTradeDesks(');
assert.match(template, /data-family-setting="tradeMode"/, 'family desk must include account mode setting');
assert.match(template, /data-family-setting="tradeAccount"/, 'family desk must include authorized account selector');
assert.match(template, /data-family-setting="executionStyle"/, 'family desk must include manual/auto setting');
assert.match(template, /data-family-setting="tradeStake"/, 'family desk must include stake setting');
assert.match(template, /data-family-setting="tradeStakeCap"/, 'family desk must include per-order cap');
assert.match(template, /data-family-setting="tradeMartingale"/, 'family desk must include Martingale control');
assert.match(template, /data-family-setting="tradeLossLimit"/, 'family desk must include session loss stop');
assert.match(template, /DeskTable.*family-desk-table/, 'each desk template must build a unique family table host');
assert.match(template, /data-family-action="arm-account"/, 'each family desk must include its own account ARM action');
assert.match(template, /data-family-action="arm-auto"/, 'each family desk must include its own AUTO ARM action');
assert.match(template, /data-family-action="disarm"/, 'each family desk must include its own DISARM action');

const profileCore = section('const FAMILY_DESK_CODES=', 'function familyDeskTemplate(');
assert.match(profileCore, /FAMILY_DESK_PROFILES_KEY='pipbox\.familyDeskProfiles\.v1'/, 'family-specific profile storage must use its own localStorage key');

const profileFunctions = section('function familyDeskDefaultProfile()', 'async function armFamilyAccount(');
assert.match(profileFunctions, /function loadFamilyDeskProfiles\(/, 'all four profiles must load independently');
assert.match(profileFunctions, /function saveFamilyDeskProfile\(/, 'each family change must save only that family profile');
assert.match(profileFunctions, /function applyFamilyDeskProfile\(/, 'the active family profile must be applied before execution');
assert.match(profileFunctions, /Martingale progression reset/, 'family switching must not carry one family loss ladder into another');
assert.match(profileFunctions, /Do not discard a saved family account identifier/, 'saved OAuth account choices must survive before account data loads');

const profileRefresh = section('function refreshFamilyDeskControls(){', 'function familyDeskDefaultProfile(');
assert.match(profileRefresh, /familyDeskProfiles\[family\]/, 'desk controls must be populated from their own stored profile');
assert.doesNotMatch(profileRefresh, /control\.value=\$\(id\)\.value/, 'refresh must not overwrite every family from shared Bots settings');

const profileSync = section('function syncFamilyDeskToGlobals(', 'async function armFamilyAccount(');
assert.match(profileSync, /saveFamilyDeskProfile\(family\)/, 'family settings must save before applying');
assert.match(profileSync, /applyFamilyDeskProfile\(family\)/, 'family settings must load into execution only for the active family');

const init = section('function initFamilyTradeDesks(){', 'function showFamilyDeskError(');
assert.match(init, /loadFamilyDeskProfiles\(\)/, 'profiles must initialize before the family desks render');
assert.match(init, /data-family-candidate-arm/, 'candidate ARM clicks must be handled in the family desk');
assert.match(init, /data-family-trade/, 'TRADE NOW clicks must be handled in the family desk');
assert.match(init, /tradeFamilyCandidate\(trade\.dataset\.symbol,family,trade\.dataset\.pick,trade\.dataset\.strategy\|\|'NATIVE'\)/,
  'TRADE NOW must pass the exact family strategy row to manual execution');
assert.match(init, /armFamilyCandidate\(arm\.dataset\.symbol,family,arm\.dataset\.pick,arm\.dataset\.strategy\|\|'NATIVE'\)/,
  'candidate ARM must pass the exact family strategy row');
assert.match(init, /armFamilyAccount\(family\)/, 'account ARM must stay on the current family page');
assert.match(init, /armFamilyAutoFromDesk\(family\)/, 'family AUTO ARM must stay on the current family page');

const accountArm = section('async function armFamilyAccount(', 'function armFamilyCandidate(');
assert.match(accountArm, /syncFamilyDeskToGlobals\(family\)/, 'local family account/risk settings must be applied before ARM');
assert.match(accountArm, /await armTrading\(\)/, 'family ARM must reuse the secured Deriv account channel');
assert.doesNotMatch(accountArm, /location\.hash|location\.assign|openUrl/, 'family ARM must not route away');

const trade = section('async function tradeFamilyCandidate(', 'function armFamilyAuto(');
assert.match(trade, /route!==family\|\|routeFamily!==family/, 'trade click must be restricted to its matching family page');
assert.match(trade, /familyStrategyCandidateKey\(symbol,family,pick,exactStrategy\)/, 'TRADE NOW must use a strategy-specific candidate key');
assert.match(trade, /exactStrategy!=='NATIVE'/, 'family trade must reject Bubble strategies and keep them on AI page');
assert.match(trade, /liveFamilyStrategyCandidate\(symbol,family,pick,'NATIVE'\)/, 'TRADE NOW must re-evaluate the exact native family candidate');
assert.match(trade, /familyManualArmedKey!==candidateKey/, 'TRADE NOW must require ARM on that exact candidate row');
assert.match(trade, /await executeSignal\(signal,'manual'\)/, 'TRADE NOW must call the authenticated Deriv manual order flow');
assert.doesNotMatch(trade, /executionStyle[^;]{0,80}manual/, 'one-shot trade must not be hidden just because shared mode is AUTO');
assert.doesNotMatch(trade, /in Bots|from Bots/i, 'family trade errors must not direct the user back to Bots');

const bubbleTrade = section('async function tradeBubbleCandidate(', 'function signalForFamily(m,family,meshSource=null,options={})');
assert.match(bubbleTrade, /currentPageRoute\(\)!=='ai'/, 'Bubble manual execution must stay on the AI page');
assert.match(bubbleTrade, /tradeAICandidate\(symbol,family,pick,'BUBBLE'\)/, 'Bubble TRADE must use the shared AI account and execution confirmation flow');
assert.doesNotMatch(bubbleTrade, /syncFamilyDeskToGlobals|family Trade Desk|in Bots|from Bots/i, 'Bubble trade must not route through another family desk or Bots');

const autoArm = section('function armFamilyAuto(', 'const FAMILY_DESK_CODES');
assert.match(autoArm, /currentPageRoute\(\)!==family/, 'AUTO can only be armed from the matching family page');
assert.match(autoArm, /executionStyle[^;]*auto/, 'family AUTO requires AUTO execution mode');
assert.match(autoArm, /!tradeArmed/, 'family AUTO requires the Deriv account to be armed');
assert.match(autoArm, /tradeSocket\.readyState!==WebSocket\.OPEN/, 'family AUTO requires a ready authenticated trading socket');

const renderer = section('function renderFamilyTradeDesk(family)', 'function renderTouchPage(');
assert.match(renderer, /rankedFamilyStrategySignals\(\{eligibleOnly:false,minScore:0\}\)/, 'family trade table must source strategy candidates from the separate family ranking');
assert.match(renderer, /String\(row\.s\.strategy\|\|'NATIVE'\)==='NATIVE'/, 'family trade table must show native strategy only; Bubble stays on AI page');
assert.match(renderer, /row\.s\.family===family/, 'table must only show the current page family');
assert.ok(renderer.includes('data-strategy=')&&renderer.includes('esc(strategy)'), 'each strategy row must carry its exact strategy identifier');
assert.match(renderer, /familyStrategyCandidateKey\(m\.symbol,family,s\.pick,strategy\)/, 'strategy ARM state must be row-specific');
assert.match(renderer, /data-family-candidate-arm/, 'table must render candidate ARM actions');
assert.match(renderer, /data-family-trade/, 'table must render a real trade action');
assert.match(renderer, /familyAutoActive===family/, 'table must show its own family AUTO state');

const nativeAggregate = section('function rankedFamilySignals(', 'function rankedFamilyStrategySignals(');
assert.match(nativeAggregate, /candidates\.filter\(c=>c\.family===family&&String\(c\.strategy\|\|'NATIVE'\)==='NATIVE'\)/,
  'Home and family-level rankings must never substitute Bubble for native EO/OU strategies');
const strategyRanking = section('function rankedFamilyStrategySignals(', 'function scheduleRenderAll(');
assert.match(strategyRanking, /for\(const candidate of evaluated\.candidates\|\|\[\]\)/,
  'AI strategy ranking must still expose native and Bubble candidates as separate rows');

assert.match(html, /family:'DF'/, 'Differs must have its own native candidate family');
assert.match(html, /contract_type='DIGITDIFF'/, 'Differs must map to Deriv DIGITDIFF');
assert.match(html, /pos\.family==='DF'\)win=digit!==pos\.barrier/, 'Differs paper settlement must win when the barrier digit is not matched');
assert.match(html, /id="weeklyAIPanel"/, 'sixth AI page must include the weekly family writing board');
assert.match(html, /<select id="familyFilter"[\s\S]*?<option value="DF">Differs<\/option>/, 'family filter must include Differs');
assert.match(html, /<select id="pipTradeType"[\s\S]*?<option value="DF">Differs<\/option>/, 'Scanner trade type must include Differs');
assert.match(html, /<select id="aiTradeFamily"[\s\S]*?<option value="DF">Differs<\/option>/, 'AI execution family selector must include Differs');
assert.match(html, /WEEKLY_AI_TIMEFRAMES=[\s\S]*?\{label:'1w',seconds:604800\}/, 'weekly sweep must include the one-week timeframe');
assert.match(html, /indexedDB\.open\(WEEKLY_AI_DB_NAME,1\)/, 'weekly history must persist locally in IndexedDB');
assert.match(html, /let weeklyAIAutoEnabled=false;/, 'weekly AI sweep must start OFF on every site opening');
assert.match(html, /id="weeklyAutoToggle" type="checkbox"\s*>/, 'weekly auto-run option must be unchecked by default');
assert.match(html, /weeklySweepBtn[\s\S]*?runWeeklyAISweep\(false\)/, 'manual Run Family Sweep action must remain available');
const auto = section('function maybeAutoExecute(', 'async function drainAutoOrderQueue(');
assert.match(auto, /familyActive=.*familyAutoActive===activeRoute/s, 'family AUTO must require its exact active family latch');
assert.match(auto, /aiActive=activeRoute==='ai'.*aiAutoFamily/s, 'AI AUTO must retain its separate latch');
assert.match(auto, /quantLabActive=activeRoute==='quant-lab'.*quantLabAutoFamily/s, 'Quant Lab AUTO must have its own explicit family-scope latch');
assert.match(auto, /globalActive=activeRoute==='bots'&&globalAutoActive/, 'Bots page AUTO must have its own explicit global AUTO latch');
assert.match(auto, /if\(!aiActive&&!familyActive&&!quantLabActive&&!globalActive\)return/, 'AUTO must require explicit AI, family, Quant Lab, or Bots AUTO arming');
const autoDispatch = section('function maybeAutoExecute(', 'async function drainAutoOrderQueue(');
assert.match(autoDispatch, /rankedFamilyStrategySignals\(\{eligibleOnly:true,minScore:75\}\)/, 'AUTO must select among the separate strategies inside the active family');
const executeAuto = section('async function executeSignal(', 'async function manualTrade(');
assert.match(executeAuto, /rankedFamilyStrategySignals\(\{eligibleOnly:true,minScore:75\}\)[\s\S]{0,350}signal\.strategy/, 'AUTO must revalidate the exact strategy before sending a buy');
assert.match(auto, /\['RF','EO','OU','MT','DF'\]\.includes\(activeRoute\)/, 'family AUTO must be limited to five family routes');

const route = section('function applyPageRoute(', 'window.addEventListener(\'hashchange\'');
assert.match(route, /familyAutoActive!==route/, 'leaving a family page must stop its AUTO latch');
assert.match(route, /globalAutoActive&&route!=='bots'/, 'leaving Bots page must stop its global AUTO latch');
assert.match(route, /quantLabAutoFamily&&route!=='quant-lab'[\s\S]*?stopQuantLabAuto/, 'leaving Quant Lab must stop its AUTO latch');
assert.match(route, /activateFamilyDeskProfile\(route\)/, 'opening a family page must activate that family profile');
assert.match(route, /saveFamilyDeskProfile\(activeFamilyDeskProfile\)/, 'leaving a family page must save its own settings');
assert.match(route, /familyManualArmedKey/, 'leaving a family page must clear candidate ARM');

const settlement = section('function handleContractUpdate(c){', 'function contractFromSignal(signal){');
assert.match(settlement, /settledFamily=String\(contractRecord\?\.signal\?\.family\|\|''\)/, 'settlement must identify the family that originated the contract');
assert.match(settlement, /sameProgressionFamily=!settledFamily\|\|!activeFamilyDeskProfile\|\|settledFamily===activeFamilyDeskProfile/, 'a pending trade from another family must not change the active family Martingale');
assert.match(settlement, /sameProgressionStrategy=!settledProgressionOwner\|\|!activeProgressionStrategyKey\|\|settledProgressionOwner===activeProgressionStrategyKey/, 'a pending trade from another strategy must not change the active strategy Martingale');
assert.match(settlement, /sameProgression=sameAccount&&sameProgressionFamily&&sameProgressionStrategy/, 'Martingale progression must be isolated to the exact family/strategy owner');
assert.match(settlement, /if\(sameProgression&&martingaleEnabled\(\)\)/, 'Martingale increases must be limited to the originating/current family strategy');
assert.match(settlement, /if\(sameProgression\)\{martingaleStep=0/, 'a delayed win must not reset another family Martingale progression');

const manual = section('async function manualTrade(){', 'async function armTrading(){');
assert.match(manual, /return \(await executeSignal\(currentSignal,'manual'\)\)===true/, 'generic manual Trade button must distinguish accepted orders from cancelled proposals');

const execute = section('async function executeSignal(', 'async function manualTrade(');
assert.match(execute, /Family signal changed while the proposal was open/, 'manual order must revalidate every family immediately before BUY');
assert.match(execute, /Native Over\/Under 10-second arm/, 'native Over/Under arm must be checked again before BUY');
assert.match(execute, /const progressionOwner=/, 'execution must identify the exact family and strategy that owns the stake progression');
assert.match(execute, /activeProgressionStrategyKey!==progressionOwner/, 'switching to another family strategy must reset its Martingale progression');
assert.match(execute, /Bubble signal changed while the proposal was open/, 'Bubble order must be revalidated before BUY');
assert.match(execute, /return false;/, 'manual proposal cancellation must report that no order was accepted');
assert.match(execute, /return true;/, 'a Deriv-confirmed order must report accepted status to the calling trade table');


const matchesPanel = section('<section id="matchesMeshPanel"', '<div class="layout" id="topLayout"');
assert.match(matchesPanel, /MESH-ONLY STRATEGY/, 'Matches page must identify the Mesh-only strategy');
assert.match(matchesPanel, /five-window Digit Transition Mesh only/, 'Matches explanation must state Mesh-only qualification');
assert.doesNotMatch(html, /matchesZone|function renderMatchesZone|matchesZoneAnalysis/, 'Matches must not retain price-zone UI, cache, renderer or engine');
assert.match(html, /if\(route==='MT'\)renderMatchesMeshOnly\(\)/, 'Matches page must render the Mesh-only workspace');

const matchesCalc = section('  let matches=null;', '  if(matches)cand.push(matches);');
assert.match(matchesCalc, /five-window Digit Transition Mesh only/, 'Matches candidate calculation must be driven by the five-window Mesh');
assert.match(matchesCalc, /agreement>=3/, 'Matches must retain its 3/5 Mesh agreement gate');
assert.match(matchesCalc, /validWindows.length===MESH_WINDOW_COUNT/, 'Matches must require all five Mesh windows');
assert.match(matchesCalc, /destination share|Destination share/, 'Matches must qualify the predicted digit by its Mesh destination share');
assert.doesNotMatch(matchesCalc, /zoneTouched|zoneBonus|zoneAnalysis|zoneReady|matchesZone/i, 'Matches qualification must not use any price-zone or price-touch variable');

const matchesSignal = section('function signalForFamily(m,family,meshSource=null,options={}){', 'function signalForMarket(m){');
assert.match(matchesSignal, /family==='MT'\?\{\}:\{rsi,reg,sr,fract,bb\}/, 'Matches signal output must not expose price indicator context');
const prediction = section('function renderPrediction(){', 'function familyName(f)');
assert.match(prediction, /meshOnly\?\'MESH ONLY\'/, 'Matches prediction summary must identify its Mesh-only mode');
assert.match(prediction, /meshOnly\?\'Not used\'/, 'Matches summary must not display price-only indicators as evidence');

const armTrading = section('async function armTrading(){', 'function autoPerformanceBrake(');
assert.doesNotMatch(armTrading, /if\(!running\)/, 'account ARM must not require Start Scan');
assert.match(armTrading, /globalAutoActive=currentPageRoute\(\)==='bots'&&\$\('executionStyle'\)\.value==='auto'/, 'Bots account ARM must activate global AUTO only when AUTO is selected');
assert.match(armTrading, /return true;/, 'account ARM must report successful channel authorization');
assert.match(armTrading, /return false;/, 'account ARM must report failed authorization or cancellation');

const familyArm = section('async function armFamilyAccount(', 'function armFamilyCandidate(');
assert.match(familyArm, /const armed=await armTrading\(\)/, 'family ARM button must await the account-arm result');
assert.match(familyArm, /armed!==true\|\|!tradeArmed/, 'family desk must show a clear failure if account ARM did not finish');

const armControls = section('function refreshFamilyDeskControls(){', 'function familyDeskDefaultProfile(');
assert.match(armControls, /armButton\.disabled=!active\|\|tradeBusy/, 'account ARM must not silently disable on scan/auth/account preconditions');
assert.match(armControls, /autoButton\.disabled=!active\|\|tradeBusy\|\|auto/, 'AUTO ARM must remain clickable to display its exact missing precondition');

const candidateArm = section('function armFamilyCandidate(', 'function renderFamilyTradeDesks(');
assert.match(candidateArm, /exactStrategy!=='NATIVE'/, 'family table ARM must reject Bubble candidates and keep them on the AI page');
assert.match(candidateArm, /liveFamilyStrategyCandidate\(symbol,family,pick,'NATIVE'\)/, 'family table ARM must validate its native candidate only');
assert.match(candidateArm, /familyStrategyCandidateKey\(symbol,family,pick,'NATIVE'\)/, 'family table ARM must arm the native strategy row key');
assert.match(candidateArm, /exactStrategy!=='NATIVE'/, 'family desk must reject Bubble strategy ARM and keep Bubble on the AI page');
assert.match(candidateArm, /bubbleManualArmedKey=''/, 'native family ARM must clear any stale Bubble manual selection');
assert.doesNotMatch(candidateArm, /ARM this Bubble candidate in the Bubble Heatmap panel first/, 'Bubble family-table ARM must not require a second hidden arming step');
assert.match(candidateArm, /The native Over\/Under 10-second cascade arm is not active/, 'native Over/Under candidate ARM must preserve its exact 10-second cascade check');

const armDeskRows = section('function renderFamilyTradeDesk(family)', 'function renderTouchPage(');
assert.match(armDeskRows, /data-family-candidate-arm[\s\S]{0,220}\(!tradeBusy\?'':'disabled'\)/, 'candidate ARM buttons must be clickable so gate failures can be explained');

assert.match(html, /function rankedFamilyStrategySignals\(/, 'independent strategy ranking must exist');
assert.match(html, /rankedStrategySignalsCacheKey/, 'strategy cache must refresh when Bubble settings or live ticks change');
assert.match(html, /function familyStrategyCandidateKey\(/, 'each strategy candidate must have its own ARM identity');
assert.ok(html.includes('<th>Strategy</th>'), 'family calculations must display a separate strategy column');
assert.equal((html.match(/if\(matches\)cand\.push\(matches\);/g)||[]).length,1, 'Matches Mesh candidate must not be duplicated');


// Bubble and Matches are separate workspaces. Bubble AI lives inside AI page only.
const familyIntro = section('<section id="familyIntro"', '<section id="matchesMeshPanel"');
assert.doesNotMatch(familyIntro, /bubbleHeatmapPanel|bubbleStrategyCandidates/, 'Bubble UI must not be embedded inside Even/Odd or Over/Under family pages');
const aiPage = section('<section class="panel section" id="aiPage"', '<section class="panel section" id="quantLabPage"');
assert.match(aiPage, /id="bubbleHeatmapPanel"/, 'Bubble AI workspace must live inside the AI page');
assert.doesNotMatch(aiPage, /AI Digit Transition Mesh|aiMeshStats|aiMeshTable/, 'the visible Mesh workspace must stay on Matches, not alongside Bubble on AI');
assert.match(aiPage, /id="bubbleFamilySelect"/, 'AI Bubble workspace must select its EO or OU contract family');
assert.match(aiPage, /id="aiTradeTable"/, 'AI page must retain its own native AI execution table');
assert.match(aiPage, /id="bubbleStrategyCandidates"/, 'Bubble AI strategy must have its own Bubble trade table on the AI page');
const bubbleUi = section('function renderBubbleStrategy()', 'function signalForFamily(');
assert.match(bubbleUi, /route!=='ai'/, 'Bubble visualization must render only on the AI route');
assert.match(bubbleUi, /armAICandidate\(symbol,family,pick,'BUBBLE'\)/, 'Bubble ARM must use the AI page candidate ARM handler');
const bubbleArmExpiry = section('function updateBubbleOverUnderArm(', 'function bubbleDiameterFromShare(');
assert.ok(bubbleArmExpiry.includes("const prefix=m.symbol+'|'"), 'Bubble Over/Under 10-second arms must use the exact same symbol|pick key as order validation');
assert.match(bubbleUi, /tradeAICandidate\(symbol,family,pick,'BUBBLE'\)/, 'Bubble TRADE must use the AI page trade handler');
assert.match(bubbleUi, /accountMatches/, 'Bubble TRADE must require the selected and armed AI account');
assert.match(bubbleUi, /bubbleFamilyCandidates\(m,family,settings\)/, 'Bubble page must calculate its own EO/OU frequency candidates');
assert.match(bubbleUi, /data-bubble-trade/, 'Bubble page must render its own strategy-specific TRADE button');
const familyRendererCode = section('function renderFamilyTradeDesk(family)', 'function renderTouchPage(');
assert.match(familyRendererCode, /String\(row\.s\.strategy\|\|'NATIVE'\)==='NATIVE'/, 'EO and OU family desks must show their native strategies, not Bubble');
assert.doesNotMatch(familyRendererCode, /bubbleManualArmedKey|!bubble/, 'native family trade tables must not depend on Bubble arming state');
const aiRanking = section('function renderAIPage()', 'function renderQuantLab()');
assert.match(aiRanking, /rankedFamilyStrategySignals\(/, 'AI overview must show each strategy separately, including Bubble');
const aiExecutionTable = section('function renderAITradeTable()', 'function renderAIDigitMesh(){');
assert.match(aiExecutionTable, /scope==='ALL'\|\|row\.s\.family===scope/, 'AI execution table must display all five families or one selected family');
assert.match(aiExecutionTable, /strategy==='BUBBLE'/, 'AI execution table must keep Bubble candidates separate from native strategies');
const routeCode = section('function applyPageRoute(', 'window.addEventListener(\'hashchange\'');
assert.match(routeCode, /bubbleManualArmedKey&&route!=='ai'/, 'Bubble candidate arm must persist while staying on AI page and clear when leaving');

const aiScope = section('function armAIAutoForFamily(){', 'function stopAIAuto(){');
assert.ok(aiScope.includes("['ALL','RF','EO','OU','MT','DF'].includes(family)"), 'AI AUTO must accept ALL or one of five families');
assert.ok(aiScope.includes("aiAutoFamily=family"), 'AI AUTO must latch the selected scope');
const aiDispatch = section('function maybeAutoExecute(tickedSymbol){', 'async function drainAutoOrderQueue(');
assert.ok(aiDispatch.includes("selectedAutoFamily==='ALL'||x.s.family===selectedAutoFamily"), 'AI AUTO ALL must select across the five separate family engines');
assert.ok(aiDispatch.includes("rankedFamilyStrategySignals({eligibleOnly:true,minScore:75})"), 'AI AUTO must preserve the 75+ qualified strategy floor');
assert.ok(html.includes('id="aiChalkboard"') && html.includes('id="aiChalkboardDetails"'), 'AI page must include its calculation chalkboard');
assert.ok(html.includes("Object.entries(s.calculation||{})"), 'chalkboard must expose the real strategy calculation object');

console.log('PASS: native family strategy separation, AI-only Bubble workspace, exact strategy ARM/MANUAL/AUTO execution, and Matches Mesh-only page.');
