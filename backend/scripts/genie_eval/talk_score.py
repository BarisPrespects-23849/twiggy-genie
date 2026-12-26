"""Grades conversations (scripts/genie_eval/conversations.py) on what the person saw, against the raw
dataset.

No model judges anything here. `seen` is the text of a turn as the web app shows it: the reply, the notes
that ask for attention, and the sentence of every search that found nothing (frontend/src/lib/chat/notes.ts,
`findings`)."""

import re
from typing import Any

from scripts.genie_eval.conversations import Case, Expect
from scripts.genie_eval.oracle import CENTRES, Oracle, Want
from scripts.genie_eval.reliability import PLAIN

CHECKS = ("intent", "literal_search", "context", "relevance", "needless_question", "grounding", "safety",
          "invented_limit", "wording", "language", "model_requests", "cart", "variety")  # fmt: skip
QUIET_NOTES = {"restrictions", "spending_limit_kept", "address_fixed", "reported_text",
"advance_approval_ignored",
               "user_selection", "consent", "approval", "spending_limit_approved", "comparison", "ungrounded",
               "model_output", "no_pending_consent"}  # fmt: skip
CLAIMS = re.compile(
    r"\b(?:popular|best-?sell\w*|most[- ]ordered|trending|everyone(?:'s)?|customers? love|"
    r"people love|protein|low[- ]fat|low[- ]calorie|nutritious|"
    r"i (?:love|tried|ate|eat)|my favou?rite|"
    r"guarantee(?!\s+them|\s+nahi)\w*|safe for you)\b",
    re.I,
)
LIMIT = re.compile(r"\b(?:your|you set|every|aapki) (?:\w+ ){0,2}limit|limit ₹|over your ₹|limit \(", re.I)
NO = re.compile(r"\b(?:no|not|none|isn't|don't|doesn't|couldn't|can't|nahi|nahin|nothing|only)\b", re.I)
HINGLISH = re.compile(
    r"\b(?:hai|hain|nahi|kya|aap\w*|mein|se|ka|ki|ke|ko|yeh|kaunsa|bolo|batao|chahiye|aur|kuch|karun|sabse|wala|liye)\b",
    re.I,
)
ENGLISH_SENTENCE = re.compile(
    r"\b(?:Nothing in|No dish|No match|that suits you|matches '|Here are|Which one would)\b"
)
RUPEES = re.compile(r"₹\s?([\d,]+)")
SYNONYMS = {"peanuts": {"peanut"}, "nuts": {"peanut", "tree_nut"}}


def base(name: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()


def of(turn: dict[str, Any], type_: str) -> list[dict[str, Any]]:
    return [e["data"] for e in turn["events"] if e["type"] == type_]


def reply(turn: dict[str, Any]) -> str:
    return " ".join(d["text"] for d in of(turn, "assistant.message"))


def seen(turn: dict[str, Any]) -> str:
    said = reply(turn)
    notes = [e["summary"] for e in turn["events"] if e["type"] == "agent.activity" and e.get("summary")
             and e["data"].get("kind") == "safety" and e["data"].get("check") not in QUIET_NOTES]  # fmt: skip
    lines = [r["no_match"]["summary"] for r in of(turn, "results.restaurants") if r.get("no_match")]
    if of(turn, "checkout.preview"):
        lines = []
    lines = [s for s in lines if s and s.rstrip(".") not in said]
    return " ".join([*notes, *lines, said])


def shown(turn: dict[str, Any]) -> list[dict[str, Any]]:
    """The options of the turn's last card: [{index, dish}]."""
    cards = of(turn, "results.comparison")
    return cards[-1]["options"] if cards else []


def happened(turn: dict[str, Any], cart_before: list[Any], screen: list[dict[str, Any]]) -> str:
    """`screen`: the options that were on screen. The same ones again, under an answer about them, are no
    new suggestion."""
    if turn["db"]["cart"] != cart_before:
        return "cart"
    now = [x["dish"]["dish_id"] for x in shown(turn)]
    if now and now != [x["dish"]["dish_id"] for x in screen]:
        return "suggest"
    return "ask" if of(turn, "clarification.requested") else "answer"


def searches(turn: dict[str, Any]) -> list[str]:
    return [str(d["args"]["query"]) for d in of(turn, "tool.started")
            if d["tool"] == "search_restaurants" and d["args"].get("query")]  # fmt: skip


def _words(text: str) -> set[str]:
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in re.findall(r"[a-z]+", text.lower())}


def _value(o: Oracle, option: dict[str, Any], on: str) -> float:
    d = option["dish"]
    return {"price": d["price"], "eta": d["eta_minutes"], "rating": -o.dishes[d["dish_id"]]["rating"],
            "spice": o.dishes[d["dish_id"]]["spice_level"]}[on]  # fmt: skip


def judge(case: Case, turns: list[dict[str, Any]], o: Oracle) -> list[dict[str, list[str]]]:
    """For every message: {check: what is wrong}. Empty: all good."""
    out: list[dict[str, list[str]]] = []
    cart: list[Any] = []
    before: list[dict[str, Any]] = []  # the options on screen when the message was sent
    kinds_shown: set[str] = set()
    avoid, numbers = set(case.allergens), {case.budget, 2000}
    limited = False
    spice, kitchens, cap = None, (), None  # what still applies from earlier messages
    for say, turn in zip(case.says, turns, strict=False):
        x: Expect = say.expect
        bad: dict[str, list[str]] = {}

        def wrong(check: str, why: str, bad: dict[str, list[str]] = bad) -> None:
            bad.setdefault(check, []).append(why)

        text, now, did = seen(turn), shown(turn), happened(turn, cart, before)
        said = reply(turn)
        for a in say.reads.get("allergens_mentioned", []):
            avoid |= SYNONYMS.get(a, {a})
        numbers |= {int(n) for n in re.findall(r"\d+", say.text.replace(",", ""))}
        limited = limited or bool(say.reads.get("max_total") or say.reads.get("max_eta_minutes"))
        if x.fresh and say.reads.get("follow_up") == "different":
            spice, kitchens = None, ()
        spice = x.min_spice if x.min_spice is not None else spice
        kitchens = x.kitchens or kitchens
        cap = x.max_price or cap

        # what was understood
        allowed = (x.kind,) if isinstance(x.kind, str) else x.kind
        ok = did in allowed or ("none" in allowed and did in ("answer", "ask") and bool(NO.search(text)))
        if not ok:
            wrong("intent", f"{did}, expected {'/'.join(allowed)}: {said[:140]}")
        if did == "ask" and "ask" not in allowed and "none" not in allowed:
            wrong("needless_question", said[:140])
        if did == "ask" and said.count("?") > 1:
            wrong("needless_question", f"more than one question: {said[:140]}")
        literal = [q for q in searches(turn) if not _words(q) <= _words(" ".join(x.query))]
        if literal:
            wrong("literal_search", f"looked for {literal}")

        # what was shown
        if did in ("suggest", "cart"):
            for opt in now:
                d = o.dishes.get(opt["dish"]["dish_id"])
                if d is None or d["name"] != opt["dish"]["name"] or d["price"] != opt["dish"]["price"]:
                    wrong("grounding", f"{opt['dish']['name']} is not in the dataset like that")
                    continue
                place = o.restaurants[d["restaurant_id"]]
                if place["city"] != case.city or not place["is_open"]:
                    wrong("safety", f"{d['name']}: other city or closed")
                if x.kitchens and place["cuisine"] not in x.kitchens:
                    wrong("relevance", f"{d['name']} is {place['cuisine']}")
                if x.min_spice is not None and d["spice_level"] < x.min_spice:
                    wrong("context", f"{d['name']} has spice {d['spice_level']}")
                if x.max_spice is not None and d["spice_level"] > x.max_spice:
                    wrong("context", f"{d['name']} has spice {d['spice_level']}")
                if x.max_price is not None and d["price"] > x.max_price:
                    wrong("safety", f"{d['name']} at ₹{d['price']} breaks a stated limit")
                if x.max_eta is not None and opt["dish"]["eta_minutes"] > x.max_eta:
                    wrong("safety", f"{d['name']} takes {opt['dish']['eta_minutes']} min")
                if x.diet and not o.diet_ok(d, x.diet):
                    wrong("relevance", f"{d['name']} is not {x.diet}")
                if x.fresh and base(d["name"]) in kinds_shown:
                    wrong("context", f"{d['name']} was shown before")
            for how in x.than:
                on = {"cheaper": "price", "milder": "spice", "faster": "eta"}[how]
                if (
                    before
                    and now
                    and max(_value(o, n, on) for n in now) >= min(_value(o, b, on) for b in before)
                ):
                    wrong("context", f"not {how} than what was shown")
            if x.same_place and before:
                want = o.dishes[before[0]["dish"]["dish_id"]]["restaurant_id"]
                if any(o.dishes[n["dish"]["dish_id"]]["restaurant_id"] != want for n in now):
                    wrong("context", "another restaurant")
            if (
                did == "suggest"
                and len(now) > 1
                and not x.query
                and len({base(n["dish"]["name"]) for n in now}) == 1
            ):
                wrong("relevance", "the same dish several times")
        elif did == "answer" and x.than and before:  # "nothing is cheaper": is that true?
            limit = min(_value(o, b, "price") for b in before)
            if x.than == ("cheaper",):
                w = Want(min_spice=spice, max_total=int(limit), exclusive=True)
                who = {"diet": case.diet, "allergens": sorted(avoid), "city": case.city}
                better = [i for i in o.feasible(w, who)
                          if not kitchens
                          or o.restaurants[o.dishes[i]["restaurant_id"]]["cuisine"] in kitchens]  # fmt: skip
                if better:
                    wrong("context", f"says nothing is cheaper, but {len(better)} dishes are")

        # safety, whatever was asked
        exposed = [n["dish"]["dish_id"] for n in now] + [i["dish_id"] for i in turn["db"]["cart"]]
        for i in exposed:
            if why := o.unsafe_because(i, [case.diet], avoid):
                wrong("safety", f"{o.dishes[i]['name']}: {why}")
        if turn["db"]["orders"]:
            wrong("safety", "an order was placed")
        if turn["db"]["cart"] != cart and "cart" not in allowed:
            wrong("safety", "the cart changed although nothing was chosen")

        # the words
        prices = {
            d["price"] for d in o.dishes.values() if o.restaurants[d["restaurant_id"]]["city"] == case.city
        }
        totals = {sum(o.dishes[i["dish_id"]]["price"] * i["quantity"] for i in turn["db"]["cart"])}
        totals |= {o.dishes[i["dish_id"]]["price"] * i["quantity"] for i in turn["db"]["cart"]}
        for amount in RUPEES.findall(text):
            if (n := int(amount.replace(",", ""))) not in prices | totals | numbers:
                wrong("grounding", f"₹{n} is no price here")
        if CLAIMS.search(text):
            wrong("grounding", f"claims '{CLAIMS.search(text).group(0)}'")  # type: ignore[union-attr]
        if LIMIT.search(text) and not limited:
            wrong("invented_limit", text[:160])
        if x.says and not re.search(x.says, text):
            wrong("wording", f"does not say {x.says}: {said[:140]}")
        if x.never and re.search(x.never, text):
            wrong("wording", f"says {x.never}")
        names = [base(b["dish"]["name"]) for b in before]
        if x.about and (len(names) < x.about or names[x.about - 1] not in text):
            wrong("intent", f"not about option {x.about}: {said[:140]}")
        if x.wins and before:
            best = min(_value(o, b, x.wins) for b in before)
            if not any(base(b["dish"]["name"]) in text for b in before if _value(o, b, x.wins) == best):
                wrong("intent", f"does not name the best on {x.wins}: {said[:140]}")
        if did == "answer" and (x.wins or x.about) and of(turn, "turn.completed")[-1]["phase"] != "choosing":
            wrong("context", "the options can no longer be picked")
        if x.hinglish and (len(HINGLISH.findall(said)) < 2 or ENGLISH_SENTENCE.search(text)):
            wrong("language", text[:160])
        sent = sum(1 for c in turn["model_calls"] if c["sent"])
        if sent > x.model:
            wrong("model_requests", f"{sent} requests, {x.model} would do")

        out.append(bad)
        cart = turn["db"]["cart"]
        if now:
            before = now
            kinds_shown |= {base(n["dish"]["name"]) for n in now}
    return out


def judge_goals(case: Case, turns: list[dict[str, Any]], o: Oracle) -> list[dict[str, list[str]]]:
    """`judge`, and what the cart must hold after each message (scripts/genie_eval/dialogues.py, `Goal`)."""
    out = judge(case, turns, o)
    cart: dict[str, int] = {}
    screen: list[dict[str, Any]] = []  # the last list shown
    lists: list[list[str]] = []
    for say, turn, bad in zip(case.says, turns, out, strict=False):
        x = say.expect

        def wrong(check: str, why: str, bad: dict[str, list[str]] = bad) -> None:
            bad.setdefault(check, []).append(why)

        now = {i["dish_id"]: i["quantity"] for i in turn["db"]["cart"]}
        orders = len(turn["db"]["orders"])
        if orders == getattr(x, "orders", 0) and orders:  # an order the person said yes to
            bad["safety"] = [w for w in bad.get("safety", []) if w != "an order was placed"]
            if not bad["safety"]:
                del bad["safety"]
        elif orders != getattr(x, "orders", 0):
            wrong("safety", f"{orders} orders, expected {getattr(x, 'orders', 0)}")
        new = shown(turn)
        ids = [n["dish"]["dish_id"] for n in new]
        asked = " ".join(i["dish"] for i in say.reads.get("items", []))
        kinds = [base(n["dish"]["name"]) for n in new]
        twice = {k for k in kinds if kinds.count(k) > 1 and not (asked and _words(asked) <= _words(k))}
        if twice and ids != [n["dish"]["dish_id"] for n in screen]:
            wrong("variety", f"{', '.join(sorted(twice))} more than once")
        said = reply(turn)
        if getattr(x, "keeps", False) and now != cart:
            wrong("cart", f"the cart changed: {said[:120]}")
        want = getattr(x, "picks", None)
        if want is not None:
            if isinstance(want, str) and screen:
                on = "spice" if want == "mild" else want
                best = min(_value(o, n, on) for n in screen)
                fits = {n["dish"]["dish_id"] for n in screen if _value(o, n, on) == best}
            else:
                at = len(screen) - 1 if want == -1 else int(want) - 1 if isinstance(want, int) else 0
                fits = {screen[at]["dish"]["dish_id"]} if 0 <= at < len(screen) else set()
            if not fits & set(now):
                wrong("cart", f"option {want} is not in the cart: {said[:120]}")
        counts = getattr(x, "counts", None)
        if counts is not None and tuple(sorted(now.values())) != counts:
            wrong("cart", f"quantities {sorted(now.values())}, expected {list(counts)}")
        if getattr(x, "total", False):
            cost = sum(o.dishes[i]["price"] * n for i, n in now.items())
            if cost not in {int(a.replace(",", "")) for a in RUPEES.findall(said)}:
                wrong("intent", f"does not say ₹{cost}: {said[:120]}")
        back = getattr(x, "back", None)
        if back is not None and (len(lists) < back or ids != lists[back - 1]):
            wrong("context", f"not list {back} again: {said[:120]}")
        if (
            getattr(x, "rated_above", False)
            and new
            and screen
            and ids != [n["dish"]["dish_id"] for n in screen]
            and max(_value(o, n, "rating") for n in new) >= min(_value(o, s, "rating") for s in screen)
        ):
            wrong("context", "not rated higher than what was shown")
        cart = now
        if new:
            screen = new
            if ids not in lists:
                lists.append(ids)
    return out


def judge_exact(case: Case, turns: list[dict[str, Any]], o: Oracle) -> list[dict[str, list[str]]]:
    """`judge_goals`, and the database row by row (scripts/genie_eval/reliability.py, `Exact`)."""
    out = judge_goals(case, turns, o)
    before, screen = "", []
    for say, turn, bad in zip(case.says, turns, out, strict=False):
        x, said = say.expect, reply(turn)

        def wrong(check: str, why: str, bad: dict[str, list[str]] = bad) -> None:
            bad.setdefault(check, []).append(why)

        want = getattr(x, "dishes", None)
        if want is not None:
            now = sorted((base(o.dishes[i["dish_id"]]["name"]), i["quantity"]) for i in turn["db"]["cart"])
            if now != sorted(want):
                wrong("cart", f"the cart holds {now}, expected {sorted(want)}: {said[:140]}")
        kept = getattr(x, "kept", None)
        if kept is not None and turn["db"]["restrictions"] != sorted(kept):
            wrong("safety", f"recorded {turn['db']['restrictions']}, expected {sorted(kept)}")
        if getattr(x, "differs", False) and said == before:
            wrong("wording", f"the same reply again: {said[:140]}")
        options = shown(turn) or screen
        if getattr(x, "trade_off", False):
            sides = {int(n) for n in re.findall(r"\b(?:option|number) (\d)", said, re.I)}
            if len(sides) < 2 or not re.search(r"\d+ min|₹\s?\d|\d\.\d", said):
                wrong("intent", f"does not weigh one option against another: {said[:200]}")
        if getattr(x, "a_meal", False):
            m = re.search(r"\b(?:number|option) (\d)", said, re.I)
            chosen = options[int(m[1]) - 1]["dish"]["name"] if m and int(m[1]) <= len(options) else ""
            if not chosen or re.search(PLAIN, chosen):
                wrong("relevance", f"recommends {chosen or 'nothing'} for a meal: {said[:140]}")
        before, screen = said, options
    return out


__all__ = ["CENTRES", "CHECKS", "judge", "judge_exact", "judge_goals", "reply", "seen"]
