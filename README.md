# Sim Mind

A Sims 4 script mod that brings Claude into the game. It is its own mod: it doesn't need Overtime or any other mod,
and it works alongside them.

- **Talk with Claude:** click any Sim, type a line, and Claude answers as that Sim (traits, mood, age, career,
  household and relationship are sent along), shown as their speech and acted out with a social the game allows.
  Romance is never offered for children, teens or family. Memory per Sim survives saves.
- **Furnish around here:** Claude picks furniture kinds and spots; the mod finds real catalog objects of those
  kinds from packs the player owns, checks each spot with the game's own placement test, charges the household
  (or not, with the free switch) and can undo with a refund. Walls, floors, roofs, rooms and terrain can't be made
  by a script mod.
- **Make a new Sim** from a description, with a personality note Claude then plays.

## How it reaches Claude

The game's Python 3.7 can't safely carry an API key or rely on its own TLS, so the mod only talks plain HTTP to
`127.0.0.1`. A small companion app (`companion/simmind_companion.py`, Python 3.10+, the official `anthropic`
library) runs on the player's PC, holds the credentials and calls the Claude API. It writes
`companion_link.json` (port and a fresh random token) into the mod's folder each time it starts; every request
from the game must carry that token. Calls run on a background thread and answers are handed back on the game's
own tick, so the game never waits on the network.

Talking is live: the companion streams Claude's answer and sends the game one JSON line per event (`action` as soon
as it is chosen, then each finished sentence, then `done`), so the Sim starts acting and speaking while the rest
is still being written. The answer's schema lists `action` before `say` for that reason.

Credentials: `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`,
or `"api_key"` in the companion's own `settings.json` (never in the repository). The companion keeps a daily
spending limit and logs the rough cost of every call.

Default model is `claude-opus-5-6` with low effort and structured output, with the API's server-side fallback
turned on for refusals. `claude-haiku-5-5` is the cheap setting (no server-side fallback there).

## Build and test

```
python3.7 tools/build.py                 # writes dist/SimMind-<version>.zip
python3 -m unittest discover -s tests    # pure parts, the link, and the companion against a fake API
python3 tools/check_api.py <api-index.json> <decompiled game folder>
```

The companion tests run against a fake Claude API on localhost, so they need no key and cost nothing.

Logs: `Mods/SimMind/logs/` (events, problems, report, like Overtime) and the companion's `logs/companion.txt`.
