"""Reads the buy-mode catalog once, a little at a time so the game never freezes, and keeps the result in
catalog_cache.json next to the mod. Only objects that show in buy mode and come from packs you own are used."""
import json
import os
import time

import build_buy
import services
import sims4.resources

from sim_mind import catalog_index, game, logbook

CACHE = os.path.join(game.FOLDER, 'catalog_cache.json')
BATCH_SECONDS = 0.015


class Catalog(object):

    def __init__(self):
        self.index = None
        self.keys = None
        self.cursor = 0
        self.rows = []
        self.waiting = []           # callbacks for when the index is ready
        self.started = None

    def ready(self):
        return self.index is not None

    def when_ready(self, callback):
        if self.index is not None:
            callback(self.index)
            return
        self.waiting.append(callback)
        if self.keys is None and not self._load_cache():
            self.keys = list(sims4.resources.list(type=sims4.resources.Types.OBJECTDEFINITION))
            self.cursor, self.rows, self.started = 0, [], time.time()
            logbook.event('build', 'reading the catalog: {} object definitions'.format(len(self.keys)))

    def _game_version(self):
        """How many object definitions the game has: it changes with game updates and new packs."""
        try:
            return str(len(list(sims4.resources.list(type=sims4.resources.Types.OBJECTDEFINITION))))
        except Exception:
            return ''

    def _load_cache(self):
        try:
            with open(CACHE, encoding='utf-8') as f:
                data = json.load(f)
            if data.get('game') != self._game_version() or data.get('mod') != game.VERSION:
                return False
            rows = [{'id': r['id'], 'words': set(r['w']), 'price': r['p'], 'available': r['a']}
                    for r in data['rows']]
        except (OSError, ValueError, KeyError, TypeError):
            return False
        self._finish(rows, cached=True)
        return True

    def tick(self):
        """Called often from the game thread while the catalog is being read."""
        if self.keys is None or self.index is not None:
            return
        manager = services.definition_manager()
        begin = time.perf_counter()
        while self.cursor < len(self.keys) and time.perf_counter() - begin < BATCH_SECONDS:
            key = self.keys[self.cursor]
            self.cursor += 1
            try:
                row = self._row(manager, key)
            except Exception:
                row = None
            if row is not None:
                self.rows.append(row)
        if self.cursor >= len(self.keys):
            self._save()
            self._finish(self.rows, cached=False)

    def _row(self, manager, key):
        def_id = key.instance
        if not int(build_buy.get_object_catalog_name(def_id) or 0):
            return None             # not in buy mode: hidden, debug or part of another object
        available = True
        try:
            import sims4.common
            pack = build_buy.get_object_pack_by_key(key.type, key.group, key.instance)
            available = bool(sims4.common.is_available_pack(pack))
        except Exception:
            pass
        tag_names = []
        try:
            import tag
            for value in build_buy.get_object_all_tags(def_id):
                try:
                    tag_names.append(tag.Tag(int(value)).name)
                except Exception:
                    pass
        except Exception:
            pass
        definition = manager.get(def_id, pack_safe=True, get_fallback_definition_id=False)
        if definition is None:
            return None
        return {'id': int(def_id), 'price': int(definition.price or 0), 'available': available,
                'words': catalog_index.words(getattr(definition.cls, '__name__', ''), *tag_names)}

    def _save(self):
        try:
            data = {'game': self._game_version(), 'mod': game.VERSION, 'built': time.time(),
                    'rows': [{'id': r['id'], 'w': sorted(r['words']), 'p': r['price'], 'a': r['available']}
                             for r in self.rows]}
            temp = CACHE + '.tmp'
            with open(temp, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.replace(temp, CACHE)
        except Exception:
            logbook.error('saving the catalog cache')

    def _finish(self, rows, cached):
        self.index = catalog_index.Index(rows)
        self.keys = None
        counts = self.index.counts()
        missing = sorted(k for k, n in counts.items() if not n)
        logbook.event('build', 'catalog ready{}: {} objects, {} kinds found{}'.format(
            ' (from cache)' if cached else ' in {:.0f} s'.format(time.time() - (self.started or time.time())),
            len(rows), len(counts) - len(missing), ', none found for ' + ', '.join(missing) if missing else ''))
        logbook.check('catalog has furniture', len(missing) < len(counts) // 2,
                      '{} of {} kinds missing'.format(len(missing), len(counts)))
        waiting, self.waiting = self.waiting, []
        for callback in waiting:
            try:
                callback(self.index)
            except Exception:
                logbook.error('catalog callback')


CATALOG = Catalog()
