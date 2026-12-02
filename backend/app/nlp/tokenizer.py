from __future__ import annotations

import hashlib
import re
from typing import Any, Optional

from app.schemas import Cue, Language, RubyToken

# Optional SudachiPy initialization (graceful fallback when unavailable)
_SUDACHI_TOKENIZER: Optional[Any] = None
_SUDACHI_MODE: Optional[Any] = None
_SUDACHI_CHECKED = False


def _get_sudachi() -> tuple[Optional[Any], Optional[Any]]:
    global _SUDACHI_TOKENIZER, _SUDACHI_MODE, _SUDACHI_CHECKED
    if _SUDACHI_CHECKED:
        return _SUDACHI_TOKENIZER, _SUDACHI_MODE
    _SUDACHI_CHECKED = True
    try:
        from sudachipy import dictionary as sudachi_dict
        from sudachipy import tokenizer as sudachi_tokenizer

        dic = sudachi_dict.Dictionary()
        _SUDACHI_TOKENIZER = dic.tokenizer() if hasattr(dic, "tokenizer") else dic.create()
        _SUDACHI_MODE = sudachi_tokenizer.Tokenizer.SplitMode.B
    except Exception:
        _SUDACHI_TOKENIZER = None
        _SUDACHI_MODE = None
    return _SUDACHI_TOKENIZER, _SUDACHI_MODE


def is_kanji(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or code == 0x3005  # 々
    )


def is_hiragana(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return 0x3041 <= code <= 0x3096 or code in (0x309D, 0x309E)


def is_katakana(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return 0x30A1 <= code <= 0x30FA or code in (0x30FC, 0x30FD, 0x30FE)


def has_kanji(text: str) -> bool:
    return any(is_kanji(ch) for ch in text)


def katakana_to_hiragana(text: str) -> str:
    """Convert full-width katakana characters to hiragana, preserving other chars."""
    if not text:
        return ""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch == "ヴ":
            out.append("ゔ")
        elif ch == "ヵ":
            out.append("か")
        elif ch == "ヶ":
            out.append("け")
        elif 0x30A1 <= code <= 0x30F3:
            out.append(chr(code - 0x60))
        elif ch in ("ヽ", "ヾ"):
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


_ROMAJI_DIGRAPHS: dict[str, str] = {
    "きゃ": "kya",
    "きゅ": "kyu",
    "きょ": "kyo",
    "しゃ": "sha",
    "しゅ": "shu",
    "しょ": "sho",
    "ちゃ": "cha",
    "ちゅ": "chu",
    "ちょ": "cho",
    "にゃ": "nya",
    "にゅ": "nyu",
    "にょ": "nyo",
    "ひゃ": "hya",
    "ひゅ": "hyu",
    "ひょ": "hyo",
    "みゃ": "mya",
    "みゅ": "myu",
    "みょ": "myo",
    "りゃ": "rya",
    "りゅ": "ryu",
    "りょ": "ryo",
    "ぎゃ": "gya",
    "ぎゅ": "gyu",
    "ぎょ": "gyo",
    "じゃ": "ja",
    "じゅ": "ju",
    "じょ": "jo",
    "ぢゃ": "ja",
    "ぢゅ": "ju",
    "ぢょ": "jo",
    "びゃ": "bya",
    "びゅ": "byu",
    "びょ": "byo",
    "ぴゃ": "pya",
    "ぴゅ": "pyu",
    "ぴょ": "pyo",
    "ふぁ": "fa",
    "ふぃ": "fi",
    "ふぇ": "fe",
    "ふぉ": "fo",
    "てぃ": "ti",
    "でぃ": "di",
    "とぅ": "tu",
    "どぅ": "du",
    "うぃ": "wi",
    "うぇ": "we",
    "うぉ": "wo",
    "ゔぁ": "va",
    "ゔぃ": "vi",
    "ゔぇ": "ve",
    "ゔぉ": "vo",
    "しぇ": "she",
    "ちぇ": "che",
    "じぇ": "je",
    "つぁ": "tsa",
    "つぃ": "tsi",
    "つぇ": "tse",
    "つぉ": "tso",
}

_ROMAJI_MONOGRAPHS: dict[str, str] = {
    "あ": "a",
    "い": "i",
    "う": "u",
    "え": "e",
    "お": "o",
    "か": "ka",
    "き": "ki",
    "く": "ku",
    "け": "ke",
    "こ": "ko",
    "さ": "sa",
    "し": "shi",
    "す": "su",
    "せ": "se",
    "そ": "so",
    "た": "ta",
    "ち": "chi",
    "つ": "tsu",
    "て": "te",
    "と": "to",
    "な": "na",
    "に": "ni",
    "ぬ": "nu",
    "ね": "ne",
    "の": "no",
    "は": "ha",
    "ひ": "hi",
    "ふ": "fu",
    "へ": "he",
    "ほ": "ho",
    "ま": "ma",
    "み": "mi",
    "む": "mu",
    "め": "me",
    "も": "mo",
    "や": "ya",
    "ゆ": "yu",
    "よ": "yo",
    "ら": "ra",
    "り": "ri",
    "る": "ru",
    "れ": "re",
    "ろ": "ro",
    "わ": "wa",
    "ゐ": "i",
    "ゑ": "e",
    "を": "o",
    "ん": "n",
    "が": "ga",
    "ぎ": "gi",
    "ぐ": "gu",
    "げ": "ge",
    "ご": "go",
    "ざ": "za",
    "じ": "ji",
    "ず": "zu",
    "ぜ": "ze",
    "ぞ": "zo",
    "だ": "da",
    "ぢ": "ji",
    "づ": "zu",
    "で": "de",
    "ど": "do",
    "ば": "ba",
    "び": "bi",
    "ぶ": "bu",
    "べ": "be",
    "ぼ": "bo",
    "ぱ": "pa",
    "ぴ": "pi",
    "ぷ": "pu",
    "ぺ": "pe",
    "ぽ": "po",
    "ゔ": "vu",
    "ぁ": "a",
    "ぃ": "i",
    "ぅ": "u",
    "ぇ": "e",
    "ぉ": "o",
    "ゃ": "ya",
    "ゅ": "yu",
    "ょ": "yo",
    "ゎ": "wa",
}


def hiragana_to_romaji(text: str) -> str:
    """Convert hiragana (or katakana) string to Hepburn romaji."""
    if not text:
        return ""
    hira = katakana_to_hiragana(text)
    out: list[str] = []
    i = 0
    n = len(hira)
    sokuon = False

    while i < n:
        ch = hira[i]
        if ch == "っ":
            sokuon = True
            i += 1
            continue

        if ch == "ー":
            if out and out[-1] and out[-1][-1] in "aiueo":
                out.append(out[-1][-1])
            else:
                out.append("-")
            i += 1
            continue

        rom = ""
        step = 1
        if i + 1 < n and hira[i : i + 2] in _ROMAJI_DIGRAPHS:
            rom = _ROMAJI_DIGRAPHS[hira[i : i + 2]]
            step = 2
        elif ch in _ROMAJI_MONOGRAPHS:
            rom = _ROMAJI_MONOGRAPHS[ch]
            if ch == "ん" and i + 1 < n:
                nxt = hira[i + 1]
                if nxt in "あいうえおやゆよ":
                    rom = "n'"

        if rom:
            if sokuon:
                if rom.startswith("ch"):
                    rom = "t" + rom
                elif rom[0].isalpha() and rom[0] not in "aiueon":
                    rom = rom[0] + rom
                sokuon = False
            out.append(rom)
        else:
            if sokuon:
                out.append("'")
                sokuon = False
            out.append(ch)
        i += step

    return "".join(out)


def split_kanji_okurigana(surface: str, reading: str) -> list[RubyToken]:
    """
    Strip leading, trailing, and internal okurigana so ruby readings sit strictly
    above kanji spans while guaranteeing "".join(t.surface for t in tokens) == surface.
    """
    if not surface:
        return []
    if not has_kanji(surface):
        return [RubyToken(surface=surface, reading="")]

    reading_hira = katakana_to_hiragana(reading).strip()
    # Reading must be pure kana (never kanji); if empty or still contains kanji, emit plain token
    if not reading_hira or has_kanji(reading_hira):
        return [RubyToken(surface=surface, reading="")]

    # Segment surface into alternating runs of kanji vs non-kanji
    runs: list[tuple[bool, str]] = []
    for ch in surface:
        k = is_kanji(ch)
        if runs and runs[-1][0] == k:
            runs[-1] = (k, runs[-1][1] + ch)
        else:
            runs.append((k, ch))

    # Single pure-kanji run
    if len(runs) == 1 and runs[0][0]:
        return [RubyToken(surface=surface, reading=reading_hira)]

    # Build exact regex pattern matching kana runs literally and kanji runs via capture groups
    pattern_parts: list[str] = ["^"]
    kanji_group_indices: list[int] = []
    group_counter = 0
    possible = True
    for is_k, seg in runs:
        if is_k:
            group_name = f"k{group_counter}"
            kanji_group_indices.append(group_counter)
            # Use non-greedy except on the final kanji group
            pattern_parts.append(f"(?P<{group_name}>.+?)")
            group_counter += 1
        else:
            seg_hira = katakana_to_hiragana(seg)
            if not all(is_hiragana(c) or c == "ー" for c in seg_hira):
                possible = False
                break
            pattern_parts.append(re.escape(seg_hira))
    pattern_parts.append("$")

    if possible and group_counter > 0:
        regex_str = "".join(pattern_parts)
        m = re.match(regex_str, reading_hira)
        if m:
            result: list[RubyToken] = []
            k_idx = 0
            for is_k, seg in runs:
                if is_k:
                    k_read = m.group(f"k{k_idx}")
                    result.append(RubyToken(surface=seg, reading=k_read))
                    k_idx += 1
                else:
                    result.append(RubyToken(surface=seg, reading=""))
            return result

    # Fallback: strip matching leading & trailing kana characters
    surf_hira = katakana_to_hiragana(surface)
    prefix_len = 0
    max_prefix = min(len(surface), len(reading_hira))
    while (
        prefix_len < max_prefix
        and not is_kanji(surface[prefix_len])
        and surf_hira[prefix_len] == reading_hira[prefix_len]
    ):
        prefix_len += 1

    suffix_len = 0
    max_suffix = min(len(surface) - prefix_len, len(reading_hira) - prefix_len)
    while (
        suffix_len < max_suffix
        and not is_kanji(surface[len(surface) - 1 - suffix_len])
        and surf_hira[len(surface) - 1 - suffix_len]
        == reading_hira[len(reading_hira) - 1 - suffix_len]
    ):
        suffix_len += 1

    tokens_out: list[RubyToken] = []
    if prefix_len > 0:
        tokens_out.append(RubyToken(surface=surface[:prefix_len], reading=""))

    mid_surf = surface[prefix_len : len(surface) - suffix_len]
    mid_read = reading_hira[prefix_len : len(reading_hira) - suffix_len]
    if mid_surf:
        tokens_out.append(
            RubyToken(surface=mid_surf, reading=mid_read if has_kanji(mid_surf) else "")
        )

    if suffix_len > 0:
        tokens_out.append(RubyToken(surface=surface[len(surface) - suffix_len :], reading=""))

    return tokens_out


# High-coverage built-in fallback reading lexicon when SudachiPy is not installed
_FALLBACK_JA_WORDS: dict[str, str] = {
    # Multi-char kanji compounds & irregular jukujikun
    "言い訳": "いいわけ",
    "見つけた": "みつけた",
    "見つける": "みつける",
    "見つけ": "みつけ",
    "諦める": "あきらめる",
    "諦めた": "あきらめた",
    "諦め": "あきらめ",
    "違いない": "ちがいない",
    "違い": "ちがい",
    "大丈夫": "だいじょうぶ",
    "一生懸命": "いっしょうけんめい",
    "今日": "きょう",
    "明日": "あした",
    "昨日": "きのう",
    "今夜": "こんや",
    "今朝": "けさ",
    "今年": "ことし",
    "大人": "おとな",
    "一人": "ひとり",
    "二人": "ふたり",
    "友達": "ともだち",
    "仲間": "なかま",
    "先輩": "せんぱい",
    "後輩": "こうはい",
    "先生": "せんせい",
    "学校": "がっこう",
    "教室": "きょうしつ",
    "世界": "せかい",
    "時間": "じかん",
    "瞬間": "しゅんかん",
    "気持ち": "きもち",
    "言葉": "ことば",
    "意味": "いみ",
    "理由": "りゆう",
    "約束": "やくそく",
    "秘密": "ひみつ",
    "本当": "ほんとう",
    "本気": "ほんき",
    "絶対": "ぜったい",
    "無理": "むり",
    "無駄": "むだ",
    "普通": "ふつう",
    "一緒": "いっしょ",
    "一番": "いちばん",
    "最初": "さいしょ",
    "最後": "さいご",
    "最高": "さいこう",
    "最悪": "さいあく",
    "全部": "ぜんぶ",
    "全然": "ぜんぜん",
    "仕事": "しごと",
    "電話": "でんわ",
    "部屋": "へや",
    "場所": "ばしょ",
    "名前": "なまえ",
    "未来": "みらい",
    "過去": "かこ",
    "現在": "げんざい",
    "運命": "うんめい",
    "奇跡": "きせき",
    "希望": "きぼう",
    "絶望": "ぜつぼう",
    "結果": "けっか",
    "関係": "かんけい",
    "状況": "じょうきょう",
    "問題": "もんだい",
    "必要": "ひつよう",
    "大事": "だいじ",
    "大切": "たいせつ",
    "危険": "きけん",
    "安全": "あんぜん",
    "自由": "じゆう",
    "平和": "へいわ",
    "彼女": "かのじょ",
    "彼氏": "かれし",
    "自分": "じぶん",
    "人間": "にんげん",
    "家族": "かぞく",
    "両親": "りょうしん",
    "笑顔": "えがお",
    "涙": "なみだ",
    "記憶": "きおく",
    "思い出": "おもいで",
    "考え方": "かんがえかた",
    "仕方": "しかた",
    "当たり前": "あたりまえ",
    "気をつけ": "きをつけ",
    "気づい": "きづい",
    "気づく": "きづく",
    "飛び出": "とびだ",
    "引っ越": "ひっこ",
    "申し込": "もうしこ",
    "落ち着": "おちつ",
    "間に合": "まにあ",
    "信じ": "しんじ",
    "感じ": "かんじ",
    "考え": "かんがえ",
    "覚え": "おぼえ",
    "忘れ": "わすれ",
    "助け": "たすけ",
    "守る": "まもる",
    "守り": "まもり",
    "戦う": "たたかう",
    "戦い": "たたかい",
    "逃げ": "にげ",
    "変わ": "かわ",
    "変え": "かえ",
    "戻る": "もどる",
    "戻り": "もどり",
    "帰る": "かえる",
    "帰り": "かえり",
    "探す": "さがす",
    "探し": "さがし",
    "選ぶ": "えらぶ",
    "選び": "えらび",
    "決め": "きめ",
    "終わ": "おわ",
    "始ま": "はじま",
    "始め": "はじめ",
    "続く": "つづく",
    "続け": "つづけ",
    "生き": "いき",
    "死ぬ": "しぬ",
    "死ん": "しん",
    "行く": "いく",
    "行っ": "いっ",
    "行き": "いき",
    "来る": "くる",
    "来た": "きた",
    "来て": "きて",
    "来ない": "こない",
    "見る": "みる",
    "見た": "みた",
    "見て": "みて",
    "見え": "みえ",
    "言う": "いう",
    "言っ": "いっ",
    "言い": "いい",
    "思う": "おもう",
    "思っ": "おもっ",
    "思い": "おもい",
    "知る": "しる",
    "知っ": "しっ",
    "知ら": "しら",
    "分か": "わか",
    "出る": "でる",
    "出た": "でた",
    "出て": "でて",
    "出す": "だす",
    "出し": "だし",
    "入る": "はいる",
    "入っ": "はいっ",
    "入れ": "いれ",
    "食べ": "たべ",
    "飲む": "のむ",
    "飲ん": "のん",
    "聞く": "きく",
    "聞い": "きい",
    "聞こえ": "きこえ",
    "話す": "はなす",
    "話し": "はなし",
    "待つ": "まつ",
    "待っ": "まっ",
    "持つ": "もつ",
    "持っ": "もっ",
    "使う": "つかう",
    "使っ": "つかっ",
    "作る": "つくる",
    "作っ": "つくっ",
    "書く": "かく",
    "書い": "かい",
    "読む": "よむ",
    "読ん": "よん",
    "買う": "かう",
    "買っ": "かっ",
    "歩く": "あるく",
    "歩い": "あるい",
    "走る": "はしる",
    "走っ": "はしっ",
    "立つ": "たつ",
    "立っ": "たっ",
    "泣く": "なく",
    "泣い": "ない",
    "笑う": "わらう",
    "笑っ": "わらっ",
    "怒る": "おこる",
    "怒っ": "おこっ",
    "頼む": "たのむ",
    "頼ん": "たのん",
    "願う": "ねがう",
    "許す": "ゆるす",
    "許し": "ゆるし",
    "勝つ": "かつ",
    "勝っ": "かっ",
    "負け": "まけ",
    "残る": "のこる",
    "残っ": "のこっ",
    "消え": "きえ",
    "落ち": "おち",
    "開け": "あけ",
    "開く": "ひらく",
    "閉め": "しめ",
    "良い": "よい",
    "悪い": "わるい",
    "高い": "たかい",
    "強い": "つよい",
    "弱い": "よわい",
    "早い": "はやい",
    "速い": "はやい",
    "遅い": "おそい",
    "多い": "おおい",
    "少ない": "すくない",
    "近い": "ちかい",
    "遠い": "とおい",
    "長い": "ながい",
    "短い": "みじかい",
    "新しい": "あたらしい",
    "古い": "ふるい",
    "難しい": "むずかしい",
    "優しい": "やさしい",
    "怖い": "こわい",
    "楽しい": "たのしい",
    "嬉しい": "うれしい",
    "悲しい": "かなしい",
    "寂しい": "さびしい",
    "痛い": "いたい",
    "熱い": "あつい",
    "寒い": "さむい",
    "暗い": "くらい",
    "明るい": "あかるい",
    "重い": "おもい",
    "軽い": "かるい",
    "大きい": "おおきい",
    "小さい": "ちいさい",
    # Single kanji defaults
    "夢": "ゆめ",
    "私": "わたし",
    "僕": "ぼく",
    "俺": "おれ",
    "君": "きみ",
    "彼": "かれ",
    "誰": "だれ",
    "何": "なに",
    "人": "ひと",
    "時": "とき",
    "今": "いま",
    "声": "こえ",
    "目": "め",
    "手": "て",
    "心": "こころ",
    "顔": "かお",
    "頭": "あたま",
    "体": "からだ",
    "力": "ちから",
    "道": "みち",
    "空": "そら",
    "風": "かぜ",
    "雨": "あめ",
    "雪": "ゆき",
    "光": "ひかり",
    "影": "かげ",
    "音": "おと",
    "歌": "うた",
    "話": "はなし",
    "事": "こと",
    "物": "もの",
    "方": "ほう",
    "前": "まえ",
    "後": "あと",
    "中": "なか",
    "外": "そと",
    "上": "うえ",
    "下": "した",
    "隣": "となり",
    "家": "いえ",
    "国": "くに",
    "町": "まち",
    "街": "まち",
    "店": "みせ",
    "駅": "えき",
    "車": "くるま",
    "水": "みず",
    "火": "ひ",
    "山": "やま",
    "川": "かわ",
    "海": "うみ",
    "花": "はな",
    "木": "き",
    "星": "ほし",
    "月": "つき",
    "日": "ひ",
    "年": "とし",
    "朝": "あさ",
    "昼": "ひる",
    "夜": "よる",
    "春": "はる",
    "夏": "なつ",
    "秋": "あき",
    "冬": "ふゆ",
    "愛": "あい",
    "恋": "こい",
    "罪": "つみ",
    "罰": "ばつ",
    "嘘": "うそ",
    "誠": "まこと",
    "剣": "けん",
    "王": "おう",
    "神": "かみ",
    "命": "いのち",
    "血": "ち",
    "見": "み",
    "言": "い",
    "訳": "わけ",
    "諦": "あきら",
    "行": "い",
    "来": "く",
    "思": "おも",
    "知": "し",
    "分": "わ",
    "出": "で",
    "入": "はい",
    "食": "た",
    "飲": "の",
    "聞": "き",
    "待": "ま",
    "持": "も",
    "使": "つか",
    "作": "つく",
    "書": "か",
    "読": "よ",
    "買": "か",
    "生": "い",
    "死": "し",
}

_FALLBACK_SORTED_KEYS: list[str] = sorted(_FALLBACK_JA_WORDS.keys(), key=len, reverse=True)
_OKURIGANA_TAILS = (
    "ませんでした",
    "ましょう",
    "ました",
    "ません",
    "ちゃう",
    "ちゃった",
    "じゃう",
    "じゃった",
    "ている",
    "ていく",
    "てくる",
    "ておく",
    "てある",
    "てみる",
    "てる",
    "てた",
    "ない",
    "なかっ",
    "よう",
    "たい",
    "たく",
    "たら",
    "たり",
    "れば",
    "れる",
    "られる",
    "せる",
    "させる",
    "ます",
    "た",
    "て",
    "だ",
    "で",
    "る",
    "う",
    "く",
    "ぐ",
    "す",
    "つ",
    "ぬ",
    "ぶ",
    "む",
    "い",
    "き",
    "ぎ",
    "し",
    "ち",
    "に",
    "び",
    "み",
    "り",
)


def _tokenize_japanese_fallback(text: str) -> list[RubyToken]:
    """Pure-Python lossless fallback tokenizer when SudachiPy is not installed."""
    tokens: list[RubyToken] = []
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        # Try longest-match from built-in kanji dictionary when starting at kanji
        if is_kanji(ch):
            matched_key = ""
            for key in _FALLBACK_SORTED_KEYS:
                if text.startswith(key, i):
                    matched_key = key
                    break

            if matched_key:
                base_reading = _FALLBACK_JA_WORDS[matched_key]
                end_pos = i + len(matched_key)
                # If matched stem ends with hiragana or is a verb stem, optionally attach immediate okurigana tail
                if any(is_hiragana(c) for c in matched_key) and end_pos < n and is_hiragana(text[end_pos]):
                    for tail in _OKURIGANA_TAILS:
                        if text.startswith(tail, end_pos):
                            matched_key = matched_key + tail
                            base_reading = base_reading + tail
                            end_pos += len(tail)
                            break
                tokens.extend(split_kanji_okurigana(matched_key, base_reading))
                i = end_pos
                continue

            # Unknown kanji run: group contiguous kanji without guessing non-hiragana reading
            j = i + 1
            while j < n and is_kanji(text[j]):
                j += 1
            tokens.append(RubyToken(surface=text[i:j], reading=""))
            i = j
            continue

        # Pure hiragana run
        if is_hiragana(ch):
            j = i + 1
            while j < n and is_hiragana(text[j]):
                j += 1
            tokens.append(RubyToken(surface=text[i:j], reading=""))
            i = j
            continue

        # Pure katakana run
        if is_katakana(ch):
            j = i + 1
            while j < n and is_katakana(text[j]):
                j += 1
            tokens.append(RubyToken(surface=text[i:j], reading=""))
            i = j
            continue

        # ASCII / digits run
        if ch.isascii() and ch.isalnum():
            j = i + 1
            while j < n and text[j].isascii() and text[j].isalnum():
                j += 1
            tokens.append(RubyToken(surface=text[i:j], reading=""))
            i = j
            continue

        # Whitespace or punctuation (preserve character-for-character)
        j = i + 1
        while (
            j < n
            and not is_kanji(text[j])
            and not is_hiragana(text[j])
            and not is_katakana(text[j])
            and not (text[j].isascii() and text[j].isalnum())
        ):
            j += 1
        tokens.append(RubyToken(surface=text[i:j], reading=""))
        i = j

    return tokens


_EN_TOKEN_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|\d+(?:\.\d+)?|\s+|[^\w\s]", re.UNICODE)


def _tokenize_english(text: str) -> list[RubyToken]:
    tokens: list[RubyToken] = []
    cursor = 0
    for m in _EN_TOKEN_RE.finditer(text):
        if m.start() > cursor:
            tokens.append(RubyToken(surface=text[cursor : m.start()], reading=""))
        tokens.append(RubyToken(surface=m.group(0), reading=""))
        cursor = m.end()
    if cursor < len(text):
        tokens.append(RubyToken(surface=text[cursor:], reading=""))
    return tokens


_JA_CONTEXT_POLYPHONE_FIXES: list[tuple[re.Pattern[str], str, str]] = [
    # (context_regex_in_sentence, target_kanji_surface, right_hiragana_reading)
    (re.compile(r"郷に入(?:っては|れば|り|る)"), "入", "い"),
    (re.compile(r"気に入(?:っ|る|り|ら|れ)"), "入", "い"),
    (re.compile(r"恐れ入(?:っ|る|り)"), "入", "い"),
    (re.compile(r"立ち入(?:っ|る|り|ら|れ)"), "入", "い"),
]


def _apply_context_polyphones(text: str, tokens: list[RubyToken]) -> list[RubyToken]:
    """Fix classic Japanese idiom polyphones (e.g. 郷に入っては -> いっては, not はいっては)."""
    spans_to_fix: list[tuple[int, int, str]] = []
    for pat, k_surf, right_hira in _JA_CONTEXT_POLYPHONE_FIXES:
        for m in pat.finditer(text):
            sub_idx = m.group(0).find(k_surf)
            if sub_idx >= 0:
                abs_start = m.start() + sub_idx
                spans_to_fix.append((abs_start, abs_start + len(k_surf), right_hira))

    if not spans_to_fix:
        return tokens

    out: list[RubyToken] = []
    cursor = 0
    for tok in tokens:
        t_start = cursor
        t_end = cursor + len(tok.surface)
        cursor = t_end
        matched_read = next(
            (r for s, e, r in spans_to_fix if s == t_start and e == t_end),
            None,
        )
        if matched_read is not None:
            out.append(RubyToken(surface=tok.surface, reading=matched_read))
        else:
            out.append(tok)
    return out


def tokenize_text(text: str, language: Language = "ja") -> list[RubyToken]:
    """
    Tokenize subtitle text into RubyToken list.
    Ironclad guarantee: "".join(t.surface for t in tokens) == text (100% lossless).
    Pure kana, katakana, ASCII/numbers, whitespace, and punctuation always have reading == "".
    """
    if text == "":
        return []

    if language == "en":
        tokens = _tokenize_english(text)
    else:
        sudachi_tok, sudachi_mode = _get_sudachi()
        if sudachi_tok is not None and sudachi_mode is not None:
            tokens = []
            cursor = 0
            try:
                morphemes = sudachi_tok.tokenize(text, sudachi_mode)
                for m in morphemes:
                    b, e = m.begin(), m.end()
                    if b > cursor:
                        tokens.append(RubyToken(surface=text[cursor:b], reading=""))
                    seg = text[b:e]
                    if has_kanji(seg):
                        raw_read = m.reading_form() or ""
                        hira_read = katakana_to_hiragana(raw_read)
                        if not hira_read or has_kanji(hira_read):
                            hira_read = _FALLBACK_JA_WORDS.get(seg, "")
                        tokens.extend(split_kanji_okurigana(seg, hira_read))
                    else:
                        tokens.append(RubyToken(surface=seg, reading=""))
                    cursor = e
                if cursor < len(text):
                    tokens.append(RubyToken(surface=text[cursor:], reading=""))
            except Exception:
                tokens = _tokenize_japanese_fallback(text)
        else:
            tokens = _tokenize_japanese_fallback(text)

    # Enforce strict invariants on every token
    cleaned: list[RubyToken] = []
    for tok in tokens:
        if not tok.surface:
            continue
        if not has_kanji(tok.surface):
            cleaned.append(RubyToken(surface=tok.surface, reading=""))
        else:
            hira = katakana_to_hiragana(tok.reading)
            if has_kanji(hira):
                hira = ""
            cleaned.append(RubyToken(surface=tok.surface, reading=hira))

    # Ironclad lossless check
    if "".join(t.surface for t in cleaned) != text:
        return [RubyToken(surface=text, reading="")]
    if language == "ja":
        cleaned = _apply_context_polyphones(text, cleaned)
    return cleaned


def compute_line_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def populate_cues_tokens(cues: list[Cue], language: Language = "ja") -> list[Cue]:
    """Populate lossless RubyTokens, line_hash, and offline heuristic PhraseChunks on cues."""
    from app.nlp.phrase_heuristics import extract_heuristic_phrases

    for cue in cues:
        expected_hash = compute_line_hash(cue.text)
        hash_changed = bool(cue.line_hash and cue.line_hash != expected_hash)
        cue.line_hash = expected_hash

        if (
            not cue.tokens
            or hash_changed
            or "".join(t.surface for t in cue.tokens) != cue.text
        ):
            cue.tokens = tokenize_text(cue.text, language=language)

        if not cue.phrases or hash_changed:
            cue.phrases = extract_heuristic_phrases(cue.text, language=language)

    return cues


# Deinflection rules for Japanese verbs/adjectives & colloquialisms
_JA_DEINFLECT_RULES: list[tuple[str, str, str]] = [
    ("ませんでした", "る", "動詞（丁寧過去否定）"),
    ("られませんでした", "る", "動詞（受身・可能丁寧過去否定）"),
    ("されませんでした", "する", "動詞（受身丁寧過去否定）"),
    ("ちゃった", "る", "動詞（ちゃう過去・完了口語）"),
    ("ちゃう", "る", "動詞（てしまう口語縮約）"),
    ("じゃった", "む", "動詞（じゃう過去・完了口語）"),
    ("じゃう", "む", "動詞（でしまう口語縮約）"),
    ("てしまう", "る", "動詞（完了・遺憾）"),
    ("でしまう", "む", "動詞（完了・遺憾）"),
    ("ている", "る", "動詞（進行・状態）"),
    ("てた", "る", "動詞（ていました口語縮約）"),
    ("てる", "る", "動詞（ている口語縮約）"),
    ("とく", "る", "動詞（ておく口語縮約）"),
    ("なきゃ", "ない", "助動詞（なければならない口語縮約）"),
    ("なくちゃ", "ない", "助動詞（なくてはならない口語縮約）"),
    # Godan causative-passive (使役受身縮約: 行かされる -> 行く, 泣かされた -> 泣く, 読まされる -> 読む)
    ("わされない", "う", "五段動詞（使役受身否定）"),
    ("わされた", "う", "五段動詞（使役受身過去）"),
    ("わされて", "う", "五段動詞（使役受身て形）"),
    ("わされる", "う", "五段動詞（使役受身）"),
    ("かされない", "く", "五段動詞（使役受身否定）"),
    ("かされた", "く", "五段動詞（使役受身過去）"),
    ("かされて", "く", "五段動詞（使役受身て形）"),
    ("かされる", "く", "五段動詞（使役受身）"),
    ("がされない", "ぐ", "五段動詞（使役受身否定）"),
    ("がされた", "ぐ", "五段動詞（使役受身過去）"),
    ("がされる", "ぐ", "五段動詞（使役受身）"),
    ("たされない", "つ", "五段動詞（使役受身否定）"),
    ("たされた", "つ", "五段動詞（使役受身過去）"),
    ("たされる", "つ", "五段動詞（使役受身）"),
    ("ばされない", "ぶ", "五段動詞（使役受身否定）"),
    ("ばされた", "ぶ", "五段動詞（使役受身過去）"),
    ("ばされる", "ぶ", "五段動詞（使役受身）"),
    ("まされない", "む", "五段動詞（使役受身否定）"),
    ("まされた", "む", "五段動詞（使役受身過去）"),
    ("まされる", "む", "五段動詞（使役受身）"),
    ("らされない", "る", "五段動詞（使役受身否定）"),
    ("らされた", "る", "五段動詞（使役受身過去）"),
    ("らされる", "る", "五段動詞（使役受身）"),
    # Godan passive stems (e.g. 蔑まれる -> 蔑む, 書かれる -> 書く, 話される -> 話す)
    ("われない", "う", "五段動詞（受身否定）"),
    ("われた", "う", "五段動詞（受身過去）"),
    ("われて", "う", "五段動詞（受身て形）"),
    ("われる", "う", "五段動詞（受身・自発）"),
    ("かれない", "く", "五段動詞（受身否定）"),
    ("かれた", "く", "五段動詞（受身過去）"),
    ("かれて", "く", "五段動詞（受身て形）"),
    ("かれる", "く", "五段動詞（受身・自発）"),
    ("がれない", "ぐ", "五段動詞（受身否定）"),
    ("がれた", "ぐ", "五段動詞（受身過去）"),
    ("がれる", "ぐ", "五段動詞（受身・自発）"),
    ("されない", "す", "動詞（受身否定）"),
    ("された", "す", "動詞（受身過去）"),
    ("されて", "す", "動詞（受身て形）"),
    ("される", "す", "動詞（受身）"),
    ("たれない", "つ", "五段動詞（受身否定）"),
    ("たれた", "つ", "五段動詞（受身過去）"),
    ("たれる", "つ", "五段動詞（受身）"),
    ("ばれない", "ぶ", "五段動詞（受身否定）"),
    ("ばれた", "ぶ", "五段動詞（受身過去）"),
    ("ばれる", "ぶ", "五段動詞（受身）"),
    ("まれない", "む", "五段動詞（受身否定）"),
    ("まれた", "む", "五段動詞（受身過去）"),
    ("まれて", "む", "五段動詞（受身て形）"),
    ("まれる", "む", "五段動詞（受身）"),
    ("られない", "る", "一段動詞（受身・可能否定）"),
    ("られた", "る", "一段動詞（受身・可能過去）"),
    ("られて", "る", "一段動詞（受身・可能て形）"),
    ("られる", "る", "一段動詞（受身・可能）"),
    ("わせる", "う", "五段動詞（使役）"),
    ("かせる", "く", "五段動詞（使役）"),
    ("させる", "る", "一段動詞（使役）"),
    # Godan negative stems
    ("わない", "う", "五段動詞（否定形）"),
    ("かない", "く", "五段動詞（否定形）"),
    ("がない", "ぐ", "五段動詞（否定形）"),
    ("さない", "す", "五段動詞（否定形）"),
    ("たない", "つ", "五段動詞（否定形）"),
    ("ばない", "ぶ", "五段動詞（否定形）"),
    ("まない", "む", "五段動詞（否定形）"),
    ("らない", "る", "五段動詞（否定形）"),
    ("かった", "い", "形容詞（過去形）"),
    ("くない", "い", "形容詞（否定形）"),
    ("くて", "い", "形容詞（て形）"),
    ("すぎる", "い", "形容詞・動詞（過度）"),
    ("ました", "る", "動詞（丁寧過去形）"),
    ("ません", "る", "動詞（丁寧否定形）"),
    ("ます", "る", "動詞（丁寧形）"),
    ("ない", "る", "動詞（否定形）"),
    ("よう", "る", "動詞（意向形）"),
    ("たい", "る", "動詞（希望形）"),
    ("たら", "る", "動詞（条件形）"),
    ("った", "う", "五段動詞（過去形）"),
    ("って", "う", "五段動詞（て形）"),
    ("いた", "く", "五段動詞（過去形）"),
    ("いて", "く", "五段動詞（て形）"),
    ("いだ", "ぐ", "五段動詞（過去形）"),
    ("いで", "ぐ", "五段動詞（て形）"),
    ("した", "す", "動詞（過去形）"),
    ("して", "す", "動詞（て形）"),
    ("んだ", "む", "五段動詞（過去形）"),
    ("んで", "む", "五段動詞（て形）"),
    ("た", "る", "一段動詞（過去形）"),
    ("て", "る", "一段動詞（て形）"),
]

_IRREGULAR_JA_LEMMAS: dict[str, tuple[str, str, str]] = {
    "行った": ("行く", "いった", "動詞"),
    "行って": ("行く", "いって", "動詞"),
    "行っちゃう": ("行く", "いっちゃう", "動詞（口語縮約）"),
    "行っちゃった": ("行く", "いっちゃった", "動詞（口語縮約）"),
    "来た": ("来る", "きた", "動詞"),
    "来て": ("来る", "きて", "動詞"),
    "来ない": ("来る", "こない", "動詞"),
    "した": ("する", "した", "動詞"),
    "して": ("する", "して", "動詞"),
    "しない": ("する", "しない", "動詞"),
    "見つけた": ("見つける", "みつけた", "動詞"),
    "見つけて": ("見つける", "みつけて", "動詞"),
    "諦めた": ("諦める", "あきらめた", "動詞"),
    "諦めない": ("諦める", "あきらめない", "動詞"),
}

_EN_IRREGULAR_LEMMAS: dict[str, tuple[str, str]] = {
    "went": ("go", "verb"),
    "gone": ("go", "verb"),
    "going": ("go", "verb"),
    "took": ("take", "verb"),
    "taken": ("take", "verb"),
    "found": ("find", "verb"),
    "gave": ("give", "verb"),
    "given": ("give", "verb"),
    "knew": ("know", "verb"),
    "known": ("know", "verb"),
    "thought": ("think", "verb"),
    "told": ("tell", "verb"),
    "saw": ("see", "verb"),
    "seen": ("see", "verb"),
    "came": ("come", "verb"),
    "made": ("make", "verb"),
    "got": ("get", "verb"),
    "gotten": ("get", "verb"),
    "ran": ("run", "verb"),
    "kept": ("keep", "verb"),
    "left": ("leave", "verb"),
    "felt": ("feel", "verb"),
    "brought": ("bring", "verb"),
    "bought": ("buy", "verb"),
    "caught": ("catch", "verb"),
    "taught": ("teach", "verb"),
    "spoke": ("speak", "verb"),
    "spoken": ("speak", "verb"),
    "broke": ("break", "verb"),
    "broken": ("break", "verb"),
    "chose": ("choose", "verb"),
    "chosen": ("choose", "verb"),
    "wrote": ("write", "verb"),
    "written": ("write", "verb"),
    "was": ("be", "verb"),
    "were": ("be", "verb"),
    "been": ("be", "verb"),
    "am": ("be", "verb"),
    "is": ("be", "verb"),
    "are": ("be", "verb"),
    "had": ("have", "verb"),
    "has": ("have", "verb"),
    "did": ("do", "verb"),
    "done": ("do", "verb"),
    "does": ("do", "verb"),
    "children": ("child", "noun"),
    "men": ("man", "noun"),
    "women": ("woman", "noun"),
    "better": ("good", "adj"),
    "best": ("good", "adj"),
    "worse": ("bad", "adj"),
    "worst": ("bad", "adj"),
}


def deinflect_japanese(surface: str) -> tuple[str, str]:
    """Return (guessed_lemma, pos_hint) for an inflected Japanese word."""
    if surface in _IRREGULAR_JA_LEMMAS:
        lemma, _read, pos = _IRREGULAR_JA_LEMMAS[surface]
        return lemma, pos

    for suffix, repl, pos_hint in _JA_DEINFLECT_RULES:
        if len(surface) > len(suffix) and surface.endswith(suffix):
            candidate = surface[: -len(suffix)] + repl
            return candidate, pos_hint

    if surface.endswith("い") and len(surface) >= 2 and has_kanji(surface):
        return surface, "形容詞"
    if surface.endswith("る") and len(surface) >= 2 and has_kanji(surface):
        return surface, "動詞"
    return surface, "名詞・語彙"


def _surface_to_reading(surface: str) -> str:
    if not surface:
        return ""
    if surface in _IRREGULAR_JA_LEMMAS:
        return _IRREGULAR_JA_LEMMAS[surface][1]
    if surface in _FALLBACK_JA_WORDS:
        return _FALLBACK_JA_WORDS[surface]
    toks = tokenize_text(surface, language="ja")
    parts: list[str] = []
    for t in toks:
        if t.reading:
            parts.append(t.reading)
        else:
            parts.append(katakana_to_hiragana(t.surface))
    joined = "".join(parts)
    return joined if not has_kanji(joined) else ""


def _lemmatize_english(word: str) -> tuple[str, str]:
    low = word.lower().strip()
    if low in _EN_IRREGULAR_LEMMAS:
        return _EN_IRREGULAR_LEMMAS[low]
    if len(low) > 4 and low.endswith("ies"):
        return low[:-3] + "y", "verb/noun"
    if len(low) > 5 and low.endswith("ing"):
        stem = low[:-3]
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            return stem[:-1], "verb"
        return stem, "verb"
    if len(low) > 4 and low.endswith("ed"):
        stem = low[:-2]
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            return stem[:-1], "verb"
        if low.endswith("ied"):
            return low[:-3] + "y", "verb"
        return stem, "verb"
    if len(low) > 4 and low.endswith("ly"):
        return low, "adv"
    if len(low) > 3 and low.endswith("s") and not low.endswith("ss"):
        return low[:-1], "noun/verb"
    return low, "word"


def analyze_word_in_context(
    cue_text: str,
    surface: str,
    char_start: int = 0,
    char_end: int = 0,
    language: Language = "ja",
) -> dict[str, str]:
    """
    Analyze a clicked word within cue_text and return:
    { "lemma": str, "reading": str, "romaji_or_ipa": str, "pos": str }
    """
    clean_surface = surface.strip() or surface
    if not clean_surface and cue_text and 0 <= char_start < char_end <= len(cue_text):
        clean_surface = cue_text[char_start:char_end]

    # Resolve span in cue_text if char_start/char_end not provided or drifted
    if cue_text:
        if not (0 <= char_start < char_end <= len(cue_text)) or cue_text[char_start:char_end] != clean_surface:
            idx = cue_text.find(clean_surface)
            if idx >= 0:
                char_start = idx
                char_end = idx + len(clean_surface)

    if language == "en":
        from app.nlp.dictionary import get_english_meta

        lemma, pos_guess = _lemmatize_english(clean_surface)
        ipa, dict_pos = get_english_meta(clean_surface, lemma)
        return {
            "lemma": lemma,
            "reading": "",
            "romaji_or_ipa": ipa,
            "pos": dict_pos or pos_guess,
        }

    # Japanese analysis: prefer SudachiPy contextual morpheme analysis when available
    sudachi_tok, sudachi_mode = _get_sudachi()
    if sudachi_tok is not None and sudachi_mode is not None and cue_text:
        try:
            morphemes = sudachi_tok.tokenize(cue_text, sudachi_mode)
            overlapping = [
                m for m in morphemes if m.end() > char_start and m.begin() < char_end
            ]
            if overlapping:
                primary = overlapping[0]
                pos_tuple = primary.part_of_speech()
                pos_str = "-".join(p for p in pos_tuple[:2] if p and p != "*")
                if len(overlapping) == 1:
                    lemma = primary.dictionary_form() or clean_surface
                    reading = katakana_to_hiragana(primary.reading_form() or "")
                else:
                    # e.g., verb + passive/auxiliary (蔑ま + れる -> lemma 蔑む, surface reading さげすまれる)
                    tail_all_aux = all(
                        m.part_of_speech()[0] in ("助動詞", "助詞", "接尾辞")
                        or (
                            m.part_of_speech()[0] == "動詞"
                            and len(m.part_of_speech()) > 1
                            and m.part_of_speech()[1] == "非自立可能"
                        )
                        for m in overlapping[1:]
                    )
                    lemma = (
                        primary.dictionary_form()
                        if tail_all_aux
                        else "".join(m.surface() for m in overlapping)
                    )
                    # Unwrap Japanese short-causative (五段サ行化: 行かされる -> 行かす -> 行く, 泣かされた -> 泣かす -> 泣く)
                    if (
                        tail_all_aux
                        and pos_tuple[0] == "動詞"
                        and lemma.endswith(("かす", "がす", "たす", "なす", "ばす", "ます", "らす", "わす"))
                    ):
                        cand_lemma, _ = deinflect_japanese(clean_surface)
                        if cand_lemma != lemma and cand_lemma != clean_surface:
                            cand_m = sudachi_tok.tokenize(cand_lemma, sudachi_mode)
                            if (
                                len(cand_m) == 1
                                and cand_m[0].part_of_speech()[0] == "動詞"
                                and cand_m[0].dictionary_form() == cand_lemma
                            ):
                                lemma = cand_lemma
                    reading = katakana_to_hiragana(
                        "".join(m.reading_form() or m.surface() for m in overlapping)
                    )
                romaji = hiragana_to_romaji(reading) if reading else ""
                return {
                    "lemma": lemma,
                    "reading": reading,
                    "romaji_or_ipa": romaji,
                    "pos": pos_str or "語彙",
                }
        except Exception:
            pass

    # Pure-Python fallback contextual analysis
    from app.nlp.dictionary import get_japanese_meta

    lemma_guess, pos_guess = deinflect_japanese(clean_surface)
    dict_lemma, dict_reading, dict_pos = get_japanese_meta(clean_surface, lemma_guess)
    final_lemma = dict_lemma or lemma_guess
    reading = dict_reading if clean_surface == final_lemma and dict_reading else _surface_to_reading(clean_surface)
    if not reading and dict_reading:
        reading = dict_reading
    romaji = hiragana_to_romaji(reading) if reading else hiragana_to_romaji(clean_surface)
    return {
        "lemma": final_lemma,
        "reading": reading,
        "romaji_or_ipa": romaji,
        "pos": dict_pos or pos_guess,
    }
