# V3 creative audit

## Material reviewed

The user-supplied 223.683 s Blood reference was decoded again into local sheets at 3 s intervals across its full duration. Detail sheets from the earlier review were also inspected. FFprobe identifies 1080p60 and stereo AAC at 48 kHz. The 36 s V2 was decoded into a fresh full-film sheet at 1 fps and inspected alongside its source scene code and score. The reference remains outside the repository.

The reference's opening uses a lit doorway and character movement before the reflected title at 10 s. At 15–21 s code scans lead into large comparative figures. At 110–116 s a field of glyphs bridges the source and target. At 134–158 s test results and verification diagrams build toward an inverted result. At 180–210 s short typographic statements alternate with a sparse closing light. Depth comes from the moving foreground, changes in scale and the relationship of detailed fields to large type. The reference's rendered character scenes have no equivalent in the technical demonstration.

Fresh FFmpeg measurement of the reference gives −14.0 LUFS and −1.1 dBFS true peak. Its opening is quieter than its title and technical passages. The existing onset analysis has competing tempo candidates, including 85.9, 231.3 and 125.3 BPM. A stable reference tempo and individual instruments remain unverified by listening. V2 measures −14.0 LUFS and −2.4 dBFS true peak. Its score uses a 120 BPM grid and repeated kick, hats and lead. Signal measurements establish presence and require listening to assess perceived impact.

## Edit comparison

| V2 time | Reference analogue | Evidence and change |
| --- | --- | --- |
| 0–4 | 0–14 s | V2 opens with the label Source and a fixed expression. The reference establishes a moving environment. Open on a large expression and question, with near and distant source planes already moving. |
| 4–7 | 10–14 s | V2 repeats the title at two scales. Keep the identity for the resolution and use the opening's moving baseline to lead into source. |
| 7–13 | 110–116 s | V2 alternates almost identical code layouts. The reference changes the material within the frame. Sweep from the source expression into the generated function across overlapping planes. |
| 13–17 | 90–101 s | V2's Compile and Built words alternate with short output holds. Follow the actual function into a scan and expose the Blood VM test result at reading size. |
| 17–21 | 134–145 s | V2 uses two lines and a separate Matched card. Use corresponding input positions and converging traces, with a sampled-agreement qualification. |
| 21–25 | 152–158 s | V2's inversion has impact but the surrounding shots repeat its headline. Break the aligned paths at the changed operator and retain the actual 2 != 1 failure. |
| 25–28 | 145–158 s | V2 presents a static one-byte result. Move from the passing zero probe to the failing one probe, exposing the actual VM results. |
| 28–32 | 116–134 s | V2 cuts through repair and recheck cards. Restore the operator in place and carry the converging traces into the passing test. |
| 32–36 | 205–210 s | V2 repeats the same logo composition. Let the approach settle into a reflected wordmark and two closing lines with a distinct musical release. |

V2's 27 cuts conceal a repeated layout. The renderer applies a small per-shot zoom, a fixed right-hand code texture and repeated scan rules. These moves reset at boundaries. V3 uses a shared moving baseline, projected planes, continuous camera coordinates and overlapping entry and exit. The score follows a varied 3+3+2 accent cycle, with a breakdown at the mismatch and a return at repair.

Fresh VM evidence was captured with `python scripts/capture_film_v3.py --out .lab/v3-reduced.json`. The native capture failed because Clang was unavailable. The film uses the successful VM compilation and execution, and labels it accordingly. Transfusion's integer reducer shrank input 16 to 1 using real VM probes. Zero passed and one failed.
