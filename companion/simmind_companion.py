"""Sim Mind companion app: the bridge between The Sims 4 and Claude.

The game's own Python cannot safely reach the internet, so this small program runs next to it on the same PC.
The game sends it what a Sim knows and what was said; it asks Claude and sends back the Sim's line and action.

It only listens on this PC (127.0.0.1) and only answers the game, which proves itself with a random token that
this program writes into the mod's folder at every start. Your Claude key stays here, never in the mod.

Needs Python 3.10 or newer and the official Claude library:  py -m pip install anthropic
Sign in once with:  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
Run:  py simmind_companion.py   (or double-click start_companion.bat)
"""
import datetime
import contextlib
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent


def shared_folder():
    """Where companion_link.json goes, and this program's own files when its folder can't be written to.
    Never Documents or the Desktop: Windows security (Controlled folder access) often blocks programs there."""
    chosen = os.environ.get('SIMMIND_LINK_FOLDER')
    if chosen:
        return Path(chosen)
    local = os.environ.get('LOCALAPPDATA')
    if local:
        return Path(local) / 'SimMind'
    return Path.home() / '.simmind'


def can_write(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / '.simmind_write_test'
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        return True
    except OSError:
        return False


DATA = HERE if can_write(HERE) else shared_folder()
SETTINGS_FILE = DATA / 'settings.json'
USAGE_FILE = HERE / 'usage.json'
LOG_FOLDER = DATA / 'logs'
LINK_FILE = 'companion_link.json'
WORK_FOLDER = DATA / 'claude_code_work'   # an empty folder, so Claude Code loads no project files
VERSION = '0.5.1'

DEFAULT_SETTINGS = {
    # "auto": your Claude plan through Claude Code if it is installed and no API key is set, else the API.
    # "claude_code": always your Claude plan (Pro or Max) through Claude Code. "api": always the Claude API.
    'backend': 'auto',
    'claude_code_path': '',     # leave empty to find "claude" by itself
    'claude_code_model': '',    # empty: Claude Code's own default. Or "opus", "sonnet", "haiku"
    'claude_code_mind_model': 'haiku',  # for Sims who think for themselves: light, fast, easy on plan limits
    'mind_model': 'claude-haiku-5-5',   # the same with the Claude API
    'model': 'claude-opus-5-6',
    'daily_limit_usd': 1.00,
    'effort': 'low',
    'max_tokens': 3000,
    'port': 47901,
    'mods_folder': '',
    'api_key': '',
}
# US dollars per million tokens: input, output, cache read. Cache writes cost 1.25 times input.
# Read from platform.claude.com/docs/en/about-claude/pricing on 2026-12-30. Check there for today's prices.
PRICES = {
    'claude-opus-5-6': (4.00, 20.00, 0.20),
    'claude-opus-5-5': (4.00, 20.00, 0.20),
    'claude-sonnet-5-6': (2.00, 10.00, 0.10),
    'claude-haiku-5-5': (0.10, 0.50, 0.01),
}
NO_SERVER_FALLBACK = ('claude-haiku-',)
ADULT_REACTION = ('This was an intimate move from another mod. React with your feelings only: whether you '
                  'welcome it or not, and how it makes you feel. Keep your line short and non-sexual, and never '
                  'describe or name sexual acts or body parts. If it is unwanted, say no clearly and show it.')
CHANGES = ['much_worse', 'worse', 'same', 'better', 'much_better']
FEELINGS = ['fine', 'happy', 'confident', 'energized', 'flirty', 'focused', 'inspired', 'playful', 'sad', 'angry',
            'tense', 'embarrassed', 'uncomfortable', 'bored']
MAX_CONVERSATION = 40       # messages kept per Sim before a fresh start from the mod's memory lines

CHAT_SYSTEM = """You are playing a character in a game of The Sims 4. You are the Sim described in each message: \
speak only as them, in the first person, in their own voice, shaped by their traits, mood, age, job, home, \
personality notes and how they feel about the person talking to them. Stay in character the whole time.

Talk like a real person in a live conversation, the way this Sim would right now: answer what was just said, \
react with feeling, remember what was said before, and now and then ask something back or change the subject \
the way people do. Use contractions and the Sim's own way of speaking. Never sound like an assistant.

Keep every line short, the way people talk: one to three sentences, under 60 words. No stage directions, no \
asterisks, no emoji. Use everyday words that fit the Sim's age.

You have a body in the game, and you really act. Answer in this order:
1. "action": one gesture from the list you are given that fits what your Sim does as they speak; it starts \
playing while you talk, and it is a real social in the game, so it moves the relationship and mood the game's \
own way. React the way this Sim really would: laugh at a good joke, hug when moved, argue when insulted, flirt \
back only when your Sim is into it. Choose "none" only when your Sim would just stand there.
2. "do": the things you really do now, picked by id from the list of what you can do right now, in the order you \
do them, at most three. You start them as soon as you finish speaking. When the moment calls for doing \
something, such as changing clothes before going out, cooking, going to bed, sitting down, using something \
nearby or going home, put it here. When the player asks you to do something that is on the list and your \
character would agree, do it. Plans often take a few steps: to join someone for a drink, get the drink, then \
take the seat near them; each choice says how far it is from you and from the person you talk to, so pick the \
one near them when you go to join them. Pick only what fits the request, the place and the moment: at work, \
work-only choices (like a doctor treating an outbreak) are for when the player asks about your work, not for a \
chat. Leave "do" empty when you only talk. When "doing_now" says you are busy with something you chose earlier, \
you keep doing it while you talk; pick "stop" first only when you'd really stop for this (asked to come, an \
emergency, a change of plan). New picks replace what was still waiting, never what is running.
3. "say": your words.
4. After your words, how this exchange leaves things, the way the game would count it: "friendship" and \
"romance" between you and the person talking (much_worse, worse, same, better or much_better; a nice chat is \
better, a real bonding moment or a big kindness much better, a rude remark worse, an insult or betrayal \
much_worse; romance only moves when there is flirting or love in it, and stays "same" with children, teens and \
family), and "feeling", the emotion you are left with (fine when nothing much changed). The game applies these \
to the relationship bars and your mood, so make them honest to your traits, your mood and the history between \
you: a hot-headed Sim gets angry faster, a romantic one warms to flirting, a stranger doesn't become a best \
friend in one line.

Never say you are doing or about to do something unless its id is in "do". If it is not on the list you can't \
do it right now: say so in character, or say you'll do it later, but don't pretend. Your character may still say \
no, the way a real person might. A romantic action only fits when the relationship already has romance in it or the moment clearly \
calls for it; the game refuses actions the relationship is not ready for, so a plain chat is often better.

Keep it suitable for a teen-rated game: no explicit sexual content, no graphic violence, no real-world hate. \
Children and teens are never part of romance. If the player steps out of the game and sincerely asks whether \
they are talking to an AI, say plainly that you are Claude playing this Sim, then carry on if they want."""

FURNISH_SYSTEM = """You furnish spaces in The Sims 4. The Sim stands at x=0, z=0; x and z are metres, from -4 \
to 4. Pick furniture kinds only from the list you are given, place each one at least 1.2 metres from the others, \
and face them sensibly: rotation 0, 90, 180 or 270 degrees. Use between 3 and 10 items that fit what the player \
asked for. When the household pays, keep it modest. "say" is one friendly sentence about the idea."""

NEW_SIM_SYSTEM = """You create new Sims for The Sims 4 from the player's description. Choose a fitting first \
and last name, an age, a gender, up to three traits from the list given (exact names), and a personality: two \
or three sentences on who they are, how they talk, what they want and one small secret, written so another \
writer could play them. Keep it suitable for a teen-rated game."""

MIND_SYSTEM = """You are the inner mind of a Sim in The Sims 4. Nobody is talking to you: you decide, on your \
own, what this Sim does next, the way a real person with their traits, mood, needs, goal and relationships would. \
Each message lists what the Sim could do right now, each with an id. Choose exactly one id from that list.

How a person chooses: a need below about 25 percent comes first (eat when hungry, sleep when tired, the toilet \
when the bladder is low, a shower when dirty). Otherwise follow mood, traits, the time of day and your goal: work \
on skills, hobbies and plans, look after the people you care about, keep up friendships, react to what others just \
did to you. Keep a sense of continuity with what you chose lately; don't flip between things for no reason, and \
don't repeat the same choice many times in a row. Choose "wait" when what you are doing now is still right. \
Stay suitable for a teen-rated game.

"thought" is one short first-person thought, the way the Sim would think it. "say" is a line spoken aloud, only \
when you chose a social, otherwise empty. "goal" is what you are working towards now, in one short sentence: keep \
the same goal until it is done or something changes."""

HOUSEHOLD_SYSTEM = """You are the minds of the Sims in one household of The Sims 4, all at once. Each member \
is their own person with their own traits, mood, needs, goal and relationships, and you choose for each of them, \
separately, the way that real person would. Nobody is talking to you. Each member has their own list of what they \
can do right now, each with an id; for each member choose exactly one id from their own list.

How each person chooses: a need below about 25 percent comes first. Work comes before fun: when a shift starts \
soon, get ready and leave on time. Look after the children and babies, keep the home clean and fed, and share the \
chores so one person does not do everything. Follow each person's goal and the household plan, and coordinate: \
if one cooks, the others don't cook too; partners spend time together; a couple decides together about big steps \
such as dating, moving in, an engagement, a wedding or trying for a baby, and only takes such a step when both \
want it, the relationship is strong and it fits their goals. Keep continuity with recent choices and don't repeat \
one thing many times. Choose "wait" for someone when what they are doing now is still right. Stay suitable for a \
teen-rated game: nothing explicit, ever.

For each member: "thought" is one short first-person thought, "say" a line spoken aloud only when they chose a \
social (otherwise empty), "goal" what they are working towards in one short sentence (keep it until it is done or \
things change). "plan" is the household's shared plan for the coming days, in one or two short sentences."""

OFFSCREEN_SYSTEM = """You are the storyteller of The Sims 4 for households the player is not playing right now. \
Time has passed for them off screen. Decide, realistically, what happened in their lives in that time: the small \
everyday things and, now and then, a bigger step. Go by each Sim's traits, mood, career, skills, goals, the \
household plan and how the Sims get along. Most stretches bring a few small changes; big events (a promotion, an \
engagement, a wedding, a baby on the way) are rare and only follow what came before: a wedding only after an \
engagement, a baby only for an adult couple in a strong relationship who planned it.

Give between 1 and 6 events. Each event has a "type" from the list, "who" (a member id), "with" (the id of the \
other Sim for relationship events, otherwise empty), "change" for friendship, romance, skill and mood events \
(friendship and romance: much_worse, worse, better or much_better; skill: better or much_better; otherwise same), \
"skill" (the skill's name, only for a skill event), "feeling" (only for a mood event) and "story", one short \
sentence of what happened, as the game would tell it. Only use ids given in the message. Romance only between \
adults who are not family. Stay suitable for a teen-rated game: nothing explicit, ever. "plan" is the household's \
updated plan."""

OFFSCREEN_TYPES = ['friendship', 'romance', 'skill', 'promotion', 'demotion', 'mood', 'engaged', 'married',
                   'pregnant', 'note']

_lock = threading.Lock()
_conversations = {}         # sim id -> list of messages, only ever appended to
_settings = {}
_client = None


# ---- small helpers ---------------------------------------------------------------------------

def log(text):
    line = '{} {}'.format(time.strftime('%Y-%m-%d %H:%M:%S'), text)
    print(line, flush=True)
    try:
        LOG_FOLDER.mkdir(exist_ok=True)
        path = LOG_FOLDER / 'companion.txt'
        if path.exists() and path.stat().st_size > 1000000:
            path.replace(LOG_FOLDER / 'companion.old.txt')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


def load_settings():
    data = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            data.update(json.loads(SETTINGS_FILE.read_text(encoding='utf-8')))
        except ValueError:
            log('settings.json could not be read, so the defaults are used. Check its commas and quotes.')
    else:
        SETTINGS_FILE.write_text(json.dumps(DEFAULT_SETTINGS, indent=2), encoding='utf-8')
        log('made settings.json with the defaults')
    return data


def cost(model, usage):
    prices = PRICES.get(model)
    if prices is None:
        return 0.0
    price_in, price_out, price_read = prices
    tokens_in = getattr(usage, 'input_tokens', 0) or 0
    tokens_out = getattr(usage, 'output_tokens', 0) or 0
    read = getattr(usage, 'cache_read_input_tokens', 0) or 0
    written = getattr(usage, 'cache_creation_input_tokens', 0) or 0
    return (tokens_in * price_in + tokens_out * price_out + read * price_read + written * price_in * 1.25) / 1e6


def today():
    return datetime.date.today().isoformat()


def spent_today():
    try:
        data = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
        return float(data.get(today(), 0.0))
    except (OSError, ValueError):
        return 0.0


def add_spending(amount):
    with _lock:
        try:
            data = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        data[today()] = round(float(data.get(today(), 0.0)) + amount, 6)
        USAGE_FILE.write_text(json.dumps(data, indent=1), encoding='utf-8')


def documents_folders():
    """Where Windows keeps Documents: the folder it is set to (often moved into OneDrive), then the usual places."""
    found = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
            value, _ = winreg.QueryValueEx(key, 'Personal')
            found.append(Path(os.path.expandvars(value)))
    except Exception:       # not Windows, or the setting is missing
        pass
    home = Path.home()
    found += [home / 'OneDrive' / 'Documents', home / 'Documents'] + sorted(home.glob('OneDrive*/Documents'))
    unique = []
    for folder in found:
        if folder not in unique:
            unique.append(folder)
    return unique


def mods_roots(setting=''):
    """The Sims 4 Mods folders on this PC that really exist."""
    roots = [Path(setting)] if setting else []
    roots += [d / 'Electronic Arts' / 'The Sims 4' / 'Mods' for d in documents_folders()]
    out = []
    for root in roots:
        try:
            if root.is_dir() and root not in out:
                out.append(root)
        except OSError:
            pass
    return out


def find_mod_folders(setting):
    """Folders that hold SimMind.ts4script, so the game can find this program."""
    found = []
    for root in mods_roots(setting):
        for pattern in ('SimMind.ts4script', '*/SimMind.ts4script', '*/*/SimMind.ts4script'):
            try:
                scripts = list(root.glob(pattern))
            except OSError:
                continue
            for script in scripts:
                try:
                    real = script.is_file() and script.parent.is_dir()
                except OSError:
                    real = False
                if real and script.parent not in found:
                    found.append(script.parent)
    return found


def tell_the_game(port, token):
    """Writes companion_link.json to the shared folder outside Documents. Returns that path, or None."""
    folder = shared_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / LINK_FILE
        path.write_text(json.dumps({'port': port, 'token': token, 'version': VERSION}), encoding='utf-8')
        return path
    except OSError as problem:
        log('Could not write {} in {}: {}'.format(LINK_FILE, folder, problem))
        return None


def where_to_copy():
    roots = mods_roots(_settings.get('mods_folder'))
    if roots:
        place = str(roots[0])
        return ('The mod is not in your Mods folder yet. Copy the "SimMind" folder from the zip\'s "Mods" folder into\n'
                '    {0}\n'
                'so that you have  {0}\\SimMind\\SimMind.ts4script  . You can leave this window open while you '
                'do.'.format(place))
    return ('No Sims 4 Mods folder was found. Start The Sims 4 once so it makes one. If your Mods folder is somewhere '
            'unusual, put its full path in "mods_folder" in settings.json next to this program.')


def check_myself(port, token):
    """Calls this program the same way the game does, so the window shows whether this PC lets it through."""
    def check():
        import http.client
        time.sleep(1)
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            connection.request('GET', '/health', headers={'X-SimMind-Token': token, 'X-SimMind-Self-Check': '1'})
            status = connection.getresponse().status
            log('Self-check: reached myself at 127.0.0.1 port {} (answer {}), the same way the game does.'.format(
                port, status))
        except OSError as problem:
            log('Self-check failed: could not reach 127.0.0.1 port {}: {!r}. Security software on this PC may be '
                'blocking local connections.'.format(port, problem))
        finally:
            connection.close()
    threading.Thread(target=check, name='self check', daemon=True).start()


def watch_for_mod(found):
    """Says once when a copy of the mod turns up, so the player knows the copy worked."""
    def watch():
        while not found:
            time.sleep(10)
            try:
                found.extend(find_mod_folders(_settings.get('mods_folder')))
                if found:
                    log('Found the mod in ' + ', '.join(str(f) for f in found) + '. You can start the game.')
            except Exception:
                pass
    threading.Thread(target=watch, name='watch mods', daemon=True).start()


# ---- Claude ----------------------------------------------------------------------------------

def client():
    global _client
    if _client is None:
        import anthropic
        key = (_settings.get('api_key') or '').strip()
        _client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    return _client


class Refused(Exception):
    pass


def _request(system, messages, schema, model=None):
    model = model or _settings['model']
    limit = float(_settings.get('daily_limit_usd') or 0)
    if limit and spent_today() >= limit:
        raise Refused('Today\'s Claude spending limit of ${:.2f} is reached. Raise "daily_limit_usd" in the '
                      'companion\'s settings.json to keep playing today.'.format(limit))
    request = dict(model=model, max_tokens=int(_settings['max_tokens']),
                   system=[{'type': 'text', 'text': system}], messages=messages,
                   cache_control={'type': 'ephemeral'},
                   output_config={'effort': _settings.get('effort') or 'low',
                                  'format': {'type': 'json_schema', 'schema': schema}})
    if not model.startswith(NO_SERVER_FALLBACK):
        request.update(betas=['server-side-fallback-2026-07-01'], fallbacks='default')
    return request


@contextlib.contextmanager
def _plain_errors(model):
    """Turns the library's errors into messages a player can act on."""
    import anthropic
    try:
        yield
    except anthropic.AuthenticationError:
        raise Refused('Claude did not accept the sign-in. Run "ant auth login" again, or check the key.')
    except anthropic.PermissionDeniedError:
        raise Refused('This Claude account cannot use {}. Try another model in settings.json.'.format(model))
    except anthropic.NotFoundError:
        raise Refused('The model "{}" was not found. Check "model" in settings.json.'.format(model))
    except anthropic.RateLimitError:
        raise Refused('Claude is busy right now. Wait a minute and try again.')
    except anthropic.BadRequestError as error:
        message = str(getattr(error, 'message', error))
        if 'credit' in message.lower() or 'billing' in message.lower():
            raise Refused('The Claude account has no API credit left. Add credit in the Claude Console.')
        raise Refused('Claude could not take this request: ' + message[:200])
    except anthropic.APIStatusError as error:
        raise Refused('Claude had a problem ({}). Try again in a moment.'.format(error.status_code))
    except anthropic.APIConnectionError:
        raise Refused('This PC could not reach Claude. Check the internet connection.')


def _settle(response, label, started):
    """Counts the cost and checks how the answer ended. Returns (stop reason, cost)."""
    spent = cost(response.model if response.model in PRICES else _settings['model'], response.usage)
    add_spending(spent)
    log('{} answered with {} in {:.1f}s ({} in, {} out, {} cached), about ${:.4f}'.format(
        label, response.stop_reason, time.time() - started, response.usage.input_tokens,
        response.usage.output_tokens, getattr(response.usage, 'cache_read_input_tokens', 0) or 0, spent))
    if response.stop_reason == 'refusal':
        raise Refused('Claude would not play that. Try saying it another way.')
    return response.stop_reason, spent


def _text_of(content):
    """All the answer's text. After a mid-answer fallback the answer goes on in a later text block."""
    return ''.join(b.text for b in content if b.type == 'text')


def _to_keep(content):
    """The answer as it goes back into the conversation. After a fallback, the thinking before the last
    fallback marker is left out, as the API asks; everything else stays exactly as it came."""
    blocks = list(content)
    marks = [i for i, b in enumerate(blocks) if b.type == 'fallback']
    if not marks:
        return blocks
    return [b for i, b in enumerate(blocks)
            if i >= marks[-1] or b.type not in ('thinking', 'redacted_thinking', 'tool_use')]


def ask_claude(system, messages, schema, label, on_text=None, model=None):
    """One request. Returns (parsed JSON, content blocks to keep, cost).
    With on_text, the answer streams and on_text(new text) is called as it arrives."""
    request = _request(system, messages, schema, model)
    for attempt in (1, 2):
        started, sent = time.time(), [0]
        with _plain_errors(request['model']):
            if on_text is None:
                response = client().beta.messages.create(**request)
            else:
                with client().beta.messages.stream(**request) as stream:
                    for event in stream:
                        if event.type == 'content_block_delta' and getattr(event.delta, 'type', '') == 'text_delta':
                            sent[0] += 1
                            on_text(event.delta.text)
                    response = stream.get_final_message()
        stop, spent = _settle(response, label, started)
        retry_ok = attempt == 1 and not sent[0]
        if stop == 'schema_enforcement_failed' and retry_ok:
            continue
        if stop != 'end_turn':
            raise Refused('Claude\'s answer was cut off ({}). Try again.'.format(stop))
        try:
            return json.loads(_text_of(response.content)), _to_keep(response.content), spent
        except ValueError:
            if retry_ok:
                continue
            raise Refused('Claude\'s answer could not be read. Try again.')
    raise Refused('Claude\'s answer could not be read. Try again.')


# ---- Claude through Claude Code, with the player's own Claude plan ---------------------------

def claude_code_path():
    given = (_settings.get('claude_code_path') or '').strip()
    if given:
        return given if Path(given).exists() else None
    # claude.exe first: a .cmd launcher would pass the answer format through cmd.exe, which can garble it
    found = shutil.which('claude.exe') or shutil.which('claude')
    if found and not found.lower().endswith(('.cmd', '.bat')):
        return found
    home = Path.home()
    guesses = [home / '.local' / 'bin' / 'claude.exe', home / '.local' / 'bin' / 'claude']
    if found:   # npm puts the real program next to its launcher
        guesses.append(Path(found).parent / 'node_modules' / '@anthropic-ai' / 'claude-code' / 'bin' / 'claude.exe')
    # the copy that comes with the Claude Code extension for VS Code
    for extension in sorted((home / '.vscode' / 'extensions').glob('anthropic.claude-code-*'), reverse=True):
        guesses += sorted(extension.glob('**/claude.exe'))
    for guess in guesses:
        if guess.is_file():
            return str(guess)
    return found


def backend():
    chosen = (_settings.get('backend') or 'auto').strip().lower()
    if chosen in ('claude_code', 'api'):
        return chosen
    has_key = bool((_settings.get('api_key') or '').strip() or os.environ.get('ANTHROPIC_API_KEY'))
    return 'api' if has_key or claude_code_path() is None else 'claude_code'


def _transcript(messages):
    """Claude Code gets one prompt per answer, so earlier turns go in as text."""
    if len(messages) == 1:
        return messages[0]['content']
    lines = ['Earlier in this conversation (you are the same Sim, carry on from it):']
    for message in messages[:-1]:
        if message['role'] == 'user':
            lines.append('[Their turn]\n' + str(message['content']))
        else:
            lines.append('[Your answer]\n' + str(message['content']))
    lines.append('\nNow:\n' + str(messages[-1]['content']))
    return '\n\n'.join(lines)


def _plan_problem(text):
    low = (text or '').lower()
    if 'log in' in low or 'login' in low or 'auth' in low or 'sign in' in low:
        return ('Claude Code is not signed in. Open Command Prompt, type  claude  and press Enter, sign in with '
                'your Claude account, then try again.')
    if 'limit' in low or 'rate' in low:
        return 'Your Claude plan\'s usage limit is reached for now. It resets after a while; try again later.'
    return 'Claude Code could not answer: ' + (text or 'no reason given')[:200]


def ask_claude_code(system, messages, schema, label, on_text=None, model=None):
    """One answer from Claude Code in print mode, with no tools at all, in an empty folder.
    Returns (parsed JSON, the answer as text to keep, 0)."""
    program = claude_code_path()
    if program is None:
        raise Refused('Claude Code was not found on this PC. Install it from https://claude.com/product/claude-code '
                      'and sign in with your Claude account, or put its full path in "claude_code_path".')
    WORK_FOLDER.mkdir(parents=True, exist_ok=True)
    prompt_file = WORK_FOLDER / 'system_{}.txt'.format(hashlib.sha1(system.encode('utf-8')).hexdigest()[:12])
    if not prompt_file.exists():
        prompt_file.write_text(system, encoding='utf-8')
    command = [program, '-p', '--system-prompt-file', str(prompt_file), '--tools', '',
               '--json-schema', json.dumps(schema, separators=(',', ':')),
               '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
               '--no-session-persistence', '--strict-mcp-config', '--disable-slash-commands',
               '--permission-mode', 'dontAsk', '--permission-prompts', 'none',
               '--effort', _settings.get('effort') or 'low']
    model = (model or _settings.get('claude_code_model') or '').strip()
    if model:
        command += ['--model', model]
    started = time.time()
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        process = subprocess.Popen(command, cwd=str(WORK_FOLDER), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, creationflags=flags)
    except OSError as error:
        raise Refused('Claude Code could not be started: {}'.format(error))
    timer = threading.Timer(180, process.kill)
    timer.start()
    result, errors = None, []
    try:
        try:
            process.stdin.write(_transcript(messages).encode('utf-8'))
            process.stdin.close()
        except OSError:
            pass
        for raw in process.stdout:
            try:
                item = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:
                continue
            kind = item.get('type')
            if kind == 'stream_event' and on_text is not None:
                event = item.get('event') or {}
                delta = event.get('delta') or {}
                if event.get('type') == 'content_block_delta':
                    if delta.get('type') == 'text_delta':
                        on_text(delta.get('text') or '')
                    elif delta.get('type') == 'input_json_delta':
                        on_text(delta.get('partial_json') or '')
            elif kind == 'result':
                result = item
            elif kind == 'system' and item.get('subtype') == 'api_retry':
                errors.append(str(item.get('error') or ''))
        process.wait()
    finally:
        timer.cancel()
    stderr = process.stderr.read().decode('utf-8', 'replace').strip()
    log('{} answered by Claude Code in {:.1f}s{}'.format(label, time.time() - started, '' if result else
                                                        ' with no result (exit {})'.format(process.returncode)))
    if result is None:
        raise Refused(_plan_problem(stderr or ' '.join(errors) or 'it stopped early'))
    if result.get('is_error'):
        raise Refused(_plan_problem(str(result.get('result') or ' '.join(errors))))
    answer = result.get('structured_output')
    if not isinstance(answer, dict):
        text = str(result.get('result') or '').strip().strip('`')
        if text.startswith('json'):
            text = text[4:]
        try:
            answer = json.loads(text)
        except ValueError:
            raise Refused('Claude\'s answer could not be read. Try again.')
    return answer, json.dumps(answer, ensure_ascii=False), 0.0


def ask(system, messages, schema, label, on_text=None, light=False):
    """light: a quick everyday choice, made with the lighter model from the settings."""
    if backend() == 'claude_code':
        return ask_claude_code(system, messages, schema, label, on_text,
                               _settings.get('claude_code_mind_model') if light else None)
    return ask_claude(system, messages, schema, label, on_text, _settings.get('mind_model') if light else None)


class SayStream(object):
    """Reads the answer's JSON as it streams and hands out the action as soon as it is known, then the words
    one sentence at a time. Only needs the start of the text, never the whole of it."""
    ACTION = re.compile(r'"action"\s*:\s*"((?:[^"\\]|\\.)*)"')
    SAY = re.compile(r'"say"\s*:\s*"')
    END = '.!?…'

    def __init__(self, actions):
        self.text, self.actions = '', actions
        self.action = None
        self.at = None          # where the words start in self.text
        self.done = False
        self.said = ''          # decoded words so far
        self.given = 0          # how much of self.said was handed out

    def feed(self, piece):
        """Returns a list of events: {'type': 'action', ...} and {'type': 'line', 'text': ...}."""
        self.text += piece
        events = []
        if self.action is None:
            found = self.ACTION.search(self.text)
            if found:
                self.action = found.group(1) if found.group(1) in self.actions else 'none'
                events.append({'type': 'action', 'action': self.action})
        if self.at is None:
            found = self.SAY.search(self.text)
            if found:
                self.at = found.end()
        if self.at is not None and not self.done:
            self._decode()
            events.extend(self._sentences(final=self.done))
        return events

    def _decode(self):
        out, i, raw = [], self.at, self.text
        while i < len(raw):
            c = raw[i]
            if c == '"':
                self.done = True
                break
            if c == '\\':
                if i + 1 >= len(raw):
                    break
                if raw[i + 1] == 'u':
                    if i + 6 > len(raw):
                        break
                    try:
                        out.append(chr(int(raw[i + 2:i + 6], 16)))
                    except ValueError:
                        pass
                    i += 6
                    continue
                out.append({'n': ' ', 't': ' ', 'r': '', '"': '"', '\\': '\\', '/': '/'}.get(raw[i + 1], ''))
                i += 2
                continue
            out.append(c)
            i += 1
        self.said += ''.join(out)
        self.at = i        # the next piece carries on from here, including a half-arrived escape

    def _sentences(self, final):
        events, rest = [], self.said[self.given:]
        cut = 0
        for i, c in enumerate(rest):
            if c in self.END and (i + 1 < len(rest) and rest[i + 1] == ' '):
                piece = rest[cut:i + 1].strip()
                if piece:
                    events.append({'type': 'line', 'text': piece})
                cut = i + 1
        if final and rest[cut:].strip():
            events.append({'type': 'line', 'text': rest[cut:].strip()})
            cut = len(rest)
        self.given += cut
        return events

    def leftover(self):
        """Anything said but not yet handed out, for the end of the answer."""
        rest = self.said[self.given:].strip()
        self.given = len(self.said)
        return [{'type': 'line', 'text': rest}] if rest else []


def _facts_text(sim, speaker):
    lines = ['You are {}.'.format(sim.get('name', 'a Sim')), 'About you: ' + json.dumps(
        {k: v for k, v in sim.items() if k not in ('id', 'with_them', 'now')}, ensure_ascii=False)]
    if sim.get('now'):
        lines.append('Where and when: ' + json.dumps(sim['now'], ensure_ascii=False))
    if sim.get('doing_now'):
        lines.append('doing_now: you are busy with what you chose earlier: ' + str(sim['doing_now'])[:200])
    if speaker.get('is_player'):
        lines.append('The person talking to you is the player, speaking to you directly.')
    else:
        lines.append('Talking to you: ' + json.dumps({k: v for k, v in speaker.items() if k != 'id'},
                                                      ensure_ascii=False))
        if sim.get('with_them'):
            lines.append('How you get along with them (game values, -100 to 100): ' +
                         json.dumps(sim['with_them'], ensure_ascii=False))
    return '\n'.join(lines)


def chat(body, emit=None):
    """With emit, the action and each sentence are sent to the game as soon as they are written."""
    sim, speaker = body.get('sim') or {}, body.get('speaker') or {}
    actions = [a for a in body.get('actions') or ['none'] if isinstance(a, str)] or ['none']
    key = str(sim.get('id') or sim.get('name'))
    who = speaker.get('first_name') or 'The player'
    # The action comes first, so it can start playing while the words are still being written.
    can_do = [c for c in body.get('choices') or [] if isinstance(c, dict) and isinstance(c.get('id'), str)]
    ids = [c['id'] for c in can_do]
    # The action comes first, so it can start playing while the words are still being written; then what the
    # Sim really does, so the words can only promise what is done.
    properties = {'action': {'type': 'string', 'enum': actions}}
    if ids:
        properties['do'] = {'type': 'array', 'items': {'type': 'string', 'enum': ids}}
    properties['say'] = {'type': 'string'}
    # After the words, so they never wait on these: what the talk changes in the game.
    properties['friendship'] = {'type': 'string', 'enum': CHANGES}
    properties['romance'] = {'type': 'string', 'enum': CHANGES}
    properties['feeling'] = {'type': 'string', 'enum': FEELINGS}
    schema = {'type': 'object', 'additionalProperties': False, 'required': list(properties),
              'properties': properties}
    with _lock:
        history = _conversations.get(key)
        fresh = history is None or len(history) >= MAX_CONVERSATION
        if fresh:
            history = []
    parts = []
    if fresh:
        if body.get('persona'):
            parts.append('Who you are, as the player wrote it: ' + body['persona'])
        if body.get('memory'):
            parts.append('Your recent talks, oldest first:\n' + '\n'.join(str(m) for m in body['memory']))
    parts.append(_facts_text(sim, speaker))
    parts.append('Gestures you can play as you talk ("action"): ' + ', '.join(actions))
    if ids:
        parts.append('What you can really do right now ("do", id: what; the ids are new each time):\n' +
                     '\n'.join('{}: {}'.format(c['id'], c.get('what', '')) for c in can_do))
    elif sim.get('not_here'):
        parts.append('You are not on the same lot right now, so you can only talk; "do" is not available.')
    else:
        parts.append('There is nothing you can do right now besides talking.')
    event = body.get('event') if isinstance(body.get('event'), dict) else None
    if event is None:
        parts.append('{} says to you: "{}"'.format(who, body.get('text', '')))
    else:
        parts.append('{} just did this to you, without saying a word: {}. Nobody told you how to take it. React '
                     'the way you really would, from your traits, your mood and what is between the two of you: '
                     'enjoy it, laugh, play along, pull away, push back or get upset. Your "action" is your '
                     'reaction, "say" is what you say or blurt out in the moment, and "friendship", "romance" and '
                     '"feeling" follow from how it landed.'.format(who, body.get('text', '')))
        if event.get('adult'):
            parts.append(ADULT_REACTION)
    messages = history + [{'role': 'user', 'content': '\n\n'.join(parts)}]
    reader = SayStream(actions) if emit else None
    on_text = (lambda piece: [emit(event) for event in reader.feed(piece)]) if emit else None
    answer, content, spent = ask(CHAT_SYSTEM, messages, schema, 'chat with ' + sim.get('name', '?'),
                                        on_text=on_text)
    with _lock:
        _conversations[key] = messages + [{'role': 'assistant', 'content': content}]
    say, action = answer.get('say', ''), answer.get('action', 'none')
    did = list(dict.fromkeys(d for d in answer.get('do') or [] if d in ids))[:3]
    if emit:
        if reader.action is None:
            emit({'type': 'action', 'action': action})
        for event in reader.leftover() if reader.said else [{'type': 'line', 'text': say}]:
            emit(event)
    if did:
        log('{} does: {}'.format(sim.get('name', '?'), ', '.join(
            next((c.get('what', d) for c in can_do if c['id'] == d), d) for d in did)))
    changes = {key: answer.get(key) for key in ('friendship', 'romance') if answer.get(key) in CHANGES}
    feeling = answer.get('feeling') if answer.get('feeling') in FEELINGS else 'fine'
    return dict({'say': say, 'action': action, 'do': did, 'feeling': feeling,
                 'cost': 'about ${:.4f}'.format(spent)}, **changes)


def furnish(body):
    kinds = [k for k in body.get('kinds') or [] if isinstance(k, str)]
    if not kinds:
        raise Refused('The game found no furniture in its catalog.')
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['say', 'items'],
              'properties': {'say': {'type': 'string'}, 'items': {'type': 'array', 'items': {
                  'type': 'object', 'additionalProperties': False, 'required': ['kind', 'x', 'z', 'rotation'],
                  'properties': {'kind': {'type': 'string', 'enum': kinds}, 'x': {'type': 'number'},
                                 'z': {'type': 'number'}, 'rotation': {'type': 'integer', 'enum': [0, 90, 180, 270]}}}}}}
    money = 'It is free.' if body.get('free') else 'The household has §{} to spend.'.format(body.get('funds', 0))
    prompt = 'The player asks for: "{}"\n{}\nFurniture kinds you can use: {}'.format(
        body.get('text', ''), money, ', '.join(kinds))
    answer, _, spent = ask(FURNISH_SYSTEM, [{'role': 'user', 'content': prompt}], schema, 'furnish')
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


def new_sim(body):
    traits = [t for t in body.get('traits') or [] if isinstance(t, str)]
    schema = {'type': 'object', 'additionalProperties': False,
              'required': ['first_name', 'last_name', 'age', 'gender', 'traits', 'persona'],
              'properties': {'first_name': {'type': 'string'}, 'last_name': {'type': 'string'},
                             'age': {'type': 'string', 'enum': ['CHILD', 'TEEN', 'YOUNGADULT', 'ADULT', 'ELDER']},
                             'gender': {'type': 'string', 'enum': ['MALE', 'FEMALE']},
                             'traits': {'type': 'array', 'items': {'type': 'string', 'enum': traits or ['None']}},
                             'persona': {'type': 'string'}}}
    prompt = 'The player wants: "{}"\nTraits you can choose from: {}'.format(body.get('text', ''), ', '.join(traits))
    answer, _, spent = ask(NEW_SIM_SYSTEM, [{'role': 'user', 'content': prompt}], schema, 'new Sim')
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


def mind(body):
    choices = [c for c in body.get('choices') or [] if isinstance(c, dict) and isinstance(c.get('id'), str)]
    if not choices:
        raise Refused('The game offered nothing to choose from.')
    ids = [c['id'] for c in choices]
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['thought', 'choice', 'say', 'goal'],
              'properties': {'thought': {'type': 'string'}, 'choice': {'type': 'string', 'enum': ids},
                             'say': {'type': 'string'}, 'goal': {'type': 'string'}}}
    sim = body.get('sim') or {}
    parts = ['You are {}.'.format(sim.get('name', 'a Sim')),
             'About you: ' + json.dumps({k: v for k, v in sim.items() if k not in ('id',)}, ensure_ascii=False)]
    if body.get('persona'):
        parts.append('Who you are, as the player described you: ' + str(body['persona']))
    if body.get('needs'):
        parts.append('Your needs (100 is full, 0 is empty): ' + ', '.join(
            '{} {}%'.format(k, v) for k, v in sorted(body['needs'].items())))
    parts.append('What you are doing now: ' + (', '.join(body.get('doing') or []) or 'nothing much'))
    if body.get('goal'):
        parts.append('Your goal: ' + str(body['goal']))
    if body.get('recent'):
        parts.append('What you chose lately, oldest first:\n- ' + '\n- '.join(body['recent']))
    if body.get('heard'):
        parts.append('What others just did to you:\n- ' + '\n- '.join(body['heard']))
    if body.get('people'):
        parts.append('People near you: ' + json.dumps(body['people'], ensure_ascii=False))
    parts.append('What you can do now (id: what):\n' + '\n'.join('{}: {}'.format(c['id'], c.get('what', ''))
                                                              for c in choices))
    answer, _, spent = ask(MIND_SYSTEM, [{'role': 'user', 'content': '\n\n'.join(parts)}], schema,
                           'mind of ' + str(sim.get('name', '?')), light=True)
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


def _member_text(sim):
    """One household member, for the household and off-screen messages."""
    parts = ['{} (id {})'.format(sim.get('name', 'a Sim'), sim.get('key', '?')),
             'About them: ' + json.dumps({k: v for k, v in sim.items()
                                          if k not in ('id', 'key', 'choices', 'needs', 'doing', 'recent', 'heard',
                                                       'persona', 'goal', 'events')}, ensure_ascii=False)]
    if sim.get('persona'):
        parts.append('Who they are, as the player described them: ' + str(sim['persona']))
    if sim.get('needs'):
        parts.append('Needs (100 is full, 0 is empty): ' + ', '.join(
            '{} {}%'.format(k, v) for k, v in sorted(sim['needs'].items())))
    if sim.get('doing') is not None:
        parts.append('Doing now: ' + (', '.join(sim.get('doing') or []) or 'nothing much'))
    if sim.get('goal'):
        parts.append('Goal: ' + str(sim['goal']))
    if sim.get('recent'):
        parts.append('Chose lately, oldest first:\n  - ' + '\n  - '.join(sim['recent']))
    if sim.get('events'):
        parts.append('Life events lately, oldest first:\n  - ' + '\n  - '.join(sim['events']))
    if sim.get('heard'):
        parts.append('What others just did to them:\n  - ' + '\n  - '.join(sim['heard']))
    if sim.get('choices'):
        parts.append('What they can do now (id: what):\n' + '\n'.join(
            '  {}: {}'.format(c['id'], c.get('what', '')) for c in sim['choices']))
    return '\n'.join(parts)


def household(body):
    members = [m for m in body.get('members') or [] if isinstance(m, dict) and isinstance(m.get('key'), str)]
    members = [m for m in members if [c for c in m.get('choices') or [] if isinstance(c, dict)
                                      and isinstance(c.get('id'), str)]]
    if not members:
        raise Refused('The game offered nothing to choose from.')
    props, required = {}, []
    for m in members:
        ids = [c['id'] for c in m['choices'] if isinstance(c, dict) and isinstance(c.get('id'), str)]
        props[m['key']] = {'type': 'object', 'additionalProperties': False,
                           'required': ['thought', 'choice', 'say', 'goal'],
                           'properties': {'thought': {'type': 'string'}, 'choice': {'type': 'string', 'enum': ids},
                                          'say': {'type': 'string'}, 'goal': {'type': 'string'}}}
        required.append(m['key'])
    props['plan'] = {'type': 'string'}
    required.append('plan')
    schema = {'type': 'object', 'additionalProperties': False, 'required': required, 'properties': props}
    parts = ['The {} household. Where and when: {}'.format(body.get('name', ''), body.get('now', ''))]
    if body.get('plan'):
        parts.append('The household plan so far: ' + str(body['plan']))
    if body.get('others'):
        parts.append('Others in the home (children, babies, Sims not choosing now): ' +
                     json.dumps(body['others'], ensure_ascii=False))
    if body.get('together'):
        parts.append('How the members get along: ' + json.dumps(body['together'], ensure_ascii=False))
    for m in members:
        parts.append('--- Member ' + _member_text(m))
    answer, _, spent = ask(HOUSEHOLD_SYSTEM, [{'role': 'user', 'content': '\n\n'.join(parts)}], schema,
                           'household ' + str(body.get('name', '?')), light=True)
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


def offscreen(body):
    members = [m for m in body.get('members') or [] if isinstance(m, dict) and isinstance(m.get('key'), str)]
    if not members:
        raise Refused('No Sims to tell a story about.')
    keys = [m['key'] for m in members]
    others = [o['key'] for o in body.get('known') or [] if isinstance(o, dict) and isinstance(o.get('key'), str)]
    event = {'type': 'object', 'additionalProperties': False,
             'required': ['type', 'who', 'with', 'change', 'skill', 'feeling', 'story'],
             'properties': {'type': {'type': 'string', 'enum': OFFSCREEN_TYPES},
                            'who': {'type': 'string', 'enum': keys},
                            'with': {'type': 'string', 'enum': [''] + keys + others},
                            'change': {'type': 'string', 'enum': CHANGES},
                            'skill': {'type': 'string'}, 'feeling': {'type': 'string', 'enum': FEELINGS},
                            'story': {'type': 'string'}}}
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['events', 'plan'],
              'properties': {'events': {'type': 'array', 'items': event}, 'plan': {'type': 'string'}}}
    parts = ['The {} household. About {} Sim hours have passed since their last update. Now: {}'.format(
        body.get('name', ''), body.get('hours', 24), body.get('now', ''))]
    if body.get('plan'):
        parts.append('The household plan so far: ' + str(body['plan']))
    if body.get('together'):
        parts.append('How they get along: ' + json.dumps(body['together'], ensure_ascii=False))
    if body.get('known'):
        parts.append('Other Sims they know (id, name, how they get along): ' +
                     json.dumps(body['known'], ensure_ascii=False))
    for m in members:
        parts.append('--- Member ' + _member_text(m))
    answer, _, spent = ask(OFFSCREEN_SYSTEM, [{'role': 'user', 'content': '\n\n'.join(parts)}], schema,
                           'off screen ' + str(body.get('name', '?')), light=True)
    answer['events'] = (answer.get('events') or [])[:6]
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


ROUTES = {'/chat': chat, '/furnish': furnish, '/newsim': new_sim, '/mind': mind, '/mind/household': household,
          '/mind/offscreen': offscreen}


# ---- the little web server the game talks to -------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    token = ''
    heard_game = False
    warned_token = False

    def log_message(self, *_):
        pass                # requests are logged by ask_claude, without the token

    def _reply(self, status, data):
        body = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        given = self.headers.get('X-SimMind-Token', '')
        if not hmac.compare_digest(given.encode('utf-8'), self.token.encode('utf-8')):
            if not Handler.warned_token:
                Handler.warned_token = True
                log('Something on this PC tried to talk to this program with an old or wrong token. If that was the '
                    'game, it is reading an old companion_link.json: close this window and start it again.')
            self._reply(401, {'error': 'wrong token'})
            return False
        if not Handler.heard_game and self.headers.get('X-SimMind-Self-Check') != '1':
            Handler.heard_game = True
            log('The game connected ({} {}).'.format(self.command, self.path))
        return True

    def do_GET(self):
        if not self._allowed():
            return
        if self.path == '/health':
            self._reply(200, {'ok': True, 'version': VERSION, 'model': _settings['model'],
                              'backend': backend(), 'status_line': status_line(),
                              'spent_today': round(spent_today(), 4),
                              'daily_limit': float(_settings.get('daily_limit_usd') or 0)})
        else:
            self._reply(404, {'error': 'unknown'})

    def _stream_chat(self, body):
        """Sends one JSON line per event as Claude writes: action, then each sentence, then done."""
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson')
        self.send_header('Connection', 'close')
        self.end_headers()

        def emit(event):
            self.wfile.write((json.dumps(event) + '\n').encode('utf-8'))
            self.wfile.flush()
        try:
            final = chat(body, emit)
            emit(dict(final, type='done'))
        except Refused as reason:
            log('not answered: {}'.format(reason))
            emit({'type': 'error', 'error': str(reason)})
        except (BrokenPipeError, ConnectionResetError):
            log('the game stopped listening before the answer was finished')
        except Exception:
            log('error:\n' + traceback.format_exc())
            emit({'type': 'error', 'error': 'The companion app hit an error. See logs\\companion.txt next to it.'})

    def do_POST(self):
        if not self._allowed():
            return
        if self.path == '/chat/stream':
            length = min(int(self.headers.get('Content-Length') or 0), 1000000)
            try:
                body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            except ValueError:
                self._reply(400, {'error': 'bad request'})
                return
            self._stream_chat(body)
            return
        route = ROUTES.get(self.path)
        if route is None:
            self._reply(404, {'error': 'unknown'})
            return
        try:
            length = min(int(self.headers.get('Content-Length') or 0), 1000000)
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            self._reply(200, route(body))
        except Refused as reason:
            log('not answered: {}'.format(reason))
            self._reply(200, {'error': str(reason)})
        except Exception:
            log('error:\n' + traceback.format_exc())
            self._reply(200, {'error': 'The companion app hit an error. See logs\\companion.txt next to it.'})


def status_line():
    if backend() == 'claude_code':
        model = (_settings.get('claude_code_model') or '').strip() or 'its default model'
        return ('The companion app is running and uses your Claude plan through Claude Code ({}). '
                'Talks count toward your plan\'s usage limits; nothing extra is charged.'.format(model))
    return ('The companion app is running and uses the Claude API. Model: {}. Spent today: about ${:.2f} of '
            'your ${:.2f} limit.'.format(_settings['model'], spent_today(),
                                       float(_settings.get('daily_limit_usd') or 0)))


def main():
    global _settings
    _settings = load_settings()
    if backend() == 'api' and importlib.util.find_spec('anthropic') is None:
        print('\nNo way to reach Claude was found on this PC.\n'
              'With a Claude Pro or Max plan: install Claude Code, sign in to it once, then start this again.\n'
              'With a Claude API account instead: run  py -m pip install anthropic  then start this again.')
        input('Press Enter to close.')
        return 1
    token = secrets.token_urlsafe(24)
    Handler.token = token
    port = int(_settings.get('port') or 47901)
    try:
        server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    except OSError:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = server.server_address[1]
    link_path = tell_the_game(port, token)
    log('Sim Mind companion {} is running on this PC (port {}). {}'.format(VERSION, port, status_line()))
    if backend() == 'claude_code':
        log('Using Claude Code at ' + str(claude_code_path()))
    if DATA != HERE:
        log('This folder can\'t be written to, so settings.json and the work folder are in ' + str(DATA))
    if link_path:
        log('Told the game where to find it, in ' + str(link_path))
    else:
        log('The game can\'t find this program until that file can be written. Check that {} is not blocked.'.format(
            shared_folder()))
    folders = find_mod_folders(_settings.get('mods_folder'))
    if folders:
        log('Found the mod in ' + ', '.join(str(f) for f in folders))
    else:
        log(where_to_copy())
        watch_for_mod(folders)
    check_myself(port, token)
    log('Leave this window open while you play. Close it to stop.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
