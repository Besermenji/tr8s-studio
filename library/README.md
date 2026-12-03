# Pattern library

Tracks built by `track.create` and exported with `pattern.export`.
Load one back with `pattern.import`, into any slot:

```
tr8s call pattern.import '{"slot": "8-12", "pattern": <the json>}'
```

Each carries its style, key and seed, so it can be rebuilt or varied
rather than only replayed. Melodies are stored as note names against
the tone's measured root; they need `MOTION [ON]` and Coarse Tune on
that instrument's CTRL knob to be audible.

| file | style | key | tempo | variations | with a line |
|---|---|---|---|---|---|
| `hypno.json` | hypnotic | F# phrygian | 132 | 8 | 3 |
| `peaktime.json` | techno | C minor | 138 | 8 | 3 |
| `acidtrax.json` | acid | A minor | 138 | 8 | 3 |
| `dubtech.json` | dub | D minor | 118 | 8 | 3 |
| `hardtek.json` | hard | G phrygian | 146 | 8 | 3 |
| `minimal.json` | hypnotic | F# phrygian | 129 | 8 | 3 |
| `broken.json` | broken | E minor | 133 | 8 | 3 |
| `slowjam.json` | lofi | A minor | 110 | 8 | 3 |
| `rollers.json` | dnb | F minor | 174 | 8 | 3 |

## What each one is

**HYPNO** — 5- and 7-step cycles against the four. F# phrygian, 132 BPM.

**PEAKTIME** — driving peak-time techno. C minor, 138 BPM.

**ACIDTRAX** — 303 line with accents over 16th hats. A minor, 138 BPM.

**DUBTECH** — soft kick, offbeat stabs, space. D minor, 118 BPM.

**HARDTEK** — rolling kick, no room left. G phrygian, 146 BPM.

**MINIMAL** — sparse, an arpeggio turning under it. F# phrygian, 129 BPM.

**BROKEN** — the kick syncopates. E minor, 133 BPM.

**SLOWJAM** — soft and behind the beat. A minor, 110 BPM.

**ROLLERS** — two-step at 174. F minor, 174 BPM.

## FM-1 parts

A track made with `track.create`'s `synth` argument can be kept with
`library.save`, which adds a `"synth"` block next to `_meta`: the inputs of the
FM-1 parts (`target`, `voicing`, `key`, `energy`, `seed`, `length`, `override`,
`arrange`, `bars`), not the notes, and not the FM-1 project slot, so a replay
never overwrites one. `library.load` returns it, and `synth.send` with those
inputs rebuilds the same parts. Files written by `synth.export` go in
`synth/` (`.json`, `.mid`, `.syx`); `library.list` does not list them.

## Sets

`set.build` (or `tr8s set FILE.json`) writes a set to `sets/`:
`NAME.json` holds its tracks with every default filled in and every seed fixed,
so `tr8s set` on that file builds the same set again, and `NAME.md`
is the cue sheet to play it from. `library.list` does not list them.

## Where your own files go

`sets/`, `synth/` and the tracks `library.save` keeps are written under
`$TR8S_SETS`, so they can live outside this repo:

```
export TR8S_SETS=~/my-music
```

The value is an absolute path (`~` is fine); a relative one is refused.

Unset, they go here in `library/`, where git ignores `sets/` and `synth/` but
not a saved track. With it set, `library.list` and `library.load` see both the
tracks in this directory and the saved ones; a saved track hides one here of the
same name.
