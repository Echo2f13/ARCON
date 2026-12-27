# Third-party notices

ARCON itself is licensed under [GPL-3.0-or-later](LICENSE). The parts below belong to others and keep their own licenses.

## Included in this repository

| What | Where | License |
|---|---|---|
| [Open Ultron](https://github.com/codeWithNitish01/OpenUltron), Copyright 2026 Nitish, based on [OpenJarvis](https://github.com/open-jarvis/OpenJarvis), Copyright The OpenJarvis Authors and contributors | The orb in `app/ui`, `phone/ui`, `voice-test/web` and `design/hud`, and the window matching in `voice-test`. Changed for ARCON | Apache-2.0: [license](app/ui/LICENSE-ultron), [notice](app/ui/NOTICE-ultron) |
| [Saira](https://github.com/Omnibus-Type/Saira), Copyright 2020 The Saira Project Authors | `app/ui`, `phone/ui` | OFL-1.1: [license](app/ui/LICENSE-saira) |

## Downloaded when you install or build ARCON

These are not in this repository. Each comes with its own license text.

| Project | Used for | License |
|---|---|---|
| [OpenClaw](https://github.com/openclaw/openclaw) | Conversation | MIT |
| [Pipecat](https://github.com/pipecat-ai/pipecat) | Live voice | BSD-2-Clause |
| [Ollama](https://github.com/ollama/ollama) | Running the local model | MIT |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Hearing | MIT |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Noticing when somebody talks | MIT |
| [Kokoro](https://github.com/hexgrad/kokoro) | ARCON's voice | Apache-2.0 |
| [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) | Running that voice | MIT |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Its name on the phone, and telling voices apart | Apache-2.0 |
| WeSpeaker ResNet34 voice model, by the [WeSpeaker](https://github.com/wenet-e2e/wespeaker) authors | Telling voices apart | CC BY 4.0 |
| [ShazamIO](https://github.com/shazamio/ShazamIO) | Recognising songs | MIT |
| [edge-tts](https://github.com/rany2/edge-tts) | Voices for other languages | See the project |

The complete lists, with exact versions, are in `voice-test/uv.lock`, `voice-test/brain/package-lock.json` and `app/package-lock.json`.
Models such as Qwen and NVIDIA Nemotron have their own terms, set by their makers.
