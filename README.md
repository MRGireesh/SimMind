# Sim Mind

A Sims 4 script mod that brings Claude into the game. It is its own mod: it doesn't need Overtime or any other mod,
and it works alongside them.

- **Let Claude be their mind:** a Sim whose mind is switched on chooses what to do next by themselves. Whenever
  they are free (nothing the player clicked, the last choice finished), the mod lists what the game really offers
  them right now: interactions on nearby objects that pass the game's own tests, safe socials with nearby Sims,
  reactions alone, or carrying on. Claude picks one id from that list from their needs, mood, traits, goal,
  recent choices and what others just did to them; the mod pushes it like a click would. Pickers, cheats, selling,
  deleting and adult interactions are never listed, and romance is never listed for under 18s or family.
- **Doing what they chose:** `doing.py` runs a Sim's picks one at a time, each pushed with
  `SOURCE_SCRIPT_WITH_USER_INTENT` so the game treats it like a player's click and stops a chat or sit in the
  way (a plain `SOURCE_SCRIPT` push waits behind them). Each push is watched to its end and logged: accepted,
  running or still queued, done, or stopped by the game with the finishing type. Talking to a busy Sim doesn't
  push new socials on them; Claude sees `doing_now` and can pick `stop`.
- **Household minds:** `household.py` gives a mind to every young adult, adult and elder of a household and
  batches everyone who is free into one `/mind/household` call (one object per member with its own choice enum,
  plus a shared `plan`). Members' choices include their partner's and the little ones' menus (`care=True`), work
  facts (job, level, hours to the next shift) and the mind steps back during shift hours so the game's
  go-to-work runs. Try for Baby is let through `mind_plan.usable` only inside `mind_plan.allowing(FAMILY_LIFE)`
  for two grown-up, non-family partners with romance 30 or more; WooHoo and adult mod interactions stay blocked.
- **Off screen:** `offscreen.py` counts Sim hours while no grown-up of a mind household is on the lot; every
  `offscreen_every_hours` it asks `/mind/offscreen` for 1 to 6 typed events with ids only from that message and
  applies each through the game: relationship score changes, skill points to the next level, `career.promote` or
  `demote`, a moodlet, the engagement and marriage bits from `RelationshipGlobalTuning`, and
  `pregnancy_tracker.start_pregnancy`. Each is validated first and logged under LIFE and in the Sim's memory.
- **Track and cancel:** `track.py` (menu and `simmind.track`) lists every mind Sim with where they are, their
  goal and life events; minds stop per Sim, per household or all at once (`simmind.stopall`).
- **Talks change the game:** each answer also carries `friendship`, `romance` (much_worse to much_better) and a
  `feeling`; `feelings.py` adds them to the relationship tracks (romance only for two adults outside a family)
  and gives the Sim a matching conversation moodlet, logged under FEEL.
- **Reactions on their own:** `reactions.py` listens to interactions starting. When a Sim with Sim Mind on (or
  talked with in the last hour) is the target of something a player clicked or autonomy chose, Claude gets it as
  an event and the Sim reacts with a social, a line and relationship changes. Sim Mind's own pushes never
  count, adult mod interactions get a feelings-only, non-explicit reaction and none with children or teens.
- **Talk with Claude:** click any Sim, type a line, and Claude answers as that Sim (traits, mood, age, career,
  household and relationship are sent along), shown as their speech and acted out with a social the game allows.
  The Sim also does what they say: each message carries what the Sim can really do right now, read from the
  game's own pie menus (`choices.py`: their own menu, outfits by category, the Sims nearby, objects near them
  and near the speaker, with picker submenus expanded into rows the way the pie menu shows them). Claude answers
  with `do`, up to three ids from that list, which the mod queues in order after the words, through
  `test_and_execute` like a click; each one is logged as accepted or refused. The prompt forbids promising what
  is not in `do`. Romance is never offered for children, teens or family. Memory per Sim survives saves.
- **Furnish around here:** Claude picks furniture kinds and spots; the mod finds real catalog objects of those
  kinds from packs the player owns, checks each spot with the game's own placement test, charges the household
  (or not, with the free switch) and can undo with a refund. Walls, floors, roofs, rooms and terrain can't be made
  by a script mod.
- **Make a new Sim** from a description, with a personality note Claude then plays.

## How it reaches Claude

The game's Python 3.7 can't safely carry credentials or rely on its own TLS, so the mod only talks plain HTTP to
`127.0.0.1`. A small companion app (`companion/simmind_companion.py`, Python 3.10+) runs on the player's PC and
reaches Claude one of two ways (`"backend"` in its `settings.json`, `"auto"` by default):

- **Claude Code** (`claude_code`): for a Claude Pro or Max plan. Each answer runs `claude -p` with no tools at all,
  no session saved, the answer format given as `--json-schema` and `--output-format stream-json`, in an empty
  work folder so no project files load. Usage counts toward the plan's limits; nothing is billed per call.
  Thinking Sims use `--model haiku` (`claude_code_mind_model`).
- **Claude API** (`api`): with the official `anthropic` library and an API account, paid per use.

`auto` uses the API when a key is set and Claude Code otherwise. It writes
`companion_link.json` (port and a fresh random token) into %LOCALAPPDATA%\SimMind (never Documents, which Windows' Controlled folder access can block) each time it starts; every request
from the game must carry that token. Calls run on a background thread and answers are handed back on the game's
own tick, so the game never waits on the network.

Talking is live: the companion streams Claude's answer and sends the game one JSON line per event (`action` as soon
as it is chosen, then each finished sentence, then `done`), so the Sim starts acting and speaking while the rest
is still being written. The answer's schema lists `action` and `do` before `say` for that reason.

API credentials: `ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`,
or `"api_key"` in the companion's own `settings.json` (never in the repository). The companion keeps a daily
spending limit and logs the rough cost of every call.

With the API the default model is `claude-opus-5-6` with low effort and structured output, with the API's server-side fallback
turned on for refusals. `claude-haiku-5-5` is the cheap setting (no server-side fallback there).

## Build and test

```
python3.7 tools/build.py                 # writes dist/SimMind-<version>.zip
python3 -m unittest discover -s tests    # pure parts, the link, and the companion against a fake API
python3 tools/check_api.py <api-index.json> <decompiled game folder>
```

The companion tests run against a fake Claude API on localhost and a stand-in `claude` script
(`tests/fake_claude_code.py`), so they need no key, no sign-in and cost nothing.

Logs: `Mods/SimMind/logs/` (events, problems, report, like Overtime) and the companion's `logs/companion.txt`.
