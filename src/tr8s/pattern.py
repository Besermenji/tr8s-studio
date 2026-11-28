"""
Layer 2 — the Pattern model. Parses and builds the 24504-byte blob.

Layout is documented in docs/PROTOCOL.md. In brief:

    0..15    name             16..17  tempo (tenths of a BPM)
    18       kit (1-based)    19      scale        32  shuffle
    144 + blk*2436            variation block, blk 0..9
      +4 + track*64 + step*4  4 bytes per step
        instrument tracks 0..10 : 0 = velocity, 1 = sub step / flam,
                                  2 = probabilities (SUB PROB high nibble, PROB low)
        motion lanes 12..22     : 0 = tune, 2 = ctrl, 3 = presence mask
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

TRACKS = ["BD", "SD", "LT", "MT", "HT", "RS", "HC", "CH", "OH", "CC", "RC"]
VARIATIONS = "ABCDEFGH"

SIZE = 24504
HEADER = 144
BLOCK = 2436
NBLOCKS = 10
TRACK_BASE = 4
TRACK_STRIDE = 64
STEP_STRIDE = 4
STEPS = 16

OFF_NAME = slice(0, 16)
OFF_TEMPO = 16
OFF_KIT = 18
OFF_SCALE = 19
OFF_SHUFFLE = 32
OFF_MASTER_PROB = 115           # Master Probability: 101 + value (-100..100); 0 = never set

SCALES = {"8T": 0, "16T": 1, "16": 2, "32": 3}
SCALE_NAMES = {v: k for k, v in SCALES.items()}

VELOCITY = {"X": 112, "x": 100, "o": 55}

# Per-step settings, decoded on the panel 2026-11-14 (docs/PROTOCOL.md §2, "Step bytes").
VELOCITY_MAX = 127            # the display shows the stored number; 0 ("---") is no hit
VELOCITY_NORMAL = 80          # what the panel gives a new hit
SUB_CODES = {"flam": 1, "1/2": 2, "1/3": 3, "1/4": 4}      # step byte +1, low bits
SUB_NAMES = {v: k for k, v in SUB_CODES.items()}
STEP_MARK = 0x80              # step byte +1 bit 7: set on factory steps, meaning unknown; kept
PROB_STEP = 10                # PROB and SUB PROB move in 10 % steps

MOTION_TUNE_LANE_BASE = 12
MASK_TUNE = 0x80
MASK_CTRL = 0x09


def _char_for(v: int) -> str:
    if v >= 112:
        return "X"
    if v >= 90:
        return "x"
    if v:
        return "o"
    return "."


class PatternError(ValueError):
    pass


@dataclass
class Pattern:
    """A mutable TR-8S pattern. `raw` is always a valid 24504-byte blob."""

    raw: bytearray = field(repr=False)

    def __post_init__(self):
        if len(self.raw) != SIZE:
            raise PatternError(f"pattern blob is {len(self.raw)} bytes, expected {SIZE}")
        self.raw = bytearray(self.raw)

    @classmethod
    def from_bytes(cls, blob: bytes) -> "Pattern":
        return cls(bytearray(blob))

    def to_bytes(self) -> bytes:
        return bytes(self.raw)

    def copy(self) -> "Pattern":
        return Pattern(bytearray(self.raw))

    # ------------------------------------------------------------- header

    @property
    def name(self) -> str:
        return bytes(self.raw[OFF_NAME]).decode("ascii", "replace").rstrip()

    @name.setter
    def name(self, value: str):
        self.raw[OFF_NAME] = value[:16].ljust(16).encode("ascii", "replace")

    @property
    def tempo(self) -> float:
        return struct.unpack_from("<H", self.raw, OFF_TEMPO)[0] / 10.0

    @tempo.setter
    def tempo(self, bpm: float):
        if not 40.0 <= bpm <= 300.0:
            raise PatternError(f"tempo {bpm} out of range 40..300")
        struct.pack_into("<H", self.raw, OFF_TEMPO, int(round(bpm * 10)))

    @property
    def kit(self) -> int:
        """0-based kit index (the panel shows this + 1)."""
        return self.raw[OFF_KIT] - 1

    @kit.setter
    def kit(self, index: int):
        if not 0 <= index <= 127:
            raise PatternError(f"kit index {index} out of range 0..127")
        self.raw[OFF_KIT] = index + 1

    @property
    def scale(self) -> str:
        return SCALE_NAMES.get(self.raw[OFF_SCALE], str(self.raw[OFF_SCALE]))

    @scale.setter
    def scale(self, value: str):
        if value not in SCALES:
            raise PatternError(f"scale must be one of {sorted(SCALES)}")
        self.raw[OFF_SCALE] = SCALES[value]

    @property
    def master_prob(self) -> int:
        """Master Probability, -100..100 %. A pattern where it was never set stores 0: it plays as 0."""
        b = self.raw[OFF_MASTER_PROB]
        return 0 if b == 0 else b - 101

    @master_prob.setter
    def master_prob(self, value: int):
        if not (isinstance(value, int) and -100 <= value <= 100):
            raise PatternError("master_prob must be -100..100")
        self.raw[OFF_MASTER_PROB] = 101 + value

    @property
    def shuffle(self) -> int:
        return self.raw[OFF_SHUFFLE] - 128

    @shuffle.setter
    def shuffle(self, amount: int):
        if not -128 <= amount <= 127:
            raise PatternError("shuffle must be -128..127")
        self.raw[OFF_SHUFFLE] = (amount + 128) & 0xFF

    # ------------------------------------------------------------ offsets

    @staticmethod
    def _blk(variation) -> int:
        if isinstance(variation, int):
            blk = variation
        else:
            v = str(variation).upper()
            if v not in VARIATIONS:
                raise PatternError(f"variation must be one of {VARIATIONS}")
            blk = VARIATIONS.index(v)
        if not 0 <= blk < NBLOCKS:
            raise PatternError(f"variation block {blk} out of range")
        return blk

    @classmethod
    def _step_offset(cls, blk: int, track: int, step: int) -> int:
        return (HEADER + blk * BLOCK + TRACK_BASE
                + track * TRACK_STRIDE + step * STEP_STRIDE)

    @classmethod
    def _inst_offset(cls, blk: int, inst: str, step: int) -> int:
        if inst not in TRACKS:
            raise PatternError(f"unknown instrument {inst!r}; expected one of {TRACKS}")
        return cls._step_offset(blk, TRACKS.index(inst), step)

    @classmethod
    def _motion_offset(cls, blk: int, inst: str, step: int) -> int:
        if inst not in TRACKS:
            raise PatternError(f"unknown instrument {inst!r}")
        return cls._step_offset(blk, MOTION_TUNE_LANE_BASE + TRACKS.index(inst), step)

    # -------------------------------------------------------------- steps

    def get_steps(self, variation, inst: str) -> str:
        blk = self._blk(variation)
        return "".join(_char_for(self.raw[self._inst_offset(blk, inst, s)])
                       for s in range(STEPS))

    def set_steps(self, variation, inst: str, pattern: str):
        """`pattern` is up to 16 characters of X (accent), x, o (ghost) or . """
        blk = self._blk(variation)
        if len(pattern) > STEPS:
            raise PatternError(f"{len(pattern)} steps; a variation holds {STEPS}")
        bad = set(pattern) - set("Xxo.")
        if bad:
            raise PatternError(f"illegal step characters {sorted(bad)}; use X x o .")
        for s in range(STEPS):
            ch = pattern[s] if s < len(pattern) else "."
            o = self._inst_offset(blk, inst, s)
            self.raw[o] = VELOCITY.get(ch, 0)
            if not self.raw[o]:
                self._drop_extras(o)

    def _drop_extras(self, o: int):
        """A removed hit keeps no sub step or probability; the unknown mark bit stays."""
        self.raw[o + 1] &= STEP_MARK
        self.raw[o + 2] = 0

    def get_step(self, variation, inst: str, step: int) -> dict:
        """
        One step's settings (`step` is 0-based). `prob` and `sub_prob` are percentages; 100 is
        the panel's default, which it shows as ----. `sub` is None, "flam", "1/2", "1/3" or "1/4".
        """
        blk = self._blk(variation)
        if not 0 <= step < STEPS:
            raise PatternError(f"step {step} out of range 0..{STEPS - 1}")
        o = self._inst_offset(blk, inst, step)
        vel, sub, prob = self.raw[o], self.raw[o + 1], self.raw[o + 2]
        code = sub & ~STEP_MARK & 0xFF
        return {
            "velocity": vel,
            "sub": SUB_NAMES.get(code) if code else None,
            "sub_code": code,
            "prob": 100 - PROB_STEP * (prob & 0x0F),
            "sub_prob": 100 - PROB_STEP * (prob >> 4),
            "mark": bool(sub & STEP_MARK),
        }

    def set_step(self, variation, inst: str, step: int, *, velocity: int | None = None,
                 sub: str | None = None, prob: int | None = None, sub_prob: int | None = None):
        """
        Change one step's settings; arguments left as None are kept. `sub="none"` removes a
        sub step or flam. Only the step's own bytes change: never a motion lane, and never the
        unknown mark bit in byte +1.
        """
        blk = self._blk(variation)
        if not 0 <= step < STEPS:
            raise PatternError(f"step {step} out of range 0..{STEPS - 1}")
        o = self._inst_offset(blk, inst, step)
        if velocity is not None:
            if not 0 <= velocity <= VELOCITY_MAX:
                raise PatternError(f"velocity must be 0..{VELOCITY_MAX} (0 removes the hit)")
        vel = self.raw[o] if velocity is None else velocity
        if vel == 0 and (sub not in (None, "none") or prob is not None or sub_prob is not None):
            raise PatternError(f"{inst} step {step + 1}: no hit to give a sub step or probability")
        if sub is not None and sub != "none" and sub not in SUB_CODES:
            raise PatternError(f"sub must be one of {sorted(SUB_CODES)} or 'none'")
        for name, value in (("prob", prob), ("sub_prob", sub_prob)):
            if value is not None and not (0 <= value <= 100 and value % PROB_STEP == 0):
                raise PatternError(f"{name} must be 0..100 in steps of {PROB_STEP}")
        # every argument is checked: only now is anything written
        if sub is not None:
            code = 0 if sub == "none" else SUB_CODES[sub]
            self.raw[o + 1] = (self.raw[o + 1] & STEP_MARK) | code
        for name, value in (("prob", prob), ("sub_prob", sub_prob)):
            if value is None:
                continue
            n = (100 - value) // PROB_STEP
            if name == "prob":
                self.raw[o + 2] = (self.raw[o + 2] & 0xF0) | n
            else:
                self.raw[o + 2] = (self.raw[o + 2] & 0x0F) | (n << 4)
        if velocity is not None:
            self.raw[o] = velocity
            if velocity == 0:
                self._drop_extras(o)

    def clear_variation(self, variation):
        blk = self._blk(variation)
        for track in range(len(TRACKS)):
            for s in range(STEPS):
                o = self._step_offset(blk, track, s)
                self.raw[o] = self.raw[o + 1] = self.raw[o + 2] = 0
        for inst in TRACKS:
            for s in range(STEPS):
                o = self._motion_offset(blk, inst, s)
                self.raw[o] = self.raw[o + 2] = self.raw[o + 3] = 0

    def variation_summary(self, variation) -> dict:
        blk = self._blk(variation)
        out = {}
        for inst in TRACKS:
            steps = self.get_steps(blk, inst)
            if steps.strip("."):
                out[inst] = steps
        return out

    # ------------------------------------------------------------- motion

    def set_motion(self, variation, inst: str, step: int,
                   tune: int | None = None, ctrl: int | None = None):
        """
        Write per-step motion. `tune` is -128..127 (fine), `ctrl` is the raw
        CTRL byte. The presence mask must be set or the step is ignored.
        """
        blk = self._blk(variation)
        o = self._motion_offset(blk, inst, step)
        mask = self.raw[o + 3]
        if tune is not None:
            if not -128 <= tune <= 127:
                raise PatternError("tune must be -128..127")
            self.raw[o] = (tune + 128) & 0xFF
            mask |= MASK_TUNE
        if ctrl is not None:
            self.raw[o + 2] = ctrl & 0xFF
            mask |= MASK_CTRL
        self.raw[o + 3] = mask

    def get_motion(self, variation, inst: str, step: int) -> dict:
        blk = self._blk(variation)
        o = self._motion_offset(blk, inst, step)
        mask = self.raw[o + 3]
        return {
            "tune": self.raw[o] - 128 if mask & MASK_TUNE else None,
            "ctrl": self.raw[o + 2] if mask & MASK_CTRL else None,
            "mask": mask,
        }

    def clear_motion(self, variation, inst: str, step: int | None = None):
        """Clear motion on one step, or on every step when `step` is None."""
        blk = self._blk(variation)
        steps = range(STEPS) if step is None else [step]
        for s in steps:
            if not 0 <= s < STEPS:
                raise PatternError(f"step {s} out of range 0..{STEPS - 1}")
            o = self._motion_offset(blk, inst, s)
            self.raw[o] = self.raw[o + 2] = self.raw[o + 3] = 0

    # --------------------------------------------------------------- info

    def describe(self) -> dict:
        return {
            "name": self.name,
            "tempo": self.tempo,
            "kit": self.kit,
            "kit_panel": self.kit + 1,
            "scale": self.scale,
            "shuffle": self.shuffle,
            "variations": {
                v: self.variation_summary(v)
                for v in VARIATIONS
                if self.variation_summary(v)
            },
        }
