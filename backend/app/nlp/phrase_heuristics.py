from __future__ import annotations

import re
from dataclasses import dataclass

from app.nlp.tokenizer import katakana_to_hiragana, tokenize_text
from app.schemas import Language, PhraseChunk


@dataclass(frozen=True)
class _JaPatternRule:
    pattern: re.Pattern[str]
    meaning_zh: str
    note: str


# Prefix matcher for attaching preceding content word (verb/adjective/noun stem, including passive/causative tails)
_VP = r"(?:[\u4e00-\u9fff\u3005]+[\u3041-\u309f]{0,7}|[\u30a1-\u30fc]{2,}[\u3041-\u309f]{0,5})"

_JA_PHRASE_RULES: list[_JaPatternRule] = [
    _JaPatternRule(
        re.compile(_VP + r"わけにはいかない"),
        "从情理、信念或立场上讲绝不能……",
        "〜わけにはいかない：表受心理底线、社会责任或客观情理约束而不能做某事",
    ),
    _JaPatternRule(
        re.compile(r"ないわけにはいかない"),
        "不能不……；非……不可",
        "〜ないわけにはいかない：双重否定表情理或道义上必须做某事",
    ),
    _JaPatternRule(
        re.compile(_VP + r"わけ(?:が|は)?ない"),
        "绝不可能……；哪有……的道理",
        "〜わけがない：基于常理强烈否定某种可能性",
    ),
    _JaPatternRule(
        re.compile(_VP + r"わけ(?:では|じゃ)ない"),
        "并非……；并不是说……",
        "〜わけではない：部分否定，委婉修正对方的极端推断",
    ),
    _JaPatternRule(
        re.compile(_VP + r"しかない"),
        "只能……；别无选择唯有……",
        "〜しかない：排除其他可能性，表达破釜沉舟或无奈的唯一选择",
    ),
    _JaPatternRule(
        re.compile(_VP + r"ざるを得ない"),
        "不得不……；迫不得已只能……",
        "〜ざるを得ない（N2）：虽不情愿但迫于形势不得不做",
    ),
    _JaPatternRule(
        re.compile(_VP + r"ことにな(?:る|った|っている)"),
        "结果变成……；按规定/安排决定……",
        "〜ことになる：客观情势发展或团体规则导致的决定与结果",
    ),
    _JaPatternRule(
        re.compile(_VP + r"ことに(?:する|した|している)"),
        "决定……；养成习惯坚持……",
        "〜ことにする：说话人凭主观意志做出的决定",
    ),
    _JaPatternRule(
        re.compile(_VP + r"ように(?:する|している|して)"),
        "尽量做到……；设法使……",
        "〜ようにする：为达成某目标而有意识地持续努力或留意",
    ),
    _JaPatternRule(
        re.compile(_VP + r"ようにな(?:る|った)"),
        "变得能够……；逐渐开始……",
        "〜ようになる：能力或习惯状态随时间发生转变",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:てしまう|てしまった|ちゃう|ちゃった|でしまう|でしまった|じゃう|じゃった)"),
        "彻底……完；不小心/遗憾地……了",
        "〜てしまう（口语缩约：ちゃう/じゃう）：表动作彻底完了，或带懊悔、意外语气",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:ておく|ておいた|とく|といた|でおく|どく)"),
        "提前做好……；姑且先……着",
        "〜ておく（口语缩约：とく/どく）：为后续需要预先做准备或暂且维持现状",
    ),
    _JaPatternRule(
        re.compile(_VP + r"かもしれない"),
        "也许……；说不定……",
        "〜かもしれない：表约 30%～50% 把握的推测，语气柔和",
    ),
    _JaPatternRule(
        re.compile(_VP + r"に違いない"),
        "一定……；毫无疑问……",
        "〜に違いない：基于经验或直觉做出的高度确信判断",
    ),
    _JaPatternRule(
        re.compile(_VP + r"に決まって(?:いる|る)"),
        "肯定……；用不着想必然……",
        "〜に決まっている（口语：に決まってる）：主观断定必然如此",
    ),
    _JaPatternRule(
        re.compile(_VP + r"の?おかげで"),
        "多亏了……；托……的福",
        "〜おかげで：引出带来积极、正面结果的原因（偶作反语）",
    ),
    _JaPatternRule(
        re.compile(_VP + r"の?せいで"),
        "都怪……；因为……导致不良后果",
        "〜せいで：引出造成消极负面结果的原因，常含责怪之意",
    ),
    _JaPatternRule(
        re.compile(_VP + r"つもり(?:だ|はない|だった)?"),
        "打算……；自以为……",
        "〜つもり：接动词原形表主观打算；接た形/の表「自以为/权当」",
    ),
    _JaPatternRule(
        re.compile(_VP + r"はず(?:が|は)?ない"),
        "不可能……；按理绝不会……",
        "〜はずがない：基于逻辑与已知事实否定可能性",
    ),
    _JaPatternRule(
        re.compile(_VP + r"っぱなし"),
        "一直……着不管；搁置原样",
        "〜っぱなし：动词ます形＋っぱなし，表动作后放任原状态未善后",
    ),
    _JaPatternRule(
        re.compile(_VP + r"の?ついでに"),
        "顺便……；借……之便",
        "〜ついでに：做主事时顺带做另一件事",
    ),
    _JaPatternRule(
        re.compile(_VP + r"の?くせに"),
        "明明……却……",
        "〜くせに：含不满、责备或轻视语气的逆接表达",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:なければ|なきゃ|なくちゃ)(?:ならない|いけない)?"),
        "必须……；不得不……",
        "〜なければならない（口语缩约：なきゃ/なくちゃ）：表达义务或必要",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:てはいけない|ちゃいけない|ちゃだめ|じゃだめ)"),
        "不可以……；禁止……",
        "〜てはいけない（口语：ちゃいけない/ちゃだめ）：禁止或劝阻某行为",
    ),
    _JaPatternRule(
        re.compile(_VP + r"ずにはいられない"),
        "禁不住……；情不自禁地……",
        "〜ずにはいられない（N1/N2）：情感或冲动无法抑制地自然流露",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:てたまらない|てしょうがない|てしかたがない)"),
        "……得不得了；非常……",
        "〜てたまらない／てしょうがない：形容生理或心理感受强烈到难以忍受",
    ),
    _JaPatternRule(
        re.compile(_VP + r"たばかり"),
        "刚刚才……",
        "〜たばかり：强调动作刚结束不久（主观心理感觉很近）",
    ),
    _JaPatternRule(
        re.compile(r"せっかく[\u3041-\u309f\u4e00-\u9fff]{0,8}(?:から|のに|だし)"),
        "好不容易……（所以/却……）",
        "せっかく〜から／のに：珍惜难得的机会，或惋惜白白辜负好意",
    ),
    _JaPatternRule(
        re.compile(r"にもかかわらず"),
        "尽管……却依然……",
        "〜にもかかわらず（N2）：不受前项条件制约，出现出乎意料的后项",
    ),
    _JaPatternRule(
        re.compile(r"かのように"),
        "宛如……一般；就好像……似的",
        "〜かのように：比喻与事实不符但表面极其相似的样子",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:てくる|てきた|ていく|ていった)"),
        "……起来／一直……过来；逐渐……下去",
        "〜てくる／ていく：表动作在空间远近或时间推移上的趋向变化",
    ),
    _JaPatternRule(
        re.compile(_VP + r"(?:てもらう|てくれる|てあげる|ていただく|てくださる)"),
        "请某人……／某人为我……",
        "授受补助动词：表达动作伴随的恩惠方向与人际立场",
    ),
    _JaPatternRule(
        re.compile(_VP + r"にすぎない"),
        "只不过是……罢了",
        "〜にすぎない：轻视或客观限定事物的程度与范围",
    ),
    _JaPatternRule(
        re.compile(_VP + r"とは限らない"),
        "未必……；不见得一定……",
        "〜とは限らない：指出存在例外，否定绝对化判断",
    ),
    _JaPatternRule(
        re.compile(r"だったんだ(?:よね|よ|ね)?"),
        "（原来/之前）是……来着",
        "だった（だ过去式）＋んだ（のだ口语说明/确认语气）",
    ),
]


@dataclass(frozen=True)
class _EnIdiomRule:
    pattern: re.Pattern[str]
    meaning_zh: str
    note: str


_EN_IDIOM_RULES: list[_EnIdiomRule] = [
    _EnIdiomRule(
        re.compile(r"\bcan(?:'t|not)\s+afford\s+to\b", re.IGNORECASE),
        "承受不起……的代价；绝不能……",
        "can't afford to do sth.：常指形势严峻，一旦做某事后果太重",
    ),
    _EnIdiomRule(
        re.compile(r"\bgive\s+up(?:\s+on)?\b", re.IGNORECASE),
        "放弃；对……死心",
        "give up (on sb./sth.)：高频短语动词，表停止尝试或放弃希望",
    ),
    _EnIdiomRule(
        re.compile(r"\bfigure\s+(?:it\s+|this\s+|that\s+)?out\b", re.IGNORECASE),
        "想出办法；弄明白，搞清楚",
        "figure out：口语极高频，指经思考解决难题或理解真相",
    ),
    _EnIdiomRule(
        re.compile(r"\bfind\s+out\b", re.IGNORECASE),
        "查明，发现，得知真相",
        "find out：强调经过探寻或偶然获知原本不知道的信息",
    ),
    _EnIdiomRule(
        re.compile(r"\blook(?:ing)?\s+forward\s+to\b", re.IGNORECASE),
        "期待，盼望",
        "look forward to + 名词/动名词（doing）：满怀欣喜地期盼某事",
    ),
    _EnIdiomRule(
        re.compile(r"\bend(?:ed|s|ing)?\s+up\b", re.IGNORECASE),
        "最终落得……结果；到头来",
        "end up + doing / adj. / prep.：往往指意料之外的最终结局",
    ),
    _EnIdiomRule(
        re.compile(r"\bturn(?:ed|s|ing)?\s+out\b", re.IGNORECASE),
        "结果证明是；原来是",
        "turn out (to be)：真相水落石出，常含出乎意料色彩",
    ),
    _EnIdiomRule(
        re.compile(r"\bmake(?:s|d)?\s+(?:no\s+|any\s+)?sense\b", re.IGNORECASE),
        "讲得通，合乎情理（make no sense：毫无道理）",
        "make sense：判断逻辑、行为或话语是否合理易懂",
    ),
    _EnIdiomRule(
        re.compile(r"\btake\s+care\s+of\b", re.IGNORECASE),
        "照顾，照料；妥善处理",
        "take care of：既可指照看某人，也可指搞定某项事务",
    ),
    _EnIdiomRule(
        re.compile(r"\brun(?:ning|s)?\s+out\s+of\b", re.IGNORECASE),
        "用光，耗尽（时间、耐心、物资等）",
        "run out of sth.：口语常用，表存量即将或已经见底",
    ),
    _EnIdiomRule(
        re.compile(r"\bcome\s+up\s+with\b", re.IGNORECASE),
        "想出，提出（主意、计划、答案）",
        "come up with：构思并拿出解决方案或创意",
    ),
    _EnIdiomRule(
        re.compile(r"\bput\s+up\s+with\b", re.IGNORECASE),
        "忍受，容忍，将就",
        "put up with：相当于 tolerate，口语更地道自然",
    ),
    _EnIdiomRule(
        re.compile(r"\bkeep\s+up\s+with\b", re.IGNORECASE),
        "跟上……的步伐/进度",
        "keep up with：不掉队，持续掌握最新动态",
    ),
    _EnIdiomRule(
        re.compile(r"\b(?:am|is|are|was|were)\s+supposed\s+to\b", re.IGNORECASE),
        "按理应该……；本应……",
        "be supposed to do：按规则、约定或常理期望应当发生（过去式常暗示实际未发生）",
    ),
    _EnIdiomRule(
        re.compile(r"\bno\s+wonder\b", re.IGNORECASE),
        "难怪，怪不得",
        "No wonder (that)...：恍然大悟某现象背后的原因",
    ),
    _EnIdiomRule(
        re.compile(r"\bas\s+long\s+as\b", re.IGNORECASE),
        "只要……；长达……",
        "as long as：引导条件状语从句，表核心前提条件",
    ),
    _EnIdiomRule(
        re.compile(r"\beven\s+though\b", re.IGNORECASE),
        "即使，尽管（事实如此）",
        "even though：引导让步状语从句，语气强于 though",
    ),
    _EnIdiomRule(
        re.compile(r"\ball\s+of\s+a\s+sudden\b", re.IGNORECASE),
        "突然之间，冷不防",
        "all of a sudden：口语叙事中替代 suddenly，画面感更强",
    ),
    _EnIdiomRule(
        re.compile(r"\bafter\s+all\b", re.IGNORECASE),
        "毕竟，终究，归根结底",
        "after all：补充说明不可忽视的理由，或表示结果终归如此",
    ),
    _EnIdiomRule(
        re.compile(r"\bon\s+purpose\b", re.IGNORECASE),
        "故意地，有意地",
        "on purpose：反义搭配为 by accident（偶然、无意中）",
    ),
]


def _reading_for_ja_span(span: str) -> str:
    toks = tokenize_text(span, language="ja")
    parts: list[str] = []
    for t in toks:
        parts.append(t.reading if t.reading else katakana_to_hiragana(t.surface))
    return "".join(parts)


def _dedupe_non_overlapping(candidates: list[PhraseChunk], text: str) -> list[PhraseChunk]:
    """Keep valid non-overlapping chunks, prioritizing longer spans first, then sorting by char_start."""
    valid: list[PhraseChunk] = []
    for c in candidates:
        if 0 <= c.char_start < c.char_end <= len(text) and text[c.char_start : c.char_end] == c.surface:
            valid.append(c)

    # Sort by length descending, then char_start ascending so fuller idiomatic spans win
    valid.sort(key=lambda p: (-(p.char_end - p.char_start), p.char_start))
    selected: list[PhraseChunk] = []
    for cand in valid:
        if any(
            not (cand.char_end <= existing.char_start or cand.char_start >= existing.char_end)
            for existing in selected
        ):
            continue
        selected.append(cand)

    selected.sort(key=lambda p: p.char_start)
    return selected


def extract_heuristic_phrases(text: str, language: Language = "ja") -> list[PhraseChunk]:
    """
    Zero-cost local heuristic extractor for N3-N1 Japanese grammar chunks & English idioms.
    Provides instant offline semantic phrase chunks before/without LLM batch calibration.
    """
    if not text:
        return []

    raw_chunks: list[PhraseChunk] = []
    if language == "en":
        for rule in _EN_IDIOM_RULES:
            for m in rule.pattern.finditer(text):
                surf = text[m.start() : m.end()]
                raw_chunks.append(
                    PhraseChunk(
                        surface=surf,
                        char_start=m.start(),
                        char_end=m.end(),
                        reading="",
                        meaning_zh=rule.meaning_zh,
                        note=rule.note,
                    )
                )
        return _dedupe_non_overlapping(raw_chunks, text)

    for rule in _JA_PHRASE_RULES:
        for m in rule.pattern.finditer(text):
            surf = text[m.start() : m.end()]
            raw_chunks.append(
                PhraseChunk(
                    surface=surf,
                    char_start=m.start(),
                    char_end=m.end(),
                    reading=_reading_for_ja_span(surf),
                    meaning_zh=rule.meaning_zh,
                    note=rule.note,
                )
            )

    return _dedupe_non_overlapping(raw_chunks, text)


# Alias for external callers
extract_phrases = extract_heuristic_phrases
