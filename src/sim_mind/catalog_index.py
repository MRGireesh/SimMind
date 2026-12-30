"""Finding catalog objects by kind ("sofa", "double bed") from the words in their tags and tuning names.

No game imports. The game side (catalog.py) collects one row per buy-mode object; this file decides which rows
fit a kind. Claude only ever names a kind from KINDS, never an object id, so it cannot place anything odd.
"""
import random
import re

# kind -> alternatives; an object fits when all the words of one alternative are among its words.
KINDS = {
    'sofa': [{'sofa'}, {'couch'}, {'loveseat'}],
    'armchair': [{'armchair'}, {'living', 'chair'}, {'chair', 'living'}],
    'dining_table': [{'dining', 'table'}, {'table', 'dining'}],
    'dining_chair': [{'dining', 'chair'}],
    'coffee_table': [{'coffee', 'table'}],
    'end_table': [{'end', 'table'}, {'nightstand'}],
    'double_bed': [{'double', 'bed'}, {'bed', 'double'}],
    'single_bed': [{'single', 'bed'}, {'bed', 'single'}],
    'crib': [{'crib'}],
    'dresser': [{'dresser'}],
    'fridge': [{'fridge'}, {'refrigerator'}],
    'stove': [{'stove'}],
    'toilet': [{'toilet'}],
    'shower': [{'shower'}],
    'bathtub': [{'bathtub'}, {'tub', 'bath'}],
    'desk': [{'desk'}],
    'bookcase': [{'bookshelf'}, {'bookcase'}],
    'floor_lamp': [{'floor', 'lamp'}, {'lamp', 'floor'}],
    'plant': [{'plant'}],
    'rug': [{'rug'}],
    'easel': [{'easel'}],
    'chess_table': [{'chess'}],
    'piano': [{'piano'}],
    'guitar': [{'guitar'}],
    'treadmill': [{'treadmill'}],
    'exercise_bike': [{'exercise', 'bike'}, {'stationary', 'bike'}],
    'grill': [{'grill'}],
    'picnic_table': [{'picnic', 'table'}],
    'bench': [{'bench'}],
    'toy_box': [{'toy', 'box'}, {'toybox'}],
    'dollhouse': [{'dollhouse'}],
    'bar': [{'bar'}, {'mixology'}],
}
SKIP = {'debug', 'hidden', 'test', 'placeholder', 'dummy', 'npc', 'vfx', 'fx', 'spawner', 'broken', 'dirty',
        'burnt', 'invisible', 'proxy', 'cheat', 'temp', 'tutorial', 'wall', 'ceiling', 'counter', 'deco',
        'debris', 'puddle', 'crafted', 'collectible', 'collectable', 'harvestable', 'seed',
        'book', 'magazine', 'painting', 'craftable', 'sculpture', 'gift', 'present', 'mailbox'}

_WORDS = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+')


def words(*texts):
    found = set()
    for text in texts:
        for word in _WORDS.findall(str(text or '')):
            found.add(word.lower())
    return found


def fits(kind, row_words):
    if row_words & SKIP:
        return False
    if kind == 'bar' and ('chocolate' in row_words or 'soap' in row_words or 'bench' in row_words):
        return False
    return any(alternative <= row_words for alternative in KINDS.get(kind, ()))


class Index(object):

    def __init__(self, rows=()):
        """rows: dicts with 'id', 'words' (a set), 'price' and 'available'."""
        self.rows = list(rows)
        self.by_kind = {kind: [r for r in self.rows if r.get('available', True) and fits(kind, r['words'])]
                        for kind in KINDS}

    def kinds(self):
        """The kinds that have at least one object in this game."""
        return sorted(kind for kind, found in self.by_kind.items() if found)

    def counts(self):
        return {kind: len(found) for kind, found in self.by_kind.items()}

    def candidates(self, kind, money, free, rng=random, count=6):
        """Up to count different objects of this kind, cheaper ones more often, all affordable."""
        found = [r for r in self.by_kind.get(kind, ()) if free or r.get('price', 0) <= money]
        if not found:
            return []
        found = sorted(found, key=lambda r: r.get('price', 0))
        # Mostly the cheaper half, sometimes anything: a mix of looks at a sensible price.
        cheap = found[:max(1, len(found) // 2)]
        picks = []
        for _ in range(count * 3):
            source = cheap if rng.random() < 0.7 else found
            row = rng.choice(source)
            if row not in picks:
                picks.append(row)
            if len(picks) >= count:
                break
        return picks

    def find(self, text, limit=15):
        """For the help command: rows whose words include every word typed."""
        wanted = words(text)
        hits = [r for r in self.rows if wanted <= r['words']]
        return hits[:limit], len(hits)
