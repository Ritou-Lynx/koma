const ROMAJI_TABLE: Array<[string, string]> = [
  ["kya", "きゃ"], ["kyu", "きゅ"], ["kyo", "きょ"],
  ["sha", "しゃ"], ["shu", "しゅ"], ["sho", "しょ"],
  ["sya", "しゃ"], ["syu", "しゅ"], ["syo", "しょ"],
  ["cha", "ちゃ"], ["chu", "ちゅ"], ["cho", "ちょ"],
  ["tya", "ちゃ"], ["tyu", "ちゅ"], ["tyo", "ちょ"],
  ["cya", "ちゃ"], ["cyu", "ちゅ"], ["cyo", "ちょ"],
  ["nya", "にゃ"], ["nyu", "にゅ"], ["nyo", "にょ"],
  ["hya", "ひゃ"], ["hyu", "ひゅ"], ["hyo", "ひょ"],
  ["mya", "みゃ"], ["myu", "みゅ"], ["myo", "みょ"],
  ["rya", "りゃ"], ["ryu", "りゅ"], ["ryo", "りょ"],
  ["gya", "ぎゃ"], ["gyu", "ぎゅ"], ["gyo", "ぎょ"],
  ["ja", "じゃ"], ["ju", "じゅ"], ["jo", "じょ"],
  ["jya", "じゃ"], ["jyu", "じゅ"], ["jyo", "じょ"],
  ["zya", "じゃ"], ["zyu", "じゅ"], ["zyo", "じょ"],
  ["dya", "ぢゃ"], ["dyu", "ぢゅ"], ["dyo", "ぢょ"],
  ["bya", "びゃ"], ["byu", "びゅ"], ["byo", "びょ"],
  ["pya", "ぴゃ"], ["pyu", "ぴゅ"], ["pyo", "ぴょ"],
  ["fa", "ふぁ"], ["fi", "ふぃ"], ["fe", "ふぇ"], ["fo", "ふぉ"],
  ["va", "ゔぁ"], ["vi", "ゔぃ"], ["vu", "ゔ"], ["ve", "ゔぇ"], ["vo", "ゔぉ"],
  ["she", "しぇ"], ["che", "ちぇ"], ["je", "じぇ"],
  ["wi", "うぃ"], ["we", "うぇ"], ["wo", "を"],
  ["tsu", "つ"], ["shi", "し"], ["chi", "ち"], ["fu", "ふ"],
  ["ka", "か"], ["ki", "き"], ["ku", "く"], ["ke", "け"], ["ko", "こ"],
  ["sa", "さ"], ["si", "し"], ["su", "す"], ["se", "せ"], ["so", "そ"],
  ["ta", "た"], ["ti", "ち"], ["tu", "つ"], ["te", "て"], ["to", "と"],
  ["na", "な"], ["ni", "に"], ["nu", "ぬ"], ["ne", "ね"], ["no", "の"],
  ["ha", "は"], ["hi", "ひ"], ["hu", "ふ"], ["he", "へ"], ["ho", "ほ"],
  ["ma", "ま"], ["mi", "み"], ["mu", "む"], ["me", "め"], ["mo", "も"],
  ["ya", "や"], ["yu", "ゆ"], ["yo", "よ"],
  ["ra", "ら"], ["ri", "り"], ["ru", "る"], ["re", "れ"], ["ro", "ろ"],
  ["wa", "わ"], ["nn", "ん"],
  ["ga", "が"], ["gi", "ぎ"], ["gu", "ぐ"], ["ge", "げ"], ["go", "ご"],
  ["za", "ざ"], ["zi", "じ"], ["ji", "じ"], ["zu", "ず"], ["ze", "ぜ"], ["zo", "ぞ"],
  ["da", "だ"], ["di", "ぢ"], ["du", "づ"], ["de", "で"], ["do", "ど"],
  ["ba", "ば"], ["bi", "び"], ["bu", "ぶ"], ["be", "べ"], ["bo", "ぼ"],
  ["pa", "ぱ"], ["pi", "ぴ"], ["pu", "ぷ"], ["pe", "ぺ"], ["po", "ぽ"],
  ["a", "あ"], ["i", "い"], ["u", "う"], ["e", "え"], ["o", "お"],
];

const HIRA_TO_ROMAJI_DIGRAPHS: Record<string, string> = {
  きゃ: "kya", きゅ: "kyu", きょ: "kyo",
  しゃ: "sha", しゅ: "shu", しょ: "sho",
  ちゃ: "cha", ちゅ: "chu", ちょ: "cho",
  にゃ: "nya", にゅ: "nyu", にょ: "nyo",
  ひゃ: "hya", ひゅ: "hyu", ひょ: "hyo",
  みゃ: "mya", みゅ: "myu", みょ: "myo",
  りゃ: "rya", りゅ: "ryu", りょ: "ryo",
  ぎゃ: "gya", ぎゅ: "gyu", ぎょ: "gyo",
  じゃ: "ja", じゅ: "ju", じょ: "jo",
  ぢゃ: "ja", ぢゅ: "ju", ぢょ: "jo",
  びゃ: "bya", びゅ: "byu", びょ: "byo",
  ぴゃ: "pya", ぴゅ: "pyu", ぴょ: "pyo",
  ふぁ: "fa", ふぃ: "fi", ふぇ: "fe", ふぉ: "fo",
};

const HIRA_TO_ROMAJI_MONO: Record<string, string> = {
  あ: "a", い: "i", う: "u", え: "e", お: "o",
  か: "ka", き: "ki", く: "ku", け: "ke", こ: "ko",
  さ: "sa", し: "shi", す: "su", せ: "se", そ: "so",
  た: "ta", ち: "chi", つ: "tsu", て: "te", と: "to",
  な: "na", に: "ni", ぬ: "nu", ね: "ne", の: "no",
  は: "ha", ひ: "hi", ふ: "fu", へ: "he", ほ: "ho",
  ま: "ma", み: "mi", む: "mu", め: "me", も: "mo",
  や: "ya", ゆ: "yu", よ: "yo",
  ら: "ra", り: "ri", る: "ru", れ: "re", ろ: "ro",
  わ: "wa", を: "o", ん: "n",
  が: "ga", ぎ: "gi", ぐ: "gu", げ: "ge", ご: "go",
  ざ: "za", じ: "ji", ず: "zu", ぜ: "ze", ぞ: "zo",
  だ: "da", ぢ: "ji", づ: "zu", で: "de", ど: "do",
  ば: "ba", び: "bi", ぶ: "bu", べ: "be", ぼ: "bo",
  ぱ: "pa", ぴ: "pi", ぷ: "pu", ぺ: "pe", ぽ: "po",
  ゔ: "vu", ぁ: "a", ぃ: "i", ぅ: "u", ぇ: "e", ぉ: "o",
};

export type JaHitMode = "romaji" | "kana" | "kanji_romaji";
export type GradeVerdict = "exact" | "close" | "wrong";

export function katakanaToHiragana(str: string): string {
  return str
    .replace(/ヴ/g, "ゔ")
    .replace(/[\u30a1-\u30f6]/g, (ch) =>
      String.fromCharCode(ch.charCodeAt(0) - 0x60),
    );
}

export function hasKanjiText(str: string): boolean {
  return /[\u4e00-\u9fff\u3400-\u4dbf々]/.test(str);
}

export function hiraganaToRomaji(text: string): string {
  const hira = katakanaToHiragana(text.trim());
  if (!hira) return "";
  let out = "";
  let i = 0;
  let sokuon = false;

  while (i < hira.length) {
    const ch = hira[i];
    if (ch === "っ") {
      sokuon = true;
      i += 1;
      continue;
    }
    if (ch === "ー") {
      const lastVowel = out[out.length - 1];
      if (lastVowel && "aiueo".includes(lastVowel)) {
        out += lastVowel;
      }
      i += 1;
      continue;
    }
    const pair = hira.slice(i, i + 2);
    if (pair.length === 2 && HIRA_TO_ROMAJI_DIGRAPHS[pair]) {
      const seg = HIRA_TO_ROMAJI_DIGRAPHS[pair];
      out += sokuon ? seg[0] + seg : seg;
      sokuon = false;
      i += 2;
      continue;
    }
    const mono = HIRA_TO_ROMAJI_MONO[ch];
    if (mono) {
      out += sokuon ? mono[0] + mono : mono;
      sokuon = false;
      i += 1;
      continue;
    }
    sokuon = false;
    out += ch;
    i += 1;
  }
  return out;
}

/**
 * Normalize user input (hiragana, katakana, or ASCII Hepburn/Kunrei romaji like "i" / "makikaeshi")
 * into pure hiragana so users never have to switch input methods.
 */
export function normalizeReadingInput(raw: string): string {
  const trimmed = katakanaToHiragana(raw.trim().toLowerCase());
  if (!trimmed) return "";
  if (!/[a-z'-]/.test(trimmed)) return trimmed;

  let out = "";
  let i = 0;
  while (i < trimmed.length) {
    const ch = trimmed[i];
    const nxt = trimmed[i + 1] ?? "";

    if (ch === "-") {
      out += "ー";
      i += 1;
      continue;
    }

    if (ch === "n" && nxt === "'") {
      out += "ん";
      i += 2;
      continue;
    }

    // Sokuon (double consonant like kk, tt, pp, ss, tch)
    if (
      nxt &&
      ((ch === nxt && "kstcpgdbjzrfhmyw".includes(ch)) ||
        (ch === "t" && nxt === "c"))
    ) {
      out += "っ";
      i += 1;
      continue;
    }

    let matched = false;
    for (const [rom, hira] of ROMAJI_TABLE) {
      if (trimmed.startsWith(rom, i)) {
        out += hira;
        i += rom.length;
        matched = true;
        break;
      }
    }
    if (matched) continue;

    // Standalone 'n' before consonant or end of string -> ん
    if (ch === "n" && (!nxt || !"aiueoy".includes(nxt))) {
      out += "ん";
      i += 1;
      continue;
    }

    out += ch;
    i += 1;
  }
  return out;
}

const STRIP_PUNCT_RE = /[\s\u3000〜～・、。！？!?.,'"“”‘’()（）[\]【】\-_]/g;

const VOWEL_OF_KANA: Record<string, string> = {
  あ: "あ", か: "あ", さ: "あ", た: "あ", な: "あ", は: "あ", ま: "あ", や: "あ", ら: "あ", わ: "あ", が: "あ", ざ: "あ", だ: "あ", ば: "あ", ぱ: "あ", ゃ: "あ", ぁ: "あ",
  い: "い", き: "い", し: "い", ち: "い", に: "い", ひ: "い", み: "い", り: "い", ぎ: "い", じ: "い", ぢ: "い", び: "い", ぴ: "い", ぃ: "い",
  う: "う", く: "う", す: "う", つ: "う", ぬ: "う", ふ: "う", む: "う", ゆ: "う", る: "う", ぐ: "う", ず: "う", づ: "う", ぶ: "う", ぷ: "う", ゔ: "う", ゅ: "う", ぅ: "う",
  え: "え", け: "え", せ: "え", て: "え", ね: "え", へ: "え", め: "え", れ: "え", げ: "え", ぜ: "え", で: "え", べ: "え", ぺ: "え", ぇ: "え",
  お: "お", こ: "お", そ: "お", と: "お", の: "お", ほ: "お", も: "お", よ: "お", ろ: "お", を: "お", ご: "お", ぞ: "お", ど: "お", ぼ: "お", ぽ: "お", ょ: "お", ぉ: "お",
};

export function canonicalPhoneticKana(raw: string): string {
  const hira = katakanaToHiragana(raw).replace(STRIP_PUNCT_RE, "");
  let expanded = "";
  for (let i = 0; i < hira.length; i += 1) {
    const ch = hira[i];
    if (ch === "ー" && expanded.length > 0) {
      const prev = expanded[expanded.length - 1];
      expanded += VOWEL_OF_KANA[prev] ?? ch;
    } else if (ch === "ぢ") {
      expanded += "じ";
    } else if (ch === "づ") {
      expanded += "ず";
    } else if (ch === "を") {
      expanded += "お";
    } else {
      expanded += ch;
    }
  }
  // Treat おう / おお equivalently for spoken pronunciation recall
  return expanded.replace(/おお/g, "おう");
}

function editDistance(a: string, b: string): number {
  if (a === b) return 0;
  if (!a.length) return b.length;
  if (!b.length) return a.length;
  const dp = Array.from({ length: a.length + 1 }, (_, i) => i);
  for (let j = 1; j <= b.length; j += 1) {
    let prev = dp[0];
    dp[0] = j;
    for (let i = 1; i <= a.length; i += 1) {
      const tmp = dp[i];
      dp[i] =
        a[i - 1] === b[j - 1]
          ? prev
          : 1 + Math.min(prev, dp[i], dp[i - 1]);
      prev = tmp;
    }
  }
  return dp[a.length];
}

export function gradeVocabFlashcard(params: {
  language: "ja" | "en";
  surface: string;
  reading: string;
  romaji?: string;
  jaMode: JaHitMode;
  primaryInput: string;
  kanjiInput?: string;
}): GradeVerdict {
  const { language, surface, reading, romaji = "", jaMode, primaryInput, kanjiInput = "" } = params;
  const trimmed = primaryInput.trim();
  if (!trimmed && !kanjiInput.trim()) return "wrong";

  if (language === "en") {
    const cleanTarget = surface.toLowerCase().replace(STRIP_PUNCT_RE, "");
    const cleanUser = trimmed.toLowerCase().replace(STRIP_PUNCT_RE, "");
    if (!cleanUser) return "wrong";
    if (cleanUser === cleanTarget) return "exact";
    if (cleanTarget.length >= 5 && editDistance(cleanUser, cleanTarget) <= 1) {
      return "close";
    }
    return "wrong";
  }

  // Japanese grading across 3 modes
  const targetHira = reading.trim() || katakanaToHiragana(surface.trim());
  const targetCanon = canonicalPhoneticKana(targetHira);
  const targetRomaji = (romaji || hiraganaToRomaji(targetHira))
    .toLowerCase()
    .replace(STRIP_PUNCT_RE, "");

  if (jaMode === "kana") {
    if (hasKanjiText(trimmed)) return "wrong";
    const userCanon = canonicalPhoneticKana(trimmed);
    if (userCanon && userCanon === targetCanon) return "exact";
    if (targetCanon.length >= 4 && editDistance(userCanon, targetCanon) <= 1) {
      return "close";
    }
    return "wrong";
  }

  if (jaMode === "kanji_romaji" && hasKanjiText(surface)) {
    const cleanSurf = surface.replace(STRIP_PUNCT_RE, "");
    const userSurf = kanjiInput.trim().replace(STRIP_PUNCT_RE, "");
    const userHiraCanon = canonicalPhoneticKana(normalizeReadingInput(trimmed));
    const userRomClean = trimmed.toLowerCase().replace(STRIP_PUNCT_RE, "");
    const readingOk =
      (userHiraCanon && userHiraCanon === targetCanon) ||
      (userRomClean && userRomClean === targetRomaji);
    if (userSurf === cleanSurf && readingOk) return "exact";
    if (userSurf === cleanSurf || readingOk) return "close";
    return "wrong";
  }

  // Default MVP mode: "romaji" (pure romaji input -> phonetic equivalence check)
  const userHiraCanon = canonicalPhoneticKana(normalizeReadingInput(trimmed));
  const userRomClean = trimmed.toLowerCase().replace(STRIP_PUNCT_RE, "");
  if (
    (userHiraCanon && userHiraCanon === targetCanon) ||
    (userRomClean && targetRomaji && userRomClean === targetRomaji)
  ) {
    return "exact";
  }
  if (
    targetCanon.length >= 4 &&
    userHiraCanon &&
    editDistance(userHiraCanon, targetCanon) <= 1
  ) {
    return "close";
  }
  return "wrong";
}
