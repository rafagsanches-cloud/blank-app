"""Ferramentas da metodologia do Atlas das chuvas diárias de SP (cinco etapas).

Abre junto com o app principal:  streamlit run streamlit_app.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pymannkendall as mk
import pyhomogeneity as hg
import streamlit as st
from scipy import stats
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.cluster.vq import kmeans2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from chuva_sp import config  # noqa: E402
from chuva_sp.indices import indices_anuais  # noqa: E402

st.set_page_config(page_title="Ferramentas da metodologia – Chuva SP", page_icon="🧰", layout="wide")

P = config.PROCESSADOS
M = P / "metodologia"
INDICES = ["PRCPTOT", "SDII", "R10mm", "R20mm", "R50mm", "CDD", "CWD", "R95p", "R99p", "Rx1day", "Rx5day"]
UNID = {"PRCPTOT": "mm", "SDII": "mm/dia", "R10mm": "dias", "R20mm": "dias", "R50mm": "dias", "CDD": "dias",
        "CWD": "dias", "R95p": "mm", "R99p": "mm", "Rx1day": "mm", "Rx5day": "mm"}
SATELITES = ["CHIRPS", "IMERG", "PERSIANN", "CMORPH", "GPCP"]
PERIODOS = [2, 5, 10, 25, 50, 100]
AZUL, VERMELHO, CINZA = "#2a78d6", "#d03b3b", "#898781"


# ------------------------------------------------------------------ dados
@st.cache_data
def ana_diario() -> pd.DataFrame:
    return pd.read_parquet(P / "ANA_diario.parquet")


@st.cache_data
def inventario() -> pd.DataFrame:
    return pd.read_csv(P / "ANA_inventario.csv", dtype={"id": str}).set_index("id")


@st.cache_data
def media_ugrhi(escala: str, produto: str = "ANA_MEDIA") -> pd.DataFrame | None:
    a = P / f"{produto}_{escala}.parquet"
    return pd.read_parquet(a) if a.exists() else None


@st.cache_data
def qc() -> pd.DataFrame:
    return pd.read_csv(P / "ANA_controle_qualidade.csv", dtype={"estacao": str})


@st.cache_data
def validacao_ana() -> pd.DataFrame:
    return pd.read_csv(P / "validacao_sat_x_ana.csv", dtype={"estacao": str})


@st.cache_data
def tendencias_postos() -> pd.DataFrame:
    return pd.read_csv(M / "tendencias_postos.csv", dtype={"id": str}).set_index("id")


@st.cache_data
def gev_postos() -> pd.DataFrame:
    return pd.read_csv(M / "gev_postos.csv", dtype={"id": str}).set_index("id")


@st.cache_data
def nomes_ugrhi() -> dict:
    u = pd.read_csv(config.UGRHI_DIR / "ugrhi_sp.csv")
    d = {r.sigla: f"{r.codigo:02d} – {r.nome}" for r in u.itertuples()}
    d["SP"] = "Estado de São Paulo"
    return d


@st.cache_data
def contornos() -> tuple[list, list]:
    gj = json.loads((config.UGRHI_DIR / "UGRHI_SP_simplificado.geojson").read_text(encoding="utf-8"))
    xs, ys = [], []
    for f in gj["features"]:
        g = f["geometry"]
        for pol in [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]:
            xs += [c[0] for c in pol[0]] + [None]
            ys += [c[1] for c in pol[0]] + [None]
    return xs, ys


@st.cache_data
def indices_da_serie(chave: str, s: pd.Series) -> pd.DataFrame:
    """Índices ETCCDI anuais (base 1981–2010) de uma série diária; `chave` só serve ao cache."""
    ind = indices_anuais(s.dropna(), base=(1981, 2010))
    return ind[ind.index <= 2025]  # 2026 ainda incompleto


# ------------------------------------------------------------------ estatística
def mk_sen(v: pd.Series) -> dict:
    v = v.dropna()
    if v.size < 10:
        return {"n": int(v.size), "sen_decada": np.nan, "p": np.nan, "intercepto": np.nan}
    try:
        t = mk.hamed_rao_modification_test(v.values)
    except (ZeroDivisionError, ValueError):  # série constante (ex.: R50mm sempre 0)
        t = mk.original_test(v.values)
    sen, icp = stats.theilslopes(v.values, v.index.values)[:2]
    return {"n": int(v.size), "sen_decada": 10 * sen, "p": t.p, "intercepto": icp}


def limite_fdr(p, alfa: float = 0.10) -> float:
    """Benjamini-Hochberg: maior p que ainda passa no controle (0 se nenhum passa)."""
    ps = np.sort(np.asarray(p, dtype=float)[np.isfinite(p)])
    n = ps.size
    k = np.where(ps <= alfa * np.arange(1, n + 1) / n)[0]
    return float(ps[k.max()]) if k.size else 0.0


def gev_mv(x) -> tuple[float, float, float]:
    """GEV por máxima verossimilhança (scipy: c = −ξ)."""
    return stats.genextreme.fit(x, -0.1)


def gev_lmom(x) -> tuple[float, float, float]:
    """GEV por momentos-L (Hosking, 1990), no mesmo formato do scipy (c, loc, escala)."""
    x = np.sort(np.asarray(x, dtype=float))
    n = x.size
    j = np.arange(n)
    b0 = x.mean()
    b1 = np.sum(j / (n - 1) * x) / n
    b2 = np.sum(j * (j - 1) / ((n - 1) * (n - 2)) * x) / n
    l1, l2, l3 = b0, 2 * b1 - b0, 6 * b2 - 6 * b1 + b0
    t3 = l3 / l2
    z = 2 / (3 + t3) - np.log(2) / np.log(3)
    k = 7.8590 * z + 2.9554 * z ** 2  # k de Hosking = c do scipy
    gam = math.gamma(1 + k)
    alfa = l2 * k / ((1 - 2 ** (-k)) * gam)
    xi = l1 - alfa * (1 - gam) / k
    return k, xi, alfa


def niveis(par, periodos=PERIODOS) -> np.ndarray:
    c, loc, sc = par
    return stats.genextreme.isf(1 / np.asarray(periodos, dtype=float), c, loc, sc)


def figura_postos(df: pd.DataFrame, cor, titulo: str, escala="RdBu", meio=None, texto=None,
                  rotulo_cor="", discreto=False) -> go.Figure:
    xs, ys = contornos()
    fig = go.Figure(go.Scatter(x=xs, y=ys, mode="lines", line=dict(color=CINZA, width=0.8),
                               hoverinfo="skip", showlegend=False))
    if discreto:
        for g, sub in df.groupby(cor):
            fig.add_trace(go.Scatter(x=sub.lon, y=sub.lat, mode="markers", name=str(g),
                                     marker=dict(size=7), text=None if texto is None else texto[sub.index],
                                     hoverinfo="text" if texto is not None else "x+y"))
    else:
        v = df[cor]
        lim = np.nanpercentile(np.abs(v), 95) if meio == 0 else None
        fig.add_trace(go.Scatter(
            x=df.lon, y=df.lat, mode="markers", showlegend=False,
            text=texto, hoverinfo="text" if texto is not None else "x+y",
            marker=dict(size=7, color=v, colorscale=escala, line=dict(width=0.3, color="#333"),
                        cmin=-lim if lim else None, cmax=lim if lim else None,
                        colorbar=dict(title=rotulo_cor, thickness=14))))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False, scaleanchor="x", scaleratio=1 / np.cos(np.deg2rad(22.5)))
    fig.update_layout(title=titulo, height=520, margin=dict(l=0, r=0, t=40, b=0),
                      plot_bgcolor="rgba(0,0,0,0)", legend=dict(title="Grupo"))
    return fig


def baixar(df: pd.DataFrame, nome: str, rotulo="⬇️ Baixar tabela (CSV)"):
    st.download_button(rotulo, df.to_csv(sep=";", decimal=",").encode("utf-8-sig"), nome, "text/csv",
                       key=f"dl_{nome}")


# ------------------------------------------------------------------ seleção
st.title("🧰 Ferramentas da metodologia")
st.sidebar.markdown("**Desenvolvido por Rafael Grecco Sanches** · 2026")
st.caption("As cinco etapas do projeto *Atlas das chuvas diárias do Estado de São Paulo*, rodando sobre os dados "
           "do Chuva SP: postos da ANA (HidroWeb), média dos postos por UGRHI e satélites. Período 1980–2025.")

inv = inventario()
nm = nomes_ugrhi()
with st.sidebar:
    st.header("Série analisada")
    tipo = st.radio("Tipo", ["Posto da ANA", "Média dos postos da UGRHI"])
    ug = st.selectbox("UGRHI", [k for k in nm if k != "SP"] + (["SP"] if tipo != "Posto da ANA" else []),
                      format_func=nm.get)
    if tipo == "Posto da ANA":
        cand = inv[(inv.ugrhi == ug) & (inv.anos_completos >= 10)].sort_values("anos_completos", ascending=False)
        posto = st.selectbox("Posto (≥ 10 anos completos)", cand.index,
                             format_func=lambda i: f"{i} – {cand.at[i, 'nome']} ({cand.at[i, 'anos_completos']} anos)")
        serie = ana_diario()[posto]
        rotulo = f"posto {posto} – {inv.at[posto, 'nome']}"
    else:
        posto = None
        serie = media_ugrhi("diario")[ug]
        rotulo = f"média dos postos – {nm[ug]}"
    serie = serie[serie.index < "2026-01-01"]
    st.caption(f"{serie.notna().sum():,} dias com dado".replace(",", "."))

ind = indices_da_serie(rotulo, serie)
anos_ok = ind.PRCPTOT.dropna()
if anos_ok.size < 10:
    st.warning("Esta série tem menos de 10 anos completos; escolha outra para usar as ferramentas.")
    st.stop()

abas = st.tabs(["1️⃣ Rede e qualidade", "2️⃣ Índices e tendências", "3️⃣ Períodos de retorno",
                "4️⃣ Satélites nos extremos", "5️⃣ Teleconexões"])

# ------------------------------------------------------------------ 1. qualidade
with abas[0]:
    st.subheader(f"Etapa 1 · Rede, qualidade e homogeneização ({rotulo})")
    c1, c2 = st.columns(2)
    with c1:
        falt = serie.isna().groupby(serie.index.year).sum()
        fig = go.Figure(go.Bar(x=falt.index, y=falt.values, marker_color=CINZA))
        fig.add_hline(y=15, line_dash="dot", line_color=VERMELHO,
                      annotation_text="limite do ano válido (15 dias)")
        fig.update_layout(title="Dias sem dado por ano", height=340, yaxis_title="dias",
                          margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, use_container_width=True)
    with c2:
        if posto:
            sus = qc()[qc().estacao == posto]
            st.markdown(f"**Valores retirados no controle de qualidade:** {len(sus)}")
            st.dataframe(sus.drop(columns="estacao"), hide_index=True, height=280)
        else:
            st.info("O controle de qualidade valor a valor (vizinhos num raio de 50 km, valores repetidos) "
                    "é feito por posto. Escolha um posto para ver os valores retirados.")

    st.markdown("#### Homogeneidade da série anual")
    ref_anual = media_ugrhi("anual")[ug]
    if posto:
        st.caption("Testes sobre a razão entre o total anual do posto e a média anual dos postos da UGRHI "
                   "(série de referência). A referência inclui o próprio posto.")
        x = (ind.PRCPTOT / ref_anual.reindex(ind.index)).dropna()
    else:
        st.caption("Sem série de referência para uma média regional: os testes rodam sobre o total anual (PRCPTOT).")
        x = anos_ok
    alfa_h = st.select_slider("Nível de significância", [0.01, 0.05, 0.10], value=0.05, key="alfa_h")
    testes = {"Pettitt": hg.pettitt_test, "SNHT": hg.snht_test, "Buishand (U)": hg.buishand_u_test}
    linhas = []
    for nome_t, f in testes.items():
        r = f(x.values, alpha=alfa_h, sim=5000)
        linhas.append({"teste": nome_t, "quebra?": "sim" if r.h else "não",
                       "ano provável": int(x.index[r.cp]), "p": round(r.p, 4)})
    th = pd.DataFrame(linhas)
    st.dataframe(th, hide_index=True)
    n_sim = (th["quebra?"] == "sim").sum()
    if n_sim >= 2:
        st.warning(f"{n_sim} testes indicam quebra. Pela metodologia, a série deve ser ajustada (RHtestsV4) "
                   "ou retirada antes das tendências.")
    else:
        st.success("Menos de dois testes indicam quebra: a série é tratada como homogênea.")
    fig = go.Figure(go.Scatter(x=x.index, y=x.values, mode="lines+markers", line_color=AZUL))
    anos_q = th.loc[th["quebra?"] == "sim", "ano provável"].unique()
    for a in anos_q:
        fig.add_vline(x=a, line_dash="dash", line_color=VERMELHO)
    fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10),
                      yaxis_title="razão posto / UGRHI" if posto else "mm")
    st.plotly_chart(fig, use_container_width=True)

    if posto:
        st.markdown("#### Vizinhos para preenchimento de falhas")
        r_min = st.slider("Correlação diária mínima", 0.5, 0.95, 0.70, 0.05)
        raio = st.slider("Raio (km)", 10, 100, 50, 10)
        lat0, lon0 = inv.at[posto, "lat"], inv.at[posto, "lon"]
        dist = 111.2 * np.hypot(inv.lat - lat0, (inv.lon - lon0) * np.cos(np.deg2rad(lat0)))
        viz = [i for i in dist[(dist <= raio) & (dist > 0)].index if i in ana_diario().columns]
        d = ana_diario()
        linhas = []
        for v in viz:
            par = pd.concat([serie, d[v]], axis=1).dropna()
            if len(par) < 365:
                continue
            linhas.append({"posto": v, "nome": inv.at[v, "nome"], "distância (km)": round(dist[v], 1),
                           "r diário": round(par.corr().iloc[0, 1], 3),
                           "dias que preenche": int((serie.isna() & d[v].notna()).sum())})
        tv = pd.DataFrame(linhas)
        if tv.empty:
            st.info("Nenhum vizinho com pelo menos um ano de dados em comum nesse raio.")
        else:
            tv = tv.sort_values("r diário", ascending=False)
            tv["serve?"] = np.where(tv["r diário"] >= r_min, "sim", "não")
            st.dataframe(tv, hide_index=True)
            ok = tv[tv["serve?"] == "sim"]
            if ok.empty:
                st.info(f"Nenhum vizinho chega a r = {r_min:.2f}: as falhas ficam sem preencher.")
            else:
                pre = serie.copy()
                for v in ok.posto:  # o vizinho de maior r tem prioridade
                    pre = pre.fillna(d[v])
                st.success(f"Com {len(ok)} vizinho(s), {int(serie.isna().sum() - pre.isna().sum()):,} dias sem dado "
                           "seriam preenchidos.".replace(",", "."))

# ------------------------------------------------------------------ 2. índices e tendências
with abas[1]:
    st.subheader(f"Etapa 2 · Índices ETCCDI e tendências ({rotulo})")
    linhas = []
    for k in INDICES:
        r = mk_sen(ind[k])
        linhas.append({"índice": k, "unidade": UNID[k], "média": round(ind[k].mean(), 1), "anos": r["n"],
                       "Sen por década": round(r["sen_decada"], 2), "p (MK Hamed-Rao)": round(r["p"], 4)})
    tt = pd.DataFrame(linhas)
    st.dataframe(tt, hide_index=True)
    baixar(ind, "indices_etccdi.csv", "⬇️ Baixar índices anuais (CSV)")

    k = st.selectbox("Índice para o gráfico", INDICES)
    v = ind[k].dropna()
    r = mk_sen(ind[k])
    fig = go.Figure(go.Scatter(x=v.index, y=v.values, mode="lines+markers", name=k, line_color=AZUL))
    if np.isfinite(r["sen_decada"]):
        fig.add_trace(go.Scatter(x=v.index, y=r["intercepto"] + r["sen_decada"] / 10 * v.index,
                                 name=f"Sen: {r['sen_decada']:+.2f} {UNID[k]}/década (p = {r['p']:.3f})",
                                 line=dict(color=VERMELHO, dash="dash")))
    fig.update_layout(height=380, yaxis_title=UNID[k], margin=dict(l=10, r=10, t=10, b=10),
                      legend=dict(orientation="h", y=1.1))
    st.plotly_chart(fig, use_container_width=True)

    st.markdown("#### Todos os postos e significância de campo (FDR)")
    st.caption("512 postos da ANA com 30 anos completos ou mais (1980–2025), calculados de antemão "
               "(`dados/processados/metodologia/tendencias_postos.csv`).")
    tp = tendencias_postos()
    c1, c2 = st.columns([1, 1])
    k2 = c1.selectbox("Índice", INDICES, key="k_fdr")
    alfa = c2.select_slider("α global do FDR", [0.01, 0.05, 0.10, 0.20], value=0.10)
    p, s = tp[f"{k2}_p"], tp[f"{k2}_sen"]
    lim = limite_fdr(p, alfa)
    sig = (p <= lim) & (lim > 0)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Postos", int(p.notna().sum()))
    m2.metric("p < 0,05 (sem correção)", int((p < 0.05).sum()))
    m3.metric("Em alta após FDR", int((sig & (s > 0)).sum()))
    m4.metric("Em queda após FDR", int((sig & (s < 0)).sum()))
    st.caption(f"Limite de p após Benjamini-Hochberg: {lim:.4f}. Círculos maiores = significativos.")
    txt = tp.nome + "<br>" + s.round(2).astype(str) + f" {UNID[k2]}/década, p = " + p.round(3).astype(str)
    fig = figura_postos(tp.assign(v=s), "v", f"{k2}: Sen por década", escala="RdBu", meio=0, texto=txt,
                        rotulo_cor=f"{UNID[k2]}/déc.")
    fig.data[1].marker.size = np.where(sig, 11, 5)
    st.plotly_chart(fig, use_container_width=True)
    baixar(tp.assign(significativo_fdr=sig), "tendencias_postos_fdr.csv")

    st.markdown("#### Regiões homogêneas (Ward + k-médias)")
    usar = st.multiselect("Variáveis (médias dos índices nos postos)", INDICES,
                          default=["PRCPTOT", "SDII", "R50mm", "CDD", "Rx1day"])
    kgr = st.slider("Número de regiões", 2, 10, 5)
    if usar:
        X = tp[[f"{u}_media" for u in usar] + ["lat", "lon"]].dropna()
        Z = ((X - X.mean()) / X.std()).values
        g0 = fcluster(linkage(Z, "ward"), kgr, "maxclust")  # Ward dá os centros iniciais
        cent = np.array([Z[g0 == g].mean(0) for g in np.unique(g0)])
        _, g = kmeans2(Z, cent, minit="matrix")
        X["região"] = g + 1
        fig = figura_postos(X.join(tp.nome), "região", "Regiões homogêneas", discreto=True,
                            texto=tp.nome.reindex(X.index))
        st.plotly_chart(fig, use_container_width=True)
        resumo = X.groupby("região")[[f"{u}_media" for u in usar]].median().round(1)
        resumo.insert(0, "postos", X.groupby("região").size())
        st.dataframe(resumo)
        st.caption("Latitude e longitude entram padronizadas junto com os índices para formar regiões contíguas.")
        baixar(X, "regioes_homogeneas.csv")

# ------------------------------------------------------------------ 3. GEV
with abas[2]:
    st.subheader(f"Etapa 3 · Períodos de retorno do Rx1day ({rotulo})")
    x = ind.Rx1day.dropna().values
    c1, c2 = st.columns(2)
    n_boot = c1.select_slider("Reamostragens do bootstrap", [100, 200, 500, 1000], value=200)
    metodo = c2.radio("Ajuste", ["Máxima verossimilhança", "Momentos-L"], horizontal=True)
    ajusta = gev_mv if metodo.startswith("Máxima") else gev_lmom
    par = ajusta(x)
    rng = np.random.default_rng(42)
    boot = np.array([niveis(ajusta(rng.choice(x, x.size))) for _ in range(n_boot)])
    lo, hi = np.nanpercentile(boot, [2.5, 97.5], axis=0)
    rl = niveis(par)
    tab = pd.DataFrame({"período de retorno (anos)": PERIODOS, "nível (mm)": rl.round(1),
                        "IC 95% inferior": lo.round(1), "IC 95% superior": hi.round(1)})
    st.dataframe(tab, hide_index=True)
    xi = -par[0]
    st.caption(f"{x.size} máximos anuais. Parâmetros: posição = {par[1]:.1f} mm, escala = {par[2]:.1f} mm, "
               f"forma ξ = {xi:+.3f} ({'cauda pesada (Fréchet)' if xi > 0.05 else 'cauda limitada (Weibull)' if xi < -0.05 else 'próximo de Gumbel'}).")
    if abs(xi) > 0.4:
        st.warning("|ξ| > 0,4: forma instável para uma série curta. No projeto esses postos usam Gumbel.")
    ks = stats.kstest(x, "genextreme", args=par)
    st.caption(f"Kolmogorov-Smirnov: p = {ks.pvalue:.3f} ({'ajuste aceito' if ks.pvalue > 0.05 else 'ajuste rejeitado'} a 5%).")

    T = np.logspace(np.log10(1.05), 2.3, 60)
    ord_ = np.sort(x)
    Temp = 1 / (1 - (np.arange(1, x.size + 1) - 0.44) / (x.size + 0.12))  # posição de Gringorten
    bT = np.array([niveis(ajusta(rng.choice(x, x.size)), T) for _ in range(min(n_boot, 200))])
    fig = go.Figure([
        go.Scatter(x=np.r_[T, T[::-1]], y=np.r_[np.nanpercentile(bT, 97.5, 0), np.nanpercentile(bT, 2.5, 0)[::-1]],
                   fill="toself", fillcolor="rgba(42,120,214,0.15)", line=dict(width=0), name="IC 95%"),
        go.Scatter(x=T, y=niveis(par, T), line_color=AZUL, name="GEV"),
        go.Scatter(x=Temp, y=ord_, mode="markers", marker_color="#333", name="observado (Gringorten)"),
    ])
    fig.update_xaxes(type="log", title="período de retorno (anos)")
    fig.update_layout(height=420, yaxis_title="Rx1day (mm)", margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, use_container_width=True)
    baixar(tab, "niveis_de_retorno.csv")

    st.markdown("#### Nível de 100 anos nos postos")
    gp = gev_postos().join(tendencias_postos()[["nome", "lat", "lon"]])
    gp = gp[gp["shape"].abs() <= 0.4]  # mesmos critérios do projeto
    txt = gp.nome + "<br>100 anos: " + gp.RL100.round(0).astype(str) + " mm"
    st.plotly_chart(figura_postos(gp, "RL100", "Rx1day de 100 anos (GEV por máxima verossimilhança)",
                                  escala="Blues", texto=txt, rotulo_cor="mm"), use_container_width=True)
    st.caption(f"{len(gp)} postos com forma |ξ| ≤ 0,4, calculados de antemão "
               "(`dados/processados/metodologia/gev_postos.csv`).")

# ------------------------------------------------------------------ 4. satélites
with abas[3]:
    st.subheader(f"Etapa 4 · Satélites nos dias extremos – {nm[ug]}")
    st.caption("Compara a média diária dos postos da ANA da UGRHI com a média do satélite na mesma UGRHI. "
               "Um evento é um dia acima do percentil escolhido em cada série (limiar próprio de cada uma).")
    c1, c2 = st.columns(2)
    q = c1.radio("Limiar", ["P95", "P99"], horizontal=True)
    lag = c2.radio("Defasagem do satélite", [0, 1], horizontal=True,
                   help="1 = compara o posto (leitura às 7h) com o satélite do dia anterior.")
    obs_all = media_ugrhi("diario")[ug]
    linhas = []
    for prod in SATELITES:
        sat = media_ugrhi("diario", prod)
        if sat is None or ug not in sat:
            continue
        par_ = pd.concat([obs_all, sat[ug].shift(lag)], axis=1, keys=["obs", "sat"]).dropna()
        par_ = par_[par_.index < "2026-01-01"]
        if len(par_) < 365:
            continue
        qq = 0.95 if q == "P95" else 0.99
        umo, ums = par_.obs[par_.obs >= 1], par_.sat[par_.sat >= 1]
        o, s_ = par_.obs >= umo.quantile(qq), par_.sat >= ums.quantile(qq)
        H, Mi, F = int((o & s_).sum()), int((o & ~s_).sum()), int((~o & s_).sum())
        rxo, rxs = par_.obs.groupby(par_.index.year).max(), par_.sat.groupby(par_.index.year).max()
        linhas.append({"produto": prod, "período": f"{par_.index.year.min()}–{par_.index.year.max()}",
                       "eventos observados": int(o.sum()), "POD": round(H / max(H + Mi, 1), 3),
                       "FAR": round(F / max(H + F, 1), 3), "CSI": round(H / max(H + Mi + F, 1), 3),
                       "viés nos eventos (%)": round(float(100 * (par_.sat[o].sum() / par_.obs[o].sum() - 1)), 1),
                       "erro médio do Rx1day (mm)": round(float((rxs - rxo).mean()), 1)})
    tsat = pd.DataFrame(linhas)
    if tsat.empty:
        st.info("Sem satélite com série diária para esta UGRHI.")
    else:
        st.dataframe(tsat, hide_index=True)
        fig = go.Figure([go.Bar(x=tsat.produto, y=tsat[m], name=m) for m in ["POD", "FAR", "CSI"]])
        fig.update_layout(barmode="group", height=320, yaxis_range=[0, 1], margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig, use_container_width=True)
        baixar(tsat, "satelites_extremos.csv")
    if posto:
        st.markdown(f"#### Posto {posto} contra o pixel que o contém (todos os dias, chuva ≥ 1 mm)")
        va = validacao_ana()
        va = va[va.estacao == posto][["produto", "defasagem_dias", "diario_n", "diario_vies_pct", "diario_r_pearson",
                                      "diario_kge", "diario_pod", "diario_far", "diario_csi"]]
        st.dataframe(va.round(3), hide_index=True)
        st.caption("Tabela já calculada pelo pacote chuva_sp (validacao_sat_x_ana.csv).")

# ------------------------------------------------------------------ 5. teleconexões
with abas[4]:
    st.subheader("Etapa 5 · Teleconexões (ONI, ODP, AMO, SAM)")
    st.markdown("Envie um CSV com uma coluna **ano** e uma coluna por índice climático, com o valor do ano "
                "(por exemplo a média de outubro a março do ONI, atribuída ao ano de março). Separador vírgula "
                "ou ponto e vírgula. Fontes: NOAA CPC (ONI), NOAA PSL (ODP, AMO), BAS/Marshall (SAM).")
    arq = st.file_uploader("Índices climáticos (CSV)", type=["csv", "txt"])
    if arq is None:
        st.info("Exemplo de arquivo:\n\n```\nano;ONI;ODP;AMO;SAM\n1981;-0.3;0.9;-0.1;0.2\n1982;0.1;0.4;-0.2;-0.4\n```")
    else:
        tc = pd.read_csv(arq, sep=None, engine="python", decimal=",")
        tc.columns = [c.strip() for c in tc.columns]
        col_ano = next((c for c in tc.columns if c.lower() == "ano"), None)
        if col_ano is None:
            st.error("O arquivo precisa de uma coluna chamada 'ano'.")
            st.stop()
        tc = tc.set_index(col_ano).apply(pd.to_numeric, errors="coerce")
        vars_ = st.multiselect("Índices de chuva", INDICES, default=["PRCPTOT", "R95p", "CDD"])
        alvo = st.radio("Séries", ["Série escolhida na barra lateral", "Todas as UGRHIs (média dos postos)"])
        if alvo.startswith("Série"):
            series = {rotulo: ind}
        else:
            md = media_ugrhi("diario")
            series = {nm[u]: indices_da_serie(f"ugrhi {u}", md[u][md.index < "2026-01-01"]) for u in md.columns}
        linhas = []
        for nome_s, I in series.items():
            for v in vars_:
                for t in tc.columns:
                    par_ = pd.concat([I[v], tc[t]], axis=1).dropna()
                    if len(par_) < 10:
                        continue
                    rho, pv = stats.spearmanr(par_.iloc[:, 0], par_.iloc[:, 1])
                    linhas.append({"série": nome_s, "índice de chuva": v, "teleconexão": t,
                                   "anos": len(par_), "ρ de Spearman": round(rho, 3), "p": round(pv, 4)})
        tcor = pd.DataFrame(linhas)
        if tcor.empty:
            st.warning("Nenhum par com 10 anos em comum.")
        else:
            st.dataframe(tcor.style.apply(lambda c: ["font-weight: bold" if x < 0.05 else "" for x in c], subset=["p"]),
                         hide_index=True)
            baixar(tcor, "teleconexoes.csv")
        oni = next((c for c in tc.columns if c.upper() == "ONI"), None)
        if oni:
            st.markdown("#### Compostos por fase do ENOS (ONI ≥ 0,5 El Niño; ≤ −0,5 La Niña)")
            fase = pd.cut(tc[oni], [-np.inf, -0.5, 0.5, np.inf], labels=["La Niña", "Neutro", "El Niño"], right=False)
            linhas = []
            for nome_s, I in series.items():
                for v in vars_:
                    g = pd.concat([I[v], fase.rename("fase")], axis=1).dropna().groupby("fase", observed=True)[v]
                    lin = {"série": nome_s, "índice": v} | g.mean().round(1).to_dict()
                    grupos = [x.values for _, x in g if len(x) >= 3]
                    lin["p (Kruskal-Wallis)"] = round(stats.kruskal(*grupos).pvalue, 4) if len(grupos) >= 2 else np.nan
                    linhas.append(lin)
            st.dataframe(pd.DataFrame(linhas), hide_index=True)
