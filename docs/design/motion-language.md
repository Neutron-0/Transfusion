# Motion language

## Hierarchy

The camera leads, the selected code or result follows, and the surrounding code recedes. Each shot inherits the preceding baseline or focal expression. Background text stays low contrast and uses the captured source. Foreground type remains sharp at its reading position.

## Timing

The score runs at 128 BPM. Shot boundaries are specified in beats in `docs/film/scene-v3.js`. Ease camera approach and departure with smoothstep, using a short linear scan for translation. Anticipate major changes over half a beat and settle the result over one beat. Readable results receive longer holds. The mismatch interrupts the pulse for emphasis.

## Space and continuity

Use projected planes with different depths and a shared camera position. Near planes move faster than distant ones. Clip planes at the frame edges as the camera travels. The illuminated baseline continues through the translation scan and the comparison traces. The changed operator shifts the trace out of alignment. The repaired trace converges into the wordmark's reflection.

## Type and light

Use the approved outlined wordmark, Georgia or the system serif for display, and Consolas or a monospace fallback for code. Reveal text with directional masks and modest tracking. Reserve full red for the mismatch accent. Use a dark field, a restrained red pool of light and fine fixed grain. Keep code pale enough to read. Blur belongs to reflected light and distant planes; hold essential text in focus.

## Transitions

Use a moving scan, a foreground code pass, a matched operator position or a short exposure change to connect shots. Avoid a uniform dissolve. The closing reflection remains in motion as the title settles.
