# Changelog

**English** · [Русский](CHANGELOG.ru.md) · [Home](README.md)

## 0.2.0 - 2026-11-30

- Add Fish S2 Pro Q4 GGUF: install it in Models, select it for a scene and generate with an existing voice profile.
- Build its pinned s2.cpp runtime locally with Metal acceleration, verified source archives and project-local dependencies. Apple Command Line Tools are required; full Xcode is not required.
- Reuse Fish emotion tags and pauses. The native backend has no seed control, so repeatable seed settings are hidden for this model.
- Find models by their full identifier or several search words, such as `fish q4`.

Verified on an Apple Silicon Mac with 36 GiB memory: native Russian synthesis, emotion markup, UI generation, playback and persistence. Short native tests peaked at 4.8-4.9 GiB process memory; this excludes the OS and other apps. M1 with 8 GB is not certified. Model files occupy about 3.58 GB. Existing Fish MLX remains available.

Validation: 129 Python, 47 Java and 78 frontend tests, production frontend build, repository and site checks. Seven new CodeQL signals were statically traced to operator-controlled installation paths and fixed build arguments, then individually marked as false positives; scanning remains enabled.

Update following the [storage guide](docs/storage.md). Keep projects, profiles and downloaded models. The source archive contains no weights or personal audio.

## 0.1.1 - 2026-11-07

- Fix first-time setup failing with `spawnSync pnpm ENOENT` when no global pnpm is installed ([#6](https://github.com/Evgenykravchenko/voice-studio/issues/6)).
- Use the pinned project's Node.js and pnpm ESM entry point for frontend installation and builds, including nested dependency checks.
- Add regression checks for a clean environment, paths with spaces and missing local tools. No global package installation is required.

Existing users: update the project source following the [update guide](docs/storage.md), stop a running studio and run `./scripts/studio.sh` again. Keep your data and models.

## 0.1.0 - 2026-11-04

First release of the local Voice Studio for macOS 14+ on Apple Silicon.

- Generate speech using a cloned, built-in or described voice, depending on the model.
- Create reusable voice profiles from recordings and review their transcripts.
- Download selected models from a catalog of 45 entries with isolated local runtimes.
- Assemble scenes with drag and drop, takes, waveform trimming, gain and pauses; export WAV or MP3.
- Record or upload audio for noise removal and voice restoration, with before/after comparison.
- Keep projects, takes, profiles and processing history locally, with English/Russian UI and light/dark themes.
- Install the required tools through the project launcher; model weights are downloaded separately.

Repository changes require PRs, CI and Conventional Commits. Release tags and
published assets are protected. Vite includes the 6.4.5 security patches.
The 138 existing CodeQL signals were individually traced and did not establish
an exploitable path in the supported deployment; regression tests preserve the
relevant controls. See [security review](docs/security-review.md).

This is an ordinary `v0.1.0` release, not a snapshot. It does not add Windows,
Linux, Intel Mac, public hosting or multi-user support. Speech quality and memory
requirements depend on the model. See [release status](docs/status.md) and [setup](docs/setup.md).
