
Gen3fuzz is a project that uses the open source Pokemon Showdown battle simulator alongside a real emulation of Pokemon Emerald (generation 3) to test the accuracy of mechanics of the battle simulator. The goal is to find edge cases and situations that very rarely come up in real pokemon battles (weird combinations of moves, statuses, and ability interactions) to see if any innaccuracies exist in the battle simulator.

This document is not complete and may be modified or amended if it is beneficial.

# General Overview

This overview is a _plan_ of future implementation. It may depend on features in the _working_ section to be completed in order to work correctly.

The general strategy of running this program at a high level looks like this:

* Decide an "interesting" test case using one of several strategies. This test case is a "battle state" that should include current pokemon statuses of both sides, together with a "battle action" that includes the choices of both sides such as move choices or switching.
  - Ideally, the "interesting" test case should be one where many things are supposed to happen, by some metric.
* Construct the test case in the simulator to determine what _should_ happen. This result is a range of outcomes (most commonly, a damage range, but also potentially a list of things that might happen given paralysis, move accuracy, etc.)
  - This range of outcomes is a set of disjoint "outcome"s that each consist of "battle state"s
* Load a "golden savestate" in the emulator, which is a set battle savestate.
* Convert the test case starting "battle state" into the byte values that should go into each location in memory in the "golden savestate"
* Load the emulator at the golden savestate, modify the values in memory according to this test case, and run the emulator until a predicate "turn over" is true of memory in the emulator.
* Repeat this last step a configurable number of times, collecting the data values in memory that correspond to the ending "battle state".
* Convert these memory values into "battle state"s.
* Check the consistency of these "battle state"s against the earlier simulated outcomes, checking statistics on them (do they fall into the appropriate buckets the appropriate number of times)

# Architecture

This architecture is not necessarily realized yet. See the _working_ section for more information.

The bulk of the code here is written in Python. The python code reaches into any C code necessary in mGBA via FFI, to avoid (to the extent is possible) any modifications of the C code. For more information, see the _dependencies_ section.

Memory addresses and game constants come from the pret/pokeemerald decompilation (https://github.com/pret/pokeemerald), pinned in `gen3fuzz/decomp.py`. Never hard-code an address: load it with `gen3fuzz.symbols.Symbols` (e.g. `sym.gBattleMons.address`). The target ROM is Pokémon Emerald (USA) (`emerald`, symbol table `pokeemerald.sym`, sha1 f3ae0881...). `gen3fuzz.rom.require_revision` checks a ROM's hash before use.

ROMs, saves and savestates are never committed. They live in the gitignored `local/` folder on the machine that runs the emulator: the Emerald ROM and `golden.ss0` in `local/emerald/` (`decomp.rom_path()`, `decomp.golden_path()`). Tests that need them are marked `@pytest.mark.rom`; CI runs `pytest -m "not rom"`.

## Layout

* `gen3fuzz/decomp.py` pinned decomp commits; `tools/fetch_decomp.py` downloads the files into `third_party/decomp/` (gitignored).
* `gen3fuzz/symbols.py` .sym loader, name lookup and address-to-function lookup (for labelling RNG callers).
* `gen3fuzz/structs.py` byte codecs for `BattlePokemon` (`gBattleMons`) and party `Pokemon` (encrypted, checksummed). `tests/test_structs.py` compiles the decomp's own struct definitions and compares bytes.
* `gen3fuzz/ids.py` game constant tables and their Showdown ids. `gen3fuzz/data/*.json` are generated: `python tools/gen_tables.py` (from the decomp) and `node adapters/showdown/gen_ids.mjs` (from the pinned `pokemon-showdown` npm package). Do not edit them by hand. Gen 3 species indices differ from the National Dex after Celebi, ability numbers shift by one after Cacophony, and Emerald's Deoxys is the Speed Forme. pokeemerald's `items.h` is an enum; `gen_tables.py` reads enums as well as defines.
* `gen3fuzz/state.py` engine-neutral `BattleState` and its JSON form, shared by all engines.
* `adapters/showdown/` Node side of the Showdown adapter. `engine.mjs` is a long-lived process answering JSON lines: it builds a `gen3customgame` battle from a `BattleState` (exact level, IVs, EVs, nature from personality), then writes HP, max HP, stats, boosts, status and PP onto the sim's Pokemon, seeds the PRNG, runs one turn and returns the end state and protocol log. `gen3fuzz/showdown.py` (`ShowdownEngine`) drives it from Python. Preset weather, side statuses, status3 and status2 bits other than Focus Energy are refused rather than dropped.
* `gen3fuzz/cases/m1.py` hand-picked one-turn cases (one move per side). `tools/compare_m1.py` runs each in the game and in Showdown and compares end-state distributions (joint bucket plus each field, chi-square via `gen3fuzz/stats.py`, exact test for values seen in one engine only).
* `gen3fuzz/rngevents.py` every `Random()` call site in the battle files (74 in rev0, matched to the ROM by scanning for Thumb BLs) with its label (accuracy, crit, damage_roll, effect_chance, full_para...), battler and how the game reads the value. `EventMapper` turns a trace into events and `normalize` applies the documented game/Showdown asymmetries (table in its docstring). `engine.mjs` takes these events as `script`: it labels each Showdown draw from `battle.effect`/`battle.event` and the JS stack and answers it with the game's raw value. `tools/exact_m1.py` compares the M1 cases seed by seed (label sequences and end states).
* `gen3fuzz/fuzz/` coverage-guided fuzzing (M3). `gamedata.py` reads species, move and item tables from the ROM; `mutate.py` generates and mutates one-move singles states that both engines can represent (player at level 100 so a KO gives no EXP prompt, stats from the Gen 3 formula, a `speed_tie` mutation that ties the two speeds, moves whose draws are not exact yet excluded); `diff.py` `Runner` runs one case and seed in both engines (outcomes ok / mismatch / draw_diff / known / skip, with re-runs and attributions for the known differences below); `loop.py` keeps the corpus, coverage (battle script commands and their pairs from `emu/coverage.py`, RNG labels, Showdown message kinds), dedupes and shrinks findings. `tools/fuzz.py --workers N --minutes M` runs it in parallel and writes `findings/` (gitignored) with `report.json`.
* `gen3fuzz/emu/` mGBA driven through a flat C shim (`shim.c`/`shim.h`) compiled with cffi against a static libmgba (`_build.py`, `MGBA_DIR`). `core.Emulator` loads ROMs and savestates, runs frames and reads/writes memory; `savestate.py` unpacks the frontend's PNG-wrapped `.ss0` files. Build steps for Linux (`tools/setup_linux.sh`) and Windows in `docs/emulator.md`. Execution breakpoints use mGBA's ARM debugger through a minimal custom `mDebugger` (no CLI debugger): `Emulator.set_breakpoint(addr, handler)` calls the handler before the instruction runs; with none set frames run at full speed, with any set the CPU single-steps (about 1.5x slower per battle turn). `rngtrace.RngTracer` breaks on `Random` and records each call's caller (from LR), frame and RNG state. The shim includes `<mgba/flags.h>` first so `struct mCore` matches the library's layout. `coverage.ScriptCoverage` breaks on the five battle-script dispatch sites and records each executed `Cmd_*`. `battle.GameTurn` runs one singles turn from a golden savestate: `inject` a `BattleState` (gBattleMons plus party slot 0, side statuses, weather; the opponent is sent back to choose again), `seed` gRngValue, `run_turn` presses A on a fixed cadence until `gBattleResults.battleTurnCounter` moves (BattleTurnPassed finished; a recharge or Ice Ball turn would otherwise run straight into the next) or a battle outcome. The player's injected mon keeps the save's own OT id and name: a foreign mon above the badge level cap disobeys.
* `tools/make_demo_state.py` turns a `docs/known_differences/` case into a standalone mGBA savestate in `local/demos/` that plays the turn hands-free (see `docs/demo_states.md`): `GameTurn.refresh_display` redraws names, sprites and healthboxes by calling the game's own functions (`Emulator.call_at`), `run_to_commit` stops once both actions are locked in, and a seed is kept only if pressing A at any cadence gives the same end state.

## Dependencies

These forks have not necessarily been completed. The plan is to use mGBA's existing Python bindings first and limit the mGBA fork to exposing debugger breakpoints and watchpoints to Python (needed to label RNG draws by caller). See the _working_ section for more information.

A local fork of the open source emulator mgba is maintained here. Changes will be made to facilitate discovery of memory locations of important variables such as Pokemon species, status, and HP values, to the extent that memory location discovery may not already exist. This fork will have a python interface exposed.

A local fork of the smogon damage calculator with a python interface exposed is kept here.

# Working

This has two sections, _planned_ and _completed_ which describe the necessary steps needed to complete the project, or ones that have been completed respectively.

As you the agent complete tasks in the _planned_ section, you can write details about what has been done in the _completed_ section

## Planned

This section is not a complete list of tasks, only including immediate tasks that are of the higher relative priority.

* M1: decode `status2`/`status3` into named volatiles in `gen3fuzz/state.py`.
* M2: label disobedience and the other `exact=False` sites so the fuzzer can include those moves.
* M3: teach `diff.Runner` the confirmed differences below as known causes (re-run Showdown with the game's rule) so fuzzing surfaces only new ones; widen the mutator to multi-move sets and switching.

## Completed

* Emerald: decomp, symbols, ROM hash, generated tables, Random() site map matched to the ROM by BL count (`TryRunFromBattle` has 2 BLs for 3 source draws, `Cmd_metronome` 1), the AI's `ChooseMoveOrAction_Singles` draw ignored, struct layout test. `KNOWN_DIFFERENCES.md` and every case in `docs/known_differences/` are replayed on Emerald.
* M0: repo skeleton. Python package, `.gitignore` for game files, pinned decomp fetch, symbol loader, generated game and Showdown id tables, `BattlePokemon` and party `Pokemon` codecs verified against the decomp's struct layout, `BattleState` model with JSON round trip, CI running the ROM-free tests and checking the generated Showdown table is current.
* M1: one-turn round trip. Static libmgba with a cffi shim (no mGBA fork yet); `GameTurn` injects a `BattleState` into the golden Emerald savestate, seeds `gRngValue` and runs one turn with fixed input; same seed replays byte-identically. `ShowdownEngine` runs the same turn in `gen3customgame`. 21 cases in `gen3fuzz/cases/m1.py` agree in distribution with Showdown (200 game / 2000 Showdown seeds each, no p < 0.001); per-seed agreement needs the forced RNG of M2.
* M2: multi-hit moves. `Cmd_setmultihitcounter`'s one or two draws are merged into a `multihit` event carrying the hit count; Showdown's gen 3 `sample([2,2,2,3,3,3,4,5])` is answered with it (same distribution).
* M2: speed ties. `GetWhoStrikesFirst`'s two draws are labelled `turn_order` and `endturn_order` by `gBattleMainFunc`; Showdown's queue-sort and Residual shuffles are answered with them (`engine.mjs`), its other speedSort ties are `tie_other` noops.
* M3: coverage-guided fuzzer (`gen3fuzz/fuzz/`, `tools/fuzz.py`). About 9 turns/s on 4 workers with the RNG tracer and script coverage on. `gRandomTurnNumber` is set from the seed in both engines. Known causes are recognised by `diff.Runner` (see `KNOWN_DIFFERENCES.md`). Fuzz output goes outside the repo (`--out`): thousands of files in the tree keep git busy.
* Confirmed game/Showdown differences (decomp vs `pokemon-showdown` gen3 mod), found by M2/M3:
  - Type effectiveness truncates after each type-table entry (`ModulateDmgByType`); Showdown multiplies once. Shows on Fighting into Steel/Psychic and Dark/Flying.
  - Twineedle rolls its poison once after the hit loop (`BattleScript_MultiHitLoop` then `seteffectwithchance`); Showdown per hit.
  - Shed Skin cures on `Random() % 3 == 0`; Showdown `randomChance(33, 100)`.
  - Accuracy stages use the truncated `sAccuracyStageRatios` table on the net stage; Showdown uses exact thirds applied separately.
  - Revenge, Facade, SmellingSalt (and other `sDMG_MULTIPLIER` users) double the finished base damage in `Cmd_damagecalc`; Showdown doubles base power.
  - Thick Fat halves the attacker's Sp. Atk with truncation (`CalculateBaseDamage`); Showdown's gen4 mod (inherited by gen3) halves base power.
  - End-of-turn effects run in this turn's action order (`DoBattlerEndTurnEffects` over `gBattlerByTurnOrder`, so a priority move changes it); Showdown sorts residuals by speed.
  - Dream Eater on an awake target: the game fails before the accuracy roll, Showdown rolls accuracy first (RNG only).
  - Paralysis and Macho Brace speed truncate in `GetWhoStrikesFirst`; Showdown's chained modifiers round (103 paralyzed: 25 vs 26).
  - Type-boost items (Black Belt...) truncate `stat * 110 / 100`; Showdown's `chainModify(1.1)` rounds.
  - A flinched Focus Punch uses no PP in the game; Showdown's focuspunch volatile blocks flinch, so it loses focus and spends PP.
  - Shell Bell heals from damage dealt to a Substitute in the game, not in Showdown.
  - Jump Kick / High Jump Kick crash damage never crits in the game; Showdown's onMoveFail getDamage can crit.
  - A pinch stat berry (Liechi, Ganlon, Salac, Petaya, Apicot) is not eaten while its stat is at +6 in the game (`TRY_EAT_STAT_UP_BERRY`); Showdown eats it anyway.
  - Focus Band, once activated, holds for every later hit of a multi-hit move (focusBanded lasts the action); Showdown re-rolls per hit.
  - King's Rock rolls once more after a multi-hit move (BattleScript_MultiHitEnd's moveendfrom).
  - A move bounced by Magic Coat rolls accuracy once in the game (reflected before accuracycheck); Showdown rolls the user's accuracy, then the bounced move's again.
  - On a speed tie, end-of-turn effects run per battler in the game but per effect in Showdown (all poison before any trapping damage).
  - A Lansat Berry is not eaten while its holder already has Focus Energy (HOLD_EFFECT_CRITICAL_UP checks STATUS2_FOCUS_ENERGY); Showdown eats it anyway.
  - A failed Counter or Mirror Coat ignores the foe's Pressure (ppNotAffectedByPressure), spending 1 PP; Showdown spends 2.
  - Pressure and non-damaging moves: `MOVE_TARGET_USER` moves (weather, Water Sport) lose no extra PP in the game, Imprison, non-Ghost Curse and a Magic Coat bounce do; Showdown the other way round.
  - Destiny Bond never takes down a multi-hit attacker (`movevaluescleanup` clears HITMARKER_DESTINYBOND before each hit).
  - A missed Spit Up uses 2 PP (`ppreduce` before `accuracycheck` and again on the miss path).
  - Sketch fails after the target used Mimic, Transform or Sketch (last move recorded as MOVE_UNAVAILABLE); Showdown copies it.
  - Shell Bell heals after each hit of a multi-hit move, each rounded down, at least 1; Showdown once from the total.
  - A Focus Punch user held at 1 HP by Focus Band took 0 HP and keeps its focus (`jumpifnodamage` reads gHpDealt).
  - Draining a Substitute heals `damage / 2` rounded down; Showdown `Math.ceil`.
  - RNG only: no crit draw against Shell Armor / Battle Armor, and status moves check status, type and ability before `accuracycheck`; Showdown draws both.
* Showdown adapter: each move's max PP is the game's (`pp_ups`; Showdown's sets carry 3 PP Ups), and the case's items are put back after setup (a switch-in Intimidate could eat a White Herb).
* Found by the first 18-hour Linux run (27k turns, 1 worker), now `KNOWN_DIFFERENCES.md` 31-32:
  - Rage into a target it cannot affect (a Ghost) still sets rage: `setmoveeffect MOVE_EFFECT_RAGE` runs before `typecalc`; Showdown sets the volatile only on a hit.
  - Choice Band, Thick Club, Light Ball and Deep Sea Tooth multiply the raw stat before the stat stage (`CalculateBaseDamage`); Showdown applies the boost, then the item.
  - `diff.Runner` also attributes a formula cause whose small gap decides a faint, residual order that decides who faints first (with battle-end residual), HP gaps carried over by Endeavor or Pain Split, and uses Hidden Power's IV type.
* Future Sight and Doom Desire are left out of fuzzing: Showdown keeps the attack as a slot condition the adapter does not read and draws a damage roll the game does not.
