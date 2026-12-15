# Forever arena

Model agents search for higher-DPS WoW Forever builds, scored by the unmodified WoWSims Forever simulator
in `upstream/`. To set it up, run the dashboard and run rounds on any model, follow
[docs/running-rounds.md](docs/running-rounds.md); the engine, profiles and gear policy are in [README.md](README.md),
the round design in [arena/README.md](arena/README.md).

- Never edit `upstream/`: `tools/build.sh` refuses to build with upstream changes. Our engine code is `engine/`.
- Run state lives outside the repository, in `FOREVER_ARENA_STATE` (default `~/.cache/forever-arena`).
- `python3 arena/profiles.py check` checks every profile is legal and simulates.
- Known simulator behaviours agents must not rely on are in `docs/simulator-issues.md`.
