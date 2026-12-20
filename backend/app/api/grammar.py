from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from app.ai.router import ai_router, strip_think_blocks
from app.config import settings
from app.schemas import (
    GrammarClusterDetail,
    GrammarClusterSummary,
    GrammarCorpusMatch,
    GrammarPracticeItem,
    GrammarPracticeRequest,
    GrammarPracticeResponse,
    GrammarSubItem,
    UpdateGrammarProgressRequest,
)
from app.session_store import session_store
from app.study.logger import study_logger, write_feishu_inbox_markdown

router = APIRouter(prefix="/api/grammar", tags=["grammar"])

_SEED_CLUSTERS: list[dict[str, Any]] = [
    {
        "cluster_id": "n4-voice-system-matrix",
        "level": "N4",
        "category": "变形",
        "title": "可能 · 被动 · 使役 · 使役被动",
        "summary": "",
        "is_seed": True,
        "patterns": [
            "させられる",
            "せられる",
            "かされる",
            "がされる",
            "たされる",
            "なされる",
            "ばされる",
            "まされる",
            "らされる",
            "わされる",
            "こさせられる",
        ],
        "search_regex": r"(?:[いきぎしじちぢにひびぴみりえけげせぜてでねへべぺめれあかがさざただなはばぱまやらわ](?:せられる|させられる|[かさたなばまやらわがざだ]される))",
        "sub_items": [
            {
                "id": "godan-causative-passive-contraction",
                "label": "五段使役被动约音（書かせられる → 書かされる）",
                "is_exception": True,
            },
            {
                "id": "su-ending-no-contraction",
                "label": "「す」词尾不约音（話す → 話させられる）",
                "is_exception": True,
            },
            {
                "id": "u-ending-wa-shift",
                "label": "「う」词尾未然形变「わ」（買う → 買わせる / 買わされる）",
                "is_exception": True,
            },
            {
                "id": "intransitive-adversative-passive",
                "label": "自动词受害被动助词「に」（雨に降られた）",
                "is_exception": True,
            },
            {
                "id": "causative-particle-ni-vs-wo",
                "label": "使役句助词：自动词「を」vs 他动词「に」",
                "is_exception": False,
            },
        ],
        "markdown_body": """| 分类 | 原形 | 可能 | 被动 | 使役 | 使役被动 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 五段 | 書く | 書**け**る | 書**か**れる | 書**か**せる | 書**かされる**（書かせられる） |
| 五段（う） | 買う | 買**え**る | 買**わ**れる | 買**わ**せる | 買**わされる** |
| 五段（す） | 話す | 話**せ**る | 話**さ**れる | 話**さ**せる | **話させられる**（不约音） |
| 一段 | 食べる | 食べ**られる** | 食べ**られる** | 食べ**させる** | 食べ**させられる** |
| サ变 | する | **できる** | **される** | **させる** | **させられる** |
| カ变 | 来る | **こ**られる | **こ**られる | **こ**させる | **こ**させられる |

| 句式 | 助词结构 | 例句 |
| :--- | :--- | :--- |
| 被动 | B は A **に** V-(ら)れる | 母**に**日記を見られた。 |
| 使役（自动词） | A は B **を** V-(さ)せる | 子供**を**歩かせる。 |
| 使役（他动词） | A は B **に** N を V-(さ)せる | 部長は私**に**報告書を書かせた。 |
| 使役被动 | B は A **に** N を V-(さ)せられる | 私は部長**に**報告書を書かされた。 |
""",
    },
    {
        "cluster_id": "n4-honorific-prefix-matrix",
        "level": "N4",
        "category": "敬语",
        "title": "お/ご 前缀与特殊敬语",
        "summary": "",
        "is_seed": True,
        "patterns": [
            "いらっしゃる",
            "おっしゃる",
            "なさる",
            "くださる",
            "ご覧になる",
            "召し上がる",
            "拝見する",
            "伺う",
        ],
        "search_regex": r"(?:いらっしゃ(?:る|い|います)|おっしゃ(?:る|い|います)|ご覧にな|召し上が|拝見し|伺(?:い|った|います))",
        "sub_items": [
            {
                "id": "o-prefix-sino-exceptions",
                "label": "音读词加「お」：お電話・お返事・お食事・お時間・お料理・お散歩",
                "is_exception": True,
            },
            {
                "id": "go-prefix-wago-exceptions",
                "label": "训读词加「ご」：ごゆっくり・ごもっとも",
                "is_exception": True,
            },
            {
                "id": "irregular-sonkeigo-i-stem",
                "label": "特殊五段接ます变「い」（いらっしゃいます・おっしゃいます）",
                "is_exception": True,
            },
            {
                "id": "miru-kiku-iu-triad",
                "label": "見る（ご覧になる / 拝見する）・聞く（伺う）・言う（おっしゃる / 申す）",
                "is_exception": False,
            },
        ],
        "markdown_body": """| 规则 | 词例 |
| :--- | :--- |
| お + 和语 | お名前、お仕事、お休み、お忙しい |
| ご + 汉语 | ご案内、ご連絡、ご確認、ご住所 |
| **特例：汉语加 お** | **お電話、お返事、お食事、お時間、お料理、お部屋、お元気、お散歩、お掃除、お洗濯** |
| **特例：和语加 ご** | **ごゆっくり、ごもっとも** |
| 美化语 | お茶、お酒、お金、お水、お弁当 |

| 原形 | 尊他 | 自谦 | 郑重 |
| :--- | :--- | :--- | :--- |
| 行く・来る | いらっしゃる | 伺う | 参る |
| いる | いらっしゃる | — | おる |
| 言う | おっしゃる | 申し上げる | 申す |
| 見る | ご覧になる | 拝見する | — |
| 聞く・訪ねる | お聞きになる | 伺う | — |
| 食べる・飲む | 召し上がる | いただく | — |
| する | なさる | いたす | いたす |
| くれる / あげる | くださる | 差し上げる | — |
| 知っている | ご存知だ | 存じ上げる | 存じる |
""",
    },
    {
        "cluster_id": "n3-cause-nuance-cluster",
        "level": "N3",
        "category": "辨析",
        "title": "おかげで · せいで · ばかりに · ものだから",
        "summary": "",
        "is_seed": True,
        "patterns": ["おかげで", "おかげだ", "せいで", "せいだ", "ばかりに", "ものだから", "もんだから"],
        "search_regex": r"(?:おかげ[でだか]|せい[でだか]|ばかりに|ものだから|もんだから)",
        "sub_items": [
            {
                "id": "okagede-vs-seide-irony",
                "label": "おかげで / せいで 接名词均加「の」",
                "is_exception": False,
            },
            {
                "id": "bakarini-regret-constraint",
                "label": "〜ばかりに：懊悔坏结果，后项禁接意志/命令",
                "is_exception": True,
            },
            {
                "id": "monodakara-excuse-na-adj",
                "label": "〜ものだから：辩解理由，名词与な形均接「な」",
                "is_exception": True,
            },
        ],
        "markdown_body": """| 句型 | 特殊接续 | 语感与限制 | 例句 |
| :--- | :--- | :--- | :--- |
| **おかげで** | な形+な / **名+の** | 正面感激 | 先生**のおかげで**合格できた。 |
| **せいで** | な形+な / **名+の** | 负面怪罪 | 遅れ**のせいで**遅刻した。 |
| **ばかりに** | な形+な / 名+である | 悔恨，后项禁意志 | 嘘をついた**ばかりに**親友を失った。 |
| **ものだから** | な形+な / **名+な** | 解释苦衷（口语もんだから） | バスが来なかった**ものだから**遅れました。 |
""",
    },
]


def _parse_frontmatter_cluster(md_path: Path, base_dir: Path) -> Optional[dict[str, Any]]:
    """Support dropping standalone .md cluster files with YAML frontmatter directly into grammar/clusters/."""
    try:
        raw = md_path.read_text(encoding="utf-8").replace("\r\n", "\n").lstrip("\ufeff")
    except OSError:
        return None
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---\n"):
        end = raw.find("\n---\n", 4)
        if end > 0:
            for line in raw[4:end].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.strip().strip("\"'")
            body = raw[end + 5 :].lstrip("\n")

    cid = meta.get("cluster_id") or md_path.stem
    title = meta.get("title") or md_path.stem
    level = meta.get("level") or "N3"
    category = meta.get("category") or "蓝宝书语法簇"
    summary = meta.get("summary") or ""
    patterns_raw = meta.get("patterns") or ""
    patterns = [p.strip() for p in patterns_raw.split(",") if p.strip()]
    return {
        "cluster_id": cid,
        "level": level,
        "category": category,
        "title": title,
        "summary": summary,
        "file": str(md_path.relative_to(base_dir)).replace("\\", "/"),
        "patterns": patterns,
        "search_regex": meta.get("search_regex") or "",
        "sub_items": [],
        "markdown_body": body,
        "is_seed": False,
    }


def load_all_clusters() -> list[dict[str, Any]]:
    g_dir = settings.grammar_dir
    index_fp = g_dir / "index.json"
    loaded: dict[str, dict[str, Any]] = {}

    if index_fp.exists():
        try:
            raw_idx = json.loads(index_fp.read_text(encoding="utf-8").lstrip("\ufeff"))
            entries = raw_idx.get("clusters") if isinstance(raw_idx, dict) else raw_idx
            if isinstance(entries, list):
                for item in entries:
                    if not isinstance(item, dict) or not item.get("cluster_id"):
                        continue
                    cid = str(item["cluster_id"]).strip()
                    body = str(item.get("markdown_body") or "")
                    rel_file = str(item.get("file") or "").strip()
                    if not body and rel_file:
                        cand_fp = (g_dir / rel_file).resolve()
                        if cand_fp.is_relative_to(g_dir.resolve()) and cand_fp.is_file():
                            body = cand_fp.read_text(encoding="utf-8")
                            # Strip YAML frontmatter if present in external .md
                            if body.startswith("---\n"):
                                fm_end = body.find("\n---\n", 4)
                                if fm_end > 0:
                                    body = body[fm_end + 5 :].lstrip("\n")
                    entry = dict(item)
                    entry["markdown_body"] = body
                    entry["is_seed"] = False
                    loaded[cid] = entry
        except Exception:
            pass

    # Also auto-discover loose markdown files in grammar_dir/clusters/*.md
    clusters_subdir = g_dir / "clusters"
    if clusters_subdir.is_dir():
        for md_fp in sorted(clusters_subdir.glob("*.md")):
            if md_fp.stem in loaded:
                continue
            parsed = _parse_frontmatter_cluster(md_fp, g_dir)
            if parsed:
                loaded[parsed["cluster_id"]] = parsed

    # Merge built-in seeds if not overridden by user's extracted Blue Book files
    for seed in _SEED_CLUSTERS:
        if seed["cluster_id"] not in loaded:
            loaded[seed["cluster_id"]] = dict(seed)

    return list(loaded.values())


def find_corpus_matches(cluster: dict[str, Any], limit: int = 8) -> list[GrammarCorpusMatch]:
    """Scan local Echo cached Japanese episodes for authentic dialogue lines matching this grammar cluster."""
    regex_str = str(cluster.get("search_regex") or "").strip()
    patterns = [str(p).strip() for p in (cluster.get("patterns") or []) if str(p).strip()]
    compiled_re: Optional[re.Pattern[str]] = None
    if regex_str:
        try:
            compiled_re = re.compile(regex_str)
        except re.error:
            compiled_re = None

    if not compiled_re and not patterns:
        return []

    matches: list[GrammarCorpusMatch] = []
    seen_texts: set[str] = set()

    for summary in session_store.list_recent(limit=40):
        if summary.language != "ja":
            continue
        rec = session_store.get(summary.session_id)
        if rec is None:
            continue
        ep_label = (
            f"{rec.title} · {rec.episode}"
            if rec.episode and rec.episode not in rec.title
            else rec.title
        )
        for cue in rec.data.cues:
            txt = cue.text.strip()
            if not txt or txt in seen_texts:
                continue
            matched_span = ""
            for pat in patterns:
                if pat in txt:
                    matched_span = pat
                    break
            if not matched_span and compiled_re:
                m = compiled_re.search(txt)
                if m:
                    matched_span = m.group(0)
            if matched_span:
                seen_texts.add(txt)
                matches.append(
                    GrammarCorpusMatch(
                        session_id=rec.session_id,
                        episode_title=ep_label,
                        cue_index=cue.index,
                        start_ms=cue.start_ms,
                        text=txt,
                        translation=cue.translation,
                        matched_span=matched_span,
                    )
                )
                if len(matches) >= limit:
                    return matches
    return matches


def _to_summary(raw: dict[str, Any], prog_map: dict[str, dict[str, Any]]) -> GrammarClusterSummary:
    cid = str(raw["cluster_id"])
    subs = raw.get("sub_items") or []
    exc_cnt = sum(1 for s in subs if isinstance(s, dict) and s.get("is_exception"))
    prog = prog_map.get(cid) or {}
    mastery_val = prog.get("mastery")
    if mastery_val not in ("未学", "模糊", "掌握"):
        mastery_val = "未学"
    return GrammarClusterSummary(
        cluster_id=cid,
        level=str(raw.get("level") or "N3"),
        category=str(raw.get("category") or "语法簇"),
        title=str(raw.get("title") or cid),
        summary=str(raw.get("summary") or ""),
        sub_item_count=len(subs),
        exception_count=exc_cnt,
        mastery=mastery_val,  # type: ignore[arg-type]
        weak_sub_items=list(prog.get("weak_sub_items") or []),
        note=str(prog.get("note") or ""),
        is_seed=bool(raw.get("is_seed", False)),
        updated_at=str(prog.get("updated_at") or ""),
    )


@router.get("/clusters", response_model=list[GrammarClusterSummary])
def list_grammar_clusters(
    q: Optional[str] = Query(default=None),
    level: Optional[str] = Query(default=None),
) -> list[GrammarClusterSummary]:
    clusters = load_all_clusters()
    prog_map = study_logger.get_grammar_progress_map()
    needle = (q or "").strip().lower()
    lvl = (level or "").strip().upper()

    out: list[GrammarClusterSummary] = []
    for c in clusters:
        if lvl and lvl != "ALL" and lvl not in str(c.get("level") or "").upper():
            continue
        if needle:
            hay = " ".join(
                [
                    str(c.get("title") or ""),
                    str(c.get("summary") or ""),
                    str(c.get("category") or ""),
                    str(c.get("markdown_body") or ""),
                    " ".join(str(p) for p in (c.get("patterns") or [])),
                ]
            ).lower()
            if needle not in hay:
                continue
        out.append(_to_summary(c, prog_map))
    return out


@router.get("/clusters/{cluster_id}", response_model=GrammarClusterDetail)
def get_grammar_cluster_detail(cluster_id: str) -> GrammarClusterDetail:
    clusters = load_all_clusters()
    found = next((c for c in clusters if str(c.get("cluster_id")) == cluster_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail=f"未找到语法簇: {cluster_id}")

    prog_map = study_logger.get_grammar_progress_map()
    base = _to_summary(found, prog_map)
    sub_items = [
        GrammarSubItem(
            id=str(s.get("id") or f"sub_{idx}"),
            label=str(s.get("label") or ""),
            is_exception=bool(s.get("is_exception", False)),
        )
        for idx, s in enumerate(found.get("sub_items") or [])
        if isinstance(s, dict) and s.get("label")
    ]
    corpus_matches = find_corpus_matches(found, limit=8)

    return GrammarClusterDetail(
        **base.model_dump(),
        markdown_body=str(found.get("markdown_body") or ""),
        sub_items=sub_items,
        corpus_matches=corpus_matches,
    )


@router.put("/clusters/{cluster_id}/progress", response_model=GrammarClusterDetail)
def update_cluster_progress(
    cluster_id: str,
    req: UpdateGrammarProgressRequest,
) -> GrammarClusterDetail:
    clusters = load_all_clusters()
    found = next((c for c in clusters if str(c.get("cluster_id")) == cluster_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail=f"未找到语法簇: {cluster_id}")

    updated_prog = study_logger.upsert_grammar_progress(
        cluster_id=cluster_id,
        mastery=req.mastery,
        weak_sub_items=req.weak_sub_items,
        note=req.note,
    )
    try:
        from app.study.github_sync import github_sync

        github_sync.notify_change()
    except Exception:
        pass

    # Resolve human-readable labels for weak sub-items
    sub_lookup = {
        str(s.get("id")): str(s.get("label"))
        for s in (found.get("sub_items") or [])
        if isinstance(s, dict)
    }
    weak_labels = [sub_lookup.get(wid, wid) for wid in updated_prog["weak_sub_items"]]

    if req.set_as_today_focus:
        ctx_file = settings.data_dir / "active_study_context.json"
        existing: dict[str, Any] = {}
        if ctx_file.exists():
            try:
                existing = json.loads(ctx_file.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing["updated_at"] = datetime.now(timezone.utc).isoformat()
        existing["active_grammar_focus"] = {
            "cluster_id": cluster_id,
            "title": found.get("title"),
            "level": found.get("level"),
            "mastery": updated_prog["mastery"],
            "weak_points": weak_labels,
            "note": updated_prog["note"],
            "markdown_body": str(found.get("markdown_body") or "")[:4000],
        }
        try:
            ctx_file.write_text(
                json.dumps(existing, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    if req.write_to_inbox:
        res_map = {"掌握": "对", "模糊": "错", "未学": "不会"}
        res_label = res_map.get(updated_prog["mastery"], "错")
        memo_parts: list[str] = []
        if weak_labels:
            memo_parts.append("重点突破特例：" + "；".join(weak_labels[:4]))
        if updated_prog["note"]:
            memo_parts.append(updated_prog["note"])
        memo_str = " | ".join(memo_parts) if memo_parts else "已在回声完成全景对照表复盘"
        write_feishu_inbox_markdown(
            subject="日语",
            body_lines=[
                f"- 知识点：{found.get('title')} | 结果：{res_label} | 备注：{memo_str}",
                "口语：没做 | 备注：回声语法全景库专项点播",
                "纠正：\n- 无",
                f"新发现的问题：{memo_str}",
            ],
        )

    return get_grammar_cluster_detail(cluster_id)


_PRACTICE_SYS_PROMPT = (
    "你是严谨的日语语法对比教练。用户刚刚看完了语法全景对照表，并圈出了自己最容易混淆的特例。"
    "请严格围绕用户指定的易错特例，设计横向对比辨析或变形填空题（不要孤立考太简单的常规规则）。"
    "只输出 JSON 数组，每项格式为："
    '{"question": "题干（日语句子请给汉字标注平假名括号，如 読(よ)む）", '
    '"options": ["A. ...", "B. ...", "C. ...", "D. ..."], '
    '"answer": "正确选项及完整正确日语句子", '
    '"explanation": "一两句话点破为什么选这个（对比其他干扰项的变形或助词差异）", '
    '"target_point": "考察的具体特例名"}'
)


def _fallback_practice_items(cluster: dict[str, Any], weak_labels: list[str]) -> list[GrammarPracticeItem]:
    cid = str(cluster.get("cluster_id") or "")
    if cid == "n4-voice-system-matrix":
        return [
            GrammarPracticeItem(
                question="【五段约音 vs す词尾特例】上司硬逼着我在会议上发言（話(はな)す）。下列哪句变形是唯一正确的？",
                options=[
                    "A. 会議で無理やり話さされた。",
                    "B. 会議で無理やり話させられた。",
                    "C. 会議で無理やり話せられた。",
                    "D. 会議で無理やり話された。",
                ],
                answer="B. 会議で無理やり話させられた。",
                explanation="五段动词一般可约音为「〜される」（如書かされる），唯独以「す」结尾的动词（話す・出す）绝不能约音成 ×話さされる，必须用完整形「話させられる」。",
                target_point="「す」结尾五段动词绝不约音特例",
            ),
            GrammarPracticeItem(
                question="【被动 vs 使役 vs 使役被动横向区分】表达“我被妈妈逼着喝了不爱喝的牛奶（飲(の)む）”，助词与词尾搭配正确的是？",
                options=[
                    "A. 私は母に嫌いな牛乳を飲まされた。",
                    "B. 私は母を嫌いな牛乳に飲ませた。",
                    "C. 私は母に嫌いな牛乳が飲まれた。",
                    "D. 私は母から嫌いな牛乳を飲ませた。",
                ],
                answer="A. 私は母に嫌いな牛乳を飲まされた。",
                explanation="被迫做某事用使役被动：飲む（五段む）→ 飲ませられる 约音为「飲まされる」；强迫者“妈妈”用助词「に」，宾语“牛奶”保留「を」。",
                target_point="一类五段使役被动さ约音与助词格位",
            ),
        ]
    target_desc = weak_labels[0] if weak_labels else str(cluster.get("title") or "核心辨析")
    return [
        GrammarPracticeItem(
            question=f"请结合上方《{cluster.get('title')}》全景表，针对「{target_desc}」自拟一句贴近日常生活的例句并对照接续规则自检。",
            options=[],
            answer="请核对全景表中的接续形态与特殊例外红线。",
            explanation="当前未检测到在线大模型通道，已切换为离线自检卡；配置 Codex / AGY / API 后可实时生成无限变式对比题。",
            target_point=target_desc,
        )
    ]


@router.post("/clusters/{cluster_id}/practice", response_model=GrammarPracticeResponse)
async def generate_cluster_practice(
    cluster_id: str,
    req: GrammarPracticeRequest,
) -> GrammarPracticeResponse:
    clusters = load_all_clusters()
    found = next((c for c in clusters if str(c.get("cluster_id")) == cluster_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail=f"未找到语法簇: {cluster_id}")

    sub_lookup = {
        str(s.get("id")): str(s.get("label"))
        for s in (found.get("sub_items") or [])
        if isinstance(s, dict)
    }
    weak_labels = [sub_lookup.get(wid, wid) for wid in req.weak_sub_items if wid]
    count = max(2, min(6, req.count))

    focus_block = (
        "\n".join(f"- {lbl}" for lbl in weak_labels)
        if weak_labels
        else "重点考察该语法簇中的特殊变形例外与易混助词/近义项对比"
    )
    extra = f"\n用户补充要求：{req.focus_instruction.strip()}" if req.focus_instruction.strip() else ""

    prompt = (
        f"语法簇标题：{found.get('title')}\n"
        f"全景参考表：\n{str(found.get('markdown_body') or '')[:3500]}\n\n"
        f"用户圈出的薄弱/易混特例：\n{focus_block}{extra}\n\n"
        f"请生成 {count} 道高质量横向对比选择题，只返回 JSON 数组。"
    )

    raw_resp, provider = await ai_router.complete(
        dimension="ask",
        prompt=prompt,
        system_prompt=_PRACTICE_SYS_PROMPT,
        timeout=45.0,
    )

    items: list[GrammarPracticeItem] = []
    if provider != "heuristic" and raw_resp:
        cleaned = strip_think_blocks(raw_resp).strip()
        fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL | re.IGNORECASE)
        if fence:
            cleaned = fence.group(1).strip()
        arr_start = cleaned.find("[")
        arr_end = cleaned.rfind("]")
        if 0 <= arr_start < arr_end:
            try:
                parsed = json.loads(cleaned[arr_start : arr_end + 1])
                if isinstance(parsed, list):
                    for row in parsed:
                        if isinstance(row, dict) and row.get("question"):
                            opts = row.get("options")
                            items.append(
                                GrammarPracticeItem(
                                    question=str(row["question"]).strip(),
                                    options=[str(o) for o in opts] if isinstance(opts, list) else [],
                                    answer=str(row.get("answer") or "").strip(),
                                    explanation=str(row.get("explanation") or "").strip(),
                                    target_point=str(row.get("target_point") or "").strip(),
                                )
                            )
            except json.JSONDecodeError:
                pass

    if not items:
        items = _fallback_practice_items(found, weak_labels)
        provider = "offline-seed"

    return GrammarPracticeResponse(
        cluster_id=cluster_id,
        provider=provider,
        items=items,
    )
