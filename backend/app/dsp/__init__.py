"""SingLab audio engine.

Each stage lives in its own module so a component can be replaced
(e.g. swapping classic pitch correction for an AI model) without touching the rest:

- audio_io  : load / save / encode
- analysis  : key, chords and tempo detection from the backing track
- quality   : recording quality checks
- align     : latency compensation and phrase timing alignment
- cleanup   : noise, reverb and playback-bleed reduction
- pitch     : pitch tracking, correction planning and formant-preserving shifting
- harmony   : chord-aware harmony voices from the user's own voice
- mix       : vocal chain, reverb and final mix
- pipeline  : orchestrates all of the above into one process
"""

SR = 44100
