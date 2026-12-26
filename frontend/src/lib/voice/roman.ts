/**
 * Hindi in Latin letters, the way people type it. Browsers write Hindi speech in Devanagari. Genie's own rules, the ones
 * for allergies and for yes and no among them, read Hinglish. So what was heard is put into the box as Hinglish, where
 * the person sees it and can correct it.
 *
 * Common words, above all foods that people react to, come from a list: their spelling is the one the server knows
 * (backend/tests/test_spoken_hindi.py). Everything else is spelled by sound. The server reads typed Hindi with the same
 * tables (backend/app/genie/hindi.py); backend/tests/test_hindi_script.py compares them.
 */
const WORDS: Record<string, string> = {
  // Allergies and diets
  एलर्जी: "allergy", एलर्जिक: "allergic", अलर्जी: "allergy", ऐलर्जी: "allergy",
  मूंगफली: "moongphali", मूँगफली: "moongphali", मुंगफली: "moongphali", पीनट: "peanut", पीनट्स: "peanuts",
  दूध: "doodh", डेयरी: "dairy", लैक्टोज: "lactose", दही: "dahi", मक्खन: "makhan", चीज: "cheese", चीज़: "cheese",
  अंडा: "anda", अंडे: "ande", अण्डा: "anda", अण्डे: "ande", एग: "egg", एग्स: "eggs",
  गेहूं: "gehu", गेहूँ: "gehu", मैदा: "maida", ग्लूटेन: "gluten",
  सोया: "soya", सोय: "soy", काजू: "kaju", बादाम: "badam", अखरोट: "akhrot", पिस्ता: "pista", नट्स: "nuts", नट: "nut",
  झींगा: "jhinga", झींगे: "jhinga", मछली: "machhli", फिश: "fish", प्रॉन: "prawn", प्रॉन्स: "prawns",
  शाकाहारी: "shakahari", वेज: "veg", नॉनवेज: "non-veg", नॉन: "non", वेजिटेरियन: "vegetarian", जैन: "jain",
  प्याज: "pyaz", प्याज़: "pyaz", लहसुन: "lahsun",
  // Yes, no, how many
  हां: "haan", हाँ: "haan", जी: "ji", नहीं: "nahi", नही: "nahi", ना: "na", मत: "mat", ठीक: "theek", ओके: "ok", यस: "yes", नो: "no",
  एक: "ek", दो: "do", तीन: "teen", चार: "char", पांच: "paanch", पाँच: "paanch", छह: "chhe", छः: "chhe", छे: "chhe", सात: "saat", आठ: "aath", नौ: "nau", दस: "das",
  // Ordering
  मुझे: "mujhe", मेरा: "mera", मेरी: "meri", मेरे: "mere", मैं: "main", हम: "hum", हमें: "humein", है: "hai", हैं: "hain", हूं: "hoon", हूँ: "hoon",
  में: "mein", का: "ka", की: "ki", के: "ke", को: "ko", से: "se", और: "aur", या: "ya", भी: "bhi", तो: "to", कि: "ki", पर: "par", साथ: "saath",
  चाहिए: "chahiye", चाहिये: "chahiye", कुछ: "kuch", कम: "kam", ज्यादा: "zyada", ज़्यादा: "zyada", अच्छा: "accha", सस्ता: "sasta", सबसे: "sabse",
  तीखा: "teekha", तीखी: "teekhi", मीठा: "meetha", मीठी: "meethi", खाना: "khana", खाने: "khane", भूख: "bhookh", रुपये: "rupaye", रुपए: "rupaye", रूपये: "rupaye",
  ऑर्डर: "order", आर्डर: "order", कार्ट: "cart", कैंसल: "cancel", ट्रैक: "track", मेन्यू: "menu", रेस्टोरेंट: "restaurant", मिनट: "minute", बजट: "budget", प्लीज: "please", प्लीज़: "please",
  डिलीवरी: "delivery", स्पाइसी: "spicy", लार्ज: "large", रेगुलर: "regular", स्पेशल: "special", कॉम्बो: "combo", सेम: "same", लास्ट: "last",
  // Around an allergy
  प्रॉब्लम: "problem", प्रोब्लम: "problem", सूट: "suit", रहने: "rehne", लिए: "liye", लिये: "liye", वाला: "wala", वाली: "wali", वाले: "wale", बहन: "behen", इसमें: "ismein", उसमें: "usmein", बचपन: "bachpan", रिएक्शन: "reaction",
  // Dishes with an English or a settled spelling
  चिकन: "chicken", मटन: "mutton", बर्गर: "burger", पिज्जा: "pizza", पिज़्ज़ा: "pizza", सैंडविच: "sandwich", नूडल्स: "noodles", फ्राइड: "fried", राइस: "rice", केक: "cake",
  चॉकलेट: "chocolate", ब्राउनी: "brownie", थाली: "thali", छोले: "chole", भटूरे: "bhature", भटूरा: "bhatura", पाव: "pav", पूरी: "puri", रोटी: "roti", नान: "naan",
  चाय: "chai", कॉफी: "coffee", कॉफ़ी: "coffee", आइसक्रीम: "ice cream", डेजर्ट: "dessert", चाइनीज: "chinese", चाइनीज़: "chinese", बिरयानी: "biryani", टिक्का: "tikka", मसाला: "masala",
};

const CONSONANTS: Record<string, string> = {
  क: "k", ख: "kh", ग: "g", घ: "gh", ङ: "n", च: "ch", छ: "chh", ज: "j", झ: "jh", ञ: "n", ट: "t", ठ: "th", ड: "d", ढ: "dh", ण: "n", त: "t", थ: "th", द: "d", ध: "dh", न: "n",
  प: "p", फ: "ph", ब: "b", भ: "bh", म: "m", य: "y", र: "r", ल: "l", ळ: "l", व: "v", श: "sh", ष: "sh", स: "s", ह: "h",
  क़: "q", ख़: "kh", ग़: "g", ज़: "z", ड़: "d", ढ़: "dh", फ़: "f",
};
const VOWELS: Record<string, string> = {
  अ: "a", आ: "aa", इ: "i", ई: "ee", उ: "u", ऊ: "oo", ऋ: "ri", ए: "e", ऐ: "ai", ऑ: "o", ओ: "o", औ: "au",
  "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ॉ": "o", "ॅ": "e", "ो": "o", "ौ": "au",
};
const NUKTA = "़", VIRAMA = "्";

interface Sound {
  consonant: string;
  /** Null: the unwritten "a", which is often silent. */
  vowel: string | null;
  nasal: boolean;
}

function bySound(word: string): string {
  const sounds: Sound[] = [];
  const letters = Array.from(word);
  for (let i = 0; i < letters.length; i++) {
    let letter = letters[i]!;
    if (letters[i + 1] === NUKTA) letter += letters[++i]!;
    const last = sounds.at(-1);
    const [consonant, vowel] = [CONSONANTS[letter], VOWELS[letter]];
    if (consonant) sounds.push({ consonant, vowel: null, nasal: false });
    else if (letter === VIRAMA && last) last.vowel = "";
    else if ("ंँ".includes(letter) && last) last.nasal = true;
    else if (vowel) {
      if (last && last.vowel === null && /\p{M}/u.test(letter)) last.vowel = vowel;
      else sounds.push({ consonant: "", vowel, nasal: false });
    }
  }
  // The unwritten "a" is silent at the end of a word, and between two spoken vowels: na-ma-keen is namkeen.
  for (let i = sounds.length - 1; i > 0; i--) {
    const [before, sound, after] = [sounds[i - 1]!, sounds[i]!, sounds[i + 1]];
    if (sound.vowel !== null || sound.nasal) continue;
    if (!after || (before.vowel !== "" && after.consonant && after.vowel)) sound.vowel = "";
  }
  return sounds
    .map(({ consonant, vowel, nasal }, i) => {
      const sound = vowel === "aa" ? "a" : i === sounds.length - 1 && vowel === "ee" ? "i" : (vowel ?? "a");
      return consonant + sound + (nasal ? "n" : "");
    })
    .join("");
}

/** The letters with a dot below exist in one piece and in two. */
const whole = (text: string) => text.normalize("NFC");
const known = new Map(Object.entries(WORDS).map(([hindi, latin]) => [whole(hindi), latin]));

export const roman = (text: string): string =>
  whole(text)
    .replace(/[०-९]/g, (n) => String(n.charCodeAt(0) - 0x966))
    .replace(/।/g, ".")
    .replace(/[ऀ-ॣॲ-ॿ]+/g, (word) => known.get(word) ?? bySound(word));
