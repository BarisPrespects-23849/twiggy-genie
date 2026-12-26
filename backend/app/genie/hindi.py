"""Hindi script in Latin letters, the way people type it: "मुझे मूंगफली से एलर्जी है" → "mujhe moongphali se
allergy hai". Genie's own rules, the ones for allergies and for yes and no among them, read English and
Hinglish. A message in Devanagari is read to them in this spelling, so there is one set of rules. The model
still gets the message as it was written.

The web app does the same for speech (frontend/src/lib/voice/roman.ts), because there the person sees the
words before they are sent. Both use these tables; tests/test_hindi_script.py fails if they differ.
"""

import re
import unicodedata

# Common words, above all foods people react to, in the spelling the rules know. The rest is spelled by sound.
WORDS = {
    "एलर्जी": "allergy", "एलर्जिक": "allergic", "अलर्जी": "allergy", "ऐलर्जी": "allergy",
    "मूंगफली": "moongphali", "मूँगफली": "moongphali", "मुंगफली": "moongphali", "पीनट": "peanut",
    "पीनट्स": "peanuts", "दूध": "doodh", "डेयरी": "dairy", "लैक्टोज": "lactose", "दही": "dahi",
    "मक्खन": "makhan", "चीज": "cheese", "चीज़": "cheese", "अंडा": "anda", "अंडे": "ande", "अण्डा": "anda",
    "अण्डे": "ande", "एग": "egg", "एग्स": "eggs", "गेहूं": "gehu", "गेहूँ": "gehu", "मैदा": "maida",
    "ग्लूटेन": "gluten", "सोया": "soya", "सोय": "soy", "काजू": "kaju", "बादाम": "badam", "अखरोट": "akhrot",
    "पिस्ता": "pista", "नट्स": "nuts", "नट": "nut", "झींगा": "jhinga", "झींगे": "jhinga",
    "मछली": "machhli", "फिश": "fish", "प्रॉन": "prawn", "प्रॉन्स": "prawns", "शाकाहारी": "shakahari",
    "वेज": "veg", "नॉनवेज": "non-veg", "नॉन": "non", "वेजिटेरियन": "vegetarian", "जैन": "jain",
    "प्याज": "pyaz", "प्याज़": "pyaz", "लहसुन": "lahsun", "हां": "haan", "हाँ": "haan", "जी": "ji",
    "नहीं": "nahi", "नही": "nahi", "ना": "na", "मत": "mat", "ठीक": "theek", "ओके": "ok", "यस": "yes",
    "नो": "no", "एक": "ek", "दो": "do", "तीन": "teen", "चार": "char", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhe", "छः": "chhe", "छे": "chhe", "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das",
    "मुझे": "mujhe", "मेरा": "mera", "मेरी": "meri", "मेरे": "mere", "मैं": "main", "हम": "hum",
    "हमें": "humein", "है": "hai", "हैं": "hain", "हूं": "hoon", "हूँ": "hoon", "में": "mein", "का": "ka",
    "की": "ki", "के": "ke", "को": "ko", "से": "se", "और": "aur", "या": "ya", "भी": "bhi", "तो": "to",
    "कि": "ki", "पर": "par", "साथ": "saath", "चाहिए": "chahiye", "चाहिये": "chahiye", "कुछ": "kuch",
    "कम": "kam", "ज्यादा": "zyada", "ज़्यादा": "zyada", "अच्छा": "accha", "सस्ता": "sasta",
    "सबसे": "sabse", "तीखा": "teekha", "तीखी": "teekhi", "मीठा": "meetha", "मीठी": "meethi",
    "खाना": "khana", "खाने": "khane", "भूख": "bhookh", "रुपये": "rupaye", "रुपए": "rupaye",
    "रूपये": "rupaye", "ऑर्डर": "order", "आर्डर": "order", "कार्ट": "cart", "कैंसल": "cancel",
    "ट्रैक": "track", "मेन्यू": "menu", "रेस्टोरेंट": "restaurant", "मिनट": "minute", "बजट": "budget",
    "प्लीज": "please", "प्लीज़": "please", "डिलीवरी": "delivery", "स्पाइसी": "spicy", "लार्ज": "large",
    "रेगुलर": "regular", "स्पेशल": "special", "कॉम्बो": "combo", "सेम": "same", "लास्ट": "last",
    "चिकन": "chicken", "मटन": "mutton", "बर्गर": "burger", "पिज्जा": "pizza", "पिज़्ज़ा": "pizza",
    "सैंडविच": "sandwich", "नूडल्स": "noodles", "फ्राइड": "fried", "राइस": "rice", "केक": "cake",
    "चॉकलेट": "chocolate", "ब्राउनी": "brownie", "थाली": "thali", "छोले": "chole", "भटूरे": "bhature",
    "भटूरा": "bhatura", "पाव": "pav", "पूरी": "puri", "रोटी": "roti", "नान": "naan", "चाय": "chai",
    "कॉफी": "coffee", "कॉफ़ी": "coffee", "आइसक्रीम": "ice cream", "डेजर्ट": "dessert", "चाइनीज": "chinese",
    "चाइनीज़": "chinese", "बिरयानी": "biryani", "टिक्का": "tikka", "मसाला": "masala",
    "प्रॉब्लम": "problem", "प्रोब्लम": "problem", "सूट": "suit", "रहने": "rehne", "लिए": "liye", "लिये": "liye",
    "वाला": "wala", "वाली": "wali", "वाले": "wale", "बहन": "behen", "इसमें": "ismein", "उसमें": "usmein",
    "बचपन": "bachpan", "रिएक्शन": "reaction",
}  # fmt: skip
CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
    "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh",
    "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l",
    "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z",
    "ड़": "d", "ढ़": "dh", "फ़": "f",
}  # fmt: skip
VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
    "ऑ": "o", "ओ": "o", "औ": "au", "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ॉ": "o", "ॅ": "e", "ो": "o", "ौ": "au",
}  # fmt: skip
_NUKTA, _VIRAMA, _NASAL = "\u093c", "\u094d", "\u0902\u0901"
_SCRIPT = re.compile(r"[\u0900-\u0963\u0972-\u097f]+")


def _whole(text: str) -> str:
    """The letters with a dot below exist in one piece and in two."""
    return unicodedata.normalize("NFC", text)


_KNOWN = {_whole(hindi): latin for hindi, latin in WORDS.items()}


def _by_sound(word: str) -> str:
    sounds: list[list] = []  # [consonant, vowel, nasal]; None is the unwritten "a", which is often silent
    i = 0
    while i < len(word):
        letter = word[i]
        if word[i + 1 : i + 2] == _NUKTA:
            letter += _NUKTA
        i += len(letter)
        consonant, vowel = CONSONANTS.get(letter), VOWELS.get(letter)
        if consonant:
            sounds.append([consonant, None, False])
        elif letter == _VIRAMA and sounds:
            sounds[-1][1] = ""
        elif letter in _NASAL and sounds:
            sounds[-1][2] = True
        elif vowel and sounds and sounds[-1][1] is None and unicodedata.category(letter)[0] == "M":
            sounds[-1][1] = vowel
        elif vowel:
            sounds.append(["", vowel, False])
    # The unwritten "a" is silent at the end of a word, and between two spoken vowels: na-ma-keen is namkeen.
    for n in range(len(sounds) - 1, 0, -1):
        after = sounds[n + 1] if n + 1 < len(sounds) else None
        silent = after is None or (sounds[n - 1][1] != "" and after[0] and after[1])
        if silent and sounds[n][1] is None and not sounds[n][2]:
            sounds[n][1] = ""
    out = ""
    for n, (consonant, vowel, nasal) in enumerate(sounds):
        sound = "a" if vowel in ("aa", None) else "i" if vowel == "ee" and n == len(sounds) - 1 else vowel
        out += consonant + sound + ("n" if nasal else "")
    return out


def latin(text: str) -> str:
    """The same text if there is no Devanagari in it."""
    if not _SCRIPT.search(text) and "\u0964" not in text:
        return text
    text = re.sub(r"[\u0966-\u096f]", lambda m: str(ord(m.group(0)) - 0x966), _whole(text))
    text = text.replace("\u0964", ".")
    return _SCRIPT.sub(lambda m: _KNOWN.get(m.group(0)) or _by_sound(m.group(0)), text)
