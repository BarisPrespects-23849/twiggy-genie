"""The person's own earlier orders in the conversation: "my usual", "same as last time", "something like
that".

What they ordered comes from the host as plain facts (`_Turn.past`, from services/habits.py): counts and
names, no model, and only when a message needs it. An earlier order is never placed again as it was. Its
dishes are read once more from the restaurant's menu over MCP, like any dish Genie offers, so today's price,
opening, address, diet and allergies decide; then they go through the same steps as every other order:
limits, the question before another cart is replaced, the summary, the approvals and the person's yes.

Nothing said here is kept for a model: `_Turn.hidden` replaces these sentences in what later prompts may
quote."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.genie import leaveout, suggest, usual, weather
from app.genie import reading as rd
from app.genie import references as refs
from app.genie.extraction import Intent
from app.genie.phrases import rupees
from app.genie.safety import foods_named
from app.genie.state import Conversation, Option
from app.genie.suggest import Dish
from app.genie.weather import Sky

if TYPE_CHECKING:
    from app.genie.agent import Genie, _Turn

IST = timezone(timedelta(hours=5, minutes=30))
MOST = 20  # of one dish, as the cart allows
OFTEN = 3  # as in domain/habits.py; only said here, never counted
Basket = dict[str, Any]


@dataclass(frozen=True)
class Taste:
    """What a suggestion may lean on when somebody asks for nothing in particular. It orders, it never
    hides."""

    kitchen: str = ""  # the kind of food they order most
    times: int = 0
    of: int = 0
    spend: int | None = None
    recent: frozenset[str] = frozenset()  # dishes of their last orders

    def order(self, found: Sequence[Dish]) -> list[Dish]:
        """What they had lately goes last. One dish of their favourite kind goes first, and the choice of
        three different kitchens (suggest.choose) makes the other two something else."""
        out = sorted(
            found, key=lambda d: (d.kind in self.recent, self.spend is not None and d.price > self.spend)
        )
        first = next((d for d in out if d.kitchen == self.kitchen and d.kind not in self.recent), None)
        return out if first is None else [first, *(d for d in out if d is not first)]


class Again:
    """The part of `Genie` that knows what this person ordered before."""

    async def _recall(self: "Genie", t: "_Turn", place: str | None = None) -> dict[str, Any] | None:  # type: ignore[misc]
        """The facts, or None: this host keeps no orders, or they could not be read."""
        if t.past is None:
            return None
        if place in t.looked_up:
            return t.looked_up[place]  # type: ignore[no-any-return]
        try:
            facts = await t.past(place)
        except Exception:  # noqa: BLE001 - suggestions work without them, and an order says so itself
            return None
        t.looked_up[place] = facts
        n = facts["delivered"]
        if facts["last"] is not None:
            what = "Looked at your past orders." if n else "Looked at your last order."
            await t.em.emit("notice", what, check="past_orders", delivered=n)
        return facts

    async def _same_but(self: "Genie", t: "_Turn", restricted: list[str]) -> str | None:  # type: ignore[misc]
        """ "Repeat my last order, but without the rice": an earlier order with something different. The names
        of its dishes say which words are changes, so it is looked up before the message is read. None: it
        asks for no change, or for more than that. `restricted`: words the safety rules have dealt with."""
        said = t.said
        for words in restricted:
            said = re.sub(re.escape(words), " ", said, flags=re.IGNORECASE)
        about = usual.which(said) if usual.altered(t.said) else None
        if about is None or about.what not in ("last", "usual") or about.at:
            return None
        facts = await self._recall(t, about.place)
        if facts is None or facts["last"] is None:
            return None
        meant = (
            [facts["last"]] if about.what == "last" else facts["usual"] or facts["dish"] or [facts["last"]]
        )
        names = list(dict.fromkeys(x["name"] for b in meant for x in b["items"]))
        found = usual.changes(said, names, self._unwanted(t))
        read = usual.read(found.rest) if found or restricted else None
        if found:
            t.but, t.same = said, found.rest
            t.changed = [refs.base_name(n) for n in names if found.touches(n)]
        if read is None or read.what not in ("last", "usual") or read.at:
            return None  # it says more than that: the model reads it, and the order is only shown
        return await self._past_order(t, read)

    @staticmethod
    def _unwanted(t: "_Turn") -> Callable[[str], bool]:
        """Whether a word names a food whose absence from an order can be told from the names of its dishes."""  # noqa: E501
        safe = {*t.conv.restrictions, *t.conv.unconfirmed, *t.added}

        def known(word: str) -> bool:
            food = leaveout.food(word)
            return bool(food) and not leaveout.hidden(food) and not foods_named(food) & safe

        return known

    async def _lines_but(self: "Genie", t: "_Turn", lines: list[Any], agreed: bool) -> str | None:  # type: ignore[misc]
        """The answer to "shall I add these?" is another number, or one dish less. With a yes in it they are
        added like that; without one the question is asked again."""
        names = [x[2] for x in lines]
        found = usual.changes(t.said, names, self._unwanted(t))
        if not found or found.unknown or t.text.rstrip().endswith("?") or not usual.only_changes(found.rest):
            return None
        left = [[d, n, name, p] for d, q, name, p in lines if (n := found.quantity(name, q))]
        if not left or any(x[1] > MOST for x in left):
            return None
        self._decide(t, "lines_changed")
        rid = self._home_of(t.conv, left)
        if agreed:
            return await self._order_lines(t, left, rid)
        what, total = self._lines_text(t.conv, left), rupees(sum(q * p for _, q, _, p in left))
        question = self._say(t.conv, "add_these", what=what, price=total)
        return await self._ask_action(t, "partial_order", {"lines": left}, question)

    async def _past_order(self: "Genie", t: "_Turn", r: usual.Recall) -> str | None:  # type: ignore[misc]
        """A message about an earlier order. None: nobody can look it up here."""
        conv = t.conv
        if r.at and r.what == "last" and (conv.options or conv.cart_lines()):
            return None  # "that restaurant again": one they have just talked about
        facts = await self._recall(t, r.place)
        if facts is None:
            return None
        self._decide(t, "past_order", r.what)
        t.hidden = "(about an earlier order)"
        if facts["last"] is None:
            if not facts["any"]:
                lead = self._say(conv, "no_past_new" if r.what == "new" else "no_past")
            elif r.place:
                lead = self._say(conv, "no_past_place", where=r.place.title())
            else:
                lead = self._say(conv, "only_cancelled")
            return await self._suggest(t, {"restaurant_name": r.place} if r.place else {}, lead=lead)
        if r.what == "new":
            skip, avoid = facts["all_kinds"], [k for k, _ in facts["kitchens"]]
            lead = self._say(conv, "past_new")
            return await self._suggest(t, {}, wishes=["different"], lead=lead, skip=skip, avoid=avoid)
        if r.what == "similar":
            repeated = [*facts["usual"], *facts["dish"]]
            basket = repeated[0] if r.like == "usual" and repeated else facts["last"]
            which = "usual" if r.like == "usual" and repeated else "last"
            what = self._and(conv, [x["name"] for x in basket["items"]])
            lead = self._say(conv, "past_similar", which=self._say(conv, f"word_{which}"), what=what)
            skip = [refs.base_name(x["name"]) for x in basket["items"]]
            return await self._suggest(t, {"cuisine": basket["cuisine"]}, lead=lead, skip=skip)
        if r.what == "last":
            return await self._offer_again(t, facts["last"], self._when_last(t, facts["last"]), r.wanted)
        for key, sentence in (("usual", "usual_is"), ("dish", "usual_dish_is")):
            found = facts[key]
            if len(found) > 1:
                return await self._which_usual(t, found[:4], r.wanted)
            if found:
                counted = {"times": found[0]["times"], "of": found[0]["of"]}
                intro = self._say(conv, sentence, **self._named(conv, found[0]), **counted)
                # One dish out of varied orders is a guess at what "my usual" means: ask first.
                return await self._offer_again(t, found[0], intro, r.wanted and key == "usual")
        n = facts["delivered"]
        orders = self._say(conv, "orders_none" if not n else "orders_one" if n == 1 else "orders_some", n=n)
        intro = self._say(conv, "usual_none", orders=orders, often=OFTEN)
        return await self._offer_again(
            t, facts["last"], f"{intro} {self._when_last(t, facts['last'])}", False
        )

    def _named(self: "Genie", conv: Conversation, b: Basket) -> dict[str, str]:  # type: ignore[misc]
        lines = [[x["dish_id"], x["quantity"], x["name"], 0] for x in b["items"]]
        return {"what": self._lines_text(conv, lines), "where": b["restaurant_name"]}

    def _when_last(self: "Genie", t: "_Turn", b: Basket) -> str:  # type: ignore[misc]
        day = datetime.fromisoformat(b["placed_at"]).astimezone(IST).date()
        today: date | None = t.now.date() if t.now else None
        key = {0: "when_today", 1: "when_yesterday"}.get((today - day).days if today else -1, "when_on")
        when = self._say(t.conv, key, day=f"{day.day} {day:%B}")
        said = self._say(t.conv, "last_was", **self._named(t.conv, b), when=when)
        if b["status"] == "DELIVERED":
            return said
        status = b["status"].replace("_", " ").lower()
        return f"{said} {self._say(t.conv, 'last_under_way', status=status)}"

    # ---------------------------------------------------------------- several at once

    async def _which_usual(self: "Genie", t: "_Turn", baskets: list[Basket], wanted: bool) -> str:  # type: ignore[misc]
        """Equally often: nobody picks one for them."""
        conv = t.conv
        lines = "; ".join(
            self._say(conv, "past_line", i=i, **self._named(conv, b)) for i, b in enumerate(baskets, 1)
        )
        conv.usuals = {"baskets": baskets, "wanted": wanted, "turn": conv.turn, "but": t.but}
        reply = await self._ask(
            t, self._say(conv, "which_usual", times=baskets[0]["times"], lines=lines), "which_usual"
        )
        conv.last_question = "Which of your earlier orders do you mean?"  # what a model may be told about it
        return reply

    async def _usual_named(self: "Genie", t: "_Turn") -> str | None:  # type: ignore[misc]
        """The answer to that question, in the next message only."""
        asked, t.conv.usuals = t.conv.usuals, None
        if not asked or asked["turn"] != t.conv.turn - 1:
            return None
        baskets = asked["baskets"]
        i = refs.resolve_selection(t.said, len(baskets))
        if i is None:
            names = [[b["restaurant_name"], *(x["name"] for x in b["items"])] for b in baskets]
            fits = [
                k
                for k, ns in enumerate(names)
                if any(refs.mentioned_in(t.said, refs.base_name(n)) for n in ns)
            ]
            i = fits[0] if len(fits) == 1 else None
        if i is None:
            return None
        t.hidden = "(about an earlier order)"
        t.but = asked.get("but", "")
        return await self._offer_again(t, baskets[i], "", asked["wanted"])

    # ---------------------------------------------------------------- one earlier order, as of today

    async def _offer_again(self: "Genie", t: "_Turn", b: Basket, intro: str, wanted: bool) -> str:  # type: ignore[misc]
        """Check it against today, then add it (`wanted`) or ask. What can't be ordered is never replaced or
        left out in silence."""
        conv = t.conv
        items, rid = b["items"], b["restaurant_id"]
        changed: list[str] = []
        if t.but:
            found = usual.changes(t.but, [x["name"] for x in items], self._unwanted(t))
            if found.unknown:
                changed.append(self._say(conv, "past_not_in_it", names=self._and(conv, found.unknown)))
            off = [x["name"] for x in items if not found.quantity(x["name"], x["quantity"])]
            if off and len(off) == len(items):  # nothing of it is left: that is no order
                t.notes += [intro] if intro else []
                return await self._ask(t, self._say(conv, "past_all_off"), "nothing_left")
            if off and not all(leaveout.shows(n, t.turned_down.foods) for n in off):  # else: said already
                changed.append(self._say(conv, "past_left_out", names=self._and(conv, off)))
            items = [{**x, "quantity": found.quantity(x["name"], x["quantity"])} for x in items]
            items = [x for x in items if x["quantity"]]
            much = [x["name"] for x in items if x["quantity"] > MOST]
            if much:
                return await self._ask(
                    t, self._say(conv, "past_too_many", names=self._and(conv, much), most=MOST), "too_many"
                )
        self._seen_restaurant(conv, rid)  # their own order named it: its menu may be read
        then = [
            Option(i, x["dish_id"], x["name"], x["price_then"], rid, b["restaurant_name"], None, 0)
            for i, x in enumerate(items, 1)
        ]
        limits = await self._apply_limits(t, await self._check_intent(t, Intent(intent="order_food")))
        if limits is not None:
            return limits
        now, trouble = await self._as_of_now(t, then)
        price = {o.dish_id: o.price for o in now}
        if not now and trouble and not self._was_read(t):
            return f"{intro} {trouble}".strip()
        lines = [
            [x["dish_id"], x["quantity"], x["name"], price[x["dish_id"]]]
            for x in items
            if x["dish_id"] in price
        ]
        said = [*([intro] if intro else []), *changed]
        without = [
            x["name"] for x in items if x["dish_id"] not in price and leaveout.shows(x["name"], conv.left_out)
        ]
        if without:
            said.append(self._say(conv, "past_left_out", names=self._and(conv, without)))
        gone = [x for x in items if x["dish_id"] not in price and x["name"] not in without]
        for why in dict.fromkeys(x["problem"] or self._say(conv, "past_gone_limit") for x in gone):
            names = [x["name"] for x in gone if (x["problem"] or self._say(conv, "past_gone_limit")) == why]
            said.append(self._say(conv, "past_gone", names=self._and(conv, names), why=why))
        if not lines:
            wanted_kind = refs.base_name(items[0]["name"])
            t.notes += said
            return await self._suggest(t, {"query": wanted_kind}, lead=self._say(conv, "past_near"))
        for x in items:
            today, was = price.get(x["dish_id"], x["price_then"]), x["price_then"]
            if today != was:
                said.append(
                    self._say(conv, "price_was", name=x["name"], now=rupees(today), was=rupees(was)).strip()
                )
        conv.authorised += [x[0] for x in lines if x[0] not in conv.authorised]
        what, total = self._lines_text(conv, lines), rupees(sum(q * p for _, q, _, p in lines))
        have = [x for x in conv.cart_lines() if x["dish_id"] in price]
        if t.held is not None and not wanted:  # an order waits for a yes: a second question would drop it
            return " ".join(said)
        t.notes += said
        if gone:
            question = self._say(conv, "past_rest", what=what, price=total)
        elif have:
            names = self._and(conv, [f"{x['quantity']} × {x['name']}" for x in have])
            question = self._say(conv, "past_in_cart", have=names, what=what)
        elif not wanted:
            question = self._say(conv, "shall_i_add", what=what, where=b["restaurant_name"], price=total)
        else:
            return await self._order_lines(t, lines, rid)
        return await self._ask_action(t, "partial_order", {"lines": lines}, question)

    @staticmethod
    def _was_read(t: "_Turn") -> bool:
        """The menu came back; so what is missing from it can't be ordered, and nothing failed."""
        calls = [c for c in t.trace["calls"] if c["tool"] == "get_menu"]
        return bool(calls) and calls[-1].get("result") == "ok"

    # ---------------------------------------------------------------- leaning on them for a suggestion

    async def _taste(self: "Genie", t: "_Turn", wishes: Sequence[str]) -> Taste | None:  # type: ignore[misc]
        """For "surprise me" or "I'm hungry", and only then: what somebody asks for now always comes first."""
        if t.conv.cart_lines() or t.hidden:  # a dish that can join the cart comes first
            return None
        facts = await self._recall(t)
        if facts is None or not facts["delivered"]:
            return None
        kitchen, times = facts["favourite"] or ("", 0)
        if "different" in wishes and times * 2 <= facts["delivered"]:  # nothing they mostly have
            kitchen = ""
        return Taste(kitchen, times, facts["delivered"], facts["spend"], frozenset(facts["recent_kinds"]))

    async def _sky(self: "Genie", t: "_Turn") -> Sky | None:  # type: ignore[misc]
        """The weather, for an open request without a cart. What the person says about it comes first."""
        if t.conv.cart_lines() or (rd.meal(t.said) and not weather.asked(t.said)):
            return None
        if kind := weather.said(t.said):
            return Sky(kind, told=True)
        city = str((t.conv.profile or {}).get("city") or "")
        return await t.weather(city) if t.weather is not None and city else None

    def _for_the_weather(self: "Genie", t: "_Turn", first: Dish) -> str:  # type: ignore[misc]
        """What the weather did to the order, or why it did nothing if they asked. Never more than it did."""
        conv, sky = t.conv, t.sky
        if sky is None:
            return self._say(conv, "sky_unknown") if weather.asked(t.said) and t.weather is not None else ""
        t.source = None if sky.told else "open-meteo"
        if sky.kind and sky.suits(first):
            key = f"sky_{sky.kind}" + ("_told" if sky.told else "")
            return self._say(conv, key, city=sky.city, n=sky.feels, food=suggest.food_of(first.kitchen))
        if weather.asked(t.said) and not sky.told:
            return self._say(conv, "sky_plain", city=sky.city, n=sky.feels)
        t.source = None
        return ""

    def _why_these(self: "Genie", t: "_Turn", picked: Sequence[Dish], wishes: Sequence[str]) -> str:  # type: ignore[misc]
        """One sentence on what the order of a suggestion rests on, if it rests on anything."""
        conv, taste = t.conv, t.taste
        why = ""
        if taste is not None:
            food = suggest.food_of(taste.kitchen) if taste.kitchen else ""
            liked = [i for i, d in enumerate(picked, 1) if d.kitchen == taste.kitchen]
            if food and "different" in wishes:
                why = "" if liked else self._say(conv, "mine_change", food=food)
            elif food and len(liked) == 1:
                why = self._say(conv, "mine_kitchen", food=food, times=taste.times, of=taste.of, i=liked[0])
            elif (
                taste.spend and all(d.price <= taste.spend for d in picked) and conv.limits.max_total is None
            ):
                why = self._say(conv, "mine_spend", n=rupees(taste.spend))
            t.unsaid = why
        if picked and (not why or weather.asked(t.said)):
            why = self._for_the_weather(t, picked[0]) or why
        if not why and t.part in ("breakfast", "snack") and picked[0].kitchen in suggest.SUITS_HOUR[t.part]:
            why = self._say(conv, f"hour_{t.part}")
        return why
