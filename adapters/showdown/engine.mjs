// Long-lived Showdown engine for gen3fuzz: one JSON object per line in, one out.
//
// Request:  {"id": any, "cmd": "run_turn", "state": <BattleState JSON>,
//            "seed": <int or Showdown seed string>, "choices": ["move 1", "move 1"]}
// Response: {"id": any, "ok": true, "state": <BattleState JSON>, "log": [...],
//            "seed": "<starting seed>", "ended": bool, "winner": "p1"|"p2"|""|null}
//           {"id": any, "ok": false, "error": "..."}
// {"cmd": "version"} answers with the pinned pokemon-showdown version.
//
// Scripted mode: add "script": [{"label": "accuracy", "raw": 50154,
// "battler": 0, "move": "tackle"}, ...] (battler and move optional) (the
// game's battle draws, gen3fuzz/rngevents.py). Every draw Showdown makes
// during the turn is labelled from its call site (see classify) and, when
// the script still holds an unused event with that label, answered from the
// game's raw 16-bit value the way the game's code reads it; otherwise the
// seeded PRNG answers. The response then carries "draws": Showdown's own
// ordered draws [{label, call, args, result, scripted, index}].
//
// BattleState uses the game's constant names (gen3fuzz/state.py); names are
// mapped through gen3fuzz/data/showdown_ids.json. The team is built with the
// exact level, IVs, EVs and nature, then HP, status, boosts, stats and PP are
// written straight onto the sim's Pokemon objects so they match the case
// even where the stat formula or the team builder would round differently.
//
// Run from the repo root: node adapters/showdown/engine.mjs
import ps from 'pokemon-showdown';
import fs from 'fs';
import path from 'path';
import readline from 'readline';
import {fileURLToPath} from 'url';

const {Battle, Dex} = ps;
const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..');
const ids = JSON.parse(fs.readFileSync(path.join(root, 'gen3fuzz/data/showdown_ids.json')));
const version = JSON.parse(fs.readFileSync(path.join(here, 'node_modules/pokemon-showdown/package.json'))).version;
const dex = Dex.mod('gen3');
const FORMAT = 'gen3customgame';
const game = JSON.parse(fs.readFileSync(path.join(root, 'gen3fuzz/data/game_constants.json')));

// Showdown field/side ids -> the game's gBattleWeather / gSideStatuses bits.
// Weather set by a move is the game's TEMPORARY kind.
const WEATHER_BITS = {
  raindance: game.weather.RAIN_TEMPORARY,
  sandstorm: game.weather.SANDSTORM_TEMPORARY,
  sunnyday: game.weather.SUN_TEMPORARY,
  hail: game.weather.HAIL_TEMPORARY,
};
const SIDE_BITS = {
  reflect: game.side_status.REFLECT,
  lightscreen: game.side_status.LIGHTSCREEN,
  spikes: game.side_status.SPIKES,
  safeguard: game.side_status.SAFEGUARD,
  mist: game.side_status.MIST,
};
// status2 bits we can carry into Showdown as volatiles. Any other set bit is
// refused rather than silently dropped.
const STATUS2_VOLATILES = {[game.status2.FOCUS_ENERGY]: 'focusenergy'};

const reverse = {};
for (const table of ['species', 'moves', 'items', 'abilities']) {
  reverse[table] = Object.fromEntries(Object.entries(ids[table]).map(([k, v]) => [v, k]));
}

// Nature index = personality % 25, in the game's order.
const NATURES = [
  'Hardy', 'Lonely', 'Brave', 'Adamant', 'Naughty', 'Bold', 'Docile', 'Relaxed', 'Impish', 'Lax',
  'Timid', 'Hasty', 'Serious', 'Jolly', 'Naive', 'Modest', 'Mild', 'Quiet', 'Bashful', 'Rash',
  'Calm', 'Gentle', 'Sassy', 'Careful', 'Quirky',
];
// state.py order: hp, atk, def, spe, spa, spd (the game's order).
const STAT_KEYS = ['hp', 'atk', 'def', 'spe', 'spa', 'spd'];
const BOOST_KEYS = {atk: 'atk', def: 'def', spe: 'spe', spa: 'spa', spd: 'spd', acc: 'accuracy', eva: 'evasion'};
const STATUS = {SLP: 'slp', PSN: 'psn', BRN: 'brn', FRZ: 'frz', PAR: 'par', TOX: 'tox'};
const STATUS_BACK = Object.fromEntries(Object.entries(STATUS).map(([k, v]) => [v, k]));

function sdId(table, name) {
  const id = ids[table][name];
  if (!id) throw new Error(`no Showdown id for ${table}.${name}`);
  return id;
}

function gender(speciesId, personality) {
  const species = dex.species.get(speciesId);
  if (species.gender) return species.gender; // fixed: M, F or N
  // Gen 3: female when the low personality byte is below the species threshold.
  const threshold = Math.round(species.genderRatio.F * 256) - 1;
  return (personality & 0xff) < threshold ? 'F' : 'M';
}

function toSet(mon) {
  const species = sdId('species', mon.species);
  const statsObj = arr => Object.fromEntries(STAT_KEYS.map((k, i) => [k, arr[i]]));
  return {
    name: species,
    species,
    item: mon.item === 'NONE' ? '' : sdId('items', mon.item),
    ability: sdId('abilities', mon.ability),
    moves: mon.moves.map(m => sdId('moves', m.move)),
    nature: NATURES[(mon.personality >>> 0) % 25],
    gender: gender(species, mon.personality >>> 0),
    ivs: statsObj(mon.ivs),
    evs: statsObj(mon.evs),
    level: mon.level,
    happiness: mon.friendship,
  };
}

function maxPP(slot) {
  const base = dex.moves.get(sdId('moves', slot.move)).pp;
  return base + Math.floor(base * 20 * (slot.pp_ups ?? 0) / 100);
}

function applyOverrides(pokemon, mon) {
  // The case's mons are already on the field: undo what their switch-in did
  // in Showdown (Trace copying an ability, Intimidate's drop is reset below
  // with the boosts; weather from Drizzle etc. is cleared in runTurn).
  const ability = sdId('abilities', mon.ability);
  pokemon.baseAbility = pokemon.ability = ability;
  pokemon.abilityState = {id: ability, target: pokemon};
  pokemon.maxhp = mon.max_hp;
  pokemon.baseMaxhp = mon.max_hp;
  pokemon.hp = mon.hp;
  for (const k of ['atk', 'def', 'spa', 'spd', 'spe']) {
    pokemon.storedStats[k] = mon.stats[k];
    pokemon.baseStoredStats[k] = mon.stats[k];
  }
  for (const [ours, theirs] of Object.entries(BOOST_KEYS)) pokemon.boosts[theirs] = mon.stages[ours];
  // A switch-in ability can also have used up the item (Intimidate's drop
  // eats a White Herb): put the case's item back.
  const item = mon.item === 'NONE' ? '' : sdId('items', mon.item);
  pokemon.item = item;
  pokemon.itemState = {id: item, target: pokemon};
  pokemon.lastItem = '';
  pokemon.usedItemThisTurn = false;
  mon.moves.forEach((slot, i) => {
    for (const ms of [pokemon.moveSlots[i], pokemon.baseMoveSlots[i]]) {
      if (!ms) continue;
      ms.pp = slot.pp;
      // Showdown's sets carry 3 PP Ups; the game's max PP is
      // CalculatePPWithBonus: base + base * 20 * ppUps / 100.
      ms.maxpp = maxPP(slot);
    }
  });
  let rest = mon.status2 >>> 0;
  for (const [bit, volatile] of Object.entries(STATUS2_VOLATILES)) {
    if (rest & Number(bit)) {
      pokemon.addVolatile(volatile);
      rest &= ~Number(bit);
    }
  }
  if (rest) throw new Error(`status2 bits ${rest.toString(16)} not supported by the Showdown adapter`);
  if (mon.status3) throw new Error('status3 not supported by the Showdown adapter');
  const kind = mon.status.kind;
  pokemon.status = kind ? STATUS[kind] : '';
  pokemon.statusState = {id: pokemon.status, target: pokemon};
  if (kind === 'SLP') {
    // Game: turns left. Showdown: startTime/time count down the same way.
    pokemon.statusState.startTime = mon.status.counter;
    pokemon.statusState.time = mon.status.counter;
  } else if (kind === 'TOX') {
    pokemon.statusState.stage = mon.status.counter;
  }
}

function readMon(pokemon, before) {
  const t = reverse;
  return {
    ...before,
    species: t.species[pokemon.species.id] ?? before.species,
    moves: pokemon.moveSlots.map((ms, i) => ({
      move: t.moves[ms.id] ?? ms.id,
      pp: ms.pp,
      pp_ups: before.moves[i]?.pp_ups ?? 0,
    })),
    hp: pokemon.hp,
    max_hp: pokemon.maxhp,
    stats: {...pokemon.storedStats},
    ability: t.abilities[pokemon.ability] ?? pokemon.ability,
    item: pokemon.item ? (t.items[pokemon.item] ?? pokemon.item) : 'NONE',
    status: {
      kind: pokemon.status ? STATUS_BACK[pokemon.status] : null,
      counter: pokemon.status === 'slp' ? (pokemon.statusState.time ?? 0)
        : pokemon.status === 'tox' ? (pokemon.statusState.stage ?? 0) : 0,
    },
    // Volatiles are not mapped back; status2 keeps its injected value.
    stages: Object.fromEntries(Object.entries(BOOST_KEYS).map(([ours, theirs]) => [ours, pokemon.boosts[theirs]])),
  };
}

function seedString(seed) {
  if (typeof seed === 'string') return seed;
  if (Number.isInteger(seed) && seed >= 0) return `sodium,${seed.toString(16).padStart(32, '0')}`;
  throw new Error(`bad seed ${seed}`);
}

function runTurn({state, seed, choices, script, quick_claw_roll: quickClaw}) {
  if (state.format !== 'singles') throw new Error('only singles');
  if (state.weather || state.sides.some(s => s.side_status)) {
    throw new Error('preset weather and side statuses are not supported yet');
  }
  const battle = new Battle({formatid: FORMAT, seed: seedString(seed)});
  const sides = ['p1', 'p2'];
  state.sides.forEach((side, i) => {
    const team = side.party.map(toSet);
    battle.setPlayer(sides[i], {name: sides[i], team});
  });
  // Both active mons are now on the field; make them exactly the case.
  state.sides.forEach((side, i) => {
    const active = battle.sides[i].active[0];
    applyOverrides(active, side.party[side.active[0]]);
  });
  if (battle.field.weather) battle.field.clearWeather();
  for (const side of battle.sides) {
    for (const id of Object.keys(side.sideConditions)) side.removeSideCondition(id);
  }
  const startLog = battle.log.length;
  let scripted = null;
  if (script) battle.prng = scripted = new ScriptedPRNG(battle.prng, battle, script);
  // This turn's Quick Claw roll was made at the end of the previous turn (the
  // game's gRandomTurnNumber); the caller sets both.
  if (quickClaw != null) battle.quickClawRoll = !!quickClaw;
  battle.makeChoices(choices[0], choices[1]);
  const after = state.sides.map((side, i) => ({
    ...side,
    side_status: Object.keys(battle.sides[i].sideConditions)
      .reduce((bits, id) => bits | (SIDE_BITS[id] ?? 0), 0),
    party: side.party.map((mon, j) => (j === side.active[0] ? readMon(battle.sides[i].active[0], mon) : mon)),
  }));
  return {
    state: {...state, sides: after, weather: WEATHER_BITS[battle.field.weather] ?? 0},
    // Drop the wall-clock timestamp line so logs replay identically.
    log: battle.log.slice(startLog).filter(l => !l.startsWith('|t:|')),
    seed: battle.prngSeed ?? scripted?.base.startingSeed ?? null,
    ended: battle.ended,
    winner: battle.ended ? battle.winner : null,
    ...(scripted ? {draws: scripted.draws, unused: scripted.script.filter(e => !e.used && !REUSABLE_LABELS.has(e.label)).map(e => e.label)} : {}),
  };
}

// Game move names -> whether Showdown's gen 3 move rolls a secondary chance.
function moveInfo(names) {
  return Object.fromEntries(names.map(name => {
    const move = dex.moves.get(sdId('moves', name));
    return [name, {secondary: !!(move.secondary || move.secondaries)}];
  }));
}

// -- scripted PRNG ---------------------------------------------------------

// Event-handler effects whose draws have a game counterpart: (effect id,
// event id) -> label. Everything else is classified from the JS stack.
const EFFECT_LABELS = {
  'par/BeforeMove': 'full_para',
  'confusion/BeforeMove': 'confusion_self_hit',
  'attract/BeforeMove': 'attract_immobile',
  'frz/BeforeMove': 'thaw',
  'slp/Start': 'sleep_turns',
  'confusion/Start': 'confusion_turns',
  'partiallytrapped/Duration': 'wrap_turns',
  'static/DamagingHit': 'static',
  'flamebody/DamagingHit': 'flame_body',
  'poisonpoint/DamagingHit': 'poison_point',
  'cutecharm/DamagingHit': 'cute_charm',
  'effectspore/DamagingHit': 'effect_spore',
  'shedskin/Residual': 'shed_skin',
  'focusband/Damage': 'focus_band',
  'quickclaw/FractionalPriority': 'quick_claw',
};

// durationCallback runs outside any event, so battle.effect does not name the
// condition: record which volatile or status is being added. (Conditions are
// frozen, so the callbacks themselves cannot be wrapped.)
let durationOf = null;
const DURATION_LABELS = {partiallytrapped: 'wrap_turns', encore: 'encore_turns', disable: 'disable_turns'};
for (const method of ['addVolatile', 'setStatus']) {
  const inner = ps.Pokemon?.prototype?.[method] ?? null;
  if (!inner) continue;
  ps.Pokemon.prototype[method] = function (status, ...rest) {
    const prev = durationOf;
    durationOf = typeof status === 'string' ? status : status?.id;
    try { return inner.call(this, status, ...rest); } finally { durationOf = prev; }
  };
}

// Draws with no game counterpart whose result does not matter: answered by
// the seeded PRNG and left out of the comparison.
//  self_drop: battle-actions selfDrops rolls random(100) for a move's `self`
//    boosts (Overheat, Superpower) even with no chance; the game applies
//    them with no draw.
//  tie_other: speedSort ties outside the turn order and the residual order
//    (eachEvent('Update'), event handlers); the game orders those by battler
//    or by the turn order, with no draw.
const NOOP_LABELS = new Set(['self_drop', 'tie_other']);

// Speed ties. The game draws "Random() & 1" in GetWhoStrikesFirst twice per
// turn: once for the action order (SetActionsAndBattlersTurnOrder) and once
// more for the end-of-turn order (DoFieldEndTurnEffects, ENDTURN_ORDER), and
// swaps the pair when the bit is set. Showdown shuffles every tied group of
// a speedSort: the queue sort maps to turn_order, each Residual group to
// endturn_order. One game decision orders all of Showdown's residual groups,
// so endturn_order entries are reused rather than consumed.
const REUSABLE_LABELS = new Set(['endturn_order']);
const ORDER_LABELS = new Set(['turn_order', 'endturn_order']);
// Side index of a queue action or an event handler, when it has one.
const sideOf = x => (x?.pokemon ?? x?.effectHolder ?? x?.target)?.side?.n ?? x?.side?.n ?? null;

function stackNames() {
  const old = Error.stackTraceLimit;
  Error.stackTraceLimit = 40;
  const stack = new Error().stack;
  Error.stackTraceLimit = old;
  return stack.split('\n').slice(1).map(l => (l.match(/at (?:[\w$]+\.)*([\w$<>]+) /) || [])[1] || '');
}

const secondaryDraws = new WeakMap();

function classify(battle, call) {
  const names = stackNames();
  const has = n => names.includes(n);
  if (call === 'shuffle' && has('speedSort')) {
    const sorter = names[names.indexOf('speedSort') + 1];
    if (sorter === 'sort') return 'turn_order'; // BattleQueue.sort
    if (sorter === 'fieldEvent') return 'endturn_order'; // Residual
    return 'tie_other';
  }
  if (has('endTurn') && call === 'randomChance') return 'turn_number'; // gen 3 quickClawRoll
  if (has('randomizer')) return 'damage_roll';
  if (call === 'sample' && has('tryMoveHit')) return 'multihit'; // mods/gen3/scripts.js
  const key = `${battle.effect?.id}/${battle.event?.id}`;
  if (EFFECT_LABELS[key]) return EFFECT_LABELS[key];
  if (durationOf && has('durationCallback')) return DURATION_LABELS[durationOf] ?? `duration:${durationOf}`;

  if (has('selfDrops') && !has('secondaries')) return 'self_drop';
  if (has('secondaries')) {
    // secondaries() draws random(100) once per entry, in order. Gen 3 King's
    // Rock (mods/gen3/items.js) appends {chance: 10, volatileStatus: 'flinch'}
    // after the move's own entries; the game rolls it in ItemBattleEffects.
    const move = battle.activeMove;
    if (move?.secondaries?.length) {
      const own = dex.moves.get(move.id).secondaries?.length || 0;
      const seen = secondaryDraws.get(move) || 0;
      secondaryDraws.set(move, seen + 1);
      if (seen % move.secondaries.length >= own) return 'kings_rock';
    }
    return 'effect_chance';
  }
  if (has('getDamage') && call === 'randomChance') return 'crit';
  if ((has('tryMoveHit') || has('hitStepAccuracy')) && call === 'randomChance') return 'accuracy';
  const top = names.find(n => !['stackNames', 'classify', 'draw', 'random', 'randomChance',
    'sample', 'shuffle', 'Error'].includes(n));
  return `unknown:${key}:${top}`;
}

// How the game reads its raw value for each label, as Showdown's answer.
// Generic rules: random(n) -> raw % n, random(m, n) -> m + raw % (n - m),
// randomChance(n, d) -> raw % d < n. These match the game where it draws
// "Random() % d" (accuracy roll, damage roll, crit, para, thaw, 1/3
// abilities, effect chance, turn counts: & 3 == % 4).
const ANSWER_OVERRIDES = {
  // AtkCanceler_UnableToUseMove: "if (Random() & 1)" lets the move go ahead.
  // Showdown's randomChance(1, 2) means "acts" for confusion (gen4 mod
  // conditions.js) but "immobilized" for Attract (moves.js attract.onBeforeMove).
  confusion_self_hit: (raw, call) => call === 'randomChance' ? (raw & 1) === 1 : null,
  attract_immobile: (raw, call) => call === 'randomChance' ? (raw & 1) === 0 : null,
  // Shed Skin: the game cures on Random() % 3 == 0; Showdown asks randomChance(33, 100).
  shed_skin: (raw, call) => call === 'randomChance' ? raw % 3 === 0 : null,
  // GetWhoStrikesFirst: gRandomTurnNumber < 0xFFFF * 20 / 100 (Quick Claw's param).
  turn_number: (raw, call, args) => call === 'randomChance'
    ? raw < Math.floor(0xFFFF * Math.round(100 * args[0] / args[1]) / 100) : null,
  // Cmd_setmultihitcounter: the game's two draws are merged into the hit
  // count (rngevents.merge_multihit); Showdown samples [2,2,2,3,3,3,4,5].
  multihit: (raw, call) => call === 'sample' ? raw : null,
  // Focus Band: Random() % 100 < 10; Showdown asks randomChance(1, 10).
  focus_band: (raw, call, args) => call === 'randomChance' ? raw % 100 < 100 * args[0] / args[1] : null,
};

function answer(label, raw, call, args) {
  const special = ANSWER_OVERRIDES[label];
  if (special) {
    const v = special(raw, call, args);
    if (v !== null) return v;
  }
  if (call === 'randomChance') return raw % args[1] < args[0];
  // One step of PRNG.shuffle: the index swapped into place, from [start, end).
  // For a pair that is start + (raw & 1): swap when the game's bit is set.
  if (call === 'shuffle') return args[0] + raw % (args[1] - args[0]);
  if (call === 'random' && args[0] !== undefined) {
    if (args[1]) return args[0] + raw % (args[1] - args[0]);
    return raw % args[0];
  }
  return null; // real-valued random(), sample, shuffle: no game counterpart
}

class ScriptedPRNG {
  constructor(base, battle, script) {
    this.base = base;
    this.battle = battle;
    this.script = script.map(e => ({...e, used: false}));
    this.draws = [];
    this.startingSeed = base.startingSeed;
  }
  getSeed() { return this.base.getSeed(); }
  clone() { return this.base.clone(); }
  draw(call, args, fallback) {
    const label = classify(this.battle, call);
    // Entries may name the attacker (side index) and move; then only a draw
    // made while that side is using that move takes them, so an extra draw
    // (Showdown rolling accuracy before an immunity) cannot steal the next
    // move's event.
    const battler = this.battle.activePokemon?.side?.n ?? null;
    const move = this.battle.activeMove?.id ?? null;
    // A move bounced by Magic Coat is used by the other side in Showdown's
    // bookkeeping but by the reflector in the game's: match it by move only.
    const bounced = !!this.battle.activeMove?.hasBounced;
    const fits = e => (!e.used || REUSABLE_LABELS.has(e.label)) && e.label === label
      && (bounced || e.battler == null || battler == null || e.battler === battler)
      && (e.move == null || move == null || e.move === move);
    const index = NOOP_LABELS.has(label) ? -1 : this.script.findIndex(fits);
    let result = null;
    if (index >= 0) {
      const entry = this.script[index];
      // A known-cause re-run may force a chance draw to the game's decision.
      result = entry.force !== undefined && call === 'randomChance'
        ? entry.force : answer(label, entry.raw, call, args);
    }
    const scripted = result !== null;
    if (scripted) this.script[index].used = true;
    else result = fallback();
    this.draws.push({label, noop: NOOP_LABELS.has(label), battler, move, call, args: args.filter(a => typeof a !== 'object'), result: typeof result === "object" || result === undefined ? null : result,
      scripted, index: scripted ? index : null});
    return result;
  }
  random(from, to) { return this.draw('random', [from, to].filter(a => a !== undefined), () => this.base.random(from, to)); }
  randomChance(n, d) { return this.draw('randomChance', [n, d], () => this.base.randomChance(n, d)); }
  sample(items) { return this.draw('sample', [items.length], () => this.base.sample(items)); }
  // PRNG.shuffle, one labelled draw per step so each can be scripted.
  shuffle(items, start = 0, end = items.length) {
    while (start < end - 1) {
      const from = start, to = end;
      let next = this.draw('shuffle', [from, to], () => this.base.random(from, to));
      const d = this.draws[this.draws.length - 1];
      if (d.scripted && ORDER_LABELS.has(d.label) && to - from === 2) {
        // The game puts the opponent (battler 1) first when its bit is set,
        // whatever order Showdown's tied pair happens to be in.
        const first = this.script[d.index].raw & 1;
        const sides = [items[from], items[from + 1]].map(sideOf);
        if (sides.includes(0) && sides.includes(1)) next = from + sides.indexOf(first);
        d.result = next;
      }
      if (next !== start) [items[start], items[next]] = [items[next], items[start]];
      start++;
    }
  }
}

const rl = readline.createInterface({input: process.stdin, terminal: false});
rl.on('line', line => {
  if (!line.trim()) return;
  let req;
  try {
    req = JSON.parse(line);
  } catch (e) {
    process.stdout.write(JSON.stringify({ok: false, error: `bad JSON: ${e.message}`}) + '\n');
    return;
  }
  let res;
  try {
    if (req.cmd === 'version') res = {ok: true, version, format: FORMAT};
    else if (req.cmd === 'run_turn') res = {ok: true, ...runTurn(req)};
    else if (req.cmd === 'move_info') res = {ok: true, moves: moveInfo(req.moves)};
    else throw new Error(`unknown cmd ${req.cmd}`);
  } catch (e) {
    res = {ok: false, error: e.stack || String(e)};
  }
  process.stdout.write(JSON.stringify({id: req.id ?? null, ...res}) + '\n');
});
