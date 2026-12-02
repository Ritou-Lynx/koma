from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from app.config import settings
from app.schemas import Language


# Built-in high-coverage Japanese core & colloquial dictionary:
# key -> (lemma, reading_hiragana, pos, meanings_zh)
_JA_CORE_DICT: dict[str, tuple[str, str, str, list[str]]] = {
    # Colloquial contractions & sentence-ending particles (anime/drama essentials)
    "ちゃう": (
        "てしまう",
        "ちゃう",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜てしまう」的约音：① 彻底做完某事；② 不小心、遗憾地做出某事",
            "接续：动词て形去掉「て」＋ちゃう（过去式：ちゃった）",
        ],
    ),
    "ちゃった": (
        "てしまった",
        "ちゃった",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜てしまった」的约音：已经做完了；不小心……了（常带懊悔、惊讶或干脆语气）",
        ],
    ),
    "じゃう": (
        "でしまう",
        "じゃう",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜でしまう」的约音（拨音/ガ・バ・マ行后）：彻底……；不小心……",
            "例：飲んじゃう（喝光/不小心喝掉）、死んじゃう",
        ],
    ),
    "じゃった": (
        "でしまった",
        "じゃった",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜でしまった」的约音：已经……了；一不小心……了",
        ],
    ),
    "てる": (
        "ている",
        "てる",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜ている」省略「い」：① 动作正在进行（正在……）；② 结果状态持续（已经……着）",
        ],
    ),
    "てた": (
        "ていた",
        "てた",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜ていた」省略「い」：当时正在……；之前一直……",
        ],
    ),
    "とく": (
        "ておく",
        "とく",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜ておく」的约音：① 提前做好准备；② 暂时保持原样放置",
        ],
    ),
    "どく": (
        "でおく",
        "どく",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜でおく」的约音：提前做好……（接拨音便/浊音て形后）",
        ],
    ),
    "なきゃ": (
        "なければ",
        "なきゃ",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜なければならない」的省略：必须……；不得不……（后常省略「ならない/いけない」）",
        ],
    ),
    "なくちゃ": (
        "なくては",
        "なくちゃ",
        "連語（口語縮約）",
        [
            "【口语缩略】「〜なくてはならない」的约音：非得……不可；必须……",
        ],
    ),
    "じゃん": (
        "じゃないか",
        "じゃん",
        "終助詞（口語）",
        [
            "【口语终助词】「〜じゃないか」的缩略：不是挺……嘛！明明就是……嘛！（表发现、肯定或轻快反问）",
        ],
    ),
    "っけ": (
        "っけ",
        "っけ",
        "終助詞",
        [
            "【终助词】用于回忆或向对方确认模糊记忆：……来着？是这样吗？",
        ],
    ),
    "っす": (
        "です",
        "っす",
        "助動詞（くだけた丁寧語）",
        [
            "【口语礼貌体】「です」的随意年轻化说法（常见于后辈对前辈、体育社团口吻）",
        ],
    ),
    "んだ": (
        "のだ",
        "んだ",
        "連語",
        [
            "【解释/强调语气】「のだ」的口语形：说明原因、背景、决心或要求对方解释（「是怎么回事」）",
        ],
    ),
    # Core anime & everyday vocabulary
    "せっかく": (
        "せっかく",
        "せっかく",
        "副詞",
        [
            "好不容易，难得，特意（含珍惜来之不易的机会、不愿白费之意）",
        ],
    ),
    "見つける": (
        "見つける",
        "みつける",
        "動詞（一段・他動詞）",
        [
            "找到，寻获，发现（原本隐藏或一直在寻找的事物）",
            "察觉到（他人的优点、目标等）",
        ],
    ),
    "夢": (
        "夢",
        "ゆめ",
        "名詞",
        [
            "梦，梦境",
            "梦想，理想，抱负",
        ],
    ),
    "諦める": (
        "諦める",
        "あきらめる",
        "動詞（一段・他動詞）",
        [
            "放弃，死心，断念（看清形势无奈作罢）",
        ],
    ),
    "言い訳": (
        "言い訳",
        "いいわけ",
        "名詞・スル動詞",
        [
            "借口，托词，辩解，分辩",
        ],
    ),
    "わけ": (
        "訳",
        "わけ",
        "名詞",
        [
            "原因，理由，道理，情由",
            "意思，含义",
            "（语法形式名词）构成「わけだ（难怪/也就是说）」「わけにはいかない（不能…）」「わけがない（不可能…）」",
        ],
    ),
    "はず": (
        "筈",
        "はず",
        "名詞",
        [
            "按理应该，本应（基于客观依据的合乎逻辑推断）",
            "「はずがない」：绝不可能，按理不会",
        ],
    ),
    "つもり": (
        "積もり",
        "つもり",
        "名詞",
        [
            "打算，计划，意图（接动词基本形/ない形）",
            "自以为，权当（接动词た形/名词＋の）",
        ],
    ),
    "さすが": (
        "流石",
        "さすが",
        "副詞・形容動詞",
        [
            "不愧是，果然名不虚传",
            "「さすがに」：饶是……也……；到底还是……",
        ],
    ),
    "やっぱり": (
        "矢張り",
        "やっぱり",
        "副詞",
        [
            "果然，果真（与预想一致）",
            "终归还是，思来想去还是……",
        ],
    ),
    "やはり": (
        "矢張り",
        "やはり",
        "副詞",
        [
            "果然，依然，还是（较「やっぱり」稍正式）",
        ],
    ),
    "まさか": (
        "真逆",
        "まさか",
        "副詞",
        [
            "难道，莫非，不会吧（表强烈意外或难以置信）",
            "万一，绝不（后接否定）",
        ],
    ),
    "とりあえず": (
        "取り敢えず",
        "とりあえず",
        "副詞",
        [
            "姑且，暂且，先（不管其他，眼下先把某事做了）",
        ],
    ),
    "一応": (
        "一応",
        "いちおう",
        "副詞",
        [
            "姑且，大致，起码，以防万一先……",
        ],
    ),
    "結局": (
        "結局",
        "けっきょく",
        "名詞・副詞",
        [
            "结果，归根结底，到头来",
        ],
    ),
    "大丈夫": (
        "大丈夫",
        "だいじょうぶ",
        "形容動詞",
        [
            "没关系，不要紧，放心，没问题",
            "委婉拒绝：不用了，谢谢",
        ],
    ),
    "本当": (
        "本当",
        "ほんとう",
        "名詞・形容動詞",
        [
            "真的，真实，实在，的确",
        ],
    ),
    "本気": (
        "本気",
        "ほんき",
        "名詞・形容動詞",
        [
            "认真，当真，动真格",
        ],
    ),
    "絶対": (
        "絶対",
        "ぜったい",
        "名詞・副詞",
        [
            "绝对，必定，断然",
        ],
    ),
    "無理": (
        "無理",
        "むり",
        "名詞・形容動詞",
        [
            "勉强，办不到，不可能；不合理",
            "「無理をする」：硬撑，过度勉强自己",
        ],
    ),
    "気持ち": (
        "気持ち",
        "きもち",
        "名詞",
        [
            "心情，心意，感情，感受；身体感觉（舒服/恶心）",
        ],
    ),
    "言葉": (
        "言葉",
        "ことば",
        "名詞",
        [
            "话语，言辞，台词；语言，词汇",
        ],
    ),
    "意味": (
        "意味",
        "いみ",
        "名詞・スル動詞",
        [
            "意思，含义，意义，价值",
        ],
    ),
    "理由": (
        "理由",
        "りゆう",
        "名詞",
        [
            "理由，原因，借口",
        ],
    ),
    "約束": (
        "約束",
        "やくそく",
        "名詞・スル動詞",
        [
            "约定，诺言，承诺；规则，惯例",
        ],
    ),
    "秘密": (
        "秘密",
        "ひみつ",
        "名詞・形容動詞",
        [
            "秘密，机密，隐私",
        ],
    ),
    "世界": (
        "世界",
        "せかい",
        "名詞",
        [
            "世界，天地；领域，圈子",
        ],
    ),
    "時間": (
        "時間",
        "じかん",
        "名詞",
        [
            "时间，时刻；小时，课时",
        ],
    ),
    "仲間": (
        "仲間",
        "なかま",
        "名詞",
        [
            "伙伴，同伴，志同道合的人",
        ],
    ),
    "友達": (
        "友達",
        "ともだち",
        "名詞",
        [
            "朋友，好友",
        ],
    ),
    "先輩": (
        "先輩",
        "せんぱい",
        "名詞",
        [
            "前辈，学长，学姐",
        ],
    ),
    "信じる": (
        "信じる",
        "しんじる",
        "動詞（一段・他動詞）",
        [
            "相信，信赖，确信",
        ],
    ),
    "守る": (
        "守る",
        "まもる",
        "動詞（五段・他動詞）",
        [
            "守护，保护；遵守（约定、规则）",
        ],
    ),
    "戦う": (
        "戦う",
        "たたかう",
        "動詞（五段・自動詞）",
        [
            "战斗，作战；与困难/命运抗争，竞赛",
        ],
    ),
    "逃げる": (
        "逃げる",
        "にげる",
        "動詞（一段・自動詞）",
        [
            "逃跑，逃走；逃避（责任、现实）",
        ],
    ),
    "変わる": (
        "変わる",
        "かわる",
        "動詞（五段・自動詞）",
        [
            "改变，变化，转变；与众不同",
        ],
    ),
    "変える": (
        "変える",
        "かえる",
        "動詞（一段・他動詞）",
        [
            "改变，变更，转换（人为使某事物变化）",
        ],
    ),
    "戻る": (
        "戻る",
        "もどる",
        "動詞（五段・自動詞）",
        [
            "返回，回到原处，恢复原状",
        ],
    ),
    "帰る": (
        "帰る",
        "かえる",
        "動詞（五段・自動詞）",
        [
            "回去，回家，归来",
        ],
    ),
    "助ける": (
        "助ける",
        "たすける",
        "動詞（一段・他動詞）",
        [
            "救助，拯救；帮助，支援",
        ],
    ),
    "探す": (
        "探す",
        "さがす",
        "動詞（五段・他動詞）",
        [
            "寻找，搜寻，物色",
        ],
    ),
    "選ぶ": (
        "選ぶ",
        "えらぶ",
        "動詞（五段・他動詞）",
        [
            "选择，挑选，推选",
        ],
    ),
    "決める": (
        "決める",
        "きめる",
        "動詞（一段・他動詞）",
        [
            "决定，选定，下决心",
        ],
    ),
    "忘れる": (
        "忘れる",
        "わすれる",
        "動詞（一段・他動詞）",
        [
            "忘记，遗忘；忘带（物品）",
        ],
    ),
    "覚える": (
        "覚える",
        "おぼえる",
        "動詞（一段・他動詞）",
        [
            "记住，学会，掌握；感到，体验到",
        ],
    ),
    "考える": (
        "考える",
        "かんがえる",
        "動詞（一段・他動詞）",
        [
            "思考，考虑，盘算，设想",
        ],
    ),
    "感じる": (
        "感じる",
        "かんじる",
        "動詞（一段）",
        [
            "感受到，觉得，察觉",
        ],
    ),
    "思う": (
        "思う",
        "おもう",
        "動詞（五段・他動詞）",
        [
            "认为，觉得，想；思念，挂念",
        ],
    ),
    "知る": (
        "知る",
        "しる",
        "動詞（五段・他動詞）",
        [
            "知道，了解，得知，认识",
        ],
    ),
    "分かる": (
        "分かる",
        "わかる",
        "動詞（五段・自動詞）",
        [
            "明白，理解，懂得，知晓",
        ],
    ),
    "行く": (
        "行く",
        "いく",
        "動詞（五段・自動詞）",
        [
            "去，前往，通行；进展顺利",
        ],
    ),
    "来る": (
        "来る",
        "くる",
        "動詞（カ変・自動詞）",
        [
            "来，到来；（接て形后）由远及近、一直持续至今或开始出现变化",
        ],
    ),
    "見る": (
        "見る",
        "みる",
        "動詞（一段・他動詞）",
        [
            "看，注视，观看；（接て形后「〜てみる」）尝试做某事",
        ],
    ),
    "言う": (
        "言う",
        "いう",
        "動詞（五段・他動詞）",
        [
            "说，讲，叫做，称作",
        ],
    ),
    "話す": (
        "話す",
        "はなす",
        "動詞（五段・他動詞）",
        [
            "交谈，讲述，说（某语言）",
        ],
    ),
    "聞く": (
        "聞く",
        "きく",
        "動詞（五段・他動詞）",
        [
            "听，听见；询问，打听；听从",
        ],
    ),
    "待つ": (
        "待つ",
        "まつ",
        "動詞（五段・他動詞）",
        [
            "等待，等候，期待",
        ],
    ),
    "持つ": (
        "持つ",
        "もつ",
        "動詞（五段・他動詞）",
        [
            "拿，握，持有，拥有；持久，撑得住",
        ],
    ),
    "使う": (
        "使う",
        "つかう",
        "動詞（五段・他動詞）",
        [
            "使用，运用，耗费",
        ],
    ),
    "作る": (
        "作る",
        "つくる",
        "動詞（五段・他動詞）",
        [
            "制作，制造，做（饭）；建立，撰写",
        ],
    ),
    "生きる": (
        "生きる",
        "いきる",
        "動詞（一段・自動詞）",
        [
            "活着，生存，生活；发挥作用，栩栩如生",
        ],
    ),
    "終わる": (
        "終わる",
        "おわる",
        "動詞（五段・自動詞）",
        [
            "结束，完结，告终",
        ],
    ),
    "始まる": (
        "始まる",
        "はじまる",
        "動詞（五段・自動詞）",
        [
            "开始，开幕，起源于",
        ],
    ),
    "続く": (
        "続く",
        "つづく",
        "動詞（五段・自動詞）",
        [
            "继续，持续，连绵不断；紧接着",
        ],
    ),
    "気づく": (
        "気づく",
        "きづく",
        "動詞（五段・自動詞）",
        [
            "察觉到，意识到，发觉；苏醒",
        ],
    ),
    "落ち着く": (
        "落ち着く",
        "おちつく",
        "動詞（五段・自動詞）",
        [
            "冷静下来，镇定；安顿，稳定",
        ],
    ),
    "間に合う": (
        "間に合う",
        "まにあう",
        "動詞（五段・自動詞）",
        [
            "赶得上，来得及；够用，派得上用场",
        ],
    ),
    "くせに": (
        "癖に",
        "くせに",
        "接続助詞",
        [
            "明明……却……（带有责备、轻蔑或不满语气）",
        ],
    ),
    "おかげ": (
        "お陰",
        "おかげ",
        "名詞",
        [
            "托……的福，多亏了……（带来积极结果的原因）",
        ],
    ),
    "せい": (
        "所為",
        "せい",
        "名詞",
        [
            "都怪……，因为……的缘故（导致消极不良结果的原因）",
        ],
    ),
    "まま": (
        "儘",
        "まま",
        "名詞",
        [
            "保持原样，依然……着（状态未改变就进行下一动作）",
        ],
    ),
    "ここ": ("ここ", "ここ", "代名詞", ["这里，此处；眼下这个关头"]),
    "そこ": ("そこ", "そこ", "代名詞", ["那里（离听话人近）；那一点"]),
    "あそこ": ("あそこ", "あそこ", "代名詞", ["那里，那边（离双方都远）"]),
    "だから": ("だから", "だから", "接続詞", ["所以，因此；正因为如此（口语中亦表强调「所以我不是说了嘛」）"]),
    "でも": ("でも", "でも", "接続詞・係助詞", ["但是，可是；即使……也……；……之类（举例）"]),
    "けど": ("けれど", "けど", "接続助詞", ["虽然……但是……；（句末柔和铺垫或省略后半句）"]),
}

# Built-in core English dictionary: lowercase key -> (ipa, pos, meanings_zh)
_EN_CORE_DICT: dict[str, tuple[str, str, list[str]]] = {
    "give": ("/ɡɪv/", "verb", ["给予，交给，提供", "「give up」：放弃，投降；「give in」：让步，屈服"]),
    "find": ("/faɪnd/", "verb", ["找到，发现，发觉；认为", "「find out」：查明，弄清楚"]),
    "figure": ("/ˈfɪɡjər/", "verb/noun", ["人物，数字，身材；认为，盘算", "「figure out」：想出，理解，弄明白"]),
    "dream": ("/driːm/", "noun/verb", ["梦，梦想，理想；做梦，梦想"]),
    "quit": ("/kwɪt/", "verb", ["放弃，停止，辞职，退出"]),
    "abandon": ("/əˈbændən/", "verb", ["放弃，抛弃，遗弃"]),
    "excuse": ("/ɪkˈskjuːs/", "noun/verb", ["借口，理由；原谅，宽恕"]),
    "matter": ("/ˈmætər/", "noun/verb", ["事情，问题，物质；要紧，有重大关系"]),
    "sense": ("/sens/", "noun/verb", ["感觉，意识，道理；察觉到", "「make sense」：讲得通，有道理，合乎情理"]),
    "mean": ("/miːn/", "verb/adj", ["意思是，意味着，打算；刻薄的，吝啬的"]),
    "suppose": ("/səˈpoʊz/", "verb", ["猜想，假设，认为", "「be supposed to」：按理应该，本应"]),
    "afford": ("/əˈfɔːrd/", "verb", ["买得起，承担得起（时间、后果等）", "「can't afford to」：承受不起……的代价，绝不能……"]),
    "worth": ("/wɜːrθ/", "adj/noun", ["值得……的；价值，意义"]),
    "realize": ("/ˈriːəlaɪz/", "verb", ["意识到，领悟；实现（梦想、计划）"]),
    "promise": ("/ˈprɑːmɪs/", "noun/verb", ["承诺，诺言；答应，保证，预示"]),
    "believe": ("/bɪˈliːv/", "verb", ["相信，认为，信任"]),
    "protect": ("/prəˈtekt/", "verb", ["保护，守护，防护"]),
    "hesitate": ("/ˈhezɪteɪt/", "verb", ["犹豫，踌躇，迟疑"]),
    "regret": ("/rɪˈɡret/", "verb/noun", ["后悔，遗憾，懊悔"]),
    "deserve": ("/dɪˈzɜːrv/", "verb", ["值得，应得，配得上"]),
    "barely": ("/ˈberli/", "adv", ["勉强才能，几乎不，刚刚"]),
    "eventually": ("/ɪˈventʃuəli/", "adv", ["最终，终究，到头来"]),
    "apparently": ("/əˈpærəntli/", "adv", ["据看来，显然，似乎"]),
    "otherwise": ("/ˈʌðərwaɪz/", "adv", ["否则，要不然；在其他方面"]),
    "turn": ("/tɜːrn/", "verb/noun", ["转动，转变；轮流", "「turn out」：结果证明是，原来是；「turn down」：拒绝"]),
    "end": ("/end/", "noun/verb", ["结束，尽头，目的", "「end up」：最终落得……境地，到头来"]),
    "hold": ("/hoʊld/", "verb/noun", ["握住，保持，举行", "「hold on」：等一下，坚持住；「hold back」：克制，隐瞒"]),
    "keep": ("/kiːp/", "verb", ["保持，继续，遵守，保管", "「keep up with」：跟上"]),
    "run": ("/rʌn/", "verb/noun", ["奔跑，运转，经营", "「run out of」：用光，耗尽；「run into」：偶遇，遭遇"]),
    "take": ("/teɪk/", "verb", ["拿，花费，采取，接受", "「take care of」：照顾，处理；「take for granted」：视为理所当然"]),
    "look": ("/lʊk/", "verb/noun", ["看，显得", "「look forward to」：期待，盼望；「look into」：调查"]),
    "come": ("/kʌm/", "verb", ["来，到达，出现", "「come up with」：想出（主意、办法）"]),
    "put": ("/pʊt/", "verb", ["放置，表达", "「put up with」：忍受，容忍；「put off」：推迟"]),
    "let": ("/let/", "verb", ["让，允许", "「let sb. down」：让某人失望"]),
    "count": ("/kaʊnt/", "verb/noun", ["计数，重要，有价值", "「count on」：指望，依靠"]),
}


def get_japanese_meta(surface: str, lemma_guess: str) -> tuple[str, str, str]:
    """Return (lemma, reading, pos) from built-in dictionary if known."""
    if surface in _JA_CORE_DICT:
        lemma, reading, pos, _ = _JA_CORE_DICT[surface]
        return lemma, reading, pos
    if lemma_guess in _JA_CORE_DICT:
        lemma, reading, pos, _ = _JA_CORE_DICT[lemma_guess]
        return lemma, reading, pos
    return "", "", ""


def get_english_meta(surface: str, lemma: str) -> tuple[str, str]:
    """Return (ipa, pos) from built-in English dictionary if known."""
    for key in (surface.lower().strip(), lemma.lower().strip()):
        if key in _EN_CORE_DICT:
            ipa, pos, _ = _EN_CORE_DICT[key]
            return ipa, pos
    return "", ""


def _query_jmdict_sqlite(
    db_path: Path, surface: str, lemma: str, reading: str
) -> list[str]:
    """Query optional external jmdict.sqlite safely across common table layouts."""
    if not db_path.exists():
        return []
    candidates = [c for c in dict.fromkeys([surface, lemma, reading]) if c]
    if not candidates:
        return []

    results: list[str] = []
    try:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=1.5)
        try:
            cur = conn.cursor()
            tables = {
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table in ("entries", "jmdict", "dictionary", "words"):
                if table not in tables:
                    continue
                cols = {
                    row[1]
                    for row in cur.execute(f"PRAGMA table_info({table})").fetchall()
                }
                gloss_col: Optional[str] = next(
                    (c for c in ("gloss_zh", "meaning_zh", "gloss", "meanings", "meaning", "definition") if c in cols),
                    None,
                )
                key_cols = [
                    c for c in ("kanji", "surface", "expression", "keb", "lemma", "reading", "reb", "kana") if c in cols
                ]
                if not gloss_col or not key_cols:
                    continue

                placeholders = ",".join("?" for _ in candidates)
                where_clause = " OR ".join(f"{col} IN ({placeholders})" for col in key_cols)
                params = candidates * len(key_cols)
                rows = cur.execute(
                    f"SELECT {gloss_col} FROM {table} WHERE {where_clause} LIMIT 8",
                    params,
                ).fetchall()
                for (val,) in rows:
                    if val:
                        text_val = str(val).strip()
                        if text_val and text_val not in results:
                            results.append(text_val)
                if results:
                    break
        finally:
            conn.close()
    except Exception:
        return []
    return results


def lookup_offline(
    surface: str,
    lemma: str = "",
    reading: str = "",
    language: Language = "ja",
) -> list[str]:
    """
    Millisecond-latency offline dictionary lookup.
    1. Queries optional external settings.data_dir / 'jmdict.sqlite' if present.
    2. Queries built-in high-coverage JP/EN core & colloquial dictionary.
    3. Appends automatic inflection/conjugation restoration notes when surface != lemma.
    """
    clean_surface = surface.strip()
    clean_lemma = lemma.strip() or clean_surface
    if not clean_surface:
        return []

    meanings: list[str] = []

    if language == "en":
        for key in dict.fromkeys([clean_surface.lower(), clean_lemma.lower()]):
            if key in _EN_CORE_DICT:
                for m in _EN_CORE_DICT[key][2]:
                    if m not in meanings:
                        meanings.append(m)
        if clean_surface.lower() != clean_lemma.lower():
            note = f"词形还原：{clean_surface} → 原形 {clean_lemma}"
            if note not in meanings:
                meanings.append(note)
        return meanings

    # 1. External JMdict SQLite (if user placed jmdict.sqlite in data_dir)
    sqlite_path = settings.data_dir / "jmdict.sqlite"
    ext_hits = _query_jmdict_sqlite(sqlite_path, clean_surface, clean_lemma, reading)
    for hit in ext_hits:
        if hit not in meanings:
            meanings.append(hit)

    # 2. Built-in core & colloquial Japanese dictionary
    from app.nlp.tokenizer import deinflect_japanese, hiragana_to_romaji

    deinflected_lemma, pos_hint = deinflect_japanese(clean_surface)
    lookup_keys = list(
        dict.fromkeys([clean_surface, clean_lemma, deinflected_lemma, reading])
    )
    for key in lookup_keys:
        if key and key in _JA_CORE_DICT:
            _lem, _read, _pos, glosses = _JA_CORE_DICT[key]
            for g in glosses:
                if g not in meanings:
                    meanings.append(g)

    # Check colloquial suffix inside inflected surface (e.g., 行っちゃった -> ちゃう/ちゃった)
    for colloq_suffix in ("ちゃった", "ちゃう", "じゃった", "じゃう", "なきゃ", "なくちゃ", "てる", "てた", "とく", "どく", "じゃん", "っけ"):
        if clean_surface != colloq_suffix and clean_surface.endswith(colloq_suffix):
            if colloq_suffix in _JA_CORE_DICT:
                colloq_note = _JA_CORE_DICT[colloq_suffix][3][0]
                if colloq_note not in meanings:
                    meanings.append(colloq_note)
            break

    # 3. Inflection restoration note
    target_lemma = clean_lemma if clean_lemma != clean_surface else deinflected_lemma
    if target_lemma and target_lemma != clean_surface:
        rom = hiragana_to_romaji(reading) if reading else ""
        rom_part = f"（{reading} / {rom}）" if reading and rom else ""
        inflect_note = f"活用还原：{clean_surface}{rom_part} ← 原形「{target_lemma}」[{pos_hint}]"
        if inflect_note not in meanings:
            meanings.append(inflect_note)

    return meanings
