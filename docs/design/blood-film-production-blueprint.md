# Blood film production blueprint

## Reference and scope

The supplied local video was inspected at 1080p using FFmpeg, FFprobe and timestamped frame contact sheets. It runs 223.683 seconds at 60 fps with stereo AAC audio at 48 kHz. The reference is the [official Blood introduction](https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681), linked from the [Blood README](https://github.com/anomalyco/blood). The local file was supplied by the user. Its provenance has not been independently authenticated by a byte-for-byte comparison.

The boundaries below are editorial scene estimates from one-second samples. They are suitable for planning, with approximately one to two seconds of uncertainty. They do not claim frame-accurate cuts. Reference frames and audio remain outside the repository. No reference footage, artwork, audio or effects should be included in the production.

## Visual treatment

The opening is a rendered, warmly lit interior with a red character, followed by a luminous red serif title over a reflected surface. Most of the film uses near-black backgrounds, deep red illumination and fine glowing red strokes. Pale highlights and occasional full-red fields provide variation. The type alternates between very tall, narrow, high-contrast serif display lettering, small monospaced code, and occasional restrained sans-serif text. Large words and figures occupy substantial frame area. The code and chart scenes use asymmetric layouts with generous empty space and clear visual hierarchy.

Movement includes slow pushes, cropped type passing the frame, vertical and horizontal scans, text appearing in sequence, tracking across technical diagrams, and brief rotations or scale changes. Some transitions travel through letterforms or match a moving line into the next scene. The film alternates readable holds with rapid passages. The closing returns to a rendered character scene after a short greeting. Exact font identification and camera parameters remain unverified.

## Timecoded scene breakdown

Each audio number is mono downmixed RMS in dBFS for that interval, measured from the supplied file. The numbers describe signal level, including music and effects together. Individual sound effects, instruments, reverberation and stereo placement have not been identified by listening. Motion descriptions reflect the sampled frames; transitions are approximate.

| Time | Picture, type and composition | Motion and transition | Audio RMS | Narrative role |
| --- | --- | --- | ---: | --- |
| 00:00–00:10 | Warm, dim rendered lobby. A red character emerges from a lit elevator into a symmetrical wide view. No headline. | Slow forward movement and character action lead into darkness. | −20.2 | Establishes the visual world. |
| 00:10–00:14 | Large red serif BLOOD title centered above a reflective, rippling surface on black. | Reflection undulates; title gives way to a sparse text card. | −15.9 | Reveals the name. |
| 00:14–00:16 | Stacked narrow sans-serif introduction, then large serif NUMBERS. on black. | Words arrive in sequence, with a quick scale change into the technical section. | −18.9 | Introduces quantitative evidence. |
| 00:16–00:21 | Small red monospaced code in paired panes, followed by oversized 60% FASTER at left and comparison bars at right. | Vertical cursors scan code; bars extend into the next comparison. | −16.5 | Connects code with measured performance. |
| 00:21–00:29 | Paired compression and decompression illustrations, narrow stacked red bars and large serif multiplier text. | Vertical streams enter the paired stacks; text changes as the view tracks between them. | −15.9 | Explains related operations visually. |
| 00:29–00:35 | JSON code on a dark field, with red highlights and comparative bars. | Typed lines and an advancing highlight give way to bars. | −16.7 | Adds another measured example. |
| 00:35–00:40 | Code detail and large 1.52× figure, using the same dark red visual system. | Highlight and scale changes shift attention between code and figure. | −16.5 | Continues the benchmark sequence. |
| 00:40–00:49 | Dense rows and timing comparisons, with prominent figures and thin bars. | Rows scroll and bars advance; the view shifts to an interface example. | −16.1 | Broadens the scale of the demonstrations. |
| 00:49–00:53 | Terminal-style interface mockup, small monospaced text on black. | Text and interface details resolve in sequence. | −15.6 | Shows a practical interface. |
| 00:53–01:05 | Tiled benchmark field with large size and speed figures, red on black. | Tiles and numbers shift in emphasis, maintaining a regular grid. | −16.0 | Summarizes multiple comparisons. |
| 01:05–01:12 | Tilted handheld-game image and performance bars against black. | A perspective move brings the example forward. | −17.2 | Changes scale and texture. |
| 01:12–01:20 | Large serif words NUMBERS and LIGHT, with restrained space around them. | Words bounce or move across the frame into the next typographic passage. | −15.6 | Marks a change of chapter. |
| 01:20–01:30 | Large stacked words SMALL, BROKEN and FAST TO ITERATE ON. | Cropped letters and fast changes in scale carry the rhythm. | −15.8 | Introduces language design goals. |
| 01:30–01:41 | Compiler and standard-library text at left; dense code field and 150 ms timing bar at right. | A bright scan travels through the field; the camera passes through enlarged code. | −15.7 | Connects compilation with a visual timing demonstration. |
| 01:41–01:50 | Language features and memory-related serif headlines with small repeated red elements. | Text and bracket-like forms slide and replace one another. | −15.6 | Moves from speed to language features. |
| 01:50–01:56 | Rust code changes into a dense field of small glyph-like forms, then a Blood code line. | The code disperses and resolves into the next line. | −15.1 | Illustrates a language transition. |
| 01:56–02:02 | Built-in effect title and a compact highlighted function block. | Box edges and function details assemble in sequence. | −15.7 | Introduces effects. |
| 02:02–02:14 | Code, timing and test highlights in compact technical layouts. | A scan and changing highlights focus attention on individual test steps. | −15.9 | Connects execution to testing. |
| 02:14–02:19 | Cached test results and sequential zero values. | Results resolve in short successive beats. | −16.3 | Shows repeated test execution. |
| 02:19–02:25 | Verification paths and grid-like technical diagrams. | Focus travels across connected cells. | −16.0 | Introduces the verification model. |
| 02:25–02:32 | Dense state visualization with a prominent 39,648 STATES figure. | The state field changes shape and resolves into a labeled panel. | −16.0 | Communicates the scale of state exploration. |
| 02:32–02:38 | Seven highlighted cells and 7 of 7 CAUGHT in large serif type. | Cells illuminate, followed by a brief inverted emphasis. | −15.6 | Presents the detection result. |
| 02:38–02:44 | Oversized tilted BLOOD lettering, moving into a titled filmstrip. | The view travels through a letter into the next section. | −15.1 | Bridges to a creative application. |
| 02:44–02:53 | Film frames and rendered scenes alternate with a montage and editing views. | Short cuts and a moving filmstrip increase visual density. | −14.5 | Demonstrates a creative use case. |
| 02:53–03:00 | Software names and a command line resolve into an underlined BLOOD title. | Tiles change; a line draws beneath the title. | −15.7 | Extends the application sequence into a brand beat. |
| 03:00–03:05 | Benchmark timeline and large speed figure on the dark field. | A timing line advances. | −16.0 | Recalls the performance theme. |
| 03:05–03:10 | Bright red field with dark typographic emphasis. | The inversion provides a strong change of visual value. | −15.3 | Delivers a forceful statement. |
| 03:10–03:17 | Large words, hatched text and rough-edged graphic treatment. | Type changes texture and moves through the frame. | −15.7 | Shifts from technical proof to closing rhetoric. |
| 03:17–03:25 | Red-on-black statements including HARDest, PROUDEST and HACKER NEWS. | Words appear in succession with brief holds. | −15.7 | Builds the closing message. |
| 03:25–03:30 | Year and Blood title on a dark red textured field. | The statement settles before the greeting. | −15.4 | Summarizes the film's closing claim. |
| 03:30–03:34 | Small warm star-like light and centered Merry Christmas greeting. | The field fades toward black. | −17.3 | Gives the film a seasonal sign-off. |
| 03:34–03:43.683 | Rendered red-lit mechanical scene returns to the character in a cockpit. | Rapid cuts resolve into a final character hold. | −19.9 | Acts as a separate epilogue. |

## Audio progression and limits

FFmpeg ebur128 measured −14.0 LUFS integrated, 2.8 LU loudness range and −1.1 dBFS true peak. The opening is quieter than the main title. The technical middle generally stays near −16 dBFS RMS, with a stronger 02:44–02:53 passage. The greeting and epilogue recede in level. Silence detection at −45 dBFS found intervals near 00:10.046–00:10.583, 02:37.337–02:37.859, 03:33.108–03:33.985 and 03:42.722–03:43.683. These are threshold crossings, not verified musical rests.

The signal has low, mid and high frequency energy and changing transients. An onset autocorrelation test produced several competing tempo candidates, so a reliable beat or meter cannot be stated. Stereo is present in the source, but stereo width and spatial treatment have not been assessed perceptually. The measurement does not separate the score from effects. Instrumentation, synth timbre, individual impacts, reverb tails, musical phrasing and mixing judgments require listening. No reference audio should be extracted for reuse.

Before audio production, audition the supplied video on speakers and headphones and record perceived instrumentation, pulse, scene accents, transition tails, stereo placement and ending. The numerical targets above are starting points for an original mix. They do not establish a soundtrack composition.

## Proposed Transfusion mapping

A compact 58-second version is proposed. This duration is a production choice and compresses the reference's longer benchmark chapters. Use original typography, footage, graphics and sound. Keep the broad dark/red visual language, restrained glow, deliberate negative space and alternation of code with display type.

| Transfusion time | Scene | Reference principle and execution |
| --- | --- | --- |
| 00:00–00:05 | Opening | An original close view of source text resolves out of darkness. Slow push, restrained warm highlights. |
| 00:05–00:10 | Identity | Reveal a custom editable serif Transfusion wordmark on black with a subtle original reflected-light treatment. |
| 00:10–00:18 | Translation | Match a moving scan between authentic Python source and generated Blood. Use readable code crops and short display headings. |
| 00:18–00:25 | Build | Show captured successful Blood compilation, with a short progress accent grounded in the actual event. |
| 00:25–00:32 | Verification | Pair the input and observed outputs. Hold the sampled-agreement qualification long enough to read. |
| 00:32–00:39 | Failure | Reveal the actual changed operator and mismatch. Use a stronger red emphasis and a brief pause. |
| 00:39–00:45 | Reduction | Focus on the recorded reduced input and regression path. Match the selection line into the repair. |
| 00:45–00:51 | Repair | Restore the expression, show the successful build and rerun verification. |
| 00:51–00:58 | Close | Resolve into the wordmark and concise closing line, then fade to black with an original audio tail. |

The recorded evidence in [demo-capture.json](../assets/demo-capture.json) includes translation, generated code, builds, sampled agreement, the mutation, mismatch and repair. Use the captured strings and their qualifications. The reduction shown is one byte to one byte, so avoid depicting a size improvement that the capture does not demonstrate. No benchmark claims are available from this capture.

## Production specification

Use a 1920 × 1080 master. Build editable type and SVG wordmark artwork with optical spacing and a limited number of deliberate glyph changes. Choose a licensed display serif and monospace family, then record their names and licenses. Keep technical text legible at normal playback size. Render original source-driven motion with a consistent red palette and restrained bloom. Avoid decorative circuitry, stock particles and unrelated geometric motifs.

The production request authorized original audio decisions using the measured evidence where listening was unavailable. Compose an original score and effects synchronized to the scene events. Keep separate editable music, ambience, transition and interaction stems where practical. Preserve a full stereo mix and the source project. Use the reference loudness measurement as a comparison target, subject to listening and peak checks. Do not reproduce its melody, recordings or effects.

## Review and release gate

Compare the reference and production side by side at matched playback size. Check opening and closing rhythm, type hierarchy, framing, motion, transition continuity, color and legibility. Verify every terminal claim against the capture or a fresh execution. Listen for balance, transitions, stereo compatibility and ending. Record remaining differences and improve the production before release.

Visual reference review and signal measurement are complete. Subjective audio review remains open. The subsequent production request authorized original audio decisions using these measurements. See [audio production notes](audio-production-notes.md) for the listening checklist.
