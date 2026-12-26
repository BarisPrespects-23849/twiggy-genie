"""What Genie says when it suggests, compares and explains: (English, Hinglish).

Written by us, never by a model: every number and name is filled in from tool results. A key ending in `_b` is a second
wording, used on every other turn. Nothing here may claim what the menus don't record: portions, calories, what others
order, or what Genie "likes".
"""


def rupees(amount: object) -> str:
    """Whole rupees with Indian digit grouping: 2720 -> 2,720; 123456 -> 1,23,456."""
    digits = str(int(amount))  # type: ignore[call-overload]
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([head, *groups, tail] if head else [*groups, tail])


PHRASES: dict[str, tuple[str, str]] = {
    # ---- how a list of options opens; ": 1) ...; 2) ..." follows
    "lead_light": ("On the lighter side", "Halke mein yeh hain"),
    "lead_light_b": ("Lighter, going by the kitchen", "Kitchen ke hisaab se halke"),
    "lead_filling": ("For a proper appetite", "Achhi bhook ke liye yeh dekho"),
    "lead_filling_b": ("A full meal, then", "Pet bhar ke khana hai to yeh dekho"),
    "lead_comfort": ("Familiar food, no thinking needed", "Ghar jaisa, bina zyada soche"),
    "lead_comfort_b": ("Let's keep it easy and familiar", "Aaj kuch aasaan aur apna sa"),
    "lead_healthy": ("From the kitchens listed as healthy", "Healthy category wale kitchens se"),
    "lead_sweet": ("For the sweet tooth", "Meethe mein yeh hain"),
    "lead_cheap": ("Easiest on the wallet", "Sabse kam daam mein yeh hain"),
    "lead_quick": ("Quickest to reach you", "Sabse jaldi yeh aa sakte hain"),
    "lead_top_rated": ("The best rated dishes that suit you", "Aapke liye sabse achhi rating wale"),
    "lead_hidden_gem": (
        "I can't see what other people order, so here's my version of underrated, dishes rated higher than the "
        "restaurant they come from",
        "Baaki log kya mangwate hain woh mujhe nahi dikhta, to mere hisaab se underrated yeh hain, jinki rating apne "
        "restaurant se bhi upar hai",
    ),
    "lead_different": ("Here's a change of direction", "Kuch alag ke liye yeh dekho"),
    "lead_surprise": ("Happy to choose", "Theek hai, main chunta hoon"),
    "lead_surprise_b": ("Leave it to me", "Mujh par chhod do"),
    "lead_spicy": ("These have some heat", "Teekhe mein yeh hain"),
    "lead_mild": ("Easy on the spice", "Kam teekhe mein yeh hain"),
    "lead_cuisine": ("For {food}, these suit you", "{food} mein yeh hain"),
    "lead_limit": ("These are all {limit}", "Yeh sab {limit} mein hain"),
    "lead_time": ("These should reach you within {n} minutes", "Yeh lagbhag {n} minute ke andar aa jayenge"),
    "better": ("better rated", "behtar rating wale"),
    "lead_better": ("{how} than those", "Unse {how}"),
    "lead_more": ("Here are some more", "Yeh bhi dekho"),
    "lead_more_b": ("A few others", "Kuch aur options"),
    "lead_instead": ("No problem, something else then", "Koi baat nahi, phir yeh dekho"),
    "lead_here": ("From {restaurant}, so it can join your order", "{restaurant} se hi, taaki aapke order mein jud jaye"),
    "lead_place": ("From {restaurant}", "{restaurant} se"),
    "and_limit": (", all {limit}", ", sab {limit}"),
    "cannot_find": ("I can't find {what} here that fits you.", "{what} aisa nahi mila jo aapke hisaab se ho."),
    "lead_options": ("Here are some options", "Yeh options hain"),
    # ---- what Genie went by, where the menus record nothing
    "basis": (
        " Menus here don't say which dishes are '{word}', so I went by the kind of kitchen.",
        " Menu mein yeh nahi likha ki kya '{word}' hai, isliye kitchen dekh kar chuna.",
    ),
    "basis_healthy": (
        " 'Healthy' is the kitchen's category; menus here don't list calories.",
        " 'Healthy' kitchen ki category hai; menu mein calories nahi likhi hoti.",
    ),
    "word_light": ("light", "halka"),
    "word_filling": ("filling", "pet bharne wala"),
    "word_comfort": ("comfort food", "ghar jaisa"),
    "word_healthy": ("healthy", "healthy"),
    # they named the cuisine or the restaurant as well: it stays, and nothing says which of its dishes are light
    "not_judged": (
        " Menus here don't say which of them are '{word}', so I can't tell you that part.",
        " Menu mein yeh nahi likha ki inme se kaunsa '{word}' hai, isliye yeh main nahi bata sakta.",
    ),
    "not_judged_word": (
        " Menus here don't say which dishes are '{word}', so I can't promise that part.",
        " Menu mein yeh nahi likha ki kaunsi dish '{word}' hai, isliye uska vaada nahi kar sakta.",
    ),
    "lead_beyond": ("Looking beyond {left} for {what}", "{left} ke alawa, {what}"),
    # ---- the recommendation and its reason
    "pick": (" I'd go for number {i}: {why}.", " Mera suggestion number {i}: {why}."),
    "but_rating": (" Number {i} is rated higher, though ({n}).", " Par number {i} ki rating zyada hai ({n})."),
    "but_price": (" Number {i} costs less, though (₹{n}).", " Par number {i} sasta hai (₹{n})."),
    "but_eta_minutes": (" Number {i} would be here {less} min sooner, though.", " Par number {i} {less} min pehle aa jayega."),
    "why_rating": ("the best rated of these ({n})", "inme sabse achhi rating ({n})"),
    "why_price": ("the cheapest", "sabse sasta"),
    "why_eta_minutes": ("the first to arrive (about {n} min)", "sabse pehle aane wala (lagbhag {n} min)"),
    "why_balance": (
        "rated {rating}, ₹{price} and about {eta} min, so good on all three",
        "rating {rating}, ₹{price} aur lagbhag {eta} min, yaani teeno mein theek",
    ),
    "ask_pick": (" Which one shall I add?", " Kaunsa add karun?"),
    "ask_pick_hint": (
        " Which one shall I add? Say its number, or 'cheaper', 'lighter' or 'something else'.",
        " Kaunsa add karun? Number bolo, ya 'sasta', 'halka' ya 'kuch aur'.",
    ),
    "ask_single": (
        " Say 1 to add it, or tell me what you'd rather have.",
        " Add karne ke liye 1 bolo, ya batao kya chahiye.",
    ),
    # ---- nothing better, nothing left
    "least_cheaper": ("₹{n} is already the lowest price I can find{what}.", "{what}₹{n} se sasta kuch nahi mila."),
    "least_faster": ("About {n} minutes is already the quickest I can find{what}.", "{what}lagbhag {n} minute se jaldi kuch nahi mila."),
    "least_less_spicy": ("Those are already the mildest I can find{what}.", "{what}unse kam teekha kuch nahi mila."),
    "least_better": ("{n} is already the highest rating I can find{what}.", "{what}{n} se upar ki rating kahin nahi mili."),
    "for_what": (" for {what}", "Aisi cheezon mein "),
    "if_not": (" If that's not a must, there's this", " Agar woh zaroori nahi, to yeh hai"),
    "still_there": (" The ones I showed still stand: say a number.", " Pehle wale options abhi bhi hain, number bolo."),
    "all_shown": ("Those were my picks{what}. Beyond that", "{what}mere suggestions yahi the. Uske alawa"),
    "all_better": ("Those were my {how} picks. Others{what}", "{how} mein mere suggestions yahi the. {what}baaki yeh hain"),
    "all_shown_end": (
        "I'm out of new ideas that fit you. Name a dish or a cuisine and I'll look for it.",
        "Aapke hisaab se ab kuch naya nahi bacha. Koi dish ya cuisine batao, main dekhta hoon.",
    ),
    "not_recorded_one": (
        "Menus here don't record '{word}', so I can't say. What I do know: ",
        "Menu mein '{word}' nahi likha hota, isliye nahi bata sakta. Jo pata hai: ",
    ),
    "not_recorded": (
        "Menus here don't record '{word}'. Going by what they do record: ",
        "Menu mein '{word}' nahi likha hota. Jo likha hai uske hisaab se: ",
    ),
    # ---- somebody else's allergy
    "ask_avoid_other": (
        "Just to be sure: should I avoid {terms} in this order, for the person you mentioned? "
        "If it's your own allergy, say \"it's mine\".",
        "Bas pakka karne ke liye: jinka aapne zikr kiya, unke liye kya main is order mein {terms} avoid karun? "
        "Agar allergy aapki apni hai to \"meri hai\" bolo.",
    ),
    "avoid_for_other": (
        "Okay, no {terms} in this order. I haven't saved it as an allergy of yours.",
        "Theek hai, is order mein {terms} nahi. Ise aapki allergy ke roop mein save nahi kiya.",
    ),
    "not_for_this": (
        "I understood that {terms} is a problem for somebody who isn't eating this, so I'm not leaving it out.",
        "Main samjha ki {terms} ki dikkat unhe hai jo yeh nahi kha rahe, isliye use hata nahi raha.",
    ),
    # ---- foods they don't want (a dislike, not an allergy)
    "left_out": (
        "Leaving out {foods} for this order. Menus list dish names, not ingredients, so I go by the names.",
        "Is order mein {foods} nahi dikhaunga. Menu mein sirf dish ke naam hote hain, ingredients nahi, isliye naam se dekh raha hoon.",
    ),
    "left_out_chat": (
        "Leaving out {foods} in this chat. Menus list dish names, not ingredients, so I go by the names.",
        "Is chat mein {foods} nahi dikhaunga. Menu mein sirf dish ke naam hote hain, ingredients nahi, isliye naam se dekh raha hoon.",
    ),
    "left_out_hidden": (
        "Menus here don't say which dishes have {foods}, so I can't filter by that or promise it. Please check with "
        "the restaurant.",
        "Menu mein nahi likha ki kis dish mein {foods} hai, isliye main na filter kar sakta hoon na vaada. Restaurant se "
        "pooch lena.",
    ),
    "back_in": (
        "You'd asked me to leave out {foods}; you're asking for it now, so I'm including it again.",
        "Aapne {foods} hatane ko kaha tha; ab aap maang rahe ho, isliye phir se dikha raha hoon.",
    ),
    "only_left_out": ("All I found for that shows {foods} in the name. Without it", "Jo mila sabke naam mein {foods} hai. Uske bina"),
    "only_left_out_none": (
        "All I found for that shows {foods} in the name, so I haven't added anything. What else would you like?",
        "Jo mila sabke naam mein {foods} hai, isliye kuch add nahi kiya. Aur kya chahiye?",
    ),
    "cart_shows": (
        "Your cart still has {items}. Say 'remove the {first}' if you want it out.",
        "Cart mein abhi bhi {items} hai. Hatana ho to 'remove the {first}' bolo.",
    ),
    "swap_choice": ("These are {how} than your {name}: {lines}. Which one?", "{name} se {how}: {lines}. Kaunsa?"),
    "swap_choice_none": (
        "Leaving out {foods}, I found nothing {how} at {place} to replace your {name}. Your cart is unchanged.",
        "{foods} chhod ke {place} mein {name} ki jagah kuch {how} nahi mila. Cart waisa hi hai.",
    ),
    "swap_choice_other": ("In place of your {name}: {lines}. Which one?", "{name} ki jagah: {lines}. Kaunsa?"),
    # ---- choosing from a list
    "which_option_again": (
        "I still need to know which one: {names}. A number is enough, or say 'none of them'.",
        "Bas yeh batao kaunsa: {names}. Sirf number bolo, ya 'inme se koi nahi'.",
    ),
    "which_option": ("Which one shall I add: {names}?", "Kaunsa add karun: {names}?"),
    "nothing_waiting": ("There's nothing waiting for a yes yet. ", "Abhi kisi haan ka intezaar nahi hai. "),
    "shall_i_add": ("Shall I add {what} from {where} (₹{price}) to your cart?", "{where} se {what} (₹{price}) cart mein daal doon?"),
    "shall_i_swap": (
        "Shall I put {what} from {where} (₹{price}) in place of what's in your cart?",
        "Cart mein jo hai uski jagah {where} se {what} (₹{price}) kar doon?",
    ),
    "undecided": (
        "you didn't sound sure, so I left it as it is.",
        "aap sure nahi lage, isliye waisa hi rehne diya.",
    ),
    "no_hurry": ("No hurry, nothing is added yet. ", "Koi jaldi nahi, abhi kuch add nahi kiya. "),
    "two_kitchens": (
        "{names} come from different restaurants, and one order comes from one restaurant. Which one shall I start with?",
        "{names} alag-alag restaurants se hain, aur ek order ek hi restaurant se aata hai. Pehle kaunsa daalun?",
    ),
    "back_to": ("Back to the earlier ones: {lines}.", "Pehle wale options phir se: {lines}."),
    "only_list": (
        "I have no earlier list that still applies. The current ones: {lines}. Which one shall I add?",
        "Pehle ki koi list ab lagu nahi hai. Abhi yeh hain: {lines}. Kaunsa add karun?",
    ),
    "which_list": (
        "Do you mean the very first ones ({first}) or the ones just before these ({last})?",
        "Sabse pehle wale ({first}) ya inse just pehle wale ({last})?",
    ),
    "gone_now": (
        " I checked again: {names} can't be ordered for you right now.",
        " Dobara check kiya: {names} abhi aapke liye order nahi ho sakta.",
    ),
    "price_was": (" {name} is ₹{now} now, not ₹{was}.", " {name} ab ₹{now} ka hai, pehle ₹{was} tha."),
    "options_stay": (" The options are still there: say a number.", " Options abhi bhi hain, number bolo."),
    "no_size": (
        "I don't see a {size} {dish} at {place}: the others there are {others}. Your cart is unchanged.",
        "{place} mein {size} {dish} nahi dikha, baaki yeh hain: {others}. Cart waisa hi hai.",
    ),
    "no_size_at_all": (
        "{place} has {dish} in just this one version, so I left it as it is.",
        "{place} mein {dish} bas isi tarah milta hai, isliye waisa hi rehne diya.",
    ),
    "size_regular": ("smaller", "chhota"),
    "size_large": ("larger", "bada"),
    "size_label": (
        "Menus give only the label '{size}', not how much is on the plate.",
        "Menu mein sirf '{size}' likha hota hai, plate mein kitna aayega yeh nahi.",
    ),
    # ---- an order that waits for a yes
    "unclear_praise": ("Good to hear, but I need a clear yes for this.", "Badhiya, par iske liye saaf 'haan' chahiye."),
    "unclear_mixed": ("That was both a yes and a no to me.", "Isme mujhe haan bhi laga aur nahi bhi."),
    "unclear_elsewhere": ("That isn't what I asked about, so I've done nothing.", "Maine yeh nahi poocha tha, isliye kuch nahi kiya."),
    "unclear_action": ("I need a clear yes for that.", "Iske liye mujhe saaf 'haan' chahiye."),
    "glad": ("Good to hear.", "Badhiya."),
    "not_changed": (
        "I'm not sure what you'd like to change, so I left it as it is.",
        "Samajh nahi aaya kya badalna hai, isliye kuch nahi badla.",
    ),
    # ---- questions about the options
    "cmp_price": ("Option {i}, {name}, is the cheapest at ₹{n}.", "Option {i}, {name}, sabse sasta hai: ₹{n}."),
    "cmp_eta_minutes": (
        "Option {i}, {name}, should arrive first, in about {n} min.",
        "Option {i}, {name}, sabse pehle aayega, lagbhag {n} min mein.",
    ),
    "cmp_rating": ("Option {i}, {name}, is rated highest: {n} out of 5.", "Option {i}, {name}, ki rating sabse achhi hai: 5 mein se {n}."),
    "cmp_mild": ("Option {i}, {name}, is the mildest: spice {n} out of 5.", "Option {i}, {name}, sabse kam teekha hai: 5 mein se {n}."),
    "cmp_spicy": ("Option {i}, {name}, is the spiciest: spice {n} out of 5.", "Option {i}, {name}, sabse teekha hai: 5 mein se {n}."),
    "cmp_tie": ("{names} are level on that: {n}.", "{names} isme barabar hain: {n}."),
    "cmp_rest": (" That compares with {rest}.", " Baaki: {rest}."),
    "cmp_of": ("{n} for option {i}", "option {i} {n}"),
    "cmp_pick": ("I'd go for option {i}, {name}: {why}.", "Mera suggestion option {i}, {name}: {why}."),
    "cmp_value": (
        "For the money I'd take option {i}, {name}: rated {rating} for ₹{price}.",
        "Paise ke hisaab se option {i}, {name}: ₹{price} mein rating {rating}.",
    ),
    "cmp_other_rating": (" Option {i} is rated higher ({n}), for ₹{price}.", " Option {i} ki rating zyada hai ({n}), ₹{price} mein."),
    "cmp_other_price": (" Option {i} costs less (₹{n}), rated {rating}.", " Option {i} sasta hai (₹{n}), rating {rating}."),
    "cmp_other_eta_minutes": (" Option {i} gets here {less} min sooner (about {n} min).", " Option {i} {less} min pehle aayega (lagbhag {n} min)."),
    "catch": ("With option {i}, {name}, you give up this:", "Option {i}, {name}, mein yeh kami hai:"),
    "catch_none": (
        "None that the menu shows: nothing here is cheaper, faster or rated higher than option {i}, {name}.",
        "Menu ke hisaab se koi nahi: option {i}, {name}, se sasta, jaldi ya behtar rating wala yahan kuch nahi.",
    ),
    "catch_alone": ("There is nothing here to compare it with. ", "Compare karne ke liye yahan aur kuch nahi hai. "),
    "catch_still": (" What speaks for it: it's {why}.", " Iske haq mein: yeh {why} hai."),
    "cmp_line": (
        "{i}) {name}: ₹{price}, rated {rating}, spice {spice} out of 5, about {eta} min.",
        "{i}) {name}: ₹{price}, rating {rating}, teekhapan 5 mein se {spice}, lagbhag {eta} min.",
    ),
    "say_number": (" Say {i} and I'll add it.", " Chahiye to {i} bolo."),
    "why_one": (
        "You asked for {what}, and {name} fits: {facts}.",
        "Aapne {what} maanga tha, aur {name} usme aata hai: {facts}.",
    ),
    # what Genie made of a message is never put into the person's mouth
    "why_one_read": (
        "I took your message as {what}, and {name} fits that: {facts}.",
        "Aapki baat se mujhe laga {what} chahiye, aur {name} usme aata hai: {facts}.",
    ),
    "why_one_open": ("{name} fits your diet: {facts}.", "{name} aapki diet ke hisaab se hai: {facts}."),
    "option_name": ("option {i}, {name},", "option {i}, {name},"),
    "facts_rated": ("₹{price}, rated {rating}, spice {spice} out of 5, about {eta} min",
              "₹{price}, rating {rating}, teekhapan 5 mein se {spice}, lagbhag {eta} min"),
    "facts_unrated": ("₹{price}, spice {spice} out of 5, about {eta} min",
                      "₹{price}, teekhapan 5 mein se {spice}, lagbhag {eta} min"),
    "why_instead": (
        "What you asked for isn't available to you here, and {name} is one of the nearest I found: {facts}.",
        "Jo aapne maanga woh yahan nahi mila, aur {name} usse sabse milta-julta hai: {facts}.",
    ),
    "why_kitchen": (
        " It comes from a {kitchen} kitchen, which is what I went by for '{word}'.",
        " Yeh {kitchen} kitchen se hai, '{word}' ke liye maine wahi dekha.",
    ),
    "why_lead": (" It's {why}.", " Yeh {why} hai."),
    "why_all": (
        "I looked for {what} that fits what you told me, compared rating, price and delivery time, and kept the dishes "
        "different so that you have a choice.",
        "Aapne jo bataya uske hisaab se maine {what} dhoondha, phir rating, price aur time dekha, aur alag-alag dishes "
        "rakhi taaki choice rahe.",
    ),
    # ---- the request in a few words
    "what_any": ("dishes", "kuch"),
    "what_spicy": ("something spicy", "kuch teekha"),
    "what_mild": ("something mild", "kuch kam teekha"),
    "what_light": ("something light", "kuch halka"),
    "what_filling": ("something filling", "kuch pet bharne wala"),
    "what_comfort": ("comfort food", "kuch ghar jaisa"),
    "what_healthy": ("something healthy", "kuch healthy"),
    "what_sweet": ("something sweet", "kuch meetha"),
    "what_cheap": ("something cheap", "kuch sasta"),
    "what_quick": ("something quick", "kuch jaldi aane wala"),
    "what_top_rated": ("the best rated food", "sabse achhi rating wala khana"),
    "what_hidden_gem": ("something underrated", "kuch underrated"),
    "what_different": ("something different", "kuch alag"),
    "what_surprise": ("my choice", "meri pasand ka kuch"),
    "what_kitchen": ("{food}", "{food}"),
    "what_within": ("within {n} minutes", "{n} minute ke andar"),
    # ---- the person's own earlier orders (app/genie/again.py): only counts and names from their orders
    "usual_is": (
        "Your usual is {what} from {where}: {times} of your last {of} delivered orders.",
        "Aapka usual hai {where} se {what}: pichle {of} delivered orders mein se {times}.",
    ),
    "usual_dish_is": (
        "You vary your orders, but {what} is in {times} of your last {of} delivered ones, most often from {where}.",
        "Aapke orders alag-alag hote hain, par {what} pichle {of} mein se {times} mein hai, zyada tar {where} se.",
    ),
    "usual_none": (
        "I see {orders} delivered so far and nothing you order often enough to call it your usual (I'd want to see it "
        "{often} times).",
        "Abhi tak {orders} deliver hue hain, aur kuch bhi itni baar nahi mangwaya ki usual keh sakun ({often} baar chahiye).",
    ),
    "orders_none": ("no orders", "koi order nahi"),
    "orders_one": ("one order", "ek order"),
    "orders_some": ("{n} orders", "{n} orders"),
    "last_was": ("Your last order was {what} from {where}, {when}.", "Aapka pichla order: {where} se {what}, {when}."),
    "last_under_way": (
        "It hasn't been delivered yet: {status}. Say 'track my order' to follow it.",
        "Woh abhi deliver nahi hua: {status}. 'Track my order' bolo to dekh sakte ho.",
    ),
    "when_today": ("today", "aaj"),
    "when_yesterday": ("yesterday", "kal"),
    "when_on": ("on {day}", "{day} ko"),
    "which_usual": (
        "Two or more of your orders come up equally often, {times} times each: {lines}. Which one do you mean?",
        "Aapke yeh orders barabar baar aaye hain, {times} baar: {lines}. Kaunsa wala?",
    ),
    "past_line": ("{i}) {what} from {where}", "{i}) {where} se {what}"),
    "no_past": (
        "You haven't ordered with Twiggy yet, so I don't know your usual. To start with",
        "Aapne abhi tak Twiggy se order nahi kiya, isliye aapka usual mujhe nahi pata. Shuru ke liye",
    ),
    "no_past_new": (
        "You haven't ordered with Twiggy yet, so all of this is new",
        "Aapne abhi tak Twiggy se order nahi kiya, to sab kuch naya hai",
    ),
    "only_cancelled": (
        "The orders I can see were all cancelled, so there is nothing to repeat. Instead",
        "Jo orders dikh rahe hain woh sab cancel hue the, to repeat karne ko kuch nahi. Uski jagah",
    ),
    "no_past_place": (
        "I don't see an order from {where} among your recent ones. What they have for you",
        "Aapke recent orders mein {where} se kuch nahi dikha. Unke yahan aapke liye",
    ),
    "past_gone": ("I can't order {names} for you now. {why}", "{names} abhi order nahi ho sakta. {why}"),
    "past_gone_limit": ("It's over the limits you set.", "Yeh aapki limit se bahar hai."),
    "past_left_out": ("Without {names}, as you asked.", "{names} ke bina, jaisa aapne kaha."),
    "past_not_in_it": ("There was no {names} in it anyway.", "Usme {names} tha hi nahi."),
    "past_all_off": (
        "Without that, nothing of this order is left. What would you like instead?",
        "Uske bina is order mein kuch nahi bachta. Uski jagah kya chahiye?",
    ),
    "past_too_many": (
        "I can add at most {most} of one dish. How many {names} would you like?",
        "Ek dish ke zyada se zyada {most} daal sakta hoon. {names} kitne chahiye?",
    ),
    "add_these": ("Then {what} (₹{price}). Shall I add that to your cart?", "Toh {what} (₹{price}). Cart mein daal doon?"),
    "past_near": ("The closest I found", "Sabse milta-julta"),
    "past_rest": ("Shall I add the rest, {what} (₹{price}), to your cart?", "Baaki, {what} (₹{price}), cart mein daal doon?"),
    "past_same_price": ("Prices are the same as then.", "Daam wahi hain."),
    "past_in_cart": (
        "Your cart already has {have}. Shall I add {what} on top?",
        "Cart mein pehle se {have} hai. Uske upar {what} bhi daal doon?",
    ),
    "past_similar": ("In the direction of your {which} ({what})", "Aapke {which} ({what}) jaisa"),
    "word_usual": ("usual", "usual"),
    "word_last": ("last order", "pichle order"),
    "past_new": (
        "None of these dishes are in your recent orders",
        "Inme se koi dish aapke recent orders mein nahi hai",
    ),
    # why these: one sentence, and only if the orders say so
    "mine_kitchen": (
        " You've had {food} in {times} of your last {of} delivered orders, so number {i} goes that way.",
        " Pichle {of} mein se {times} orders {food} ke the, isliye number {i} usi taraf ka hai.",
    ),
    "mine_change": (
        " Your orders are mostly {food}, so these go another way.",
        " Aap zyada tar {food} mangwate ho, isliye yeh usse alag hain.",
    ),
    "mine_spend": (
        " You usually spend around ₹{n}, and these stay within that.",
        " Aap aam taur par ₹{n} ke aas-paas kharch karte ho, yeh sab usi mein hain.",
    ),
    "hour_breakfast": (
        " It's breakfast time, so I started with kitchens that suit it; menus don't say which dishes are for breakfast.",
        " Nashte ka time hai, isliye waise kitchens pehle rakhe; menu mein nahi likha ki kya nashte ka hai.",
    ),
    "hour_snack": (" It's snack time, so street food comes first.", " Shaam ke snack ka time hai, isliye street food pehle."),
    # the weather: what was looked up, then what the person said themselves
    "sky_rain": (
        " It looks rainy in {city} right now, so I started with {food}.",
        " {city} mein abhi baarish jaisa mausam hai, isliye {food} se shuru kiya.",
    ),
    "sky_hot": (
        " It feels like {n}°C in {city} right now, so I started with a mild dish.",
        " {city} mein abhi {n}°C jaisi garmi hai, isliye kam teekhi dish se shuru kiya.",
    ),
    "sky_cool": (
        " It feels like {n}°C in {city} right now, so I started with {food}.",
        " {city} mein abhi {n}°C jaisi thand hai, isliye {food} se shuru kiya.",
    ),
    "sky_rain_told": (" For the rain I started with {food}.", " Baarish ke liye {food} se shuru kiya."),
    "sky_hot_told": (" For the heat I started with a mild dish.", " Garmi hai, isliye kam teekhi dish se shuru kiya."),
    "sky_cool_told": (" For the cold I started with {food}.", " Thand hai, isliye {food} se shuru kiya."),
    "sky_plain": (
        " It feels like {n}°C in {city} right now; the weather didn't change this order.",
        " {city} mein abhi {n}°C jaisa hai; mausam ki wajah se kuch nahi badla.",
    ),
    "sky_unknown": (
        " I can't see the weather right now, so it isn't part of this.",
        " Mausam abhi pata nahi chal raha, isliye usko nahi dekha.",
    ),
    # ---- the rest
    "you_are_welcome": ("Any time.", "Koi baat nahi."),
    "welcome_options": (" Say a number if one of them sounds good.", " Koi pasand aaye to number bolo."),
    "which_place": ("Which restaurant do you mean: {names}?", "Kaunsa restaurant: {names}?"),
    "no_match_nearby": (
        "{summary} I haven't added anything. The nearest I can suggest, from {kitchens} kitchens: {lines}. Say a number, "
        "or tell me what you'd like instead.",
        "{summary} Maine kuch add nahi kiya. Sabse milta-julta, {kitchens} kitchens se: {lines}. Number bolo, ya kuch "
        "aur batao.",
    ),
    # nothing in the city is like it, so what is offered is not called similar
    "no_match_else": (
        "{summary} I haven't added anything, and nothing else here comes close. If another kind of food would do: "
        "{lines}. Say a number, or tell me what you'd like instead.",
        "{summary} Maine kuch add nahi kiya, aur yahan uske jaisa kuch aur bhi nahi hai. Kuch aur chalega to yeh hain: "
        "{lines}. Number bolo, ya kuch aur batao.",
    ),
    # the note above a reply that says the rest: why, and that nothing was added
    "nothing_added": ("No match for {dish}.", "{dish}: kuch nahi mila."),
}  # fmt: skip
