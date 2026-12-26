"""Talking about food: suggestions, follow-ups about the options on screen, comparisons and reasons.

The model (or, for plain wordings, `followups`) says what a message means; the code here decides what to
look up and what to say. Three rules hold throughout:
- what the person said stays apart from what Genie derived. "Cheaper" becomes a price to stay under for one
  search (`looking["implied"]`); it is never written into `Conversation.limits` and never called a limit;
- wishes ("light", "comfort food") are soft: when nothing fits, Genie says so and offers to go without them.
  Diet, allergies, city and stated limits are hard: every search carries them, and the server checks them
  again;
- a reason is a fact from the menu (price, rating, time, spice, kind of kitchen) or it is not given."""

from collections.abc import Iterable, Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from app.genie import followups as fu
from app.genie import leaveout, suggest, weather
from app.genie import reading as rd
from app.genie import references as refs
from app.genie.extraction import Intent
from app.genie.gateway import ToolResult
from app.genie.phrases import PHRASES, rupees
from app.genie.safety import foods_named
from app.genie.state import Conversation, Option
from app.genie.suggest import Dish

if TYPE_CHECKING:
    from app.genie.agent import Genie, _Turn

SPICE = {
    "spicy": (3, None),
    "more_spicy": (4, None),
    "medium": (2, 3),
    "mild": (None, 1),
    "less_spicy": (None, 2),
}
_COMPARED = {
    "cheaper": ("max_price", "price"),
    "less_spicy": ("max_spice", "spice"),
    "faster": ("max_eta_minutes", "eta_minutes"),
    "better": ("above_rating", "rating"),  # Genie's own filter: the search can't ask for it
}
_AS_COMPARISON = {
    "cheap": "cheaper",
    "quick": "faster",
}  # with options on screen, "cheap" means "cheaper than these"
_FIXED = ("limit", "sort", "max_price", "max_eta_minutes")  # worked out again for every search
# The order in which a wish gives a list its opening words.
_LEADS = (
    "hidden_gem", "sweet", "light", "healthy", "filling", "comfort", "quick", "cheap", "top_rated",
)  # fmt: skip
_OPEN = ("different", "surprise")  # wishes that name nothing: any other word of the request says more


class Talk:
    """The part of `Genie` that talks about food. The cart changes only when an option on screen is chosen."""

    # ---------------------------------------------------------------- what the message asks for

    async def _talk_plainly(self: "Genie", t: "_Turn") -> str | None:  # type: ignore[misc]
        """Follow-ups and wishes in plain words, read without a model. None: not one of them."""
        conv, n = t.conv, len(t.conv.options)
        if fu.thanks(t.said):  # an order that waits for a yes goes on waiting: this is not one
            self._decide(t, "small_talk", "thanks")
            choosing = conv.phase == "choosing" and n
            return self._say(conv, "you_are_welcome") + (
                self._say(conv, "welcome_options") if choosing else ""
            )
        if self._states_more(t.said):
            return None
        wishes = fu.only_wishes(t.said)
        if conv.phase == "choosing" and n:
            f = fu.read(t.said, n)
            if f is not None and f.kind == "compare":
                return await self._compare(t, f.about, f.on)
            if f is not None and f.kind == "explain":
                return await self._explain(t, f.about)
            if f is not None and f.kind == "catch":
                return await self._catch(t, f.about)
            if f is not None and f.kind == "better":
                return await self._refine_options(t, ("better",))
            if f is not None:
                return await (self._more(t) if f.kind == "more" else self._different(t))
            if wishes:
                return await self._narrow(t, wishes=wishes)
        elif wishes:
            return await self._suggest(t, {}, wishes=wishes)
        return None

    async def _talk(self: "Genie", t: "_Turn", intent: Intent) -> str | None:  # type: ignore[misc]
        """The same, as a model read it. None: the message names food, or is about something else."""
        conv, kind = t.conv, intent.intent
        if kind in ("track_order", "cancel_order", "checkout") or (
            kind == "modify_cart" and conv.cart_lines()
        ):
            return None
        n = len(conv.options) if conv.phase == "choosing" else 0
        about = fu.options_named(t.said, n) or tuple(i - 1 for i in intent.about_options if 1 <= i <= n)
        follow, wishes = intent.follow_up, self._wishes(t, intent)
        if n and not intent.items and fu.catch(t.said) and (follow or kind in ("question", "unclear")):
            return await self._catch(t, about)
        if n and not intent.items and follow == "compare":
            return await self._compare(t, about, fu.aspect(t.said))
        if n and not intent.items and follow == "explain":
            return await self._explain(t, about)
        said = self._stated(intent)
        if n and not intent.items and not said and fu.better(t.said):
            return await self._refine_options(t, ("better",))
        if fu.same_place(t.said) and not intent.items:
            place = self._place_meant(conv, about)
            names = list(dict.fromkeys(o.restaurant_name for o in conv.options if o.restaurant_name))
            if place is None and names:
                question = self._say(conv, "which_place", names=self._and(conv, names))
                return await self._ask(t, question, "which_restaurant")
            if place is not None:
                return await self._suggest(t, {**said, "restaurant_name": place}, wishes=wishes)
            # no restaurant to go back to: "wahi khana" was "the same old food"
        place = intent.restaurant_name
        if intent.items or (place and not rd.no_place_name(place)):
            return None
        limits = intent.max_total or intent.max_eta_minutes
        if follow == "more" and not said and not limits:
            return await self._more(t)
        if n and (follow == "different" or {"different", "surprise"} & set(wishes)):
            return await self._different(t, said, wishes, intent.kitchens)
        if n and not intent.cuisine:
            hard = said or limits or t.added or t.trace.get("tightened")
            if follow == "refine" or (follow is None and hard and not wishes):
                return await self._narrow(t, said, wishes, intent.kitchens)
        if wishes or (intent.kitchens and not self._bare(t.said)):
            return await self._discover(t, intent)
        return None

    async def _turned_down(self: "Genie", t: "_Turn", taken: set[str]) -> str | None:  # type: ignore[misc]
        """Foods this message turns down, or asks for after all (app/genie/leaveout.py). Both are said, so
        nothing is left out or let back in silently. `taken`: allergies, which are not dislikes. A reply only
        if the message says nothing else."""
        conv, held = t.conv, dict(t.conv.left_out)
        t.turned_down = said = leaveout.read(t.said, lambda food: not foods_named(food) & taken)
        if not fu.asks(t.said) or rd.browsing(t.said):
            back = [f for f in leaveout.asked_again(said.rest, held) if f not in said.foods]
            if back:
                conv.left_out = {f: v for f, v in held.items() if f not in back}
                t.notes.append(self._say(conv, "back_in", foods=self._and(conv, back)))
        new = {f: lasting for f, lasting in said.foods.items() if lasting > held.get(f, -1)}
        conv.left_out = {**conv.left_out, **new}
        for lasting in (False, True):
            foods = [f for f, v in new.items() if v == lasting and not leaveout.hidden(f)]
            if foods:
                key = "left_out_chat" if lasting else "left_out"
                t.notes.append(self._say(conv, key, foods=self._and(conv, foods)))
        unseen = [f for f in new if leaveout.hidden(f)]
        if unseen:
            t.notes.append(self._say(conv, "left_out_hidden", foods=self._and(conv, unseen)))
        if not said.only:
            return None
        self._decide(t, "leave_out")
        if conv.cart_lines():
            t.held = None
            return await self._preview(t)
        look = conv.looking
        if conv.phase != "choosing" or not conv.options:
            return await self._suggest(t, {})
        if not any(leaveout.shows(o.name, said.foods) for o in conv.options):
            await self._show(t, conv.options, same=True)
            return self._say(conv, "options_stay").strip()
        args = dict(conv.last_search or {})
        if leaveout.shows(args.get("query") or "", said.foods):
            args.pop("query")
        kept = {"wishes": look.get("wishes") or [], "kitchens": look.get("kitchens") or []}
        return await self._suggest(t, args, **kept, goes_on=True)

    @staticmethod
    def _bare(text: str) -> bool:
        """Nothing in it to go by: "hello", "food", "nice food please". Those get one question, not a
        guess."""
        return fu.says_nothing(text) and not fu.wishes(text) and not fu.asks_for_ideas(text)

    def _wishes(self: "Genie", t: "_Turn", intent: Intent) -> list[str]:  # type: ignore[misc]
        """What was said in so many words, then what the model made of the rest."""
        if self._bare(t.said):
            return []
        said = fu.wishes(t.said)
        # An open request for this weather: what suits it is looked up, not guessed. "It's raining and I want
        # something to munch on" says more than that, and then the model's reading of it stands.
        only = weather.asked(t.said) or not (intent.wishes or intent.kitchens)
        named = said or intent.items or self._stated(intent)
        if only and not named and weather.for_the_weather(t.said):
            return ["surprise"]
        if intent.intent == "unclear" and intent.needs_clarification and not intent.wishes:
            said = fu.only_wishes(
                t.said
            )  # a keyword does not make a message clear that the model finds unclear
        against = fu.unwanted(t.said)  # "nothing sweet": not a wish for sweets, whatever the model read
        read = [w for w in intent.wishes if w not in said and w not in against]
        if intent.follow_up != "different" and (
            said or len(read) > 1 or self._stated(intent) or intent.kitchens
        ):
            # "Something tangy" is a wish of its own, not a wish for a change: only their words can say that
            read = [w for w in read if w not in _OPEN]
        return list(dict.fromkeys([*said, *read]))

    @staticmethod
    def _stated(intent: Intent) -> dict[str, Any]:
        """The cuisine and spice level of this message, as search arguments."""
        out: dict[str, Any] = {"cuisine": intent.cuisine[:40]} if intent.cuisine else {}
        lo, hi = SPICE.get(intent.spice or "", (None, None))
        return (
            out
            | ({"min_spice": lo} if lo is not None else {})
            | ({"max_spice": hi} if hi is not None else {})
        )

    def _place_meant(self: "Genie", conv: Conversation, about: tuple[int, ...]) -> str | None:  # type: ignore[misc]
        """ "The same restaurant": of the option meant, of the cart, or the only one on screen."""
        names = [o.restaurant_name for o in conv.options]
        if len(about) == 1:
            return names[about[0]]
        return self._cart_place(conv)[1] or (names[0] if len(set(names)) == 1 else None)

    # ---------------------------------------------------------------- looking for something

    async def _suggest(  # type: ignore[misc]
        self: "Genie",
        t: "_Turn",
        args: dict[str, Any],
        *,
        wishes: Sequence[str] = (),
        kitchens: Sequence[str] = (),
        lead: str = "",
        skip: Iterable[str] = (),
        avoid: Iterable[str] = (),
        goes_on: bool = False,
        home: dict[str, Any] | None = None,
    ) -> str:
        """A new request without the name of a dish: one search, up to three different dishes, and why.
        `home`: what to go back to if the wish finds nothing (a cuisine named earlier)."""
        conv = t.conv
        if conv.unknown_allergy:
            return await self._no_pick(t)
        if not goes_on:  # a new request: how many they wanted of something else says nothing about it
            conv.requested = []
        if weather.asked(t.said) and list(wishes) == ["surprise"]:
            kitchens = ()
        args, wanted, aside = dict(args), self._suited(wishes, kitchens), ""
        if not goes_on and not args and not wanted and not set(wishes) - {"surprise", "different"}:
            t.taste = await self._taste(t, wishes)
            t.part = suggest.part_of_day(t.now.hour) if t.now and not rd.meal(t.said) else ""
            t.sky = await self._sky(t)
            if (
                t.taste is not None and "different" in wishes
            ):  # a change is a change from what they mostly have
                avoid = {*avoid, t.taste.kitchen}
        odd = self._unjudged(args, wishes)
        if odd:  # "light Chinese food": Chinese it is, and no claim about light
            wishes = [w for w in wishes if w not in suggest.BY_KITCHEN]
            aside = self._say(conv, "not_judged", word=self._say(conv, f"word_{odd}"))
        elif (word := fu.unrecorded(t.said)) and not fu.wishes(word):  # "nothing oily": their word, not ours
            aside = self._say(conv, "not_judged_word", word=word)
        if wanted and ("cuisine" in args or "restaurant_name" in args):
            wanted = ()  # they named the kitchen themselves
        elif len(wanted) == 1 and any(suggest.SUITS.get(w) == wanted for w in wishes):
            args["cuisine"], wanted = wanted[0], ()  # the server then says if the city has none
        r, picked = await self._look(t, args, {}, wishes, wanted, skip, avoid)
        if r.ok and not picked and wanted:
            what = self._what(conv, args, wishes)
            plain = [w for w in wishes if w not in suggest.BY_KITCHEN]
            args = dict(home or args)
            r, picked = await self._look(t, args, {}, plain, (), skip, avoid)
            if len(plain) < len(wishes) or home:
                lead = self._say(conv, "cannot_find", what=what) + self._say(conv, "if_not")
            # else only the model had a kitchen in mind: nothing they asked for is missing
            wishes, wanted = plain, ()
        if not r.ok:
            return self._say(conv, "search_failed", reason=r.error.get("message", r.code))
        if not picked:
            conv.last_search = args
            return await self._offer_alternatives(t, r.data, "that")
        self._decide(t, "show_options", options=len(picked))
        return await self._offer(
            t, picked, args, {}, wishes, wanted, lead or self._lead(t, args, wishes, picked), aside
        )

    @staticmethod
    def _unjudged(args: dict[str, Any], wishes: Sequence[str]) -> str:
        """The wish that only the kind of kitchen could answer, when they named another kind themselves."""
        if "cuisine" not in args and "restaurant_name" not in args:
            return ""
        own = str(args.get("cuisine") or "").casefold()
        suits = {w: {k.casefold() for k in suggest.SUITS[w]} for w in wishes if w in suggest.BY_KITCHEN}
        return next((w for w, kitchens in suits.items() if own not in kitchens), "")

    @staticmethod
    def _suited(wishes: Sequence[str], kitchens: Sequence[str]) -> tuple[str, ...]:
        """Which kitchens to look in. For a clear wish that is known here; for a mood the model may say."""
        for w in wishes:
            ours = suggest.SUITS.get(w)
            if ours and w != "comfort":
                return ours
        return tuple(kitchens) or next((suggest.SUITS[w] for w in wishes if w in suggest.SUITS), ())

    async def _look(  # type: ignore[misc]
        self: "Genie",
        t: "_Turn",
        args: dict[str, Any],
        implied: dict[str, float],
        wishes: Sequence[str],
        kitchens: Sequence[str],
        skip: Iterable[str] = (),
        avoid: Iterable[str] = (),
        n: int = 3,
    ) -> tuple[ToolResult, list[Dish]]:
        """One search with the person's limits, and Genie's choice from it. Its "no match" is Genie's own
        finding, with thresholds Genie set, so the event leaves the sentence out."""
        conv = t.conv
        for k in _FIXED:
            args.pop(k, None)
        qty = next((int(x.get("quantity") or 1) for x in conv.requested), 1)
        cap = conv.limits.per_dish_cap(qty)
        if cap is not None:
            args["max_price"] = max(cap, 1)
        if conv.limits.max_eta_minutes:
            args["max_eta_minutes"] = conv.limits.max_eta_minutes
        above = implied.get("above_rating")
        q = {**args, **{k: min(v, args.get(k, v)) for k, v in implied.items() if k != "above_rating"}}
        skip, avoid = set(skip), set(avoid)
        if "sweet" not in wishes and (rd.meal(t.said) or "sweet" in fu.unwanted(t.said)):
            avoid.add("Desserts")
        ranked = "top_rated" if above else next((w for w in wishes if w in suggest.SORT), None)
        if ranked:
            q["sort"] = suggest.SORT[ranked]
        refused = set(conv.looking.get("refused") or [])
        leans = bool(t.taste or t.part or t.sky)
        q["limit"] = 20 if kitchens or skip or avoid or refused or ranked or rd.meal(t.said) or leans else 8
        named = "cuisine" in q
        if len(kitchens) == 1 and not {"cuisine", "query", "restaurant_name"} & q.keys():
            q["cuisine"] = kitchens[0]  # only where to look: `args` keeps what they said
        rid = self._cart_place(conv)[0]
        have = {x["dish_id"] for x in conv.cart_lines()}
        picked: list[Dish] = []

        def choose(data: dict[str, Any]) -> dict[str, Any]:
            """Picks from the whole result and passes on only the picks: no browser needs a city's menu."""
            places = [
                x for x in data.get("restaurants") or [] if not kitchens or x.get("cuisine") in kitchens
            ]
            facts = self._facts_of({"restaurants": places})
            found = [facts[o.dish_id] for o in self._options({"restaurants": places})]
            if q.get("query") and not data.get("query_cuisine"):
                found = [d for d in found if refs.matches_request(d.name, q["query"])]
            if rid and rd.elsewhere(t.said):
                found = [d for d in found if d.place != rid]
            if above:
                found = [d for d in found if d.rating > above]
            if ranked == "cheap":
                found.sort(key=lambda d: d.price)
            elif ranked == "quick":
                found.sort(key=lambda d: d.eta)
            elif ranked == "top_rated":
                found.sort(key=lambda d: (-d.rating, d.price))
            elif rid and not self._stranded(conv):  # a dish that can join the cart comes first
                found.sort(key=lambda d: d.place != rid)
            usual = [d for d in found if not self._over_budget(conv, d.price, qty)]
            if len({d.kind for d in usual} - skip) >= n:  # enough to choose from within the usual budget
                found = usual
            if not ranked and "query" not in q:  # what they turned down before is the last idea
                found.sort(key=lambda d: d.kind in refused)
            if not q.get("query"):  # what is in the cart already is no new idea
                found = [d for d in found if d.id not in have]
            plain = "cuisine" in q or bool(kitchens)
            if "cuisine" not in q:
                found = self._for_meal(t, found)
            if t.sky is not None and t.sky.kind and not rid:  # the weakest reason, so it sorts first
                found.sort(key=lambda d: not t.sky.suits(d))
            if t.part and not rid:
                found.sort(key=lambda d: d.kitchen not in suggest.SUITS_HOUR[t.part])
            if t.taste is not None:
                found = t.taste.order(found)
            picked[:] = suggest.choose(
                found, [*wishes, *(["sweet"] if plain else [])], skip=skip, avoid=avoid, n=n,
                named="query" in q,
            )  # fmt: skip
            ids = {d.id for d in picked}
            if not ids:
                return {**data, "restaurants": places[:n]}
            kept = [{**x, "dishes": [d for d in x["dishes"] if d["dish_id"] in ids]} for x in places]
            return {**data, "restaurants": [x for x in kept if x["dishes"]]}

        r = await self._search(t, q, quiet=True, keep=choose)
        if named and "cuisine" not in q:  # not a cuisine the catalogue knows: it was looked up as words
            args.pop("cuisine", None)
            args["query"] = q["query"]
        return r, picked if r.ok else []

    async def _narrow(  # type: ignore[misc]
        self: "Genie",
        t: "_Turn",
        said: dict[str, Any] | None = None,
        wishes: Sequence[str] = (),
        kitchens: Sequence[str] = (),
    ) -> str:
        """More of the request behind the options on screen: a wish, a spice level, a limit. The rest of it
        stays."""
        conv, said = t.conv, dict(said or {})
        if {"different", "surprise"} & set(wishes):
            return await self._different(t, said, wishes, kitchens)
        comps = tuple(dict.fromkeys([
            *rd.comparisons(t.said),
            *(_AS_COMPARISON[w] for w in wishes if w in _AS_COMPARISON),
            *(["less_spicy"] if "max_spice" in said and "min_spice" not in said else []),
        ]))  # fmt: skip
        if comps and not self._states_more(t.said):
            return await self._refine_options(t, comps)
        args = {**(conv.last_search or {}), **said}
        if "min_spice" in said and "max_spice" not in said:
            args.pop("max_spice", None)
        if any(o.alternative for o in conv.options):
            args.pop("query", None)
        before = conv.looking.get("wishes") or []
        new = [w for w in wishes if w not in _AS_COMPARISON]
        lead, home = "", None
        wish = next((w for w in new if w in suggest.SUITS), None)
        if wish:  # another kind of food than before
            left = self._left(conv, args, said, wish)
            if left:  # they had named a dish or a cuisine: say that this looks elsewhere
                home = dict(args)
                lead = self._say(conv, "lead_beyond", left=left, what=self._say(conv, f"what_{wish}"))
            for k in ("query", "cuisine", *(["min_spice"] if "light" in new else [])):
                args.pop(k, None)
            before = [w for w in before if w not in suggest.SUITS]
        else:
            kitchens = conv.looking.get("kitchens") or kitchens
        return await self._suggest(
            t, args, wishes=[*new, *(w for w in before if w not in new)], kitchens=kitchens, home=home,
            goes_on=True, skip=self._kinds_shown(conv) if home else (),
            lead=lead or (self._say(conv, "lead_spicy") + self._and_limit(t) if "min_spice" in said else ""),
        )  # fmt: skip

    def _left(  # type: ignore[misc]
        self: "Genie", conv: Conversation, args: dict[str, Any], said: dict[str, Any], wish: str
    ) -> str:
        """The dish or cuisine named earlier that a wish like "something lighter" leaves behind, or "".
        "Something sweet" names another kind of food itself, so it leaves nothing unsaid."""
        if wish == "sweet" or "cuisine" in said:
            return ""
        ours = [suggest.SUITS.get(w) for w in conv.looking.get("wishes") or []]
        if (args.get("cuisine"),) in ours:  # Genie's choice for an earlier wish, not theirs
            return ""
        if not args.get("query") and not self._unjudged(args, [wish]):  # that cuisine suits the wish anyway
            return ""
        return self._what(conv, {k: args[k] for k in ("query", "cuisine") if args.get(k)}, ())

    async def _refine_options(self: "Genie", t: "_Turn", comps: rd.Comparisons) -> str:  # type: ignore[misc]
        """ "Something cheaper" about the options shown: strictly better than every one of them, with the
        rest of the request unchanged. If nothing is, say so, and offer what there is without the soft part
        of the request."""
        conv, shown = t.conv, t.conv.options
        if conv.unknown_allergy:
            return await self._no_pick(t)
        args, look = dict(conv.last_search or {}), conv.looking
        if any(o.alternative for o in shown):  # the dish asked for can't be had: compare with these instead
            args.pop("query", None)
        implied, possible, best = dict(look.get("implied") or {}), True, 0
        for how in comps:
            key, attr = _COMPARED[how]
            if how == "better":
                ratings = [d.rating for d in self._on_screen(conv)]
                best, possible = max(ratings), all(ratings)
                implied[key] = best
                continue
            values = [getattr(o, attr) for o in shown]
            if None in values or min(values) - 1 < (0 if how == "less_spicy" else 1):
                possible = False
                best = min((v for v in values if v is not None), default=0)
                break
            best = min(values)
            implied[key] = best - 1
            if how == "less_spicy":
                args.pop("min_spice", None)
        wishes, kitchens = look.get("wishes") or [], look.get("kitchens") or []
        picked: list[Dish] = []
        if possible:
            r, picked = await self._look(t, args, implied, wishes, kitchens)
            if not r.ok:
                return self._say(conv, "search_failed", reason=r.error.get("message", r.code))
        self._decide(t, "refine_options", ",".join(comps), found=len(picked))
        how = self._how(conv, comps)
        if picked:
            lead = self._say(conv, "lead_better", how=how)
            return await self._offer(t, picked, args, implied, wishes, kitchens, lead[:1].upper() + lead[1:])
        await t.em.emit("safety", "Nothing better on that; nothing was changed.", check="comparison",
                        wanted=list(comps))  # fmt: skip
        if len(comps) > 1 or not best and comps[0] != "less_spicy":
            await self._show(t, shown, same=True)
            return self._say(conv, "none_better", how=how, n=len(shown))
        what = self._what(conv, args, wishes)
        n = best if comps[0] == "better" else rupees(best)
        reply = self._say(conv, f"least_{comps[0]}", n=n, what=self._for(conv, what))
        reply = reply[:1].upper() + reply[1:]
        soft = bool(kitchens) or "min_spice" in args
        if possible and soft:
            plain = [w for w in wishes if w not in suggest.BY_KITCHEN]
            args.pop("min_spice", None)
            r, picked = await self._look(t, args, implied, plain, ())
            if picked:
                lead = reply + self._say(conv, "if_not")
                return await self._offer(t, picked, args, implied, plain, (), lead)
        await self._show(t, shown, same=True)
        return reply + self._say(conv, "still_there")

    async def _more(self: "Genie", t: "_Turn", opening: str = "lead_more") -> str:  # type: ignore[misc]
        """ "Anything else?": the same request, without the dishes shown already. What runs out first is given
        up first, and said: a comparison with earlier options, then the kind of food."""
        conv, look = t.conv, t.conv.looking
        if conv.unknown_allergy:
            return await self._no_pick(t)
        choosing = conv.phase == "choosing"
        args = dict(conv.last_search or {}) if choosing else {}
        wishes, kitchens = (look.get("wishes") or [], look.get("kitchens") or []) if choosing else ([], [])
        implied = dict(look.get("implied") or {}) if choosing else {}
        skip = self._kinds_shown(conv)
        if any(o.alternative for o in conv.options):
            args.pop("query", None)
        lead = self._either(conv, opening)
        what = self._for(conv, self._what(conv, args, wishes))
        r, picked = await self._look(t, args, implied, wishes, kitchens, skip)
        if r.ok and not picked and implied:
            how = self._how(conv, tuple(c for c, (key, _) in _COMPARED.items() if key in implied))
            implied = {}
            r, picked = await self._look(t, args, implied, wishes, kitchens, skip)
            lead = self._say(conv, "all_better", how=how, what=what)
            lead = lead[:1].upper() + lead[1:]
        if r.ok and not picked and (kitchens or {"query", "cuisine", "min_spice", "max_spice"} & args.keys()):
            # all of those have been shown: go on without the soft part, and say so
            args = {k: v for k, v in args.items() if k == "restaurant_name"}
            wishes, kitchens = [], []
            r, picked = await self._look(t, args, {}, (), (), skip)
            lead = self._say(conv, "all_shown", what=what)
            lead = lead[:1].upper() + lead[1:]
        if not r.ok:
            return self._say(conv, "search_failed", reason=r.error.get("message", r.code))
        self._decide(t, "show_options", "more", options=len(picked))
        if not picked:
            if choosing:
                await self._show(t, conv.options, same=True)
            return self._say(conv, "all_shown_end") + (self._say(conv, "still_there") if choosing else "")
        return await self._offer(t, picked, args, implied, wishes, kitchens, lead)

    async def _different(  # type: ignore[misc]
        self: "Genie",
        t: "_Turn",
        said: dict[str, Any] | None = None,
        wishes: Sequence[str] = (),
        kitchens: Sequence[str] = (),
    ) -> str:
        """ "Another kind of food", "not these": other dishes from other kitchens. What was only a wish goes;
        diet, allergies and stated limits stay. "Not these" turns down the dishes shown, not the cuisine or
        the dish they had asked for: that stays too."""
        conv, said = t.conv, dict(said or {})
        if fu.rejects(t.said):
            named = fu.options_named(t.said, len(conv.options)) or range(len(conv.options))
            gone = {refs.base_name(conv.options[i].name) for i in named}
            conv.looking = {**conv.looking, "refused": sorted({*(conv.looking.get("refused") or []), *gone})}
        named = {"query", "cuisine", "restaurant_name", "min_spice", "max_spice"} & (
            conv.last_search or {}
        ).keys()
        if (
            named
            and not (said or kitchens or set(wishes) - {"different", "surprise"})
            and fu.rejects(t.said)
            and not {"different", "surprise"} & set(fu.wishes(t.said))
            and not any(o.alternative for o in conv.options)
        ):
            return await self._more(t, "lead_instead")
        facts = conv.looking.get("facts") or {}
        shown = {str((facts.get(o.dish_id) or {}).get("kitchen") or "") for o in conv.options}
        avoid = () if said.get("cuisine") or kitchens else shown
        real = [w for w in wishes if w not in ("different", "surprise")]
        chosen = "surprise" in wishes
        key = "lead_surprise" if chosen else "lead_instead" if fu.rejects(t.said) else "lead_different"
        return await self._suggest(
            t, said, wishes=real, kitchens=kitchens, lead=self._either(conv, key),
            skip=self._kinds_shown(conv), avoid=avoid,
        )  # fmt: skip

    @staticmethod
    def _kinds_shown(conv: Conversation) -> set[str]:
        return {*(conv.looking.get("shown") or []), *(refs.base_name(o.name) for o in conv.options)}

    # ---------------------------------------------------------------- saying it

    async def _offer(  # type: ignore[misc]
        self: "Genie",
        t: "_Turn",
        picked: Sequence[Dish],
        args: dict[str, Any],
        implied: dict[str, int],
        wishes: Sequence[str],
        kitchens: Sequence[str],
        lead: str,
        aside: str = "",
    ) -> str:
        """Show the dishes, remember what they answer, and say which one Genie would take and why."""
        conv, look = t.conv, t.conv.looking
        same = args == conv.last_search and list(wishes) == (look.get("wishes") or [])
        shown = self._kinds_shown(conv) if same or conv.phase == "choosing" else set()
        told = list(look.get("told") or [])
        conv.last_search = dict(args)
        qty = next((int(x.get("quantity") or 1) for x in conv.requested), 1)
        least = min(d.price for d in picked)
        over = ""
        if self._over_budget(conv, least, qty):
            wanted = (
                args.get("query") if refs.matches_request(picked[0].name, args.get("query") or "") else None
            )
            over = self._say(conv, "options_over", budget=rupees(self._budget(conv)))
            asked = {k: v for k, v in implied.items() if k != "above_rating"}
            over += await self._in_budget(t, {**args, **asked, "limit": 5}, least, wanted, qty)
        lines = await self._show(t, [
            Option(i, d.id, d.name, d.price, d.place, d.where, d.eta or None, d.spice)
            for i, d in enumerate(picked, 1)
        ])  # fmt: skip
        best = suggest.pick(picked, wishes)
        why = "" if over or len(picked) < 2 else self._recommend(conv, picked, best, wishes)
        own = {*fu.wishes(t.said), *(look.get("own") or [])}
        basis = next((w for w in wishes if w in suggest.BY_KITCHEN and w not in told), "")
        if aside and basis not in own:  # their own word was answered already
            basis = ""
        if basis:
            told.append(basis)
        ask = "ask_single" if len(picked) == 1 else "ask_pick" if "hint" in told else "ask_pick_hint"
        if ask == "ask_pick_hint":
            told.append("hint")
        conv.looking = {
            "wishes": list(wishes), "kitchens": list(kitchens), "implied": implied, "told": told,
            "shown": sorted(shown | {d.kind for d in picked}), "facts": conv.looking.get("facts") or {},
            "own": [w for w in wishes if w in own], "refused": look.get("refused") or [],
            "since": conv.turn,
            **({"pick": best} if why else {}),
        }  # fmt: skip
        mine = "" if over else self._why_these(t, picked, wishes)
        return f"{lead}: {lines}.{self._basis(conv, basis)}{aside}{mine}{over}{why}{self._say(conv, ask)}"

    def _recommend(  # type: ignore[misc]
        self: "Genie", conv: Conversation, dishes: Sequence[Dish], i: int, wishes: Sequence[str]
    ) -> str:
        """ "I'd go for 2: the best rated of these (4.6). It takes 25 min longer than number 1"."""
        said = self._say(conv, "pick", i=i + 1, why=self._reason(conv, dishes, i, wishes))
        cost = suggest.ahead(dishes, i, clearly=True)[:1]
        return said + "".join(self._other(conv, dishes, i, on, k, k + 1, "but") for on, k in cost)

    def _other(  # type: ignore[misc]
        self: "Genie",
        conv: Conversation,
        dishes: Sequence[Dish],
        i: int,
        on: str,
        k: int,
        number: int,
        key: str,
    ) -> str:
        """What option `k` does better than `i`, as the menu records it."""
        d, x = dishes[i], dishes[k]
        n = {"rating": x.rating, "price": rupees(x.price), "eta_minutes": x.eta}[on]
        return self._say(
            conv, f"{key}_{on}", i=number, n=n, less=d.eta - x.eta, price=rupees(x.price), rating=x.rating
        )

    def _reason(
        self: "Genie", conv: Conversation, dishes: Sequence[Dish], i: int, wishes: Sequence[str] = ()
    ) -> str:  # type: ignore[misc]
        d = dishes[i]
        leads = [on for on in suggest.strengths(dishes, i) if on != "rating" or d.rating]
        if not leads:
            return self._say(conv, "why_balance", rating=d.rating, price=rupees(d.price), eta=d.eta)
        value = {"rating": d.rating, "eta_minutes": d.eta, "price": ""}
        return self._and(conv, [self._say(conv, f"why_{on}", n=value[on]) for on in leads[:2]])

    def _basis(self: "Genie", conv: Conversation, wish: str) -> str:  # type: ignore[misc]
        if not wish:
            return ""
        if wish == "healthy":
            return self._say(conv, "basis_healthy")
        return self._say(conv, "basis", word=self._say(conv, f"word_{wish}"))

    def _either(self: "Genie", conv: Conversation, key: str) -> str:  # type: ignore[misc]
        """One of two wordings, by turn, so that the same request twice does not get the same sentence."""
        return self._say(conv, f"{key}_b" if conv.turn % 2 == 0 and f"{key}_b" in PHRASES else key)

    def _lead(
        self: "Genie", t: "_Turn", args: dict[str, Any], wishes: Sequence[str], picked: Sequence[Dish]
    ) -> str:  # type: ignore[misc]
        """How the list opens: with what the person asked for."""
        conv, lim = t.conv, t.conv.limits
        limit = eta = ""
        if lim.max_total is not None and (t.capped or rd.money_limits(t.said)):
            limit = self._limit_text(conv, lim.max_total, lim.max_total_exclusive)
        if lim.max_eta_minutes and rd.eta_limit(t.said):
            eta = self._say(conv, "lead_time", n=lim.max_eta_minutes)
        wish = self._main_wish(args, wishes, {*fu.wishes(t.said), *(conv.looking.get("own") or [])})
        if args.get("restaurant_name") and len({d.place for d in picked}) == 1:
            here = picked[0].place == self._cart_place(conv)[0]
            lead = self._say(conv, "lead_here" if here else "lead_place", restaurant=picked[0].where)
        elif wish:
            lead = self._either(conv, f"lead_{wish}")
        elif "min_spice" in args and "max_spice" not in args:
            lead = self._say(conv, "lead_spicy")
        elif "max_spice" in args and "min_spice" not in args:
            lead = self._say(conv, "lead_mild")
        elif args.get("cuisine") and len({d.kitchen for d in picked}) == 1:
            lead = self._say(conv, "lead_cuisine", food=suggest.food_of(picked[0].kitchen))
        elif limit:
            return self._say(conv, "lead_limit", limit=limit)
        else:
            return eta or self._say(conv, "lead_options")
        return lead + self._and_limit(t)

    @staticmethod
    def _main_wish(args: dict[str, Any], wishes: Sequence[str], own: set[str]) -> str:
        """The wish that names the request: one they put in words, else one Genie read between the lines, but
        only if they said nothing more definite (a spice level, a kind of food)."""
        stated = any(args.get(k) is not None for k in ("min_spice", "max_spice", "cuisine"))
        known = [w for w in _LEADS if w in wishes]
        read = [] if stated else [*known, *(w for w in _OPEN if w in wishes)]
        return next((w for w in known if w in own), next(iter(read), ""))

    def _and_limit(self: "Genie", t: "_Turn") -> str:  # type: ignore[misc]
        """ ", all under ₹200": the limit, if this message set one."""
        lim = t.conv.limits
        if lim.max_total is None or not (t.capped or rd.money_limits(t.said)):
            return ""
        limit = self._limit_text(t.conv, lim.max_total, lim.max_total_exclusive)
        return self._say(t.conv, "and_limit", limit=limit)

    def _what(self: "Genie", conv: Conversation, args: dict[str, Any], wishes: Sequence[str]) -> str:  # type: ignore[misc]
        """The request in a few words, or "" if there was nothing particular about it."""
        wish = self._main_wish(args, wishes, set(conv.looking.get("own") or []))
        if args.get("query"):
            return str(args["query"])
        if wish:
            return self._say(conv, f"what_{wish}")
        if "min_spice" in args and "max_spice" not in args:
            return self._say(conv, "what_spicy")
        if "max_spice" in args and "min_spice" not in args:
            return self._say(conv, "what_mild")
        if args.get("cuisine"):
            return self._say(conv, "what_kitchen", food=suggest.food_of(args["cuisine"]))
        return ""

    def _for(self: "Genie", conv: Conversation, what: str) -> str:  # type: ignore[misc]
        return self._say(conv, "for_what", what=what) if what else ""

    # ---------------------------------------------------------------- questions about the options on screen

    @staticmethod
    def _on_screen(conv: Conversation, options: Sequence[Option] | None = None) -> list[Dish]:
        """The options with their facts: those on screen, or `options` from an earlier list."""
        facts = conv.looking.get("facts") or {}
        blank = {"rating": 0.0, "kitchen": "", "place_rating": 0.0}
        return [
            Dish(**{
                "id": o.dish_id, "name": o.name, "price": o.price,
                "eta": o.eta_minutes or 0, "spice": o.spice or 0,
                "place": o.restaurant_id or "", "where": o.restaurant_name or "",
                **(facts.get(o.dish_id) or blank),
            })
            for o in (conv.options if options is None else options)
        ]  # fmt: skip

    async def _compare(self: "Genie", t: "_Turn", about: tuple[int, ...], on: str | None) -> str:  # type: ignore[misc]
        """Which of the options wins on what was asked, from the facts already on screen: no search, no
        model."""
        conv = t.conv
        dishes = self._on_screen(conv)
        idx = list(about) if len(about) > 1 else list(range(len(dishes)))
        some = [dishes[i] for i in idx]

        def won(i: int) -> None:  # "that one" and "the cheaper of the two" come back to this
            self._talked_about(conv, idx[i], idx if len(about) > 1 else ())

        rated = all(d.rating for d in some)
        if on == "rating" and not rated:
            on = None
        odd = fu.unrecorded(t.said) if on is None else ""
        instead = self._say(conv, "not_recorded", word=odd) if odd else ""
        self._decide(t, "answer", f"compare_{on or 'overall'}")
        await self._show(t, conv.options, same=True)
        if odd and len(about) == 1:  # "is the second one filling?"
            known = self._line(conv, about[0] + 1, dishes[about[0]])
            return self._say(conv, "not_recorded_one", word=odd) + known
        if on in ("price", "eta_minutes", "rating", "mild", "spicy"):
            show = {"price": lambda d: f"₹{rupees(d.price)}", "eta_minutes": lambda d: f"~{d.eta} min",
                    "rating": lambda d: str(d.rating)}.get(on, lambda d: f"{d.spice}/5")  # fmt: skip
            best = suggest.winners(some, on)
            if len(best) > 1:
                names = self._and(conv, [f"{idx[i] + 1} ({some[i].name})" for i in best])
                reply = self._say(conv, "cmp_tie", names=names, n=show(some[best[0]]))
            else:
                won(best[0])
                d = some[best[0]]
                n = {"price": rupees(d.price), "eta_minutes": d.eta, "rating": d.rating}.get(on, d.spice)
                reply = self._say(conv, f"cmp_{on}", i=idx[best[0]] + 1, name=d.name, n=n)
            others = [
                self._say(conv, "cmp_of", i=idx[i] + 1, n=show(d))
                for i, d in enumerate(some)
                if i not in best
            ]
            rest = self._and(conv, others)
            return reply + (self._say(conv, "cmp_rest", rest=rest) if rest else "")
        if not rated:
            i = suggest.winners(some, "price")[0]
            won(i)
            cheapest = self._say(conv, "cmp_price", i=idx[i] + 1, name=some[i].name, n=rupees(some[i].price))
            return instead + cheapest
        value = on == "value"
        i = (
            suggest.balance(some, time=False)
            if value
            else suggest.pick(some, conv.looking.get("wishes") or [])
        )
        won(i)
        d, reply = some[i], instead
        if len(about) > 1:
            reply += " ".join(self._line(conv, idx[k] + 1, x) for k, x in enumerate(some)) + " "
        if on == "value":
            reply += self._say(
                conv, "cmp_value", i=idx[i] + 1, name=d.name, rating=d.rating, price=rupees(d.price)
            )
        else:
            reply += self._say(conv, "cmp_pick", i=idx[i] + 1, name=d.name, why=self._reason(conv, some, i))
        for key, k in suggest.ahead(some, i)[:2]:  # what speaks for another one
            if on != "value" or key != "eta_minutes":
                reply += self._other(conv, some, i, key, k, idx[k] + 1, "cmp_other")
        return reply + self._say(conv, "say_number", i=idx[i] + 1)

    async def _catch(self: "Genie", t: "_Turn", about: tuple[int, ...]) -> str:  # type: ignore[misc]
        """What speaks against an option: everything another one does better, and nothing the menu doesn't say."""  # noqa: E501
        conv = t.conv
        dishes, focus = self._on_screen(conv), self._focus(conv)
        on = fu.aspect(t.said)
        if not about and on and on != "value":  # "the catch with the cheapest one"
            about = tuple(suggest.winners(dishes, on)[:1])
        i = next(
            iter((*about[:1], *focus[:1], *([conv.looking["pick"]] if "pick" in conv.looking else []))), None
        )
        if i is None or not 0 <= i < len(dishes):
            i = suggest.pick(dishes)
        self._decide(t, "answer", "catch")
        await self._show(t, conv.options, same=True)
        self._talked_about(conv, i)
        d = dishes[i]
        name = {"i": i + 1, "name": d.name}
        found = suggest.ahead(dishes, i)
        if len(dishes) < 2:
            return self._say(conv, "catch_alone") + self._line(conv, i + 1, d)
        if not found:
            return self._say(conv, "catch_none", **name) + self._say(conv, "say_number", i=i + 1)
        said = self._say(conv, "catch", **name) + "".join(
            self._other(conv, dishes, i, on, k, k + 1, "cmp_other") for on, k in found
        )
        good = suggest.strengths(dishes, i)
        return said + (self._say(conv, "catch_still", why=self._reason(conv, dishes, i)) if good else "")

    def _line(self: "Genie", conv: Conversation, i: int, d: Dish) -> str:  # type: ignore[misc]
        return self._say(
            conv,
            "cmp_line",
            i=i,
            name=d.name,
            price=rupees(d.price),
            rating=d.rating,
            spice=d.spice,
            eta=d.eta,
        )

    async def _explain(self: "Genie", t: "_Turn", about: tuple[int, ...]) -> str:  # type: ignore[misc]
        """Why an option was shown: the request it answers and its facts, nothing else."""
        conv, look = t.conv, t.conv.looking
        about = about or tuple(self._focus(conv))
        if not about and fu.one_meant(t.said) and "pick" in look:  # "why this one?": the one Genie would take
            about = (look["pick"],)
        dishes = self._on_screen(conv)
        args, wishes = conv.last_search or {}, look.get("wishes") or []
        what = self._what(conv, {k: v for k, v in args.items() if k != "query"}, wishes)
        lim = conv.limits
        if lim.max_total is not None:
            limit = self._limit_text(conv, lim.max_total, lim.max_total_exclusive)
            what = f"{what or self._say(conv, 'what_any')} {limit}"
        self._decide(t, "answer", "explain")
        await self._show(t, conv.options, same=True)
        if len(about) != 1 and len(dishes) > 1:
            return self._say(conv, "why_all", what=what or self._say(conv, "what_any"))
        i = about[0] if about else 0
        self._talked_about(conv, i)
        d = dishes[i]
        key = "facts_rated" if d.rating else "facts_unrated"
        facts = self._say(conv, key, price=rupees(d.price), rating=d.rating, spice=d.spice, eta=d.eta)
        name = self._say(conv, "option_name", i=i + 1, name=d.name)
        if any(o.alternative for o in conv.options):
            reply = self._say(conv, "why_instead", name=name, facts=facts)
        elif what:
            wish = self._main_wish(args, wishes, set(look.get("own") or []))
            read = wish and wish not in (look.get("own") or []) and lim.max_total is None
            reply = self._say(conv, "why_one_read" if read else "why_one", what=what, name=name, facts=facts)
        else:
            reply = self._say(conv, "why_one_open", name=name, facts=facts)
            reply = reply[:1].upper() + reply[1:]
        wish = next((w for w in wishes if w in suggest.BY_KITCHEN), None)
        if wish and wish != "healthy" and d.kitchen:
            reply += self._say(conv, "why_kitchen", kitchen=d.kitchen, word=self._say(conv, f"word_{wish}"))
        if len(dishes) > 1 and all(x.rating for x in dishes) and suggest.strengths(dishes, i):
            reply += self._say(conv, "why_lead", why=self._reason(conv, dishes, i))
        return reply

    # ---------------------------------------------------------------- facts

    @staticmethod
    def _facts_of(data: dict[str, Any]) -> dict[str, Dish]:
        """Every dish of a search result, with what the result says about it."""
        out: dict[str, Dish] = {}

        def note(d: dict[str, Any], r: dict[str, Any]) -> None:
            if d.get("dish_id") and d.get("name") and isinstance(d.get("price"), int):
                out[d["dish_id"]] = Dish(
                    id=d["dish_id"], name=d["name"], price=d["price"], eta=int(d.get("eta_minutes") or 0),
                    spice=int(d.get("spice") or 0), rating=float(d.get("rating") or 0),
                    kitchen=str(r.get("cuisine") or ""),
                    place=str(r.get("restaurant_id") or d.get("restaurant_id") or ""),
                    place_rating=float(r.get("rating") or 0),
                    where=str(r.get("name") or d.get("restaurant_name") or ""),
                )  # fmt: skip

        for r in data.get("restaurants") or []:
            for d in r.get("dishes") or []:
                note(d, r)
        for d in (data.get("no_match") or {}).get("closest_options") or []:
            note(d, {})
        return out

    @staticmethod
    def _facts_kept(t: "_Turn", options: Iterable[Option]) -> dict[str, Any]:
        """What `Option` has no room for, for the dishes on screen."""
        before = t.conv.looking.get("facts") or {}
        out = {}
        for o in options:
            d = t.facts.get(o.dish_id)
            if d is not None:
                out[o.dish_id] = {
                    k: v for k, v in asdict(d).items() if k in ("rating", "kitchen", "place_rating")
                }
            elif o.dish_id in before:
                out[o.dish_id] = before[o.dish_id]
        return out
