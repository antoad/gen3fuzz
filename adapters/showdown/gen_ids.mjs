// Map game constant names to Pokemon Showdown ids for Gen 3.
// Usage (from repo root): node adapters/showdown/gen_ids.mjs
// Reads gen3fuzz/data/game_constants.json, writes gen3fuzz/data/showdown_ids.json.
import ps from 'pokemon-showdown';
import fs from 'fs';
import path from 'path';
import {fileURLToPath} from 'url';

const {Dex} = ps;
const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..');
const constants = JSON.parse(fs.readFileSync(path.join(root, 'gen3fuzz/data/game_constants.json')));
const version = JSON.parse(fs.readFileSync(path.join(here, 'node_modules/pokemon-showdown/package.json'))).version;
const dex = Dex.mod('gen3');
const toID = s => s.toLowerCase().replace(/[^a-z0-9]/g, '');

// Game names whose Showdown id is not the obvious one.
const OVERRIDES = {
  species: {
    // FireRed's Deoxys is the Attack Forme (LeafGreen: Defense, Emerald: Speed).
    DEOXYS: 'deoxysattack',
    UNOWN_EMARK: 'unownexclamation',
    UNOWN_QMARK: 'unownquestion',
  },
  moves: {SMELLING_SALT: 'smellingsalts'},
  items: {},
  abilities: {},
};

// Placeholder slots and things that cannot appear in battle; not errors.
const EXPECTED_UNMAPPED = {
  species: n => n.startsWith('OLD_UNOWN_'),
  moves: () => false,
  // Most items have no battle effect and are absent from Showdown's battle dex.
  items: () => true,
  // Cacophony exists in the game's table but no species has it.
  abilities: n => n === 'CACOPHONY',
};

const lookups = {
  species: x => dex.species.get(x),
  moves: x => dex.moves.get(x),
  items: x => dex.items.get(x),
  abilities: x => dex.abilities.get(x),
};

const out = {_showdown_version: version, _format: 'gen3'};
const problems = [];
for (const [table, get] of Object.entries(lookups)) {
  const mapped = {};
  const unmapped = [];
  for (const [name, value] of Object.entries(constants[table])) {
    if (name === 'NONE') continue;
    const sdId = OVERRIDES[table][name] ?? toID(name);
    const entry = get(sdId);
    if (!entry.exists || entry.gen > 3) {
      if (!EXPECTED_UNMAPPED[table](name)) problems.push(`${table}.${name}`);
      unmapped.push(name);
      continue;
    }
    // Move numbering is shared between the games and Showdown. Ability numbering
    // is too, except the game keeps unused Cacophony at 76, so Air Lock is 77 in
    // game and 76 in Showdown.
    const expectedNum = table === 'abilities' && value > 76 ? value - 1 : value;
    if ((table === 'moves' || table === 'abilities') && entry.num !== expectedNum) {
      problems.push(`${table}.${name}: game ${value}, showdown num ${entry.num}`);
    }
    mapped[name] = entry.id;
  }
  out[table] = mapped;
  out[`_unmapped_${table}`] = unmapped;
}

if (problems.length) {
  console.error('unexpected mapping problems:\n  ' + problems.join('\n  '));
  process.exit(1);
}
const dest = path.join(root, 'gen3fuzz/data/showdown_ids.json');
fs.writeFileSync(dest, JSON.stringify(out, null, 1) + '\n');
console.log(`wrote ${dest}: ` + Object.keys(lookups).map(t => `${t}=${Object.keys(out[t]).length}`).join(', '));
