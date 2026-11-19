import pandas as pd
import pytest

import calculadora as calc

PADRAO = {"aliq_cbs": 0.9, "aliq_ibs_uf": 0.1, "aliq_ibs_mun": 0}


def test_exemplo_oficial_reducao_60():
    # README oficial: base 1200, CBS 8,8%, redução 60% -> alíquota efetiva 3,52 e vCBS 42,24
    r = calc.calcular_linha({"base_calculo": "1.200,00", "aliq_cbs": "8,8", "aliq_ibs_uf": "0,05",
                             "aliq_ibs_mun": "0,05", "reducao_pct": "60"}, PADRAO)
    assert r["status"] == "OK"
    assert r["aliq_efet_cbs"] == 3.52 and r["v_cbs"] == 42.24
    assert r["aliq_efet_ibs_uf"] == 0.02 and r["v_ibs"] == 0.48


def test_padrao_is_e_erros():
    r = calc.calcular_linha({"base_calculo": "1000", "quantidade": "2", "is_ad_valorem": "10", "is_ad_rem": "1,5"}, PADRAO)
    assert (r["v_cbs"], r["v_ibs_uf"], r["v_is"], r["v_total_tributos"]) == (9.0, 1.0, 103.0, 113.0)
    assert calc.calcular_linha({}, PADRAO)["status"] == "ERRO"
    assert "reducao_pct" in calc.calcular_linha({"base_calculo": "1", "reducao_pct": "120"}, PADRAO)["mensagem"]
    assert "inválido" in calc.calcular_linha({"base_calculo": "abc"}, PADRAO)["mensagem"]
    assert "quantidade" in calc.calcular_linha({"base_calculo": "1", "is_ad_rem": "2"}, PADRAO)["mensagem"]


def test_arredondamento_meio_para_cima():
    assert calc.calcular_linha({"base_calculo": "0,5", "aliq_cbs": "1", "aliq_ibs_uf": "0"}, PADRAO)["v_cbs"] == 0.01


def test_cabecalhos_flexiveis():
    df = calc.normalizar(pd.DataFrame({"Base": ["10"], "NCM": ["01012100"], "Redução": ["0"]}))
    assert df.loc[0, "base_calculo"] == "10" and df.loc[0, "ncm_nbs"] == "01012100"


FORMATOS = ["csv", "xlsx", "json", "xml", "docx", "pdf"]


@pytest.mark.parametrize("fmt", FORMATOS)
def test_modelo_ida_e_volta(fmt):
    # modelo baixado em qualquer formato pode ser preenchido e reimportado sem perder colunas
    lido = calc.ler_arquivo(f"x.{fmt}", calc.exportar(calc.modelo(), fmt))
    assert list(lido["ncm_nbs"]) == ["10063021", "122011200", "84713012"]  # zeros/texto preservados
    esperado = calc.calcular(calc.modelo(), PADRAO)["v_total_tributos"].tolist()
    assert calc.calcular(lido, PADRAO)["v_total_tributos"].tolist() == esperado


@pytest.mark.parametrize("fmt", FORMATOS)
def test_resultado_reimportavel(fmt):
    res = calc.calcular(calc.modelo(), PADRAO)
    lido = calc.ler_arquivo(f"x.{fmt}", calc.exportar(res, fmt, tot=calc.totais(res)))
    assert list(lido["ncm_nbs"]) == ["10063021", "122011200", "84713012"]


@pytest.mark.parametrize("fmt", ["html", "txt"])
def test_saidas_somente_exportacao(fmt):
    res = calc.calcular(calc.modelo(), PADRAO)
    assert len(calc.exportar(res, fmt, tot=calc.totais(res))) > 100
