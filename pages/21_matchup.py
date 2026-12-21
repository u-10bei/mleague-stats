import itertools
import math

import pandas as pd
import streamlit as st

from ui import metric_row
from db import (
    get_common_games,
    get_connection,
    get_head_to_head,
    get_kyoku_matchup,
    get_latest_table_player_ids,
    get_opponent_records,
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

# 局の内訳の行。(列名, 表示名, 分母の列, 多いほど良いか)
KYOKU_ROWS = [
    ("agari",      "和了",     "kyoku",     True),
    ("tsumo",      "ツモ",     "kyoku",     True),
    ("ron",        "ロン",     "kyoku",     True),
    ("dealin",     "放銃",     "kyoku",     False),
    ("hitsumo",    "ツモられ", "kyoku",     False),
    ("oya_kaburi", "親被り",   "oya_kyoku", False),
]
# 相手との直接のやり取り。(列名, 表示名, 分母の列, 基準にする自身の項目, 多いほど良いか)
DIRECT_ROWS = [
    ("ron_from",      "相手からロン",      "kyoku",     "ron",        True),
    ("dealin_to",     "相手に放銃",        "kyoku",     "dealin",     False),
    ("hitsumo_by",    "相手のツモ",        "kyoku",     "hitsumo",    False),
    ("oya_kaburi_by", "相手のツモで親被り", "oya_kyoku", "oya_kaburi", False),
]
# 自身の平均からこれだけ離れたら目印を付ける (標準誤差の何倍か)
Z_MARK = 2.0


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
        kyoku = get_kyoku_matchup(player_ids, season, stages, conn=con)
    finally:
        con.close()
    return h2h, common, kyoku


@st.cache_data(show_spinner="集計中...")
def load_opponents(player_id, season, stages):
    return get_opponent_records(player_id, season, stages)


def shade(value, scale):
    """値の符号で緑/赤、大きさで濃さを決めた背景色。0 や欠損は無色。"""
    if value is None or pd.isna(value) or value == 0 or scale <= 0:
        return ""
    r, g, b = HIGH_RGB if value > 0 else LOW_RGB
    alpha = 0.12 + 0.43 * min(abs(value) / scale, 1.0)
    return f"background-color: rgba({r}, {g}, {b}, {alpha:.2f})"


def zscore(k, n, p0):
    """n 回中 k 回が、率 p0 からどれだけ離れているか (二項分布の正規近似)。"""
    if n <= 0 or not 0 < p0 < 1:
        return 0.0
    return (k / n - p0) / math.sqrt(p0 * (1 - p0) / n)


def rate_cell(k, n, p0=None, good_high=True):
    """「21.7% (802)」の表記と背景色。p0 から大きく離れたときだけ矢印と色を付ける。"""
    if n <= 0:
        return "—", ""
    text = f"{k / n:.1%} ({k})"
    if p0 is None:
        return text, ""
    z = zscore(k, n, p0)
    if abs(z) < Z_MARK:
        return text, ""
    good = (z > 0) == good_high
    r, g, b = HIGH_RGB if good else LOW_RGB
    alpha = 0.2 + 0.1 * min(abs(z) - Z_MARK, 3)   # 2σ で 0.2, 5σ 以上で 0.5
    return (text + (" ▲" if z > 0 else " ▼"),
            f"background-color: rgba({r}, {g}, {b}, {alpha:.2f})")


def signed(v, digits=1):
    return "—" if v is None or pd.isna(v) else f"{v:+.{digits}f}"


def record(w, l, d):
    """勝敗の表記。分けがあるときだけ 3 つ目を付ける。"""
    return f"{w}勝{l}敗" + (f"{d}分" if d else "")


# ========== 画面 ==========
st.title("⚔️ 対戦スコア")
st.caption(
    "選手どうしの直接対決の成績です。同じ半荘でどちらが上の着順だったかで勝ち負けを、"
    "自分の pt − 相手の pt で pt差を数えます。残りの 2 人は問いません。")

players, seasons, latest = load_roster()
name_of = players.set_index("player_id").player_name.to_dict()

c1, c2 = st.columns([1, 2])
with c1:
    period = st.selectbox("期間", ["全期間"] + seasons,
                          format_func=lambda s: s if s == "全期間" else f"{s} シーズン")
with c2:
    stage_key = st.radio("ステージ", list(STAGES), horizontal=True)

season = None if period == "全期間" else int(period)
stages = STAGES[stage_key]
scope_text = ("全期間" if season is None else f"{season} シーズン") + f"・{stage_key}"

tab_group, tab_rank = st.tabs(["👥 選んだ選手どうし", "📋 直対ランキング"])

# ---------- 直対ランキング: 1 人 × 同卓した全員 ----------
# 選んだ選手どうしのタブは途中で st.stop() することがあるので、こちらを先に描く。
with tab_rank:
    st.caption("1 人の選手から見た、同卓したことのある全員との直接対決です。"
               "累積pt差の大きい順に並べます。")
    ids = players.player_id.tolist()
    default = latest[0] if latest and latest[0] in name_of else ids[0]
    focus_rank = st.selectbox("選手", ids, index=ids.index(default),
                              format_func=lambda pid: name_of.get(pid, str(pid)),
                              key="rank_player")
    opp = load_opponents(focus_rank, season, stages)
    if opp.empty:
        st.info(f"{scope_text}では、{name_of[focus_rank]}の対局がありません。")
    else:
        opp = opp.sort_values("total_diff", ascending=False).reset_index(drop=True)
        best, worst = opp.iloc[0], opp.iloc[-1]
        m1, m2, m3 = metric_row(3)
        m1.metric("最も有利な相手", name_of[best.opponent_id], f"{best.total_diff:+.1f}pt")
        m2.metric("最も不利な相手", name_of[worst.opponent_id], f"{worst.total_diff:+.1f}pt")
        m3.metric("対戦相手 / 延べ同卓", f"{len(opp)}人 / {int(opp.games.sum()):,}局")

        rank_df = pd.DataFrame({
            "順位": range(1, len(opp) + 1),
            "対戦相手": opp.opponent_id.map(name_of),
            "累積pt差": opp.total_diff.astype(float),
            "勝敗": [record(int(r.wins), int(r.losses), int(r.draws))
                    for r in opp.itertuples()],
            "勝率": [r.wins / (r.wins + r.losses) if (r.wins + r.losses) else None
                    for r in opp.itertuples()],
            "同卓": opp.games.astype(int),
            "平均pt差": opp.avg_diff.astype(float),
        })
        scale = rank_df["累積pt差"].abs().max() or 1
        st.dataframe(
            rank_df.style
            .map(lambda v: shade(v, scale), subset=["累積pt差"])
            .format({"累積pt差": signed, "平均pt差": signed,
                     "勝率": lambda v: "—" if pd.isna(v) else f"{v:.1%}"}),
            hide_index=True, width="stretch", height=420,
            column_config={
                "順位": st.column_config.NumberColumn(width=56, pinned=True),
                "対戦相手": st.column_config.TextColumn(width=104, pinned=True),
                "同卓": st.column_config.NumberColumn(width=56),
            },
        )
        st.caption("同卓の少ない相手は、たまたまの偏りが大きく出ます。"
                   "4 人を選んだ詳しい比較は「👥 選んだ選手どうし」へ。")

# ---------- 選んだ選手どうし ----------
with tab_group:
    st.caption(
        "選んだ選手どうしの 1 対 1 の成績です。4 人なら 6 組を数えます。"
        "その 2 人が同卓した半荘をすべて対象にします。")
    selected = st.multiselect(
        f"対局者（{MAX_PLAYERS} 人まで）",
        options=players.player_id.tolist(),
        default=[p for p in latest if p in name_of],
        format_func=lambda pid: name_of.get(pid, str(pid)),
        max_selections=MAX_PLAYERS,
        help="初期値は最新の対局で卓を囲んだ 4 人です。",
    )

    if len(selected) < 2:
        st.info("対局者を 2 人以上選んでください（4 人で 6 組の対戦になります）。")
        st.stop()

    h2h, common, kyoku = load_matchup(tuple(selected), season, stages)

    names = [name_of[p] for p in selected]
    pairs = list(itertools.combinations(selected, 2))
    lookup = {(r.player_id, r.opponent_id): r for r in h2h.itertuples()}
    met = sum((a, b) in lookup for a, b in pairs)

    st.markdown("---")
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

    # ---------- 局の内訳 ----------
    st.subheader("🀄 局の内訳（自身の平均との比較）")
    st.caption(
        "その相手と同じ卓にいた局での率を、選んだ範囲での自分の平均と比べます。"
        "親被りの分母は自分が親の局、ほかは局数です。"
        f"平均から統計的に大きく離れた（標準誤差の {Z_MARK:.0f} 倍以上）ものだけ、"
        "▲（多い）/ ▼（少ない）と色を付けます。緑は自分に良い方向、赤は悪い方向です。")

    focus = st.radio("見る選手", selected, horizontal=True,
                     format_func=lambda pid: name_of[pid], key="kyoku_focus")
    mine = kyoku[kyoku.player_id == focus].set_index("opponent_id")
    opponents = [q for q in selected if q != focus]

    if 0 not in mine.index or mine.loc[0, "kyoku"] == 0:
        st.caption("この範囲では局のデータがありません。")
    else:
        base = mine.loc[0]

        def opp_row(q):
            return mine.loc[q] if q in mine.index else None

        cols = ["自身の平均"] + [name_of[q] for q in opponents]

        # A: 相手同卓時の率
        labels = ["局数", "親番の局数"] + [label for _, label, _, _ in KYOKU_ROWS]
        text = pd.DataFrame("—", index=labels, columns=cols)
        color = pd.DataFrame("", index=labels, columns=cols)
        text.loc["局数", "自身の平均"] = f"{int(base.kyoku):,}"
        text.loc["親番の局数", "自身の平均"] = f"{int(base.oya_kyoku):,}"
        for item, label, denom, _ in KYOKU_ROWS:
            text.loc[label, "自身の平均"] = rate_cell(int(base[item]), int(base[denom]))[0]
        for q in opponents:
            r = opp_row(q)
            if r is None:
                continue
            text.loc["局数", name_of[q]] = f"{int(r.kyoku):,}"
            text.loc["親番の局数", name_of[q]] = f"{int(r.oya_kyoku):,}"
            for item, label, denom, good_high in KYOKU_ROWS:
                p0 = base[item] / base[denom] if base[denom] else None
                text.loc[label, name_of[q]], color.loc[label, name_of[q]] = rate_cell(
                    int(r[item]), int(r[denom]), p0, good_high)

        widths = {c: st.column_config.TextColumn(width=112) for c in cols}
        st.markdown(f"**相手と同卓した局での {name_of[focus]}**")
        st.dataframe(
            text.style.apply(lambda col: color[col.name], axis=0),
            width="stretch",
            column_config={"_index": st.column_config.TextColumn(width=96, pinned=True),
                           **widths},
        )

        # B: 相手との直接のやり取り。基準は自身の平均を 3 人で割ったもの
        labels = [label for _, label, _, _, _ in DIRECT_ROWS]
        cols_b = ["基準（平均÷3）"] + [name_of[q] for q in opponents]
        text = pd.DataFrame("—", index=labels, columns=cols_b)
        color = pd.DataFrame("", index=labels, columns=cols_b)
        for item, label, denom, ref, _ in DIRECT_ROWS:
            if base[denom]:
                text.loc[label, cols_b[0]] = f"{base[ref] / base[denom] / 3:.1%}"
        for q in opponents:
            r = opp_row(q)
            if r is None:
                continue
            for item, label, denom, ref, good_high in DIRECT_ROWS:
                p0 = base[ref] / base[denom] / 3 if base[denom] else None
                text.loc[label, name_of[q]], color.loc[label, name_of[q]] = rate_cell(
                    int(r[item]), int(r[denom]), p0, good_high)

        st.markdown(f"**{name_of[focus]}と相手との直接のやり取り**")
        st.caption("「相手からロン」はその相手から直撃した率、「相手のツモ」はその相手に"
                   "ツモ和了された率です。基準は自分の平均を他家 3 人で等分した値です。")
        st.dataframe(
            text.style.apply(lambda col: color[col.name], axis=0),
            width="stretch",
            column_config={"_index": st.column_config.TextColumn(width=136, pinned=True),
                           **{c: st.column_config.TextColumn(width=112) for c in cols_b}},
        )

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
