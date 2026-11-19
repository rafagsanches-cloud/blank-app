"""Calculadora CBS/IBS/IS off-line. Rode com:  streamlit run streamlit_app.py"""
import pandas as pd
import streamlit as st

import calculadora as calc

# cache: o mesmo arquivo não é regerado a cada clique (PDF/DOCX grandes são lentos)
exportar = st.cache_data(max_entries=20, show_spinner="Gerando arquivo...")(calc.exportar)

st.set_page_config(page_title="Calculadora CBS/IBS/IS", page_icon="🧮", layout="wide")
st.title("🧮 Calculadora CBS / IBS / IS — off-line")
st.caption(calc.AVISO)

with st.sidebar:
    st.header("Alíquotas padrão (%)")
    st.caption("Usadas quando a linha não traz alíquota própria. Valores iniciais = ano-teste 2026; confirme a vigência.")
    padrao = {
        "aliq_cbs": st.number_input("CBS", 0.0, 100.0, 0.9, 0.01, format="%.4f"),
        "aliq_ibs_uf": st.number_input("IBS estadual", 0.0, 100.0, 0.1, 0.01, format="%.4f"),
        "aliq_ibs_mun": st.number_input("IBS municipal", 0.0, 100.0, 0.0, 0.01, format="%.4f"),
    }
    st.divider()
    st.header("Modelo de planilha")
    fmt_modelo = st.selectbox("Formato do modelo", list(calc.FORMATOS_SAIDA), key="fm")
    st.download_button("⬇️ Baixar modelo", exportar(calc.modelo(), fmt_modelo, "Modelo de entrada"),
                       f"modelo_calculadora.{fmt_modelo}", calc.FORMATOS_SAIDA[fmt_modelo])

arq = st.file_uploader("📂 Importar itens (" + ", ".join("." + f for f in calc.FORMATOS_ENTRADA) + ")",
                       type=calc.FORMATOS_ENTRADA)
if arq is not None:
    try:
        entrada = calc.ler_arquivo(arq.name, arq.getvalue())
        st.success(f"{len(entrada)} item(ns) lidos de {arq.name}")
    except Exception as e:  # mostra o erro do arquivo sem derrubar o app
        st.error(f"Não consegui ler {arq.name}: {e}")
        entrada = calc.modelo()
else:
    entrada = calc.modelo()

st.subheader("✏️ Itens (edite, cole do Excel ou adicione linhas)")
editado = st.data_editor(entrada.astype("string"), num_rows="dynamic", use_container_width=True,
                         key=f"ed_{arq.name if arq else 'modelo'}")

res = calc.calcular(pd.DataFrame(editado), padrao)
tot = calc.totais(res)

st.subheader("📊 Resultado")
c = st.columns(3) + st.columns(3)  # 2 linhas: valores grandes não são cortados
c[0].metric("Base de cálculo", "R$ " + calc._br(tot["base_calculo"]))
c[1].metric("CBS", "R$ " + calc._br(tot["v_cbs"]))
c[2].metric("IBS (UF+Mun)", "R$ " + calc._br(tot["v_ibs"]))
c[3].metric("Imposto Seletivo", "R$ " + calc._br(tot["v_is"]))
c[4].metric("Total tributos", "R$ " + calc._br(tot["v_total_tributos"]))
c[5].metric("Itens com erro", tot["itens_erro"])
if tot["itens_erro"]:
    st.warning("Há itens com erro: veja a coluna “mensagem”.")
st.dataframe(res, use_container_width=True, hide_index=True)

col1, col2 = st.columns([1, 3])
fmt = col1.selectbox("Formato de saída", list(calc.FORMATOS_SAIDA))
if fmt in ("pdf", "docx") and len(res) > 5000:
    # shortcut: relatório PDF/DOCX gerado linha a linha (~1 min p/ 30 mil itens); trocar por template se virar rotina
    col2.info("Muitos itens: PDF/DOCX podem levar até ~1 min. Para volume, prefira XLSX ou CSV.")
col2.download_button(f"⬇️ Baixar resultado (.{fmt})", exportar(res, fmt, tot=tot),
                     f"calculo_cbs_ibs.{fmt}", calc.FORMATOS_SAIDA[fmt], type="primary")
