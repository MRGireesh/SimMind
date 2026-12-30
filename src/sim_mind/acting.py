"""What a Sim can do when Claude answers as them. Plain Python with no game imports, so the tests can check it.

Every action is a base game social (no packs needed), named by the ids Overtime already plays in the real game.
The first id that the game knows is used; the rest are spares for older or newer game versions.
"""

SIM_OBJECT = 14965          # the object every Sim is

# Socials played with the person being talked to.
SOCIALS = {
    'talk': (24556, 37013, 26910),
    'deep_talk': (26910, 24556),
    'joke': (24556, 37013),
    'compliment': (26163,),
    'reassure': (25911,),
    'comfort': (39825, 26914, 25911),
    'hug': (26914, 39825, 316225),
    'gossip': (25584, 98634),
    'share_secret': (26912,),
    'apologize': (26006, 26154),
    'argue': (26151, 25885, 25674),
    'brush_off': (26150,),
    'yell': (26151,),
    'flirt': (26162,),
    'kiss_cheek': (97070,),
    'embrace': (26161,),
    'kiss': (28612, 39848),
    'confess': (26165, 26167),
}

# Reactions the Sim plays alone.
ALONE = {
    'cry': (378480, 378481, 378479),
    'angry': (378473,),
    'awkward': (378478,),
}

ROMANTIC = {'flirt', 'kiss_cheek', 'embrace', 'kiss', 'confess'}
ACTIONS = ('none',) + tuple(sorted(SOCIALS)) + tuple(sorted(ALONE))

# Ages are compared by name so this file needs no game import. INFANT sits after ELDER in the game's numbering.
YOUNG = {'BABY', 'INFANT', 'TODDLER', 'CHILD', 'TEEN'}
CAN_TALK = {'CHILD', 'TEEN', 'YOUNGADULT', 'ADULT', 'ELDER'}

MENU = {
    'talk': 'Talk with Claude',
    'mind_on': 'Let Claude be their mind',
    'mind_off': 'Stop Claude being their mind',
    'persona': 'Give this Sim a personality',
    'furnish': 'Furnish around here',
    'new_sim': 'Make a new Sim',
    'settings': 'Status and help',
    'household_on': 'Give Sim Mind to this household',
    'household_off': 'Take Sim Mind from this household',
    'track': 'See what Sim Minds are doing',
    'stop_all': 'Stop all Sim Minds',
}
# Who the entry is on: 'any' Sim that can talk, or only your 'own' Sims. The two mind entries are on any Sim
# that can talk, and only one of them shows at a time: switch on while Claude is not their mind, off while it is.
MENU_ON = {'talk': 'any', 'mind_on': 'mind_is_off', 'mind_off': 'mind_is_on', 'persona': 'any', 'furnish': 'own',
           'new_sim': 'own', 'settings': 'own', 'household_on': 'household_is_off', 'household_off': 'household_is_on',
           'track': 'any_mind', 'stop_all': 'any_mind'}
MENU_CLASS = {'talk': 'TalkWithClaude', 'mind_on': 'MindOn', 'mind_off': 'MindOff', 'persona': 'GivePersonality',
              'furnish': 'FurnishHere',
              'new_sim': 'MakeNewSim', 'settings': 'SimMindStatus', 'household_on': 'HouseholdMindOn',
              'household_off': 'HouseholdMindOff', 'track': 'TrackMinds', 'stop_all': 'StopAllMinds'}


def fnv64(text):
    """The id the game gives a tuning name. The top bit marks it as a mod's own tuning."""
    value = 0xcbf29ce484222325
    for byte in text.lower().encode('utf-8'):
        value = (value * 0x100000001b3) % (1 << 64)
        value ^= byte
    return value | 0x8000000000000000


def entry_name(key):
    return 'sim_mind:menu_' + key


def entry_id(key):
    return fnv64(entry_name(key))


def allowed_actions(age_a, age_b, same_household_family=False):
    """The actions this pair may play. Romance only between two adults, and never inside a family."""
    allowed = list(ACTIONS)
    if age_a in YOUNG or age_b in YOUNG or same_household_family:
        allowed = [a for a in allowed if a not in ROMANTIC]
    return tuple(allowed)


def pick(action, allowed):
    """The action to play: the one asked for if it is allowed, a plain chat if not, nothing for 'none'."""
    if action == 'none' or action is None:
        return None
    if action not in allowed:
        return 'talk'
    return action


def ids_for(action):
    return SOCIALS.get(action) or ALONE.get(action) or ()


def is_alone(action):
    return action in ALONE
