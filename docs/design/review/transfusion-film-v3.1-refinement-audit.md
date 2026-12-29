# V3.1 refinement audit

## Evidence

The V3 MP4 was decoded across its full 41.25 s at 24 fps. Review used a 3 fps
contact sheet and the frame-addressable V3 source. The supplied 223.683 s Blood
reference was decoded across its duration and sampled for visual review. Reference
scene times below follow the approximate boundaries in the [blueprint](../blood-film-production-blueprint.md).
The review uses frame sampling and source timing, without real-time playback.
Reference audio was decoded to memory for energy and onset analysis only.
No reference audio or frames are included in the production.

The reference measured −14.0 LUFS, 2.8 LU LRA and −1.1 dBFS true peak.
V3 measured −13.3 LUFS, 4.1 LU LRA and −2.4 dBFS true peak. A broadband
10 ms onset analysis found competing V3 lag candidates at 86 and 127–129 BPM,
and reference candidates at 156–160 BPM. These are correlation candidates,
especially sensitive to subdivisions and sound effects. They establish no
verified reference tempo, instrument or perceived balance. V3's source specifies
128 BPM. The reference uses large scale changes, brief typography passages and
scans that carry attention into subsequent compositions.

The upstream [MIT license](https://github.com/anomalyco/blood/blob/dev/LICENSE)
and [third-party notices](https://github.com/anomalyco/blood/blob/dev/THIRD-PARTY-NOTICES.md)
provide no identified grant for the film soundtrack or effects. No explicit
permission was available. The V3.1 score and effects are original synthesis.

## Edit decisions

Times refer to V3. Windows are derived from `scene-v3.js` and
`film_score_v3.py`. Most V3 traveling masks run ±0.48 beat (0.45 s);
the close code pass repeats at equal strength and the baseline cursor cycles
independently every eight beats. V3's repeated impacts land on scene starts.
The reference comparisons describe analogous treatment, without implying
identical content or frame timing.

| V3 time | Evidence and problem | Reference relationship | V3.1 correction |
| --- | --- | --- | --- |
| 0–3.75 | The first headline is present immediately; the second scans in from 0.45 s. Long settled framing after the reveal. | 10–16 s moves from the reflected title to successive words. | Finish the question at beat 2.5, with a tonal accent and continued camera drift. |
| 3.75–7.50 | A full-width mask and near-code pass overlap the source. The operator grows during an eased scan. | 16–21 s gives code and figures different scales. | Short trace entry; source selection drives the operator between beats 9 and 12. |
| 7.50–11.25 | Scan follows shot progress while the sweep starts before the boundary; end of the scan drifts with the camera. | 110–116 s transforms one code field into another. | Align scan to beats 16.5–22.5, with a lead-in and a completion tick. |
| 11.25–15.00 | Same mask and foreground pass, then the expression settles early at beat 30.7. | 35–40 s shifts focus between code and a large figure. | Match cut at beat 24; expression settles at 26.5 with a short tick. |
| 15.00–18.75 | Check, test and result appear at hard thresholds near 15.45, 16.05 and 16.95 s. The title fades independently. | 122–134 s resolves test details in sequence. | Place check, test and result at beats 33, 34.5 and 36; reveal the result across that phrase. |
| 18.75–22.50 | Paired routes advance on shot progress, with repeated wipe at entry. Values pop on at thresholds. | 139–158 s tracks through structured verification fields. | Split entry, stagger values along the comparison from beats 41–46.75; remove the backbeat at failure. |
| 22.50–25.31 | The hard cut lands on the impact, but the 0.88-opacity red flash obscures the first failure frame. | 185–190 s uses a full-red value inversion briefly. | Keep the hard cut, lower flash to 0.40, converge the values and retain the falling tonal answer. |
| 25.31–29.06 | The same traveling mask precedes reduction; the reduced value appears before its route resolves. | 158–164 s carries motion through typography. | Converging entry; reveal the reduced value over beats 56–59. |
| 29.06–31.88 | A reverse layout arrives with another mask; the underline advances without a distinct cue. | 49–53 s resolves terminal details in order. | Match cut to the probe at beat 62 with a short tick and baseline glint. |
| 31.88–35.63 | The restored expression scans quickly; recheck appears at a fixed progress threshold. | 102–116 s highlights code before the next detail. | Gate the repair at beat 68, scan through recheck at 70.5, land the result at 73. |
| 35.63–38.44 | The large verification word is immediately present; the route settles independently of the score. | 152–158 s resolves highlighted states into a large result. | Converging mask and an eased type reveal against the beat-76 tonal resolution. |
| 38.44–41.25 | The title scans after the entry; the beat-84 hit can precede the completed wordmark. | 178–180 s underlines the closing identity before the epilogue. | Start the reveal during the beat-81.66 rise, complete it at 84, then reveal the taglines. |

The first V3.1 render's boundary strips exposed weak joins at the generated
expression, probe and title. The second pass replaces the first two with
instant match cuts, adds a shared baseline glint, reduces the failure flash
and advances the title lead-in. The [sync map](../transfusion-film-v3.1-sync-map.md)
records the resulting events.
