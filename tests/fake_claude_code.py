"""Stands in for the claude command in tests. Answers like Claude Code's print mode with stream-json output.
What it prints is set by the FAKE_CLAUDE environment variable: 'ok', 'tool', 'error' or 'crash'.
It saves the command line and the prompt it got next to itself, so the test can check them."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
prompt = sys.stdin.read()
mode = os.environ.get('FAKE_CLAUDE', 'ok')
with open(os.path.join(os.environ['FAKE_CLAUDE_LOG']), 'a', encoding='utf-8') as f:
    f.write(json.dumps({'argv': sys.argv[1:], 'prompt': prompt, 'cwd': os.getcwd()}) + '\n')
answer = json.loads(os.environ.get('FAKE_CLAUDE_ANSWER') or '{"action": "hug", "say": "Hi there. How are you?"}')


def say(item):
    print(json.dumps(item), flush=True)


say({'type': 'system', 'subtype': 'init', 'model': 'claude-test'})
if mode == 'crash':
    sys.stderr.write('Invalid API key. Please run /login\n')
    sys.exit(1)
if mode == 'error':
    say({'type': 'result', 'subtype': 'success', 'is_error': True, 'result': "You've hit your usage limit"})
    sys.exit(0)
text = json.dumps(answer)
kind = 'input_json_delta' if mode == 'tool' else 'text_delta'
field = 'partial_json' if mode == 'tool' else 'text'
for i in range(0, len(text), 4):
    say({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'index': 0,
                                           'delta': {'type': kind, field: text[i:i + 4]}}})
result = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': '' if mode == 'tool' else text,
          'total_cost_usd': 0.01}
if mode == 'tool':
    result['structured_output'] = answer
say(result)
