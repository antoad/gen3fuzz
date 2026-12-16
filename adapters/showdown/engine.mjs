// Long-lived Showdown engine for gen3fuzz: one JSON object per line in, one out.
//
// Request:  {"id": any, "cmd": "run_turn", "state": <BattleState JSON>,
//            "seed": <int or Showdown seed string>, "choices": ["move 1", "move 1"]}
// Response: {"id": any, "ok": true, "state": <BattleState JSON>, "log": [...],
//            "seed": "<starting seed>", "ended": bool, "winner": "p1"|"p2"|""|null}
//           {"id": any, "ok": false, "error": "..."}
// {"cmd": "version"} answers with the pinned pokemon-showdown version.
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

function applyOverrides(pokemon, mon) {
  pokemon.maxhp = mon.max_hp;
  pokemon.baseMaxhp = mon.max_hp;
  pokemon.hp = mon.hp;
  for (const k of ['atk', 'def', 'spa', 'spd', 'spe']) {
    pokemon.storedStats[k] = mon.stats[k];
    pokemon.baseStoredStats[k] = mon.stats[k];
  }
  for (const [ours, theirs] of Object.entries(BOOST_KEYS)) pokemon.boosts[theirs] = mon.stages[ours];
  mon.moves.forEach((slot, i) => {
    for (const ms of [pokemon.moveSlots[i], pokemon.baseMoveSlots[i]]) {
      if (!ms) continue;
      ms.pp = slot.pp;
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

function runTurn({state, seed, choices}) {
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
  const startLog = battle.log.length;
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
    seed: battle.prngSeed ?? null,
    ended: battle.ended,
    winner: battle.ended ? battle.winner : null,
  };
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
    else throw new Error(`unknown cmd ${req.cmd}`);
  } catch (e) {
    res = {ok: false, error: e.stack || String(e)};
  }
  process.stdout.write(JSON.stringify({id: req.id ?? null, ...res}) + '\n');
});
