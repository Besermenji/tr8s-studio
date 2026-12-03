"""The rework cue sheet names the bank, pads and kits of the spec it was made from."""

from datetime import date

import pytest

from tr8s import cuesheet, rework
from fake import load_fixture_pattern
from tr8s.pattern import Pattern


def _entries(*panels):
    slot = lambda p: (int(p.split("-")[0]) - 1) * 16 + int(p.split("-")[1]) - 1
    return [{"panel": p, "kit_panel": slot(p) + 1} for p in panels]


def test_a_whole_bank_8_reads_as_it_always_has():
    entries = _entries(*[f"8-{n:02d}" for n in range(1, 17)])
    assert cuesheet._rework_rig(entries)[:2] == [
        "TR-8S only, no laptop. The set is bank 8: hold PTN SELECT, press pad 8, release, then pads 1-16 "
        "are the set.",
        "Each pattern 8-NN plays its own kit (8-01 → kit 113 … 8-16 → kit 128) and its own tempo. That "
        "needs UTILITY → GENERAL: KitSel = PTN and TempoSrc = PTN (setup below)."]
    assert f"{cuesheet._bank_names(cuesheet._banks(entries))}, {cuesheet._kit_range(entries)}" == \
        "bank 8, kits 113-128"


@pytest.mark.parametrize("panels, where, kits, head", [
    (("2-01", "2-02", "2-03"), "The set is bank 2: hold PTN SELECT, press pad 2, release, then pads 1-3 "
     "are the set.", "(2-01 → kit 17 … 2-03 → kit 19)", "bank 2, kits 17-19"),
    (("3-05",), "The set is bank 3: hold PTN SELECT, press pad 3, release, then pad 5 is the set.",
     "(3-05 → kit 37)", "bank 3, kit 37"),
    (("1-09", "1-02", "1-04"), "then pads 2, 4 and 9 are the set.",
     "(1-02 → kit 2 … 1-09 → kit 9)", "bank 1, kits 2-9"),
    (("2-16", "3-01"), "The set is on banks 2 and 3: to change bank, hold PTN SELECT, press the bank's "
     "pad, release.", "Each pattern plays its own kit (2-16 → kit 32 … 3-01 → kit 33)",
     "banks 2 and 3, kits 32-33"),
])
def test_the_rig_lines_follow_the_slots(panels, where, kits, head):
    entries = _entries(*panels)
    rig = cuesheet._rework_rig(entries)
    assert where in rig[0] and kits in rig[1] and "bank 8" not in " ".join(rig)
    assert f"{cuesheet._bank_names(cuesheet._banks(entries))}, {cuesheet._kit_range(entries)}" == head


def test_the_rendered_sheet_names_the_specs_bank(tmp_path):
    p = Pattern.from_bytes(load_fixture_pattern())
    p.kit = 64
    (tmp_path / "pattern_032.bin").write_bytes(p.to_bytes())                   # 3-01
    spec = {"name": "t", "slots": [{"slot": "2-01", "source": "3-01", "bpm": 120, "label": "ONE"}]}
    md = cuesheet.render_rework(spec, rework.plan(spec, tmp_path), date(2026, 12, 3))
    assert "minutes · bank 2, kit 17" in md and "press pad 2, release, then pad 1 is the set." in md
    assert "bank 8" not in md and "8-NN" not in md
