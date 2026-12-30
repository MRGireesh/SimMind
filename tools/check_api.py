"""Sim Mind's copy of the Overtime checker. Checks every game import, call and attribute this mod uses against an index of the game's own code.

The index comes from the game's compiled scripts (tools/api_index.py), so it shows what really exists, with
argument names. A name that is reported needs a look: it may be made at run time, which an index cannot see.

Usage: python3 tools/check_api.py <index.json> [folder with the game's .pyc files]
The folder is optional: with it, a name the index misses (an enum member, a tuned attribute) still counts as
found if the game's code mentions it, and it is listed as "word only", since its arguments cannot be checked.
"""
import re
import ast
import builtins
import json
import os
import sys

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src', 'sim_mind')
PURE = ('acting.py', 'catalog_index.py', 'link.py', 'logbook.py', 'memory.py', 'protocol.py', 'settings.py')
# Python's own modules, and names on Python objects that the game index does not list.
STDLIB = ('copy', 'functools', 'json', 'os', 'ast', 'math', 'random', 'traceback', 'time', 'enum', 'struct', 'collections', 'sys',
          're', 'importlib', 'http', 'queue', 'socket', 'threading')
PYTHON = set(dir(str) + dir(dict) + dir(list) + dir(set) + dir(tuple) + dir(int) + dir(float) + dir(os.path) + dir(os)
             + dir(builtins) + dir(json) + dir(ast) + dir(type)) | {
    'wraps', 'deepcopy', 'Random', 'random', 'choice', 'shuffle', 'format_exc', 'strftime', 'get_data', 'write',
    'loads', 'dumps', 'hypot', 'magnitude_squared'}
# Made at run time, so no index can see their arguments. Each is listed in the README as needing the game.
DYNAMIC = {'default'}      # SomeTuning.TunableFactory().default(owner, title=..., text=...) builds a dialog


def load(index_path):
    with open(index_path, encoding='utf-8') as f:
        index = json.load(f)
    defs, names = {}, set(index['attributes'])
    for module in index['modules'].values():
        names.update(module['names'])
        for fn, sig in module['defs'].items():
            defs.setdefault(fn, []).append((sig, False))
        for cls, body in module['classes'].items():
            names.add(cls)
            names.update(body.get('names', ()))
            for fn, sig in body.get('defs', {}).items():
                defs.setdefault(fn, []).append((sig, True))
    return index['modules'], defs, names


def fits(sig, method, node):
    args = list(sig['args'])
    if method and args and args[0] in ('self', 'cls'):
        args = args[1:]
    keys = set(args) | set(sig['kwonly'])
    words = {k.arg for k in node.keywords if k.arg}
    many = sig['varargs'] is not None or any(isinstance(a, ast.Starred) for a in node.args)
    return (sig['varkw'] is not None or words <= keys) and (many or len(node.args) <= len(args))


def words_in(folder):
    found = set()
    for top, _, files in os.walk(folder):
        for name in files:
            if name.endswith('.pyc'):
                with open(os.path.join(top, name), 'rb') as f:
                    found.update(w.decode() for w in re.findall(rb'[A-Za-z_][A-Za-z0-9_]{2,}', f.read()))
    return found


def main(index_path, folder=None):
    modules, defs, names = load(index_path)
    words = words_in(folder) if folder else set()
    word_only = set()
    ours, params = set(), set()
    trees = {}
    files = sorted(os.listdir(HERE))
    for name in files:
        if name.endswith('.py'):
            trees[name] = ast.parse(open(os.path.join(HERE, name), encoding='utf-8').read())
            for node in ast.walk(trees[name]):
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    ours.add(node.name)
                elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                    ours.add(node.attr)
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        ours.update(t.id for t in ast.walk(target) if isinstance(t, ast.Name))
                elif isinstance(node, ast.arguments):
                    params.update(a.arg for a in node.args + node.kwonlyargs)
    problems, checked = [], 0
    for name, tree in trees.items():
        if name in PURE:
            continue
        for node in ast.walk(tree):
            where = '{}:{}'.format(name, getattr(node, 'lineno', 0))
            if isinstance(node, ast.Import):
                for alias in node.names:
                    checked += 1
                    if alias.name.split('.')[0] not in STDLIB and alias.name not in modules:
                        problems.append('{} import {}: no such module'.format(where, alias.name))
            elif isinstance(node, ast.ImportFrom) and node.module and not node.module.startswith('sim_mind') \
                    and node.module.split('.')[0] not in STDLIB:
                module = modules.get(node.module)
                for alias in node.names:
                    checked += 1
                    inside = module is not None and (alias.name in module['names'] or alias.name in module['defs']
                                                     or alias.name in module['classes'])
                    if not inside and node.module + '.' + alias.name not in modules:
                        problems.append('{} from {} import {}: not found'.format(where, node.module, alias.name))
            elif isinstance(node, ast.Call):
                f = node.func
                called = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
                if called in DYNAMIC:
                    word_only.add(called)
                    continue
                if called is None or called in ours or called in PYTHON \
                        or isinstance(f, ast.Name) and called in params:
                    continue
                checked += 1
                if called in defs:
                    if not any(fits(sig, method, node) for sig, method in defs[called]):
                        problems.append('{} {}(): these arguments fit no definition'.format(where, called))
                elif called in words:
                    word_only.add(called)
                elif called not in names:
                    problems.append('{} {}(): not found'.format(where, called))
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                if node.attr in ours or node.attr in params or node.attr in PYTHON or node.attr.startswith('__'):
                    continue
                checked += 1
                if node.attr not in names and node.attr not in defs:
                    if node.attr in words or node.attr in DYNAMIC:
                        word_only.add(node.attr)
                    else:
                        problems.append('{} .{}: not found'.format(where, node.attr))
    for line in sorted(set(problems)):
        print(line)
    if word_only:
        print('word only: ' + ', '.join(sorted(word_only)))
    print('{} game names checked, {} to look at'.format(checked, len(set(problems))))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:3]))
