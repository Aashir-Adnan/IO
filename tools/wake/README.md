# Training the "Hey IO" head (offline, developer-only)

Runs on a developer machine, never in the app. The shipped result is
`io_assistant/wake/models/hey_io.npz` (a 1536-64-1 MLP, ~400 KB). Nothing here
uses anyone's recorded voice: positives are Kokoro TTS ("Hey IO" in 28 voices,
4 speeds, 5 spellings), negatives are Kokoro near-miss phrases plus
LibriSpeech read speech (CC BY 4.0). Never add a person's own recordings.

    # 1. synthetic clips (Kokoro model must be in ~/.local/share/io/kokoro)
    io-heavy uv run python tools/wake/gen_tts.py OUT pos
    io-heavy uv run python tools/wake/gen_tts.py OUT neg
    # 2. read speech: LibriSpeech parquet shards from HuggingFace (openslr/librispeech_asr)
    uv run --with pyarrow --with soundfile python tools/wake/prep_speech.py train.parquet OUT/train.npy 7200
    uv run --with pyarrow --with soundfile python tools/wake/prep_speech.py test.parquet  OUT/test.npy 1e9
    # 3. train (holds out 6 voices) and evaluate in streaming mode
    io-heavy uv run python tools/wake/train.py OUT
    io-heavy uv run python tools/wake/evaluate.py OUT

Alignment note: an embedding lags its audio by `EMBED_LAG` samples
(`io_assistant/wake/features.py`); positive windows are the ones that end 0-4
frames after the phrase ends.
