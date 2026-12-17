# Known differences: FireRed (USA 1.0) vs Pokémon Showdown `gen3`

> **Emerald branch:** these were found and confirmed on FireRed (USA) 1.0; the decomp references below are pokefirered's. Replayed on Emerald (USA) with each case file's state and 40 seeds, 19 of the 21 still show up. Two do not, because Emerald's code differs:
>
> - #1 `effect_chance_le`: Emerald's `Cmd_seteffectwithchance` tests `Random() % 100 < percentChance`, as Showdown does (40/40 seeds agree).
> - #20 `kings_rock_param`: Emerald's `ItemBattleEffects` compares the roll with the attacker's own King's Rock param (`atkHoldEffectParam`), as Showdown does (40/40 seeds agree).
>
> The runner on this branch no longer applies these two rules. #22 and #23 were found on Emerald; their references are pokeemerald's.

These are differences the fuzzer found and that were then checked in both sources. The game side is the pret/pokefirered decompilation pinned in `gen3fuzz/decomp.py`. The Showdown side is the `pokemon-showdown` npm package pinned in `adapters/showdown`. Each difference has a one-turn case in `docs/known_differences/`.

## Reproducing

You need the setup from `docs/emulator.md`:

- the built emulator shim;
- `local/` holding the ROM and the golden savestate `golden.ss0`;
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
| 1 | `effect_chance_le` | A secondary effect fires when `Random() % 100 <= percentChance`, in `Cmd_seteffectwithchance` (`battle_script_commands.c`). Rolls 0 to N all fire, so an N% effect fires on N+1 of 100 rolls. | `random(100) < chance` in `secondaries()`. | Goldduck's Blizzard (10% freeze), effect roll 10: Snorlax freezes in the game (10 <= 10); in Showdown 10 is not below 10, so no freeze. |
| 2 | `type_truncation` | `ModulateDmgByType` applies each matching `gTypeEffectiveness` entry in table order, truncating `dmg * mult / 10` after each one. | One combined multiplier. | Low Kick (Fighting) into Jirachi (Steel/Psychic): 17 damage vs 18. Also seen with Fighting into Rock/Flying and Dark/Flying, and Water into Relicanth (70 vs 71). |
| 3 | `twineedle_single_roll` | `BattleScript_EffectTwineedle` runs `BattleScript_MultiHitLoop`, then a single `seteffectwithchance` (`data/battle_scripts_1.s`). Poison is rolled once, after both hits. | The 20% poison chance is rolled on each hit. | Effect draws 32 then 11: the game rolls once with 32, no poison; Showdown poisons on the second hit's roll of 11. |
| 4 | `shed_skin` | `Random() % 3 == 0` (1/3), in `AbilityBattleEffects`, `ABILITY_SHED_SKIN` (`battle_util.c`). | `randomChance(33, 100)`. | The probabilities are 33.3% vs 33%. The adapter answers with the game's rule, so the replay matches. Look at the `shed_skin` line in both draw lists. |
| 5 | `accuracy_stages` | `Cmd_accuracycheck` combines the stages into one net stage (accuracy + 6 − evasion, clamped to 0..12). It then truncates `accuracy * ratio` using `sAccuracyStageRatios`: 33, 36, 43, 50, 60, 75, 100, 133, 166, 200, 233, 266, 300 (/100). A hit needs `Random() % 100 + 1 <= threshold`. | `mods/gen3/scripts.js` applies accuracy and evasion separately with exact thirds `[1, 4/3, 5/3, 2, 7/3, 8/3, 3]` and keeps the fraction. | Tackle (95) into +5 evasion: the game needs 34 or less; Showdown needs under 35.625. Roll 35 misses in the game and hits in Showdown. |
| 6 | `dmg_multiplier` | Revenge (`doubledamagedealtifdamaged`), Facade and SmellingSalt (`setbyte sDMG_MULTIPLIER, 2`) double the finished base damage, +2 included, in `Cmd_damagecalc`: `* gBattleScripting.dmgMultiplier`. | Doubles base power (Revenge `basePowerCallback`, Facade `onBasePower`). | Revenge after being hit: 55 damage vs 51 (Snorlax 400 → 345 vs 349). Other `sDMG_MULTIPLIER` users likely differ the same way: Gust, Twister, Earthquake, Surf, Whirlpool, Stomp and Pursuit in their special cases. Not checked. |
| 7 | `thick_fat` | `CalculateBaseDamage` (`pokemon.c`) halves the attacker's Sp. Atk for Fire and Ice moves, truncating: `spAttack /= 2`. | `mods/gen4/abilities.js`, which gen3 inherits, halves base power (`onSourceBasePower`). | Blizzard into Thick Fat Snorlax: 25 damage vs 26 (Sp. Atk 107 → 53 vs base power 120 → 60). |
| 8 | `residual_order` | End-of-turn effects run in this turn's action order: `DoBattlerEndTurnEffects` walks `gBattlerByTurnOrder`, which includes move priority. | Residual effects are ordered by speed. | Faster Rattata uses Focus Punch (−3) at 99 HP with Toxic counter 8, against poisoned Meowth. The game poisons Meowth first (200 → 175), then Rattata faints. In Showdown Rattata goes first, faints, and Meowth takes nothing. |
| 9 | `battle_end_residual` | `BattleTurnPassed` stops the end-of-turn effects once `gBattleOutcome` is set. A weather or residual loop stops at `checkteamslost`. | Every residual handler runs, then the winner is checked. | Makuhita at 1 HP sets Sandstorm and faints to it. Pelipper takes no chip in the game (261) and 16 in Showdown (245). |
| 10 | `dream_eater_accuracy` | Dream Eater on an awake target fails before the accuracy check. | Rolls accuracy (a 100/100 roll that always passes), then fails. | This changes only the random draws, never the end state: Showdown draws one extra value. The 1 HP gap in this case file is difference 2 (Sky Uppercut into Dark/Flying). |
| 11 | `speed_rounding` | `GetWhoStrikesFirst` (`battle_main.c`) truncates: `speed /= 2` for Macho Brace, then `speed /= 4` for paralysis. | Paralysis is `chainModify(0.25)` (`mods/gen4/conditions.js`, inherited by gen3) and Macho Brace `chainModify(0.5)`; the chained modifier rounds half down, so a quarter of 103 is 26. | Paralyzed Snorlax with Speed 103 is 25 in the game and 26 in Showdown, so against Meowth (26) the game lets Meowth move first, while Showdown sees a tie (seed 1: Snorlax first). Paralysis plus Macho Brace at 101: 12 vs 13. When the speeds come out equal, the game draws a tie and Showdown does not. |
| 12 | `residual_tie_order` | `DoBattlerEndTurnEffects` runs all of one battler's end-of-turn effects, then the other's, in the order `ENDTURN_ORDER` set (a speed tie draws `Random() & 1`). | Residuals run effect by effect: poison and partial trapping share order 10, then speed, then sub-order (poison 6, trapping 9), so on a tie every poison runs before any trapping damage. | Squirtle (122) vs badly poisoned Rattata (122, 1 HP) that used Whirlpool, end-of-turn draw "player first": the game hurts Squirtle with Whirlpool, then Rattata faints to Toxic. In Showdown Rattata faints first, the trap ends, and Squirtle takes nothing. |
| 13 | `type_item_rounding` | `CalculateBaseDamage` (`pokemon.c`) raises Attack or Sp. Atk for a matching type-boost item (`sHoldEffectToType`: Black Belt, Charcoal...) as `stat * (100 + param) / 100`, truncating. | `mods/gen3/items.js`: `onModifyAtk` / `onModifySpA` with `chainModify(1.1)` (Sea Incense 1.05), which rounds half down. | Black Belt on Attack 106 to 109: 116 to 119 in the game, one more in Showdown. Seen on the ROM: Rattata's Rolling Kick with Black Belt, a crit into Squirtle, 2 HP more damage in Showdown. |
| 14 | `focus_punch_flinch` | The flinch check in `AtkCanceller_UnableToUseMove` stops the move before Focus Punch's `ppreduce`, so a flinched Focus Punch uses no PP. | The `focuspunch` volatile refuses flinch (`onTryAddVolatile` in `moves.js`, no gen 3/4 override); the user then loses focus after its PP is spent. | Diglett's Focus Punch after Rattata's Astonish flinched it (roll 21 <= 30): 3 PP left in the game, 2 in Showdown. |
| 15 | `shell_bell_substitute` | Shell Bell heals 1/8 of `gSpecialStatuses[target].dmg` (`ItemBattleEffects`), which `Cmd_datahpupdate`'s substitute branch sets to the damage the substitute took. | Heals `move.totalDamage / 8` (`items.js`), which does not count damage to a substitute. | Pidgey at 101/200 with Shell Bell hits Oddish's Substitute with Astonish: 102 HP in the game, 101 in Showdown. |
| 16 | `crash_no_crit` | Jump Kick / High Jump Kick crash damage runs `BattleScript_MoveMissedDoDamage`: `damagecalc`, `typecalc`, `adjustnormaldamage`, `manipulatedamage DMG_RECOIL_FROM_MISS`, with no `critcalc`, so it never crits and draws no crit. | `highjumpkick.onMoveFail` (gen3 `moves.js`) calls `getDamage(source, target, move, true)`, which rolls a crit (1 in 16) and doubles the crash damage. | Hoothoot's High Jump Kick misses Butterfree: Hoothoot ends at 216 HP in the game, 209 in Showdown (crash damage crit). Jump Kick uses the same script and shows the same difference on the ROM. |
| 17 | `stat_berry_max_stage` | `TRY_EAT_STAT_UP_BERRY` (`battle_util.c`) eats a pinch stat berry (Liechi, Ganlon, Salac, Petaya, Apicot) only while that stat is below `MAX_STAT_STAGE`, so at +6 the berry stays. | The gen 3 berries (`onResidual` in `mods/gen3/items.js`) are eaten at the HP threshold whatever the stage; the boost then does nothing. | Rattata at +6 Sp. Atk with a Petaya Berry drops to a quarter of its HP: the game keeps the berry, Showdown eats it. |
| 18 | `focus_band_persists` | `Cmd_adjustnormaldamage` sets `gSpecialStatuses[target].focusBanded` when Focus Band activates; it is cleared only by `SpecialStatusesClear` before the next action, so the holder survives every later hit of a multi-hit move. | `focusband.onDamage` rolls again on each hit. | Groudon's Fury Attack (4 hits) into Mawile with Focus Band: the band activates on hit 1 and Mawile ends at 1 HP in the game; in Showdown it fails on hit 2 and Mawile faints. |
| 19 | `kings_rock_multihit_extra` | After a multi-hit move, `BattleScript_MultiHitEnd`'s `moveendfrom MOVEEND_IMMUNITY_ABILITIES` runs the King's Rock check once more (each hit already ran it through `moveendto MOVEEND_NEXT_TARGET`), with `gBattleMoveDamage` still set. | One King's Rock roll per hit. | Jumpluff with King's Rock, Comet Punch (5 hits) into Smeargle: a 6th roll of 7 flinches Smeargle in the game; in Showdown Smeargle moves. |
| 20 | `kings_rock_param` | `ItemBattleEffects(ITEMEFFECT_KINGSROCK_SHELLBELL, 0, ...)` compares the roll with `battlerHoldEffectParam`, which is read from battler 0 (the player), not the attacker. The opponent's King's Rock flinches on `roll < param of the player's item`: never if the player holds nothing. | 10% for whoever holds it. | The opponent's Squirtle with King's Rock hits the player's itemless Pidgey with Surf, King's Rock roll 6: no flinch in the game (6 < 0 is false), so Pidgey uses Rain Dance; Showdown flinches Pidgey. |
| 21 | `magic_coat_accuracy` | Magic Coat reflects in `attackcanceler`, before `accuracycheck` (`BattleScript_EffectPoison` etc.), so a bounced move rolls accuracy once, for the reflector. | The user's accuracy is rolled first (`hitStepAccuracy`), then `magiccoat.onTryHit` bounces the move and the bounced move rolls accuracy again: a 75% move lands 56% of the time. | Persian's Magic Coat against Pidgey's Poison Powder: the game rolls 58 (hit) and poisons Pidgey; Showdown's first roll misses and Pidgey stays healthy. |
| 22 | `lansat_focus_energy` | Found on Emerald. `ItemBattleEffects`, `case HOLD_EFFECT_CRITICAL_UP` (pokeemerald `src/battle_util.c`) eats a Lansat Berry only if the holder's `status2` lacks `STATUS2_FOCUS_ENERGY`, so a holder already pumped keeps it. pokefirered has the same check, so FireRed very likely does too (not run there). | `lansatberry.onUpdate` eats it at a quarter HP whatever; the `focusenergy` volatile then fails. | Regirock with Focus Energy and a Lansat Berry drops to 52/278 from Sky Uppercut: the game keeps the berry, Showdown eats it. |
| 23 | `pressure_failed_counter` | Found on Emerald. When there is nothing to return, `Cmd_counterdamagecalculator` and `Cmd_mirrorcoatdamagecalculator` (pokeemerald `src/battle_script_commands.c`) set `gSpecialStatuses[attacker].ppNotAffectedByPressure` before jumping to `BattleScript_FailedFromAtkString`, whose `ppreduce` then takes 1 PP. pokefirered has the same code. | Pressure's `onDeductPP` takes one more PP whether the move fails or not. | Hoothoot's Mirror Coat (2 PP) fails against Entei (Pressure), which used Tackle: 1 PP left in the game, 0 in Showdown. |

## How the fuzzer handles these

`gen3fuzz/fuzz/diff.py` `Runner.known_cause` handles them in three ways.

**Proven by re-run.** The runner re-runs Showdown on the same draws with the game's rule applied. It reports the cause only if the end states then agree.

- **#1 effect chance** (FireRed branch only): a roll exactly equal to the chance is moved down by one.
- **#5 accuracy stages:** the game's threshold is computed (including Compound Eyes, Hustle and BrightPowder), and Showdown's accuracy roll is forced to the game's hit or miss.
- **#3 Twineedle:** Showdown's extra per-hit poison rolls are answered "does not fire".
- **#11 speed rounding:** Showdown is re-run with a Speed stat that gives the game's truncated speed.
- **#13 type-boost items:** Showdown is re-run without the item and with the game's truncated boosted Attack or Sp. Atk (rounding can skip the game's value: Attack 76 gives 83 in the game, Showdown gives 82 or 84).
- **#18 Focus Band:** once Showdown's band has activated on a target, its later rolls that turn are answered "activates".
- **#19 King's Rock after a multi-hit move:** re-run without the game's extra roll; if that roll flinched, the end difference is attributed (`~`).
- **#20 King's Rock threshold** (FireRed branch only): Showdown's roll is answered with the game's decision (battler 0's item param).
- **#21 Magic Coat accuracy:** when Showdown's log shows Magic Coat and it made an accuracy roll the game has no counterpart for, that roll (the user's, before the bounce) is forced to hit.
- **#16 crash damage crit:** Showdown's crash-damage crit roll is answered "no crit".

**Handled in the adapter or log.**

- **Speed ties:** not a difference. The game's two tie draws (`turn_order` for the action order, `endturn_order` for the end-of-turn order) answer Showdown's tie shuffles, with the side the game put first placed first.
- **#4 Shed Skin:** the adapter (`adapters/showdown/engine.mjs`) answers Showdown's roll with the game's rule.
- **#9 battle-end residual:** recognised from the Showdown log, by residual damage after the battle was decided.
- **#17 stat berry at +6:** recognised when the only difference is a pinch stat berry the game kept, with that stat at +6, and the Showdown log shows it eaten.
- **#22 Lansat Berry:** recognised the same way: a Lansat Berry the game kept on a holder with Focus Energy, eaten in the Showdown log.
- **#23 Pressure on a failed Counter / Mirror Coat:** recognised when the only difference is one more PP left in the game on a Counter or Mirror Coat user whose foe has Pressure, and the move dealt no damage in Showdown.

**Attributed, reported with a `~` prefix.** These come from Showdown's damage formula, so the runner can't re-run them. It names #6, #7 and #2 only when nothing but HP differs, by at most `HP_SLACK` (4), on the side hit by a move the cause applies to. It names #15 when only a Shell Bell holder's HP differs (the game's higher) and Showdown logs a hit on a Substitute, or the Substitute breaking. It names #14 when the only difference is one PP on a Focus Punch user that a flinching move or King's Rock hit, and Showdown logs it losing focus. It names #8 and #12 when there is residual damage and either priority let the slower Pokémon act first or the speeds tie.

#10 is not attributed. It only changes the draws, so these turns count as `draw_diff`.

## Not Showdown bugs

These are behaviours the harness works around, because they are not differences in battle mechanics.

- **Item theft.** In a regular trainer battle the opponent cannot take or swap the player's item (`Cmd_tryswapitems`, `MOVE_EFFECT_STEAL_ITEM`). Showdown plays by link rules, so the mutator never gives the opponent Thief or Trick.
- **Unreachable start states.** A cure berry already holding its matching status, a status-immunity ability that is already statused, or a pinch berry already below its threshold cannot happen in a real battle. Showdown resolves these at once and the game only at its next check, so the mutator drops them.
