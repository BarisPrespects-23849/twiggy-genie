"""Acting on a choice from a list: the options on screen, the lists shown before, and the cart.

`app.genie.choice` says which option a message means. Here that becomes a cart change, one question, or
nothing. A model's label for the message ("a change to the cart") decides nothing: what counts is what the
person said, which list they can see, and what is in the cart."""

from collections.abc import Sequence
from dataclasses import asdict
from dataclasses import replace as changed
from typing import TYPE_CHECKING, Any

from app.genie import cart_words as cw
from app.genie import choice, earlier, stance, suggest
from app.genie import followups as fu
from app.genie import reading as rd
from app.genie import references as refs
from app.genie.choice import Choice
from app.genie.extraction import Intent
from app.genie.phrases import rupees
from app.genie.state import Conversation, Option

if TYPE_CHECKING:
    from app.genie.agent import Genie, _Turn

LISTS_KEPT = 4
MOST = 20  # of one dish, as in the cart service
_WINS_ON: dict[str, fu.Aspect] = {"cheap": "price", "quick": "eta_minutes", "top_rated": "rating"}


def _since(entry: dict[str, Any]) -> int:
    """The turn in which a list was first shown."""
    return int(entry["looking"].get("since") or 0)


class Picking:
    """The part of `Genie` that turns "the second one" into a dish."""

    # ---------------------------------------------------------------- the lists

    @staticmethod
    def _put_away(conv: Conversation) -> None:
        """Keep the list on screen for later ("back to the first list"), then take it off the screen."""
        if conv.options:
            ids = [o.dish_id for o in conv.options]
            entry = {
                "options": [asdict(o) for o in conv.options],
                "search": conv.last_search,
                "looking": {k: v for k, v in conv.looking.items() if k not in ("told", "shown", "count")},
            }
            lists = [x for x in conv.past if [o["dish_id"] for o in x["options"]] != ids] + [entry]
            if len(lists) > LISTS_KEPT:  # "back to the first ones" must work after any number of lists
                first = min(lists, key=_since)
                lists = [first, *[x for x in lists if x is not first][1 - LISTS_KEPT :]]
            conv.past = lists
        conv.options = []

    @staticmethod
    def _choices(conv: Conversation) -> list[Option]:
        """What a choice can be about: the list on screen, else the one shown last."""
        if conv.options or not conv.past:
            return conv.options
        return [Option(**o) for o in conv.past[-1]["options"]]

    async def _again(self: "Genie", t: "_Turn", which: int, *, unsure: bool = False) -> str:  # type: ignore[misc]
        """Back to the first list or to the one before this (app/genie/earlier.py). `unsure`: the words fit
        both, so with two different ones Genie asks. What was offered then is looked up again before it is
        shown."""
        conv = t.conv
        on_screen = [o.dish_id for o in conv.options]
        lists = [x for x in conv.past if [o["dish_id"] for o in x["options"]] != on_screen]
        first = min(lists, key=_since) if lists else None
        if unsure and first is not None and first is not lists[-1]:
            conv.looking = {**conv.looking, "which_list": conv.turn}
            names = [self._and(conv, [o["name"] for o in x["options"]]) for x in (first, lists[-1])]
            question = self._say(conv, "which_list", first=names[0], last=names[1])
            return await self._ask(t, question, "which_list")
        since = conv.looking.get("since", conv.turn)
        already = which == earlier.FIRST and not unsure and first is not None and since < _since(first)
        if first is None or (already and conv.options):
            if not conv.options:
                return await self._ask(t, self._say(conv, "no_options"), "no_options_shown")
            await self._show(t, conv.options, same=True)
            return self._say(conv, "only_list", lines="; ".join(self._fmt(o) for o in conv.options))
        entry = first if which == earlier.FIRST else lists[-1]
        then = [Option(**o) for o in entry["options"]]
        now, note = await self._as_of_now(t, then)
        if not now:
            if conv.options:
                await self._show(t, conv.options, same=True)
                return note.strip() + self._say(conv, "still_there")
            return await self._ask(t, f"{note.strip()} {self._say(conv, 'what')}", "earlier_list_gone")
        conv.past = [x for x in conv.past if x is not entry]
        told = {k: v for k, v in conv.looking.items() if k in ("told", "shown")}
        self._put_away(conv)
        looking = dict(entry["looking"])
        if [o.dish_id for o in now] != [o.dish_id for o in then]:  # its places point at other dishes now
            looking = {k: v for k, v in looking.items() if k not in ("pick", "focus", "pair")}
        conv.options, conv.last_search, conv.looking = now, entry["search"], {**looking, **told}
        conv.looking["facts"] = self._facts_kept(t, now)
        self._decide(t, "show_options", "earlier_list")
        lines = await self._show(t, conv.options, same=True)
        return self._say(conv, "back_to", lines=lines) + note + self._say(conv, "ask_pick")

    async def _as_of_now(  # type: ignore[misc]
        self: "Genie", t: "_Turn", then: list[Option]
    ) -> tuple[list[Option], str]:
        """Dishes offered earlier, as they can be ordered now, and one sentence about what is gone or costs
        something else. Read from the menus of their restaurants, which list every dish this person may have
        (a search returns only the best few): the server applies the diet, allergies, prices and opening of
        this moment, `_call` the foods left out, and the limits of this conversation are compared here."""
        conv, lim = t.conv, t.conv.limits
        ids = {o.dish_id for o in then}

        def only(data: dict[str, Any]) -> dict[str, Any]:
            return {**data, "dishes": [d for d in data.get("dishes") or [] if d["dish_id"] in ids]}

        menu: dict[str, dict[str, Any]] = {}
        failed = ""
        for rid in dict.fromkeys(o.restaurant_id for o in then):
            r = await self._call(t, "get_menu", {"restaurant_id": rid}, "planner", keep=only)
            if r.ok and r.data.get("accepting_orders"):
                menu |= {d["dish_id"]: d for d in r.data["dishes"]}
            elif not r.ok:
                failed = r.error.get("message", r.code)
        if failed:
            return [], self._say(conv, "search_failed", reason=failed)
        most = lim.per_dish_cap(1)
        now: list[Option] = []
        gone: list[str] = []
        moved = ""
        for o in then:
            d = menu.get(o.dish_id)
            if (
                d is None
                or (most is not None and d["price"] > most)
                or (lim.max_eta_minutes is not None and d["eta_minutes"] > lim.max_eta_minutes)
                or (lim.max_spice is not None and d["spice"] > lim.max_spice)
            ):
                gone.append(o.name)
                continue
            now.append(self._option(len(now) + 1, d, o.restaurant_id, o.restaurant_name, o.alternative))
            if d["price"] != o.price:
                was = {"now": rupees(d["price"]), "was": rupees(o.price)}
                moved += self._say(conv, "price_was", name=o.name, **was)
        return now, (self._say(conv, "gone_now", names=self._and(conv, gone)) if gone else "") + moved

    # ---------------------------------------------------------------- what the message chooses

    async def _pointed_at(self: "Genie", t: "_Turn") -> str | None:  # type: ignore[misc]
        """A message that chooses an option in words Genie knows completely: no model is asked."""
        conv, screen = t.conv, self._choices(t.conv)
        if not screen or self._states_more(t.said) or rd.elsewhere(t.said):
            return None
        c = choice.read(t.said, [o.name for o in screen])
        return await self._choose(t, c, screen) if c and c.whole and self._about_list(conv, c) else None

    async def _chosen(self: "Genie", t: "_Turn", intent: Intent) -> str | None:  # type: ignore[misc]
        """The same with a model's help. It may name the option and the count; what it calls the message is
        not used, except that a question, a new dish or a new limit is not a choice."""
        conv, screen = t.conv, self._choices(t.conv)
        if not screen or intent.intent in ("track_order", "cancel_order", "checkout"):
            return None
        if intent.follow_up in ("compare", "explain", "more") or rd.elsewhere(t.said):
            return None
        if intent.max_total or intent.max_eta_minutes or t.added or intent.cuisine or intent.restaurant_name:
            return None
        names = [o.name for o in screen]
        if any(not any(refs.matches_request(n, i.dish) for n in names) for i in intent.items):
            return None  # they name something that is not on the list
        about = tuple(i - 1 for i in intent.about_options if 1 <= i <= len(screen))
        c = choice.read(t.said, names)
        acts = intent.intent in ("order_food", "modify_cart")
        if c is None:
            if not acts or fu.asks(t.text) or fu.excepts(t.said) or conv.phase != "choosing":
                return None
            wins = [_WINS_ON[w] for w in intent.wishes if w in _WINS_ON]
            if not about and not intent.items and len(wins) == 1 and fu.definite(t.said):
                # "whichever is rated best, get me that"
                act: choice.Act = "take" if stance.asks(t.said) else "like"
                c = Choice(act, by=wins[0], count=rd.servings(t.said))
            elif len(about) == 1 and not (conv.cart_lines() and intent.cart_edit):
                c = Choice("like", about, count=rd.servings(t.said))  # only the model saw an option: ask
            else:
                return None
        elif c.that and not self._focus(conv) and len(about) == 1:
            c = changed(c, act="like", places=about, that=False)
        elif (
            not c.whole
            and not (acts or intent.intent == "unclear")
            and about != c.places
            and (about or not c.places or c.act != "like")
        ):  # a remark about an option in the person's own words goes on: Genie only asks
            return None
        return await self._choose(t, c, screen) if self._about_list(conv, c) else None

    @staticmethod
    def _about_list(conv: Conversation, c: Choice) -> bool:
        """Whether the words are about the list and not about the cart. On screen, the list comes first."""
        cart = conv.cart_lines()
        if c.act == "instead" and c.named:
            return False  # "swap it for a dosa": looked up on the menu of the cart's restaurant
        if not cart:
            return conv.phase == "choosing" or not (c.named or c.by)
        if conv.phase == "choosing":
            return not c.bare  # "make it two" is about what they have
        return c.explicit or (bool(c.places) and not c.named and (c.act == "instead" or len(cart) == 1))

    def _focus(self, conv: Conversation) -> list[int]:
        """The option last talked about: explained, or named as the winner of a comparison."""
        n = len(self._choices(conv))
        return [i for i in conv.looking.get("focus") or [] if i < n] if conv.options else []

    @staticmethod
    def _talked_about(conv: Conversation, focus: int, pair: Sequence[int] = ()) -> None:
        conv.looking = {**conv.looking, "focus": [focus], "focus_turn": conv.turn, "pair": list(pair)}

    async def _choose(self: "Genie", t: "_Turn", c: Choice, screen: list[Option]) -> str:  # type: ignore[misc]
        conv, n = t.conv, len(screen)
        places = list(c.places)
        pair = [i for i in conv.looking.get("pair") or [] if i < n] or (list(range(n)) if n == 2 else [])
        if c.by:
            pool = pair if c.pair else list(range(n))
            dishes = self._on_screen(conv, screen)
            known = pool and (c.by != "rating" or all(dishes[i].rating for i in pool))
            if known and c.second:
                first = suggest.winners([dishes[i] for i in pool], c.by)
                pool = [x for k, x in enumerate(pool) if k not in first] or pool
            places = [pool[k] for k in suggest.winners([dishes[i] for i in pool], c.by)] if known else []
        elif c.pair:
            places = pair
        elif c.that:
            places = self._focus(conv) or ([0] if n == 1 else [])
        if c.count is not None and c.count > MOST and places:
            return await self._ask(
                t, self._say(conv, "too_many_qty", dish=screen[places[0]].name), "quantity"
            )
        if c.count is not None:  # kept for "two of those": "which one?" "the second"
            conv.looking = {**conv.looking, "count": c.count}
        several = c.pair or len(c.places) > 1
        if len(places) > 1 and several and not c.by and not c.named and c.act == "take":
            return await self._take_all(t, [screen[i] for i in places], c.count)
        if len(places) != 1:
            first = self._heard(t) if c.act == "like" else ""
            return await self._ask_which(t, [screen[i] for i in places] or screen, first)
        o = screen[places[0]]
        if not conv.options:  # from a list that is no longer on screen
            fresh, note = await self._as_of_now(t, [o])
            if not fresh:
                return await self._ask(t, f"{note.strip()} {self._say(conv, 'what')}", "earlier_option_gone")
            o = changed(fresh[0], index=o.index)
        if c.act == "instead" and conv.cart_lines():
            return await self._put_in_place(t, o, c.count)
        ambiguous = bool(conv.cart_lines()) and conv.phase != "choosing" and not c.explicit
        if c.act == "like":
            swap = c.swap and bool(conv.cart_lines())
            return self._heard(t) + await self._ask_to_add(t, o, c.count, swap=swap)
        if ambiguous and conv.pending_order is None:
            return await self._ask_to_add(t, o, c.count)
        return await self._select(t, o, c.count)

    def _heard(self: "Genie", t: "_Turn") -> str:  # type: ignore[misc]
        """What Genie says to interest: that it was noticed, and that nothing came of it yet."""
        if stance.hedges(t.said):
            return self._say(t.conv, "no_hurry")
        return self._say(t.conv, "glad") + " " if stance.praises(t.said) else ""

    async def _ask_which(  # type: ignore[misc]
        self: "Genie", t: "_Turn", among: list[Option], first: str = ""
    ) -> str:
        conv = t.conv
        if conv.options:
            await self._show(t, conv.options, same=True)
        else:
            self._back_on_screen(conv)
        names = self._either_or(conv, [f"{o.index}) {o.name}" for o in among])
        question = self._say(conv, "which_option", names=names)
        if question in (conv.last_question or ""):  # asked in the same words just before
            question = self._say(conv, "which_option_again", names=names)
        return await self._ask(t, first + question, "which_option")

    def _back_on_screen(self, conv: Conversation) -> None:
        """The list shown last can be picked from again."""
        if not conv.options and conv.past:
            entry = conv.past[-1]
            conv.options, conv.last_search = self._choices(conv), entry["search"]
            kept = {k: v for k, v in conv.looking.items() if k in ("told", "shown", "count")}
            conv.looking = {**entry["looking"], **kept}
        if conv.options:
            conv.phase = "choosing"

    def _either_or(self: "Genie", conv: Conversation, names: list[str]) -> str:  # type: ignore[misc]
        if len(names) <= 1:
            return "".join(names)
        return f"{', '.join(names[:-1])} {'ya' if self._lang(conv) else 'or'} {names[-1]}"

    async def _ask_to_add(  # type: ignore[misc]
        self: "Genie", t: "_Turn", o: Option, count: int | None, *, swap: bool = False
    ) -> str:
        """They like it. That is no request yet, so one question; their yes only fills the cart. `swap`: it
        would take the place of what is there."""
        conv = t.conv
        n = count or conv.looking.get("count") or 1
        self._back_on_screen(conv)
        self._talked_about(conv, o.index - 1)
        what = f"{n} × {o.name}" if n > 1 else o.name
        key = "shall_i_swap" if swap else "shall_i_add"
        question = self._say(conv, key, what=what, where=o.restaurant_name or "", price=rupees(o.price * n))
        data = {"option": asdict(o), "count": n, "swap": swap}
        return await self._ask_action(t, "partial_order", data, question)

    async def _take_all(self: "Genie", t: "_Turn", chosen: list[Option], count: int | None) -> str:  # type: ignore[misc]
        """ "1 and 2 please": one order comes from one restaurant."""
        conv = t.conv
        if len({o.restaurant_id for o in chosen}) > 1:
            names = self._and(conv, [o.name for o in chosen])
            question = self._say(conv, "two_kitchens", names=names)
            await self._show(t, conv.options, same=True)
            return await self._ask(t, question, "one_restaurant")
        conv.authorised += [o.dish_id for o in chosen if o.dish_id not in conv.authorised]
        lines = [[o.dish_id, count or 1, o.name, o.price] for o in chosen]
        return await self._order_lines(t, lines, chosen[0].restaurant_id)

    async def _put_in_place(self: "Genie", t: "_Turn", o: Option, count: int | None) -> str:  # type: ignore[misc]
        """ "I'd rather have option 3": it replaces the dish chosen from that list, or the only one."""
        conv, lines = t.conv, t.conv.cart_lines()
        listed = {x.dish_id for x in self._choices(conv)}
        mine = [x for x in lines if x["dish_id"] in listed] or lines
        if len(mine) > 1:
            names = ", ".join(x["name"] for x in lines)
            return await self._ask(t, self._say(conv, "which_item", names=names), "which_cart_item")
        line = mine[0]
        if line["dish_id"] == o.dish_id:
            return await self._preview(t)
        if o.dish_id not in conv.authorised:
            conv.authorised.append(o.dish_id)
        if o.restaurant_id == self._cart_place(conv)[0]:
            return await self._swap_to(t, line["dish_id"], o.dish_id, (), count)
        return await self._ask_switch(t, [[o.dish_id, count or line["quantity"], o.name, o.price]])

    async def _yes_to_options(self: "Genie", t: "_Turn") -> str:  # type: ignore[misc]
        """ "Yes" after a list. It means an option only if the last message was about exactly one."""
        conv, focus = t.conv, self._focus(t.conv)
        fresh = conv.looking.get("focus_turn") == conv.turn - 1
        one = 0 if len(conv.options) == 1 else focus[0] if focus and fresh else None
        if one is not None and not self._stale(t):
            return await self._select(t, conv.options[one])
        # Nobody asked for the alternatives, so a yes to them may be meant for the dish that isn't there.
        first = self._say(conv, "nothing_waiting") if conv.options[0].alternative else ""
        return await self._ask_which(t, conv.options, first)

    # ---------------------------------------------------------------- the cart, in relative words

    async def _count_step(self: "Genie", t: "_Turn") -> str | None:  # type: ignore[misc]
        """ "One less", "ek aur": a change by a number, never the removal of the whole line."""
        conv, lines, step = t.conv, t.conv.cart_lines(), cw.count_step(t.said)
        if step is None or not lines:
            return None
        some = [x for x in lines if x["quantity"] > 1] if step < 0 else lines[-1:]
        line = some[0] if len(some) == 1 else lines[0] if len(lines) == 1 else None
        if line is None:
            names = ", ".join(x["name"] for x in lines)
            return await self._ask(t, self._say(conv, "which_item", names=names), "which_cart_item")
        self._decide(t, "change_count")
        left = max(line["quantity"] + step, 0)
        if left > MOST:
            return await self._ask(t, self._say(conv, "too_many_qty", dish=line["name"]), "quantity")
        how = {"delta": step} if left else {"quantity": 0}
        return await self._cart_change(t, "update_cart_item", {"dish_id": line["dish_id"], **how})

    async def _swap_choice(  # type: ignore[misc]
        self: "Genie", t: "_Turn", line: dict[str, Any], comps: rd.Comparisons
    ) -> str:
        """ "Something cheaper instead", when some foods are to be left out: the dishes of the same restaurant
        that are strictly better on it, for the person to pick from. None: nothing changes."""
        conv, place = t.conv, t.conv.cart["restaurant_name"]  # type: ignore[index]
        r = await self._call(t, "get_menu", {"restaurant_id": conv.cart["restaurant_id"]}, "planner")  # type: ignore[index]
        if not r.ok:
            return self._say(conv, "couldnt_change", reason=r.error.get("message", r.code))
        have = {x["dish_id"] for x in conv.cart_lines()}
        now = {"spice": line["spice"], "price": line["unit_price"], "eta_minutes": None}
        now |= next((d for d in r.data.get("dishes") or [] if d["dish_id"] == line["dish_id"]), {})
        on = [{"less_spicy": "spice", "cheaper": "price", "faster": "eta_minutes"}[c] for c in comps]
        fits = [
            d for d in r.data.get("dishes") or []
            if d["dish_id"] not in have and all(now[k] is None or d[k] < now[k] for k in on)
        ]  # fmt: skip
        mine = refs.base_name(line["name"])
        fits.sort(key=lambda d: (refs.base_name(d["name"]) == mine, -(d.get("rating") or 0)))
        kinds = list({refs.base_name(d["name"]): d for d in reversed(fits)}.values())[::-1][:3]
        how = self._how(conv, comps)
        if not kinds:
            foods = self._and(conv, [*conv.left_out, *(x.replace("_", " ") for x in conv.unconfirmed)])
            why = self._say(conv, "swap_choice_none", foods=foods, place=place, name=line["name"], how=how)
            return await self._preview(t, prefix=" ".join(why.split()))
        self._decide(t, "ask", "swap_choice")
        lines = await self._show(t, [self._option(0, d, conv.cart["restaurant_id"], place) for d in kinds])  # type: ignore[index]
        conv.pending_order = {"swap": line["dish_id"], "strategies": list(comps)}
        key = "swap_choice" if comps else "swap_choice_other"
        return self._say(conv, key, how=how, name=line["name"], lines=lines)

    async def _resize(self: "Genie", t: "_Turn", line: dict[str, Any], size: str) -> str:  # type: ignore[misc]
        """ "The same but smaller": menus know only labels ("Regular", "Large"), so that is what is compared,
        and the reply says so. Without such a dish nothing changes."""
        conv = t.conv
        place = conv.cart["restaurant_name"]  # type: ignore[index]
        r = await self._call(t, "get_menu", {"restaurant_id": conv.cart["restaurant_id"]}, "planner")  # type: ignore[index]
        if not r.ok:
            return self._say(conv, "couldnt_change", reason=r.error.get("message", r.code))
        kind = refs.base_name(line["name"])
        same = [d for d in r.data.get("dishes") or [] if refs.base_name(d["name"]) == kind]
        fits = [d for d in same if refs.variant(d["name"]) == size and d["dish_id"] != line["dish_id"]]
        if refs.variant(line["name"]) == size or not fits:
            others = sorted({d["name"] for d in same if d["dish_id"] != line["dish_id"]})
            key = "no_size" if others else "no_size_at_all"
            word = self._say(conv, f"size_{size.lower()}")
            why = self._say(conv, key, dish=kind, size=word, place=place, others=self._and(conv, others))
            return await self._preview(t, prefix=why)
        best = min(fits, key=lambda d: d["price"])
        conv.authorised.append(best["dish_id"])
        t.notes.append(self._say(conv, "size_label", size=size))
        return await self._swap_to(t, line["dish_id"], best["dish_id"], ())
