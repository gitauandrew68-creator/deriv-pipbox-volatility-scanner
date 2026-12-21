'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('index.html', 'utf8');
function extract(startMarker, endMarker) {
  const start = html.indexOf(startMarker);
  const end = html.indexOf(endMarker, start + startMarker.length);
  assert.ok(start >= 0 && end > start, 'Could not locate source section: ' + startMarker);
  return html.slice(start, end);
}

const context = vm.createContext({
  clamp: (value, min, max) => Math.max(min, Math.min(max, value))
});
vm.runInContext(
  extract('function bubbleHeatmapStats(m,settings=bubbleSettings()){', 'function bubbleCandidateForMarket(m,family,pick){'),
  context,
  { timeout: 1000 }
);
vm.runInContext(
  extract('function contractFromSignal(signal){', 'function maxOpenContracts(){'),
  context,
  { timeout: 1000 }
);
vm.runInContext(
  extract('function resolvesPosition(pos,m){', 'function resolvePending(m){'),
  context,
  { timeout: 1000 }
);


const sizingContext = vm.createContext({ clamp: (value,min,max) => Math.max(min,Math.min(max,value)) });
vm.runInContext(extract('function bubbleDiameterFromShare(', 'function renderBubbleStrategy(){'), sizingContext, { timeout: 1000 });
const bubbleSize = sizingContext.bubbleDiameterFromShare;
assert.ok(bubbleSize(10,10) > bubbleSize(5,10), 'higher percentage must render as a larger bubble');
assert.ok(bubbleSize(5,10) > bubbleSize(1,10), 'mid percentage must render as a medium bubble');
assert.ok(bubbleSize(0,10) < bubbleSize(1,10), 'zero-frequency digit must render as the smallest bubble');
assert.ok(bubbleSize(10,10) <= 112, 'largest percentage bubble must remain within the chart scale');
assert.ok(bubbleSize(10,10) >= 34, 'nonzero bubble must remain visible');
assert.match(html, /data-share=/, 'bubble markup must expose the observed percentage');
assert.match(html, /bubble area, rather than diameter, tracks the observed percentage/i, 'bubble diameter must scale by square root of percentage so area tracks frequency');

const settings = { lookback: 100, minEdge: 10, barrier: 4 };

// Even/Odd: a 60/40 split has a 10 percentage-point raw edge.
// Reliability shrinkage reduces the adjusted edge, but the family gate remains passable.
const parityMarket = { digits: [...Array(60).fill(2), ...Array(40).fill(1)] };
const parity = context.bubbleFamilyCandidates(parityMarket, 'EO', settings);
const bubbleEven = parity.find(row => row.pick === 'BUBBLE EVEN');
const bubbleOdd = parity.find(row => row.pick === 'BUBBLE ODD');
assert.equal(bubbleEven.rawProbability, 0.6);
assert.equal(bubbleEven.baselineProbability, 0.5);
assert.equal(bubbleEven.n, 100);
assert.equal(bubbleEven.eligible, true);
assert.ok(bubbleEven.score >= 62);
assert.equal(bubbleOdd.eligible, false);

// Incomplete lookback must never qualify, even if the partial sample looks extreme.
const shortParity = context.bubbleFamilyCandidates(
  { digits: [...Array(59).fill(2), ...Array(40).fill(1)] },
  'EO',
  settings
);
assert.equal(shortParity.every(row => row.eligible === false), true);

// Barrier 4: 65 digits >4, 25 digits <4, and 10 equal to 4.
// Equality is excluded from both winning groups and therefore counted as a loss.
const barrierDigits = [
  ...Array(7).fill(0),
  ...Array(6).fill(1),
  ...Array(6).fill(2),
  ...Array(6).fill(3),
  ...Array(10).fill(4),
  ...Array(13).fill(5),
  ...Array(13).fill(6),
  ...Array(13).fill(7),
  ...Array(13).fill(8),
  ...Array(13).fill(9)
];
assert.equal(barrierDigits.length, 100);
const ou = context.bubbleFamilyCandidates({ digits: barrierDigits }, 'OU', settings);
const bubbleOver = ou.find(row => row.pick === 'BUBBLE OVER 4');
const bubbleUnder = ou.find(row => row.pick === 'BUBBLE UNDER 4');
assert.equal(bubbleOver.rawProbability, 0.65);
assert.equal(bubbleOver.baselineProbability, 0.5);
assert.equal(bubbleOver.eligible, true);
assert.equal(bubbleOver.score, 75);
assert.equal(bubbleUnder.rawProbability, 0.25);
assert.equal(bubbleUnder.baselineProbability, 0.4);
assert.equal(bubbleUnder.eligible, false);
assert.equal(bubbleOver.calculation['Equal-to-barrier count (loses)'], 10);

// The theoretical baselines follow strict Deriv digit comparisons: >b and <b.
const barrierOne = context.bubbleFamilyCandidates({ digits: barrierDigits }, 'OU', {...settings, barrier: 1});
assert.equal(barrierOne.find(row => row.pick === 'BUBBLE OVER 1').baselineProbability, 0.8);
assert.equal(barrierOne.find(row => row.pick === 'BUBBLE UNDER 1').baselineProbability, 0.1);

// Bubble display prefixes map to the existing Deriv contract types and barrier field.
function assertJsonEqual(actual, expected, label) {
  assert.equal(JSON.stringify(actual), JSON.stringify(expected), label);
}
assertJsonEqual(
  context.contractFromSignal({ family: 'EO', pick: 'BUBBLE EVEN' }),
  { contract_type: 'DIGITEVEN' },
  'BUBBLE EVEN maps to DIGITEVEN'
);
assertJsonEqual(
  context.contractFromSignal({ family: 'EO', pick: 'BUBBLE ODD' }),
  { contract_type: 'DIGITODD' },
  'BUBBLE ODD maps to DIGITODD'
);
assertJsonEqual(
  context.contractFromSignal({ family: 'OU', pick: 'BUBBLE OVER 4' }),
  { contract_type: 'DIGITOVER', barrier: '4' },
  'BUBBLE OVER barrier maps to DIGITOVER'
);
assertJsonEqual(
  context.contractFromSignal({ family: 'OU', pick: 'BUBBLE UNDER 4' }),
  { contract_type: 'DIGITUNDER', barrier: '4' },
  'BUBBLE UNDER barrier maps to DIGITUNDER'
);

// Equality must lose for both strict Over and strict Under barriers.
const basePosition = { targetIndex: 0, entryPrice: 100, entryPriceText: '100', market: 'Test', symbol: 'TEST', score: 80, horizon: 1, barrier: 4 };
assert.equal(
  context.resolvesPosition({...basePosition, family: 'OU', pick: 'BUBBLE OVER 4'}, {prices:[101], digits:[4], quoteTexts:['101']}).result,
  'LOSS'
);
assert.equal(
  context.resolvesPosition({...basePosition, family: 'OU', pick: 'BUBBLE UNDER 4'}, {prices:[101], digits:[4], quoteTexts:['101']}).result,
  'LOSS'
);
assert.equal(
  context.resolvesPosition({...basePosition, family: 'OU', pick: 'BUBBLE OVER 4'}, {prices:[101], digits:[5], quoteTexts:['101']}).result,
  'WIN'
);
assert.equal(
  context.resolvesPosition({...basePosition, family: 'OU', pick: 'BUBBLE UNDER 4'}, {prices:[101], digits:[3], quoteTexts:['101']}).result,
  'WIN'
);

process.stdout.write('Bubble Heatmap strategy tests passed: parity, lookback gate, strict barrier baselines, contract mapping and equality losses.\n');
