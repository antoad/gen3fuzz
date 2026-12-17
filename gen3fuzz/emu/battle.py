"""Run one battle turn in Emerald from a golden savestate.

    turn = GameTurn(rom_path)
    turn.load("local/emerald/golden.ss0")
    turn.inject(state)          # BattleState, singles, battlers 0 and 1
    turn.seed(0x1234)
    result = turn.run_turn(player_move_slot=0)

The golden state must sit at the start of a turn: gBattleMainFunc at
HandleTurnActionSelectionState and the player's controller waiting in
HandleInputChooseAction. The opponent may already have picked its move by
then (the game lets the AI choose first), so ``inject`` sends the opponent
back to "choose an action" and it picks again from the injected moves.

Input is a fixed schedule: the action and move cursors are written directly
and A is pressed on a fixed cadence until the turn is over, so the same
seed and state always replay the same frames.

All addresses come from gen3fuzz.symbols.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import ids
from ..rom import identify
from ..state import BattleState, MonState, SideState
from ..structs import BATTLE_POKEMON_SIZE, POKEMON_NAME_LENGTH, POKEMON_SIZE, BattlePokemon, Pokemon
from ..symbols import Symbols
from .core import Emulator, EmulatorError

KEY_A = 1 << 0

# src/battle_main.c, enum before HandleTurnActionSelectionState (not in a header).
STATE_BEFORE_ACTION_CHOSEN = 0

# A is held for PRESS frames, then released for RELEASE frames.
PRESS, RELEASE = 2, 2

TURN_START = "HandleTurnActionSelectionState"
TURN_COUNTER_OFFSET = 0x13
PLAYER_WAITING = "HandleInputChooseAction"

PLAYER, OPPONENT = 0, 1  # battler ids in singles
PARTIES = ("gPlayerParty", "gEnemyParty")
HEALTHBOX_ALL = 0  # include/battle_interface.h


@dataclass
class TurnResult:
    state: BattleState
    frames: int
    outcome: int  # gBattleOutcome; 0 while the battle goes on
    main_funcs: list[str] = field(default_factory=list)  # distinct, in first-seen order


class TurnError(RuntimeError):
    pass


class GameTurn:
    def __init__(self, rom_path: str | Path, symbols: Symbols | None = None):
        if symbols is None:
            revision = identify(Path(rom_path)).revision
            if revision is None:
                raise ValueError(f"{rom_path} is not a known clean Emerald dump")
            symbols = Symbols.load(revision)
        self.sym = symbols
        self.rom_path = Path(rom_path)
        self.emu = Emulator(rom_path)

    def close(self) -> None:
        self.emu.close()

    def __enter__(self) -> "GameTurn":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- helpers ---------------------------------------------------------
    def _addr(self, name: str) -> int:
        return self.sym[name].address

    def _func_name(self, pointer: int) -> str:
        hit = self.sym.lookup(pointer & ~1)
        if hit is None:
            return f"{pointer:#010x}"
        symbol, offset = hit
        return symbol.name if offset == 0 else f"{symbol.name}+{offset:#x}"

    def main_func(self) -> str:
        return self._func_name(self.emu.read32(self._addr("gBattleMainFunc")))

    def controller_func(self, battler: int) -> str:
        return self._func_name(self.emu.read32(self._addr("gBattlerControllerFuncs") + 4 * battler))

    def battle_type_flags(self) -> int:
        return self.emu.read32(self._addr("gBattleTypeFlags"))

    def trainer_ai_flags(self) -> int | None:
        """The opponent trainer's aiFlags from gTrainers, or None in a wild battle."""
        if not self.battle_type_flags() & ids.game()["battle_type"]["TRAINER"]:
            return None
        opponent = self.emu.read16(self._addr("gTrainerBattleOpponent_A"))
        trainers = self.sym["gTrainers"]
        # include/battle.h struct Trainer: 0x28 bytes, aiFlags at 0x1C.
        return self.emu.read32(trainers.address + opponent * 0x28 + 0x1C)

    def _party_addr(self, side: int, slot: int) -> int:
        return self._addr(PARTIES[side]) + slot * POKEMON_SIZE

    def read_party(self, side: int, slot: int) -> Pokemon:
        return Pokemon.unpack(self.emu.read(self._party_addr(side, slot), POKEMON_SIZE))

    def read_battler(self, battler: int) -> BattlePokemon:
        addr = self._addr("gBattleMons") + battler * BATTLE_POKEMON_SIZE
        return BattlePokemon.unpack(self.emu.read(addr, BATTLE_POKEMON_SIZE))

    # -- setup -----------------------------------------------------------
    def load(self, path: str | Path) -> None:
        self.emu.load_state_file(path)
        self._check_turn_start()

    def _check_turn_start(self) -> None:
        main, ctrl = self.main_func(), self.controller_func(PLAYER)
        if main != TURN_START or ctrl != PLAYER_WAITING:
            raise TurnError(f"not at turn start: main={main}, player controller={ctrl}")
        if self.emu.read8(self._addr("gBattlersCount")) != 2:
            raise TurnError("GameTurn only drives singles")

    def seed(self, value: int) -> None:
        self.emu.write32(self._addr("gRngValue"), value & 0xFFFFFFFF)

    def inject(self, state: BattleState, faint_bench: bool = True) -> None:
        """Write the active mon of each side into gBattleMons and party slot 0.

        With ``faint_bench`` every other party mon is set to 0 HP, so a
        faint ends the battle instead of bringing in a replacement.

        The player's mon keeps the OT id and name already in party slot 0
        (the save's own trainer), whatever ``ot_id`` the state gives: a mon
        from another trainer above the badge level cap disobeys
        (IsMonDisobedient), which would turn the case into a different one.
        """
        if state.format != "singles":
            raise ValueError("GameTurn only drives singles")
        for side_index, side in enumerate(state.sides):
            mon = side.party[side.active[0]]
            battler = side_index  # singles: player 0, opponent 1
            bp = mon.to_battle_pokemon()
            if side_index == PLAYER:
                own = self.read_party(PLAYER, 0)
                bp.ot_id, bp.ot_name = own.ot_id, own.ot_name
            self.emu.write(self._addr("gBattleMons") + battler * BATTLE_POKEMON_SIZE, bp.pack())
            self.emu.write32(self._addr("gStatuses3") + 4 * battler, mon.status3)
            self._write_party_slot(side_index, 0, mon, keep_ot=side_index == PLAYER)
            self.emu.write8(self._addr("gBattlerPartyIndexes") + 2 * battler, 0)
            if faint_bench:
                for slot in range(1, 6):
                    p = self.read_party(side_index, slot)
                    if p.species and p.hp:
                        p.hp = 0
                        self.emu.write(self._party_addr(side_index, slot), p.pack())
            self.emu.write16(self._addr("gSideStatuses") + 2 * side_index, side.side_status)
        self.emu.write16(self._addr("gBattleWeather"), state.weather)
        # Let the opponent choose again from the injected moves.
        self.emu.write8(self._addr("gBattleCommunication") + OPPONENT, STATE_BEFORE_ACTION_CHOSEN)

    def _write_party_slot(self, side: int, slot: int, mon: MonState, keep_ot: bool) -> None:
        p = self.read_party(side, slot)
        bp = mon.to_battle_pokemon()
        p.personality = bp.personality
        if not keep_ot:
            p.ot_id = bp.ot_id
        p.species, p.held_item, p.friendship = bp.species, bp.item, bp.friendship
        p.moves, p.pp, p.pp_bonuses = list(bp.moves), list(bp.pp), bp.pp_bonuses
        p.evs = list(mon.evs)
        p.set_ivs(tuple(mon.ivs), ability_num=mon.ability_num)
        p.status, p.level, p.hp, p.max_hp = bp.status1, bp.level, bp.hp, bp.max_hp
        p.attack, p.defense, p.speed = bp.attack, bp.defense, bp.speed
        p.sp_attack, p.sp_defense = bp.sp_attack, bp.sp_defense
        self.emu.write(self._party_addr(side, slot), p.pack())

    # -- reading state back ----------------------------------------------
    def _read_party_settled(self, side: int, slot: int, frames: int = 8) -> Pokemon:
        """Read a party mon, waiting out a frame that ended mid GetMonData.

        GetMonData/SetMonData decrypt the struct in place and encrypt it again;
        a frame can end in between, leaving a checksum that does not match.
        """
        for _ in range(frames):
            try:
                return self.read_party(side, slot)
            except ValueError:
                self.emu.run_frame()
        return self.read_party(side, slot)

    def read_state(self) -> BattleState:
        sides = []
        for side in (PLAYER, OPPONENT):
            bm = self.read_battler(side)
            status3 = self.emu.read32(self._addr("gStatuses3") + 4 * side)
            evs = tuple(self._read_party_settled(side, 0).evs)
            mon = MonState.from_battle_pokemon(bm, status3=status3, evs=evs)
            side_status = self.emu.read16(self._addr("gSideStatuses") + 2 * side)
            sides.append(SideState(party=[mon], active=[0], side_status=side_status))
        return BattleState(sides=(sides[0], sides[1]),
                           weather=self.emu.read16(self._addr("gBattleWeather")))

    def refresh_display(self) -> None:
        """Show the injected mons on screen, for a savestate a person loads.

        ``inject`` writes memory only, so the screen still shows the golden
        state's mons. This names each mon after its species (gBattleMons and
        party slot 0; battle text uses the name, so the turn's timing and
        draws can change) and calls the game's own LoadBattleMonGfxAndAnimate
        and UpdateHealthboxAttribute (HEALTHBOX_ALL) for each battler at the
        start of BattleMainCB2 (one frame).
        """
        names = self._addr("gSpeciesNames")
        for battler in (PLAYER, OPPONENT):
            bm = self.read_battler(battler)
            name = self.emu.read(names + bm.species * (POKEMON_NAME_LENGTH + 1), POKEMON_NAME_LENGTH + 1)
            bm.nickname = name
            self.emu.write(self._addr("gBattleMons") + battler * BATTLE_POKEMON_SIZE, bm.pack())
            p = self.read_party(battler, 0)
            p.nickname = name[:POKEMON_NAME_LENGTH]
            self.emu.write(self._party_addr(battler, 0), p.pack())
        update = self.sym["UpdateHealthboxAttribute"].address
        load = self.sym["LoadBattleMonGfxAndAnimate"].address
        calls = []
        for battler in (PLAYER, OPPONENT):
            box = self.emu.read8(self._addr("gHealthboxSpriteIds") + battler)
            sprite = self.emu.read8(self._addr("gBattlerSpriteIds") + battler)
            calls.append((load, (battler, 1, sprite)))
            calls.append((update, (box, self._party_addr(battler, 0), HEALTHBOX_ALL)))
        self.emu.call_at(self.sym["BattleMainCB2"].address, calls)

    # -- running ---------------------------------------------------------
    def run_to_commit(self, player_move_slot: int = 0, max_frames: int = 600) -> int:
        """Choose the move with run_turn's inputs and stop once both actions
        are locked in (gBattleMainFunc leaves HandleTurnActionSelectionState).

        Returns the frames run. Continuing with run_turn's cadence (A held for
        PRESS frames of every PRESS + RELEASE, counted from this method's first
        frame) replays run_turn exactly. From here on the game needs a button
        only where a message waits for one (a faint message, for instance).
        """
        self._check_turn_start()
        action_cursor = self._addr("gActionSelectionCursor") + PLAYER
        move_cursor = self._addr("gMoveSelectionCursor") + PLAYER
        self.emu.write8(self._addr("gBattleResults") + TURN_COUNTER_OFFSET, 0)
        frames = 0
        while self.main_func() == TURN_START:
            if frames >= max_frames:
                raise TurnError(f"actions not chosen after {max_frames} frames")
            self.emu.write8(action_cursor, 0)  # FIGHT
            self.emu.write8(move_cursor, player_move_slot)
            self.emu.set_keys(KEY_A if frames % (PRESS + RELEASE) < PRESS else 0)
            self.emu.run_frame()
            frames += 1
        self.emu.set_keys(0)
        return frames

    def finish_turn(self, period: int, phase: int = 0, max_frames: int = 4000) -> TurnResult:
        """From a committed turn, press A for PRESS frames every ``period``
        frames (from ``phase``) until the turn or the battle is over."""
        counter_addr = self._addr("gBattleResults") + TURN_COUNTER_OFFSET
        outcome_addr = self._addr("gBattleOutcome")
        frames = 0
        while not (self.emu.read8(outcome_addr) or self.emu.read8(counter_addr)):
            if frames >= max_frames:
                raise TurnError(f"turn not over after {max_frames} frames")
            self.emu.set_keys(KEY_A if (frames + phase) % period < PRESS else 0)
            self.emu.run_frame()
            frames += 1
        self.emu.set_keys(0)
        return TurnResult(self.read_state(), frames, self.emu.read8(outcome_addr))

    def run_turn(self, player_move_slot: int = 0, max_frames: int = 3000) -> TurnResult:
        self._check_turn_start()
        action_cursor = self._addr("gActionSelectionCursor") + PLAYER
        move_cursor = self._addr("gMoveSelectionCursor") + PLAYER
        outcome_addr = self._addr("gBattleOutcome")
        # gBattleResults.battleTurnCounter (include/battle.h): BattleTurnPassed
        # increments it once the end-of-turn effects are done. Waiting for the
        # main function to come back to action selection is not enough: after
        # a recharge or a locked move (Ice Ball) the next turn runs at once.
        counter_addr = self._addr("gBattleResults") + TURN_COUNTER_OFFSET
        self.emu.write8(counter_addr, 0)
        seen: list[str] = []
        frames = 0
        while True:
            if frames >= max_frames:
                raise TurnError(f"turn not over after {max_frames} frames; main funcs {seen}")
            main = self.main_func()
            if main not in seen:
                seen.append(main)
            outcome = self.emu.read8(outcome_addr)
            if outcome or self.emu.read8(counter_addr):
                break
            self.emu.write8(action_cursor, 0)  # FIGHT
            self.emu.write8(move_cursor, player_move_slot)
            self.emu.set_keys(KEY_A if frames % (PRESS + RELEASE) < PRESS else 0)
            self.emu.run_frame()
            frames += 1
        self.emu.set_keys(0)
        if not outcome:
            # Let the player's controller reach the action menu, without input,
            # so the end state can start the next turn.
            # Stop early if the next turn starts on its own (recharge, Ice Ball).
            while self.controller_func(PLAYER) != PLAYER_WAITING:
                if frames >= max_frames:
                    raise TurnError("player controller never returned to action selection")
                if self.main_func() not in (TURN_START, "BattleTurnPassed"):
                    break
                self.emu.run_frame()
                frames += 1
        return TurnResult(self.read_state(), frames, outcome, seen)
