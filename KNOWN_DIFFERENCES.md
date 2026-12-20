# Known differences: Pokémon Emerald (USA) vs Pokémon Showdown `gen3`

These are differences the fuzzer found and that were then checked in both sources. The game side is the pret/pokeemerald decompilation pinned in `gen3fuzz/decomp.py`; file names below are pokeemerald's. The Showdown side is the `pokemon-showdown` npm package pinned in `adapters/showdown`. Each difference has a one-turn case in `docs/known_differences/`, and every example below is that case replayed on Emerald.

## Reproducing

You need the setup from `docs/emulator.md`:

- the built emulator shim;
- `local/emerald/` holding the Emerald ROM and the golden savestate `golden.ss0`;
- Node, for the Showdown adapter.

Then run:

```
python tools/replay.py docs/known_differences/<name>.json
```

Each case file holds a `BattleState` (player = side 0, opponent = side 1, one move each), the `choices`, and a `seed`.

**How a replay works.**

- The seed is the turn's starting `gRngValue`. `gRandomTurnNumber` (the Quick Claw roll) is derived from the seed.
- The game runs the turn from the golden savestate with that state injected, and every `Random()` call is traced.
- Showdown then runs the same turn, and each of its random draws is answered with the game's value for the same event.

**What the replay prints.**

- Both draw lists and the Showdown log.
- The end-state fields that differ.
- The runner's verdict:
  - `known <cause>`: the runner recognised this difference.
  - A `~` before the cause (as in `known ~thick_fat`): the cause is inferred from a small HP gap, not proven by a re-run; see "How the fuzzer handles these" below.
  - `mismatch`: an unexplained difference.

Pass `--seed N` to try other seeds on the same state.

## The differences

| # | Case file | Game (decomp) | Showdown | Example (game vs Showdown) |
|---|---|---|---|---|
| 1 | `type_truncation` | `ModulateDmgByType` (`battle_script_commands.c`) applies each matching `gTypeEffectiveness` entry in table order, truncating `dmg * mult / 10` after each one. | One combined multiplier. | Low Kick (Fighting) into Jirachi (Steel/Psychic): Jirachi ends at 159 in the game, 158 in Showdown. Also in the `dream_eater_accuracy` case: Sky Uppercut (Fighting) into Murkrow (Dark/Flying), 136 vs 135. |
| 2 | `twineedle_single_roll` | `BattleScript_EffectTwineedle` runs `BattleScript_MultiHitLoop`, then a single `seteffectwithchance` (`data/battle_scripts_1.s`). Poison is rolled once, after both hits. | The 20% poison chance is rolled on each hit. | Effect draws 58 then 11: the game rolls once with 58, no poison; Showdown poisons Pidgey on the second hit's roll of 11, and poison takes it to 151 (176 in the game). |
| 3 | `shed_skin` | `Random() % 3 == 0` (1/3), in `AbilityBattleEffects`, `ABILITY_SHED_SKIN` (`battle_util.c`). | `randomChance(33, 100)`. | The probabilities are 33.3% vs 33%. The adapter answers with the game's rule, so the replay matches. Look at the `shed_skin` line in both draw lists. |
| 4 | `accuracy_stages` | `Cmd_accuracycheck` combines the stages into one net stage (accuracy + 6 − evasion, clamped to 0..12). It then truncates `accuracy * ratio` using `sAccuracyStageRatios`: 33, 36, 43, 50, 60, 75, 100, 133, 166, 200, 233, 266, 300 (/100). A hit needs `Random() % 100 + 1 <= threshold`. | `mods/gen3/scripts.js` applies accuracy and evasion separately with exact thirds `[1, 4/3, 5/3, 2, 7/3, 8/3, 3]` and keeps the fraction. | Rattata's Tackle (95) into Pikachu at +5 evasion: the game needs 34 or less, Showdown under 35.625, so rolls 35 and 36 miss in the game and hit in Showdown. Roll 36: Pikachu keeps 200 HP in the game, drops to 138 in Showdown. |
| 5 | `dmg_multiplier` | Revenge (`doubledamagedealtifdamaged`), Facade and SmellingSalt (`setbyte sDMG_MULTIPLIER, 2`) double the finished base damage, +2 included, in `Cmd_damagecalc`: `* gBattleScripting.dmgMultiplier`. | Doubles base power (Revenge `basePowerCallback`, Facade `onBasePower`). | Voltorb's Revenge after being hit: Snorlax 400 → 342 in the game, 346 in Showdown. Other `sDMG_MULTIPLIER` users likely differ the same way: Gust, Twister, Earthquake, Surf, Whirlpool, Stomp and Pursuit in their special cases. Not checked. |
| 6 | `thick_fat` | `CalculateBaseDamage` (`pokemon.c`) halves the attacker's Sp. Atk for Fire and Ice moves, truncating: `spAttack /= 2`. | `mods/gen4/abilities.js`, which gen3 inherits, halves base power (`onSourceBasePower`). | Golduck's Blizzard into Thick Fat Snorlax (Sp. Atk 107 → 53 vs base power 120 → 60): Snorlax ends at 376 in the game, 375 in Showdown. |
| 7 | `residual_order` | End-of-turn effects run in this turn's action order: `DoBattlerEndTurnEffects` (`battle_util.c`) walks `gBattlerByTurnOrder`, which includes move priority. | Residual effects are ordered by speed. | Faster Rattata uses Focus Punch (−3) at 99 HP with Toxic counter 8, against poisoned Meowth. The game poisons Meowth first (200 → 175), then Rattata faints. In Showdown Rattata goes first, faints, and Meowth takes nothing. |
| 8 | `battle_end_residual` | `BattleTurnPassed` (`battle_main.c`) stops the end-of-turn effects once `gBattleOutcome` is set. A weather or residual loop stops at `checkteamslost`. | Every residual handler runs, then the winner is checked. | Makuhita at 1 HP sets Sandstorm and faints to it. Pelipper takes no chip in the game (261) and 16 in Showdown (245). |
| 9 | `dream_eater_accuracy` | Dream Eater on an awake target fails before the accuracy check. | Rolls accuracy (a 100/100 roll that always passes), then fails. | This changes only the random draws, never the end state: Showdown draws one extra value. The 1 HP gap in this case file is difference 1. |
| 10 | `speed_rounding` | `GetWhoStrikesFirst` (`battle_main.c`) truncates: `speedBattler /= 2` for Macho Brace, then `/= 4` for paralysis. | Paralysis is `chainModify(0.25)` (`mods/gen4/conditions.js`, inherited by gen3) and Macho Brace `chainModify(0.5)`; the chained modifier rounds half down, so a quarter of 103 is 26. | Paralyzed Snorlax with Speed 103 is 25 in the game and 26 in Showdown. Against Meowth (26) the game lets Meowth move first and KO Snorlax, while Showdown sees a tie (seed 1: Snorlax first) and Snorlax KOs Meowth. Paralysis plus Macho Brace at 101: 12 vs 13. When the speeds come out equal, the game draws a tie and Showdown does not. |
| 11 | `residual_tie_order` | `DoBattlerEndTurnEffects` runs all of one battler's end-of-turn effects, then the other's, in the order `ENDTURN_ORDER` set (a speed tie draws `Random() & 1`). | Residuals run effect by effect: poison and partial trapping share order 10, then speed, then sub-order (poison 6, trapping 9), so on a tie every poison runs before any trapping damage. | Squirtle (122) vs badly poisoned Rattata (122, 1 HP) that used Whirlpool, end-of-turn draw "player first": the game hurts Squirtle with Whirlpool (185 HP), then Rattata faints to Toxic. In Showdown Rattata faints first, the trap ends, and Squirtle stays at 197. |
| 12 | `type_item_rounding` | `CalculateBaseDamage` (`pokemon.c`) raises Attack or Sp. Atk for a matching type-boost item (`sHoldEffectToType`: Black Belt, Charcoal...) as `stat * (100 + param) / 100`, truncating. | `mods/gen3/items.js`: `onModifyAtk` / `onModifySpA` with `chainModify(1.1)` (Sea Incense 1.05), which rounds half down. | Black Belt on Attack 106 to 109: 116 to 119 in the game, one more in Showdown. Machop's Karate Chop with Black Belt crits Snorlax: 136 HP left in the game, 131 in Showdown. |
| 13 | `focus_punch_flinch` | The flinch check in `AtkCanceler_UnableToUseMove` (`battle_util.c`) stops the move before Focus Punch's `ppreduce`, so a flinched Focus Punch uses no PP. | The `focuspunch` volatile refuses flinch (`onTryAddVolatile` in `moves.js`, no gen 3/4 override); the user then loses focus after its PP is spent. | Rattata's Headbutt flinches Machop (roll 22, under 30) before its Focus Punch: 10 PP left in the game, 9 in Showdown. |
| 14 | `shell_bell_substitute` | Shell Bell heals 1/8 of `gSpecialStatuses[target].dmg` (`ItemBattleEffects`), which `Cmd_datahpupdate`'s substitute branch sets to the damage the substitute took. | Heals `move.totalDamage / 8` (`items.js`), which does not count damage to a substitute. | Pidgey at 101/200 with Shell Bell hits Oddish's Substitute with Gust: 107 HP in the game, 101 in Showdown. |
| 15 | `crash_no_crit` | Jump Kick / High Jump Kick crash damage runs `BattleScript_MoveMissedDoDamage`: `damagecalc`, `typecalc`, `adjustnormaldamage`, `manipulatedamage DMG_RECOIL_FROM_MISS`, with no `critcalc`, so it never crits and draws no crit. | `highjumpkick.onMoveFail` (gen3 `moves.js`) calls `getDamage(source, target, move, true)`, which rolls a crit (1 in 16) and doubles the crash damage. | Machop's High Jump Kick misses Voltorb: Machop ends at 149 HP in the game, 100 in Showdown (crash damage crit). Jump Kick uses the same script. |
| 16 | `stat_berry_max_stage` | `TRY_EAT_STAT_UP_BERRY` (`battle_util.c`) eats a pinch stat berry (Liechi, Ganlon, Salac, Petaya, Apicot) only while that stat is below `MAX_STAT_STAGE`, so at +6 the berry stays. | The gen 3 berries (`onResidual` in `mods/gen3/items.js`) are eaten at the HP threshold whatever the stage; the boost then does nothing. | Rattata at +6 Sp. Atk with a Petaya Berry drops to a quarter of its HP: the game keeps the berry, Showdown eats it. |
| 17 | `focus_band_persists` | `Cmd_adjustnormaldamage` sets `gSpecialStatuses[target].focusBanded` when Focus Band activates; it is cleared only by `SpecialStatusesClear` before the next action, so the holder survives every later hit of a multi-hit move. | `focusband.onDamage` rolls again on each hit. | Groudon's Fury Attack (5 hits) into Mawile with Focus Band: the band activates on hit 3 (roll 0) and Mawile survives the rest at 1 HP, then uses Stomp; Showdown rolls again on each hit and Mawile faints on hit 4. |
| 18 | `kings_rock_multihit_extra` | After a multi-hit move, `BattleScript_MultiHitEnd`'s `moveendfrom MOVEEND_IMMUNITY_ABILITIES` runs the King's Rock check once more (each hit already ran it through `moveendto MOVEEND_NEXT_TARGET`), with `gBattleMoveDamage` still set. | One King's Rock roll per hit. | Jumpluff with King's Rock, Comet Punch (3 hits, rolls 49, 78, 38) into Smeargle: a 4th roll of 2 flinches Smeargle in the game (Jumpluff stays at 267); in Showdown Smeargle uses Sonic Boom (247). |
| 19 | `magic_coat_accuracy` | Magic Coat reflects in `attackcanceler`, before `accuracycheck` (`BattleScript_EffectPoison` etc.), so a bounced move rolls accuracy once, for the reflector. | The user's accuracy is rolled first (`hitStepAccuracy`), then `magiccoat.onTryHit` bounces the move and the bounced move rolls accuracy again: a 75% move lands 56% of the time. | Persian's Magic Coat against Pidgey's Poison Powder: the game rolls 39 (hit) and poisons Pidgey; Showdown's first roll misses and Pidgey stays healthy. |
| 20 | `lansat_focus_energy` | `ItemBattleEffects`, `case HOLD_EFFECT_CRITICAL_UP` (`battle_util.c`) eats a Lansat Berry only if the holder's `status2` lacks `STATUS2_FOCUS_ENERGY`, so a holder already pumped keeps it. | `lansatberry.onUpdate` eats it at a quarter HP whatever; the `focusenergy` volatile then fails. | Regirock with Focus Energy and a Lansat Berry drops to 52/278 from Sky Uppercut: the game keeps the berry, Showdown eats it. |
| 21 | `pressure_failed_counter` | When there is nothing to return, `Cmd_counterdamagecalculator` and `Cmd_mirrorcoatdamagecalculator` (`battle_script_commands.c`) set `gSpecialStatuses[attacker].ppNotAffectedByPressure` before jumping to `BattleScript_FailedFromAtkString`, whose `ppreduce` then takes 1 PP. | Pressure's `onDeductPP` takes one more PP whether the move fails or not. | Hoothoot's Mirror Coat (2 PP) fails against Entei (Pressure), which used Tackle: 1 PP left in the game, 0 in Showdown. |
| 22 | `pressure_imprison`, `pressure_field_move`, `pressure_curse`, `pressure_magic_coat` | Pressure's extra PP for non-damaging moves. `Cmd_ppreduce` (`battle_script_commands.c`) adds it only when `gBattlerTarget` is a foe with Pressure, so `MOVE_TARGET_USER` moves (Sunny Day, Rain Dance, Sandstorm, Hail, Water Sport) lose none. A non-Ghost Curse is `MOVE_TARGET_SELECTED`, so the foe's Pressure applies. Imprison (`PressurePPLoseOnUsingImprison`, even when it fails) and a Magic Coat that bounces a Pressure user's move (`PressurePPLose` in `Cmd_attackcanceler`) lose one more PP on their own. | PP is taken for each Pokémon in `getMoveTargets`' `pressureTargets` (gen3 `useMove`): a field move counts the foe, while Imprison, non-Ghost Curse and Magic Coat target the user and lose none. | Skarmory's Imprison (10 PP) against Raikou (Pressure): 8 left in the game, 9 in Showdown. Skarmory's Sunny Day (3 PP) against Raikou: 2 vs 1. Pidgey's Curse (8 PP) against Lugia: 6 vs 7. Venomoth's Magic Coat (3 PP) bounces Ho-Oh's Attract: 1 vs 2. |
| 23 | `destiny_bond_multihit` | `HITMARKER_DESTINYBOND` is set by `JumpIfMoveFailed`, which `accuracycheck` calls once before `BattleScript_MultiHitLoop`. The loop's `movevaluescleanup` clears it before every hit (`MoveValuesCleanUp`), so when the Destiny Bond user faints, `Cmd_tryfaintmon` finds no marker. A multi-hit move is never taken down by Destiny Bond. | Destiny Bond takes the attacker down on any faint. | Golem's Arm Thrust (2 hits) KOs Nidoran♀, which used Destiny Bond: Golem keeps 287 HP in the game; in Showdown it faints and the battle is a tie. |
| 24 | `spit_up_miss_pp` | `BattleScript_EffectSpitUp` runs `ppreduce`, then `accuracycheck`, whose miss path `BattleScript_PrintMoveMissed` runs `attackstring` and `ppreduce` again: a missed Spit Up uses 2 PP. Accuracy is rolled before the stockpile is checked. | Spit Up with nothing stockpiled fails before any accuracy roll, using 1 PP. | Grovyle's Spit Up (10 PP, nothing stockpiled) misses Aron at +2 evasion: 8 left in the game, 9 in Showdown. |
| 25 | `sketch_after_mimic` | `Cmd_mimicattackcopy`, `Cmd_transformdataexecution` and `Cmd_copymovepermanently` set `gChosenMove = MOVE_UNAVAILABLE`, which `MOVEEND_UPDATE_LAST_MOVES` stores as the user's last move, so a Sketch afterwards fails. | Sketch copies `target.lastMove` (Mimic, Transform or Sketch). | Ninjask uses Mimic, then Regirock's Sketch (1 PP) fails in the game (0 PP); in Showdown it learns Mimic with 10 PP. |
| 26 | `shell_bell_multihit` | `Cmd_datahpupdate` records `shellBellDmg` only while it is 0; `HOLD_EFFECT_SHELL_BELL` (`ItemBattleEffects`) heals `shellBellDmg / 8` (at least 1) and resets it. `moveendto MOVEEND_NEXT_TARGET` runs this after every hit, so each hit of a multi-hit move heals separately, each rounded down and at least 1. | Heals `move.totalDamage / 8` once. | Rattata at 129/200 with Shell Bell hits Charmander 4 times with Fury Swipes: 133 in the game, 134 in Showdown. |
| 27 | `focus_punch_zero_damage` | `BattleScript_EffectFocusPunch`'s `jumpifnodamage` reads `gProtectStructs[attacker].physicalDmg / specialDmg`, which come from `gHpDealt`. A user already at 1 HP that Focus Band holds there takes 0 HP, so it keeps its focus. | The user loses focus on any damaging hit. | Skarmory at 1/241 with Focus Band survives Raikou's Water Spout, then hits with Focus Punch: Raikou ends at 51 in the game, 224 in Showdown. |
| 28 | `drain_substitute_rounding` | `Cmd_negativedamage` heals `gHpDealt / 2`, rounded down, at least 1, also when the hit landed on a Substitute. | The substitute's hit handler (`mods/gen4/moves.js`, `substitute`) heals `Math.ceil(damage * drain)`. | Pidgey at 67/200 uses Absorb for 9 damage on Machop's Substitute: heals 4 in the game (71), 5 in Showdown (72). |
| 29 | `shell_armor_crit_draw` | `Cmd_critcalc` draws no `Random()` against Shell Armor or Battle Armor. | Rolls a crit (1 in 16) and then ignores it. | RNG only, like #9: Showdown draws one more value. Rattata's Tackle into Kabutops (Battle Armor). |
| 30 | `status_fails_before_accuracy` | Status-move scripts (`BattleScript_EffectSleep`, `...Poison`, `...Toxic`, `...Paralyze`, `...WillOWisp` and others) check the target's Substitute, status, type and ability before `accuracycheck`, so a move that cannot work draws no accuracy roll. | Rolls accuracy first, then fails. | RNG only, like #9 (the most common `draw_diff` in a long run). Oddish's Sleep Powder into Banette (Insomnia). |
| 31 | `rage_immune` | `BattleScript_EffectRage` (`data/battle_scripts_1.s`) runs `setmoveeffect MOVE_EFFECT_RAGE` and `seteffectprimary` right after `accuracycheck`, before `BattleScript_HitFromAtkString`'s `typecalc`. A Rage that hits a target it cannot affect (a Ghost) still sets `STATUS2_RAGE`, and a later hit that turn raises the user's Attack. Only the miss path (`BattleScript_RageMiss`) clears it. | Rage's `self: {volatileStatus: 'rage'}` (`moves.js`) applies only when the move hits, so an immune target leaves no rage. | Granbull's Rage into Banette has no effect, then Banette's Mega Drain hits Granbull (203 → 139): Granbull ends at +1 Attack in the game, +0 in Showdown. |
| 32 | `stat_item_before_stages` | `CalculateBaseDamage` (`pokemon.c`) multiplies the raw stat for Choice Band (`attack = (150 * attack) / 100`), Thick Club, Light Ball and Deep Sea Tooth, and only then applies the stat stage (`APPLY_STAT_MOD`). Hustle, Guts, Huge Power and Pure Power are applied the same way, before the stage. | `getDamage` applies the boost to the stat first, then the item's `onModifyAtk` / `onModifySpA` (`chainModify`). With a stage on the stat the results can differ. | Omastar (Attack 202, Choice Band) after Sandshrew's Tickle (-1 Attack) uses Hidden Power (Steel, 49 power): 202 → 303 → 202 in the game, 202 → 134 → 201 in Showdown; Sandshrew ends at 190 in the game, 191 in Showdown. The abilities are likely to differ the same way. Not checked. |

## How the fuzzer handles these

`gen3fuzz/fuzz/diff.py` `Runner.known_cause` handles them in three ways.

**Proven by re-run.** The runner re-runs Showdown on the same draws with the game's rule applied. It reports the cause only if the end states then agree.

- **#4 accuracy stages:** the game's threshold is computed (including Compound Eyes, Hustle and BrightPowder), and Showdown's accuracy roll is forced to the game's hit or miss.
- **#2 Twineedle:** Showdown's extra per-hit poison rolls are answered "does not fire".
- **#10 speed rounding:** Showdown is re-run with a Speed stat that gives the game's truncated speed.
- **#12 type-boost items:** Showdown is re-run without the item and with the game's truncated boosted Attack or Sp. Atk (rounding can skip the game's value: Attack 76 gives 83 in the game, Showdown gives 82 or 84).
- **#17 Focus Band:** once Showdown's band has activated on a target, its later rolls that turn are answered "activates".
- **#18 King's Rock after a multi-hit move:** re-run without the game's extra roll; if that roll flinched, the end difference is attributed (`~`).
- **#19 Magic Coat accuracy:** when Showdown's log shows Magic Coat and it made an accuracy roll the game has no counterpart for, that roll (the user's, before the bounce) is forced to hit.
- **#15 crash damage crit:** Showdown's crash-damage crit roll is answered "no crit".
- **#32 stat items before stages:** Showdown is re-run without the item and with the game's multiplied Attack or Sp. Atk, keeping the stages (also a stage set this turn by the foe moving first, as Tickle does).

**Handled in the adapter or log.**

- **Speed ties:** not a difference. The game's two tie draws (`turn_order` for the action order, `endturn_order` for the end-of-turn order) answer Showdown's tie shuffles, with the side the game put first placed first.
- **#3 Shed Skin:** the adapter (`adapters/showdown/engine.mjs`) answers Showdown's roll with the game's rule.
- **#8 battle-end residual:** recognised from the Showdown log, by residual damage after the battle was decided.
- **#16 stat berry at +6:** recognised when the only difference is a pinch stat berry the game kept, with that stat at +6, and the Showdown log shows it eaten.
- **#20 Lansat Berry:** recognised the same way: a Lansat Berry the game kept on a holder with Focus Energy, eaten in the Showdown log.
- **#21 Pressure on a failed Counter / Mirror Coat:** recognised when the only difference is one more PP left in the game on a Counter or Mirror Coat user whose foe has Pressure, and the move dealt no damage in Showdown.
- **#23 Destiny Bond:** recognised when the Showdown log shows Destiny Bond, the attacker used a multi-hit move, and only that attacker differs: alive in the game, fainted in Showdown.
- **#24 Spit Up:** recognised when the only difference is one PP less in the game on a Spit Up user that the game rolled accuracy for.
- **#25 Sketch:** recognised when only the Sketch user's PP differs, its foe used Mimic, Transform or Sketch, and Showdown logs the copy.
- **#27 Focus Punch at 1 HP:** recognised when the Focus Punch user starts at 1 HP and the Showdown log shows its Focus Band, then it losing focus.
- **#31 Rage into an immune target:** recognised when only the Rage user's Attack stage differs, higher in the game, and the Showdown log shows its Rage having no effect (`-immune`).

**Attributed, reported with a `~` prefix.** These come from Showdown's damage formula, so the runner can't re-run them. It names #5, #6 and #1 only when nothing but HP differs, by at most `HP_SLACK` (4), on the side hit by a move the cause applies to. It names #14 when only a Shell Bell holder's HP differs (the game's higher) and Showdown logs a hit on a Substitute, or the Substitute breaking. It names #13 when the only difference is one PP (two when the foe has Pressure) on a Focus Punch user that a flinching move or King's Rock hit, and Showdown logs it losing focus. It names #7 and #11 when there is residual damage and either priority let the slower Pokémon act first or the speeds tie. It names #22 when only PP differs, by one, on a non-damaging move whose foe has Pressure, in the direction the game's rule gives (Imprison, Magic Coat, Snatch, Perish Song and non-Ghost Curse lose more in the game; `MOVE_TARGET_USER` moves lose more in Showdown). It names #26 when only a Shell Bell holder's HP differs after its multi-hit move, by at most one per hit. It names #28 when only a drainer's HP differs, one less in the game, and Showdown logs a hit on a Substitute and a drain heal.

Three more cases cover a difference whose effects spread past HP:

- **A small gap decides a faint.** When one engine has a battler at 0 HP and the other at 1 to `HP_SLACK`, and the foe's move has a formula cause (#1, #5, #6), that cause is named even though everything after the faint (the survivor's move, residuals, PP) differs.
- **Residual order decides who faints first.** When the game's battle ended this turn, #7 or #11 applies, only HP, status counters, stages or items differ, and Showdown logs end-of-turn effects on a side that differs, the cause is named with `+battle_end_residual` (#8): the game's first battler to faint ended the battle before the other's poison, berry or trapping damage.
- **Endeavor and Pain Split** set HP from both battlers' HP, so an HP gap made by a cause on one side carries over to the other.

Hidden Power is checked with the type the game gives it from the user's IVs (`Cmd_hiddenpowercalc`), not its listed Normal type, for #1, #6 and #12.

#9, #29 and #30 are not attributed. They only change the draws, so these turns count as `draw_diff`.

## Not Showdown bugs

These are behaviours the harness works around, because they are not differences in battle mechanics.

- **Item theft.** In a regular trainer battle the opponent cannot take or swap the player's item (`Cmd_tryswapitems`, `MOVE_EFFECT_STEAL_ITEM`). Showdown plays by link rules, so the mutator never gives the opponent Thief or Trick.
- **Unreachable start states.** A cure berry already holding its matching status, a status-immunity ability that is already statused, or a pinch berry already below its threshold cannot happen in a real battle. Showdown resolves these at once and the game only at its next check, so the mutator drops them.
- **Badge boosts.** Outside link and Battle Frontier battles, the game raises the player's stats for some badges (Speed in `GetWhoStrikesFirst`; Attack, Defense, Sp. Atk and Sp. Def in `CalculateBaseDamage`). Showdown has no badges. The golden save has none, so these never apply.
- **Future Sight and Doom Desire.** Left out of fuzzing: Showdown keeps the pending attack as a slot condition the adapter does not read, and computes its damage when the move is used with a draw the game does not make. Not compared yet.
