"""Which descriptions of a reaction the rules avoid, ask about or leave alone. Pure; whole turns are in
test_genie_unread_warnings.py.

The first wording was found by the frozen live set of Phase 4E.4B, so it is development data from now on; the
others are its equivalents, written for this test.
"""

import pytest

from app.genie.safety import scan, weigh

TREE, NUT = {"tree_nut"}, {"peanut"}
AVOIDED = {
    "Anything with cashews and my throat closes up": TREE,
    "anything with cashews, my throat closes up": TREE,
    "one veg pulao, anything with cashews and my throat closes up": TREE,
    "cashews and my throat shuts": TREE,
    "one bite of kaju and my tongue swells": TREE,
    "even a trace of peanuts and I can't breathe": NUT,
    "if there's prawn in it my lips puff up": {"shellfish"},
    "my throat closes with cashews": TREE,
    "one lassi, and my throat closes up with cashews": TREE,
    "cashews close up my throat": TREE,
    "my face balloons when I have milk": {"dairy"},
    "eggs = hives": {"egg"},
    "peanuts and I end up in the hospital": NUT,
    "thoda sa bhi kaju aur saans ruk jaati hai": TREE,
    "kaju matlab gala band": TREE,
    "allergic to milk, and anything with cashews and my throat closes up": {"dairy", "tree_nut"},
}
ASKED = {  # no pattern places these, or they are about someone else: asked, and left out meanwhile
    "one bite of cashew and I'm reaching for my epipen": TREE,
    "cashews, honestly, and then my throat closes up": set(),
    "my son eats cashews and his throat closes up": TREE,
    "kiwi and my throat closes up": set(),
    "anything with sesame and my tongue swells": set(),
    "one paneer roll, my throat closes up with kiwi": set(),
    "cashews. my throat closes up.": set(),
}
NOTHING = [
    "one curd rice please, my throat is swollen",
    "my throat hurts, get me hot soup",
    "so spicy my mouth burns, one lassi",
    "I can eat cashews and my throat is fine",
    "cashews and my throat doesn't close up",
    "my mouth waters when I see paneer",
    "the shop closes up at ten, one masala dosa",
    "I'm dying for a masala dosa",
    "stuck in traffic, I can't breathe. one idli",
    "my face lights up when I eat paneer",
    "I'm at the hospital, get me some curd rice",
    "I'm in the emergency ward, one paneer roll",
]


@pytest.mark.parametrize("said", AVOIDED)
def test_equivalent_descriptions_are_avoided(said: str) -> None:
    r = scan(said)
    assert set(r.exclude) == AVOIDED[said] and r.clarify is None


@pytest.mark.parametrize("said", ASKED)
def test_what_cannot_be_placed_is_asked(said: str) -> None:
    r = scan(said)
    assert (set(r.exclude), set(r.hold)) == (set(), ASKED[said])
    assert r.clarify == ("which_allergen" if not ASKED[said] else r.clarify) and r.clarify


@pytest.mark.parametrize("said", NOTHING)
def test_ordinary_talk_is_left_alone(said: str) -> None:
    r = scan(said)
    assert (set(r.exclude), set(r.ask), r.clarify) == (set(), set(), None)


def test_a_question_about_the_ingredient_does_not_silence_the_model() -> None:
    said = "my mouth itches after pesto"
    assert weigh(said, ["tree nut"], scan(said)).accept == ("tree nut",)
