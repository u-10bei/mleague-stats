import itertools

import pandas as pd
import streamlit as st

from db import (
    get_common_games,
    get_connection,
    get_head_to_head,
    get_latest_table_player_ids,
    show_sidebar_navigation,
)

st.set_page_config(
    page_title="対戦スコア | Mリーグダッシュボード",
    page_icon="🀄",
    layout="wide",
)

show_sidebar_navigation()

MAX_PLAYERS = 4

# 集計範囲 -> 合算するステージ (None は全部)。称号ランキングと同じ区分。
STAGES = {
    "全ステージ": None,
    "レギュラーシーズン": ("regular",),
    "ポストシーズン（セミファイナル・ファイナル）": ("semifinal", "final"),
}
STAGE_LABEL = {"regular": "レギュラー", "semifinal": "セミファイナル", "final": "ファイナル"}

# キャラクターシートと同じ配色。上回っている側を緑、下回っている側を赤にする。
HIGH_RGB = (31, 111, 92)    # #1f6f5c
LOW_RGB = (168, 64, 47)     # #a8402f


@st.cache_data(show_spinner=False)
def load_roster():
    """選べる選手 (1 対局以上ある人) と、選べる期間、初期表示の 4 人。"""
    con = get_connection(readonly_local=True)
    try:
        players = pd.read_sql_query("""
            SELECT p.player_id, p.player_name, COUNT(*) AS games
            FROM game_results gr
            JOIN players p ON p.player_id = gr.player_id
            GROUP BY p.player_id, p.player_name
            ORDER BY p.player_name
        """, con)
        seasons = [r[0] for r in con.execute(
            "SELECT DISTINCT season FROM game_results ORDER BY season DESC")]
        latest = get_latest_table_player_ids(conn=con)
    finally:
        con.close()
    return players, seasons, latest


@st.cache_data(show_spinner="集計中...")
def load_matchup(player_ids, season, stages):
    con = get_connection(readonly_local=True)
    try:
        h2h = get_head_to_head(player_ids, season, stages, conn=con)
        common = get_common_games(player_ids, season, stages, conn=con)
    finally:
        con.close()
    return h2h, common


def shade(value, scale):
    """値の符号で緑/赤、大きさで濃さを決めた背景色。0 や欠損は無色。"""
    if value is None or pd.isna(value) or value == 0 or scale <= 0:
        return ""
    r, g, b = HIGH_RGB if value > 0 else LOW_RGB
    alpha = 0.12 + 0.43 * min(abs(value) / scale, 1.0)
    return f"background-color: rgba({r}, {g}, {b}, {alpha:.2f})"


def signed(v, digits=1):
    return "—" if v is None or pd.isna(v) else f"{v:+.{digits}f}"


def record(w, l, d):
    """勝敗の表記。分けがあるときだけ 3 つ目を付ける。"""
    return f"{w}勝{l}敗" + (f"{d}分" if d else "")


# ========== 画面 ==========
st.title("⚔️ 対戦スコア")
st.caption(
    "選んだ選手どうしの 1 対 1 の成績です。4 人なら 6 組を数えます。"
    "その 2 人が同卓した半荘をすべて対象にし、残りの 2 人は問いません。"
    "勝ち負けは同じ半荘でどちらが上の着順だったか、pt差は自分の pt − 相手の pt です"
    "（半荘別分析の「直対」と同じ定義）。")

players, seasons, latest = load_roster()
name_of = players.set_index("player_id").player_name.to_dict()

selected = st.multiselect(
    f"対局者（{MAX_PLAYERS} 人まで）",
    options=players.player_id.tolist(),
    default=[p for p in latest if p in name_of],
    format_func=lambda pid: name_of.get(pid, str(pid)),
    max_selections=MAX_PLAYERS,
    help="初期値は最新の対局で卓を囲んだ 4 人です。",
)

c1, c2 = st.columns([1, 2])
with c1:
    period = st.selectbox("期間", ["全期間"] + seasons,
                          format_func=lambda s: s if s == "全期間" else f"{s} シーズン")
with c2:
    stage_key = st.radio("ステージ", list(STAGES), horizontal=True)

if len(selected) < 2:
    st.info("対局者を 2 人以上選んでください（4 人で 6 組の対戦になります）。")
    st.stop()

season = None if period == "全期間" else int(period)
stages = STAGES[stage_key]
h2h, common = load_matchup(tuple(selected), season, stages)

names = [name_of[p] for p in selected]
pairs = list(itertools.combinations(selected, 2))
lookup = {(r.player_id, r.opponent_id): r for r in h2h.itertuples()}
met = sum((a, b) in lookup for a, b in pairs)

st.markdown("---")
scope_text = ("全期間" if season is None else f"{season} シーズン") + f"・{stage_key}"
st.caption(f"集計範囲: {scope_text} ／ {len(pairs)} 組中 {met} 組に同卓あり")

if met == 0:
    st.warning("この範囲では、選んだ選手どうしの同卓がありません。")
    st.stop()

# ---------- 序列: 選んだ他の全員に対する通算 ----------
st.subheader("🏁 この顔ぶれでの序列")
st.caption("それぞれ、ほかに選んだ選手全員との 1 対 1 を合算したもの。pt差の合計順です。")

summary = []
for p in selected:
    mine = h2h[h2h.player_id == p]
    w, l, d = int(mine.wins.sum()), int(mine.losses.sum()), int(mine.draws.sum())
    n = int(mine.games.sum())
    summary.append({
        "選手": name_of[p],
        "pt差合計": float(mine.total_diff.sum()) if n else None,
        "勝敗": record(w, l, d),
        "勝率": w / (w + l) if (w + l) else None,
        "延べ対戦": n,
        "平均pt差": float(mine.total_diff.sum()) / n if n else None,
    })
summary = (pd.DataFrame(summary)
           .sort_values("pt差合計", ascending=False, na_position="last")
           .reset_index(drop=True))
summary.insert(0, "順位", range(1, len(summary) + 1))

scale = summary["pt差合計"].abs().max() or 1
st.dataframe(
    summary.style
    .map(lambda v: shade(v, scale), subset=["pt差合計"])
    .format({"pt差合計": signed, "平均pt差": signed,
             "勝率": lambda v: "—" if pd.isna(v) else f"{v:.1%}"}),
    hide_index=True, width="stretch",
    column_config={
        # 固定列は左へ寄せられるので、順位も固定して「順位・選手」の並びを保つ
        "順位": st.column_config.NumberColumn(width=56, pinned=True),
        "選手": st.column_config.TextColumn(width=104, pinned=True),
    },
)

# ---------- 組ごとの 1 対 1 ----------
st.subheader(f"🤝 1 対 1（{len(pairs)} 組）")
st.caption("左の選手から見た成績です。pt差がプラスなら左の選手が上回っています。")

rows = []
for a, b in pairs:
    r = lookup.get((a, b))
    if r is None:
        rows.append({"組み合わせ": f"{name_of[a]} × {name_of[b]}", "同卓": 0,
                     "勝敗": "—", "累積pt差": None, "平均pt差": None, "優勢": "—"})
        continue
    lead = name_of[a] if r.total_diff > 0 else name_of[b] if r.total_diff < 0 else "互角"
    rows.append({
        "組み合わせ": f"{name_of[a]} × {name_of[b]}",
        "同卓": int(r.games),
        "勝敗": record(int(r.wins), int(r.losses), int(r.draws)),
        "累積pt差": float(r.total_diff),
        "平均pt差": float(r.avg_diff),
        "優勢": lead,
    })
# 狭い画面で最初に見えるところに結論 (累積pt差と勝敗) が来るように並べる
pair_df = pd.DataFrame(rows)[["組み合わせ", "累積pt差", "勝敗", "同卓", "平均pt差", "優勢"]]
scale = pair_df["累積pt差"].abs().max() or 1
st.dataframe(
    pair_df.style
    .map(lambda v: shade(v, scale), subset=["累積pt差"])
    .format({"累積pt差": signed, "平均pt差": signed}),
    hide_index=True, width="stretch",
    column_config={
        "組み合わせ": st.column_config.TextColumn(width="medium", pinned=True),
        "同卓": st.column_config.NumberColumn(width=56),
    },
)

# ---------- 対戦表 ----------
st.subheader("🗂️ 対戦表")
st.caption("行の選手から見た、列の選手との成績です。")

tab_pt, tab_wl, tab_n = st.tabs(["累積pt差", "勝敗", "同卓数"])


def matrix(value_of, text_of):
    """行=自分、列=相手の表を、表示用の文字と色付け用の数値の 2 枚で作る。"""
    text = pd.DataFrame("—", index=names, columns=names)
    value = pd.DataFrame(float("nan"), index=names, columns=names)
    for a in selected:
        for b in selected:
            r = lookup.get((a, b))
            if a == b or r is None:
                continue
            text.loc[name_of[a], name_of[b]] = text_of(r)
            value.loc[name_of[a], name_of[b]] = value_of(r)
    return text, value


def show_matrix(text, value, colored=True):
    scale = value.abs().max().max()
    styler = text.style
    if colored and pd.notna(scale) and scale > 0:
        styler = styler.apply(
            lambda col: [shade(v, scale) for v in value[col.name]], axis=0)
    st.dataframe(
        styler, width="stretch",
        column_config={
            "_index": st.column_config.TextColumn(width=96, pinned=True),
            # 名前は最長 5 文字。既定幅だとスマホで 2 人ぶんしか見えない
            **{n: st.column_config.TextColumn(width=84) for n in names},
        },
    )


with tab_pt:
    show_matrix(*matrix(lambda r: r.total_diff, lambda r: signed(r.total_diff)))
with tab_wl:
    # 色は勝率の 5 割からのずれ
    show_matrix(*matrix(
        lambda r: (r.wins / (r.wins + r.losses) - 0.5) if (r.wins + r.losses) else 0,
        lambda r: record(int(r.wins), int(r.losses), int(r.draws))))
with tab_n:
    show_matrix(*matrix(lambda r: r.games, lambda r: f"{int(r.games)}"), colored=False)

# ---------- 全員そろった対局 ----------
n_common = common.game_id.nunique() if not common.empty else 0
who = "4 人" if len(selected) == 4 else f"{len(selected)} 人"
with st.expander(f"🀄 {who}がそろった対局（{n_common} 回）", expanded=False):
    if n_common == 0:
        st.caption(f"この範囲では、選んだ {who}が同じ卓を囲んだ対局はありません。"
                   "同じ 4 人の卓は、全期間でも最多 3 回しかありません。")
    else:
        common = common.assign(cell=common.apply(
            lambda r: f"{int(r['rank'])}着 {r['points']:+.1f}", axis=1))
        table = (common
                 .assign(name=common.player_id.map(name_of))
                 .pivot_table(index=["game_date", "season", "stage", "game_number"],
                              columns="name", values="cell", aggfunc="first")
                 .reindex(columns=names)
                 .rename_axis(columns=None)
                 .reset_index())
        table["stage"] = table["stage"].map(STAGE_LABEL).fillna(table["stage"])
        table = table.rename(columns={"game_date": "日付", "season": "シーズン",
                                      "stage": "ステージ", "game_number": "試合"})
        st.dataframe(
            table, hide_index=True, width="stretch",
            column_config={
                "日付": st.column_config.TextColumn(width=96, pinned=True),
                "シーズン": st.column_config.NumberColumn(width=72, format="%d"),
            },
        )
