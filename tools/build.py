"""Builds the Sim Mind download. Must run on Python 3.7, the version inside The Sims 4.

Usage: python3.7 tools/build.py
Writes dist/SimMind-<version>.zip with the mod, the companion app and the read-me.
"""
import os
import py_compile
import re
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
import zipfile

assert sys.version_info[:2] == (3, 7), 'The Sims 4 only loads Python 3.7 bytecode'
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, 'src'))
from sim_mind import acting  # noqa: E402
sys.path.insert(0, os.path.join(HERE, 'tools'))
import dbpf  # noqa: E402  (a small writer for the game's .package files)

VERSION = re.search(r"VERSION = '(.+)'", open(os.path.join(HERE, 'src/sim_mind/game.py')).read()).group(1)
COMPANION_VERSION = re.search(r"VERSION = '(.+)'", open(os.path.join(HERE, 'companion/simmind_companion.py')).read()).group(1)
assert VERSION == COMPANION_VERSION, 'mod and companion versions differ'
DIST = os.path.join(HERE, 'dist')
os.makedirs(DIST, exist_ok=True)
TUNING_INTERACTION = 0xE882D22F
ENTRY = '''<?xml version="1.0" encoding="utf-8"?>
<I c="{cls}" i="interaction" m="sim_mind.menu" n="{name}" s="{id}">
  <V n="_saveable" t="disabled" />
  <T n="allow_autonomous">False</T>
  <T n="allow_user_directed">True</T>
  <T n="pie_menu_priority">{priority}</T>
</I>'''


def zip_write(archive, name, data):
    entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    entry.compress_type = zipfile.ZIP_DEFLATED
    entry.external_attr = 0o644 << 16
    archive.writestr(entry, data)


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def windows_text(path):
    return read(path).replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')


resources = []
for place, key in enumerate(acting.MENU):
    xml = ENTRY.format(cls=acting.MENU_CLASS[key], name=acting.entry_name(key), id=acting.entry_id(key),
                       priority=8 - place)
    ElementTree.fromstring(xml.split('\n', 1)[1])
    resources.append((TUNING_INTERACTION, 0, acting.entry_id(key), xml.encode('utf-8')))
assert len({r[2] for r in resources}) == len(resources)

with tempfile.TemporaryDirectory() as temp:
    package = os.path.join(DIST, 'SimMind.package')
    dbpf.write(package, resources)
    assert dbpf.read(package) == resources, 'package did not read back'
    print('package ok:', len(resources), 'menu entries')
    script = os.path.join(DIST, 'SimMind.ts4script')
    folder = os.path.join(HERE, 'src/sim_mind')
    with zipfile.ZipFile(script, 'w') as archive:
        for name in sorted(os.listdir(folder)):
            if name.endswith('.py'):
                compiled = os.path.join(temp, name + 'c')
                py_compile.compile(os.path.join(folder, name), compiled, 'sim_mind/' + name, doraise=True,
                                   invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                zip_write(archive, 'sim_mind/' + name + 'c', read(compiled))
    print('script ok:', len(zipfile.ZipFile(script).namelist()), 'modules')

release = os.path.join(DIST, 'SimMind-{}.zip'.format(VERSION))
with zipfile.ZipFile(release, 'w') as archive:
    zip_write(archive, 'Mods/SimMind/SimMind.ts4script', read(script))
    zip_write(archive, 'Mods/SimMind/SimMind.package', read(package))
    companion = os.path.join(HERE, 'companion')
    zip_write(archive, 'SimMind Companion/simmind_companion.py', read(os.path.join(companion, 'simmind_companion.py')))
    zip_write(archive, 'SimMind Companion/start_companion.bat', windows_text(os.path.join(companion, 'start_companion.bat')))
    zip_write(archive, 'SimMind Companion/requirements.txt', read(os.path.join(companion, 'requirements.txt')))
    zip_write(archive, 'READ ME FIRST.txt', windows_text(os.path.join(HERE, 'docs/READ ME FIRST.txt')))
print(release, os.path.getsize(release), 'bytes')
