# Demo savestates

Each case in `docs/known_differences/` can be turned into a standalone mGBA
savestate. Load it in the plain mGBA frontend (no Python) and the turn plays
out on its own, showing the game doing what Showdown, and the usual damage
or chance formula, would not.

## Making them

Needs the emulator setup from `docs/emulator.md` (ROM and `golden.ss0` in
`local/emerald/`) and Node for the Showdown adapter.

```
python tools/make_demo_state.py docs/known_differences/*.json
```

This writes to `local/emerald/demos/` (gitignored, like every savestate):

- `<case>.ss0`: the savestate, in the frontend's own format (a PNG screenshot
  with the core state and the golden state's extdata in private chunks);
- `<case>.png`: its first screen;
- `summary.json`: per case, the seed used, the runner's verdict, the end HP
  and the end-state fields that differ from Showdown.

`--seeds N` sets how many seeds are tried (default 500), `--out` the file
for a single case.

## How a demo is built

1. The golden state gets the case's state injected (`GameTurn.inject`).
2. `GameTurn.refresh_display` names each mon after its species and calls
   the game's own `LoadBattleMonGfxAndAnimate` and `UpdateHealthboxAttribute`,
   so the sprites and healthboxes show the injected mons rather than the
   golden ones. The calls run inside the game at the start of
   `BattleMainCB2` (`Emulator.call_at`).
3. The RNG is seeded and the move is chosen with the runner's own inputs
   (`GameTurn.run_to_commit`). The savestate is taken once both actions are
   locked in, as the turn starts.

From that point the turn needs no input, except A where a message waits for
one (a faint message). The battle's VBlank callback draws `Random()` every
frame, so the frame on which A is pressed changes the draws after it. A seed
is kept only if

- the runner (game traced and compared with Showdown, as in
  `tools/replay.py`, along the same demo path) gives the case's own verdict,
  and
- pressing A on five unrelated cadences (every 9, 23, 41, 67 and 113 frames)
  ends the turn in the same state as the runner's inputs.

The case's seed is tried first, then 1, 2, ... The written file is then
reloaded in a fresh emulator and replayed twice to check it.

## Watching one

In mGBA: File > Load ROM (Emerald USA), then File > Load State File and
pick the `.ss0`. The turn plays straight away; press A if a message waits.
Loading a state does not change the ROM's own save file unless the game
saves.

The player's HP is on screen. The opponent's healthbox only has a bar: to
read its HP, open Tools > View memory and watch the 16-bit value at the
opponent's `gBattleMons[1].hp` (`summary.json` gives both addresses; for
Emerald USA they are `0x020240AC` for the player and `0x02024104` for
the opponent).

`local/emerald/demos/README.md`, written with the demos, says for each case what
happens on screen and which numbers to look at.

## Emerald results

All 21 cases give a demo that shows the case's own verdict. Five needed a
different seed from the case file, because pressing A at other cadences
changed the case seed's outcome: `accuracy_stages` (37), `crash_no_crit`
(158), `focus_band_persists` (37), `focus_punch_flinch` (1) and
`kings_rock_multihit_extra` (7). The numbers on screen can differ from
`KNOWN_DIFFERENCES.md` because the demo
reaches the turn through the menus, and the battle's per-frame `Random()`
calls then leave the turn on a different RNG value than `tools/replay.py`.
`summary.json` and the demos' `README.md` give each demo's own numbers.

Weak demos, where the screen alone does not show the difference:

- `shed_skin`: the probabilities differ (1/3 vs 33%), not any one turn.
- `dream_eater_accuracy`: only the random draws differ; its 1 HP gap is
  `type_truncation`.
- `type_truncation`, `thick_fat`, `dmg_multiplier`, `type_item_rounding`,
  `shell_bell_substitute`: a gap of 1 to 6 HP, readable on the player's
  healthbox or in memory for the opponent.
- `focus_punch_flinch`, `pressure_failed_counter`: PP, seen on the move
  menu of the next turn (Pressure: the opponent's PP, in memory only).
- `stat_berry_max_stage`, `lansat_focus_energy`: the berry is kept; no
  "ate its berry" message appears.
