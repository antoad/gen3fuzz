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
Emerald USA they are `0x02023C0C` for the player and `0x02023C64` for
the opponent).

`local/emerald/demos/README.md`, written with the demos, says for each case what
happens on screen and which numbers to look at.
