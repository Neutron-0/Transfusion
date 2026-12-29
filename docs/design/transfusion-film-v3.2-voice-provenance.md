# V3.2 generated narration provenance

The narration is synthetic speech generated locally with Kokoro v1.0 using
the stock `am_michael` preset. No Blood narrator recording, voice clone or
reference audio was used. No human performance is claimed.

The [Kokoro model card](https://huggingface.co/hexgrad/Kokoro-82M) identifies
Apache-2.0 model licensing and credits the Koniwa and SIWIS training datasets
under CC BY 3.0 and CC BY 4.0 respectively. See the card for attribution
links. The [voice documentation](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md)
describes the presets. Inference used kokoro-onnx 0.7.0 and ONNX Runtime
1.32.0, with the [v1.1 model files](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1).

The downloaded ONNX model SHA-256 is
`beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a`.
The voice pack SHA-256 is
`bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d`.
Weights are downloaded separately and are excluded from the repository.

Three presets were generated at normal speed. Michael was selected for
timing fit and its upstream quality grade. This selection was not based on
verified subjective listening. The approved script was shortened in several
places to leave space between lines without time stretching.

The selected individual PCM clips and their timing manifest are in
`docs/assets/audio/v3.2-voice-clips`. Regenerate takes with
`scripts/generate_narration_v32.py` in an environment with
`kokoro-onnx==0.7.0` and `soundfile`. Supply the downloaded model and voice
pack paths using the script's arguments. Rebuild the processed voice, mix
and clean-picture mux with `python scripts/finalize_narrated_v32.py`.
This last step uses FFmpeg and the committed clips and stems, with no model
download required.
