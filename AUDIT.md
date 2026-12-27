# ARCON Phase 1 audit

Date: 2026-12-24. Based on the clones in `references/`.

**How this was checked:** Ultron, OpenJarvis and Pipecat findings come from selected source files. OpenClaw findings come mostly from its own docs. OpenClaw and Pipecat have since been run together in a small test: see [voice-test/README.md](voice-test/README.md) for measured delays and limits.

## Decision

| Part | Pick | How we use it |
|---|---|---|
| Brain, agents, memory, scheduling, device pairing | **OpenClaw** (MIT) | Run it unmodified, configure and extend it |
| Live voice pipeline | **Pipecat** (BSD-2) | Library |
| HUD orb, Pilot, voice ID, redaction | **Ultron** (Apache-2.0) | Copy selected files |
| Wake word | **openWakeWord** (Apache-2.0 code) | Library, with our own trained "ARCON" model |

This replaces the earlier idea of using OpenJarvis as the brain.

## Why not OpenJarvis as the brain

- **Its agent replies are not really streamed.** `server/stream_bridge.py` runs the whole agent, then splits the finished text into words with a 12 ms delay. A voice assistant would stay silent until the full answer was ready.
- **No device layer found.** A search for pairing or remote device hosting found nothing relevant. We would have to build it.
- **No automatic model failover found** in the engine files searched. It routes by model name.
- Much of it is research code: evals and learning are about 52,000 lines.
- Its security modules, approval queue and memory trust tiers are good reference material.

## Why OpenClaw

- One server (the Gateway) with paired devices (nodes) is already its design, matching our server-plus-clients plan.
- It has Android, Linux and Windows companion apps. The Windows app lives in a separate repo, `openclaw/openclaw-windows-node`.
- A device can publish its own MCP tools to the server. Pilot can plug in this way without changing OpenClaw.
- Built-in model fallback chains, with Ollama, OpenRouter, NVIDIA, Groq and Google extensions.
- Memory is plain Markdown files, readable and easy to back up.
- Pipecat already ships an OpenClaw Gateway client.

**Costs:** it is very large (about 70,000 files), TypeScript, and changes fast. We pin a version and do not fork it.

## What Ultron really is

- A renamed copy of all of OpenJarvis. 1,458 source files are identical apart from the name.
- Its voice brain (`ultron_brain.py`, 2,970 lines) does not import the OpenJarvis agents, memory, tools or scheduler.

| Ultron piece | Verdict | Reason |
|---|---|---|
| Orb (`neuralOrb.ts`, `orbStates.ts`) | **Copy** | Standalone WebGL2; imports nothing else from the app |
| Pilot (`pilot_mode.py`, `desktop_control.py` and helpers) | **Copy and adapt** | Strong safety checks; some calls into the brain must be cut |
| Voice ID (`voice_id.py`) | **Copy** | 172 lines, nearly standalone |
| Redaction and action log (`ultron_safety.py`) | **Copy** | Small and useful |
| Metallic voice effect (`ultron_voice.py`) | Optional | Small filter that works on any voice |
| HUD page (`UltronPage.tsx`) | **Rebuild around the orb** | 2,762 lines tied to Ultron's own API |
| Listening loop (`ultron_desktop.py`) | **Skip** | See below |
| Brain, self-modifying code, bug bounty tools | **Skip** | Not needed; self-modification adds risk |

### Problems in Ultron's voice loop

- The wake word is a tiny Whisper model transcribing every loud sound, not a wake-word engine. The file's own header says openWakeWord, which is not what the code does.
- Speech is detected by loudness, so noisy rooms will cause trouble.
- No echo cancellation. It guesses whether it heard itself by comparing words.
- Each sentence is fully downloaded before it plays.

Pipecat covers these with Silero VAD, a bundled turn-detection model, interruption handling and WebRTC transport. Echo cancellation comes from the client, for example the browser.

## Other repos

| Repo | Verdict |
|---|---|
| `faster-whisper`, `silero-vad`, `kokoro` | Used through Pipecat, not directly |
| `litellm` | Hold. OpenClaw already does failover |
| `mem0` | Hold. Try OpenClaw's memory first |
| `livekit-agents` | Skip. Its own models may only be used inside LiveKit Agents |
| `letta` | Empty shell; the code moved to `letta-ai/letta-code`. Skip |
| `open-interpreter` | Now a coding agent derived from OpenAI Codex. Skip |
| `ovos-core` | Skip |
| `openjarvis` | Reference only |

## Architecture

```
 Windows PC / Ubuntu desktop / Android / browser
   mic, wake word, speaker, HUD orb
   Windows only: Pilot, as an MCP server on an OpenClaw node
              |
         Tailscale
              |
 Ubuntu home server
   Pipecat voice server:  speech -> text,  text -> speech
   OpenClaw Gateway:      agents, memory, schedules, approvals
   Models:                free cloud APIs, then local Ollama
```

## Risks to handle

1. **OpenClaw device permissions.** Its docs say command approvals on a node default to `full` with `ask: "off"`. Tighten this before pairing any device.
2. **Voice ID is a filter, not a lock.** Clips with under 0.8 s of speech are let through, and so is everyone if the model fails. Risky actions need confirmation on a trusted device.
3. **Pilot confirmations** must be enforced in our own code when it moves to MCP, not left to the model.
4. **Wake word licence.** openWakeWord's ready-made models are non-commercial. Training our own also needs data with suitable terms.
5. **Free API limits** change without notice, so the local fallback has to work.
6. **mem0 and OpenJarvis include PostHog analytics.** OpenJarvis has it off by default. Check mem0 before ever using it.

## Attribution to keep

- Ultron and OpenJarvis: Apache-2.0 licence and Ultron's `NOTICE`.
- Voice ID model (WeSpeaker): CC BY 4.0.
- If the humanoid HUD look is used: Lee Perry-Smith head scan, CC BY 3.0.

## Next: a thin working slice

1. OpenClaw Gateway running with one free model and one fallback.
2. Pipecat talking to it, from a browser page with the orb.
3. Measure the time from end of speech to first sound.
4. Compare Kokoro, Piper and Edge voices by ear.

If OpenClaw is too slow or awkward for voice, this shows it before we build on top of it.
