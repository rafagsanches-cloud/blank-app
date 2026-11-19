"""Núcleo off-line: cálculo de CBS/IBS/IS por item + leitura e escrita de arquivos.

Fórmula (a mesma da calculadora oficial RTC, regime regular):
    alíquota efetiva = alíquota nominal × (1 − redução/100)
    valor            = base de cálculo × alíquota efetiva / 100
    IS               = base × IS ad valorem/100 + quantidade × IS ad rem
"""
import io
import json
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import pandas as pd

COLUNAS_ENTRADA = [
    "item", "descricao", "ncm_nbs", "cst", "cclasstrib", "quantidade", "unidade",
    "base_calculo", "aliq_cbs", "aliq_ibs_uf", "aliq_ibs_mun", "reducao_pct",
    "is_ad_valorem", "is_ad_rem",
]
COLUNAS_SAIDA = [
    "aliq_efet_cbs", "aliq_efet_ibs_uf", "aliq_efet_ibs_mun",
    "v_cbs", "v_ibs_uf", "v_ibs_mun", "v_ibs", "v_is", "v_total_tributos",
    "status", "mensagem",
]
NUMERICAS = ["quantidade", "base_calculo", "aliq_cbs", "aliq_ibs_uf", "aliq_ibs_mun",
             "reducao_pct", "is_ad_valorem", "is_ad_rem"]
VALORES = ["v_cbs", "v_ibs_uf", "v_ibs_mun", "v_ibs", "v_is", "v_total_tributos"]
# Colunas que cabem numa página A4 deitada (DOCX/PDF)
COLUNAS_RELATORIO = ["item", "ncm_nbs", "cclasstrib", "base_calculo", "aliq_efet_cbs", "v_cbs",
                     "aliq_efet_ibs_uf", "v_ibs_uf", "aliq_efet_ibs_mun", "v_ibs_mun", "v_is", "status"]
ALIASES = {"base": "base_calculo", "vbc": "base_calculo", "valor": "base_calculo",
           "ncm": "ncm_nbs", "nbs": "ncm_nbs", "reducao": "reducao_pct", "qtd": "quantidade",
           "cbs": "aliq_cbs", "ibs_uf": "aliq_ibs_uf", "ibs_mun": "aliq_ibs_mun"}

FORMATOS_ENTRADA = ["csv", "tsv", "txt", "xlsx", "xlsm", "json", "xml", "docx", "pdf"]
FORMATOS_SAIDA = {  # extensão -> MIME
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "json": "application/json",
    "xml": "application/xml",
    "html": "text/html",
    "txt": "text/plain",
}

CENT = Decimal("0.01")
AVISO = ("Alíquotas e reduções são informadas pelo usuário. Confirme enquadramento (NCM/NBS, CST, "
         "cClassTrib), base de cálculo e alíquotas vigentes na LC 214/2025 e normas complementares.")


# ---------- normalização ----------

def _chave(nome) -> str:
    s = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode().strip().lower()
    s = "".join(c if c.isalnum() else "_" for c in s).strip("_")
    while "__" in s:
        s = s.replace("__", "_")
    return ALIASES.get(s, s)


def num(valor):
    """Converte '1.234,56', '1234.56', 8.8 ou vazio em Decimal (ou None)."""
    if valor is None or (isinstance(valor, float) and valor != valor):
        return None
    s = str(valor).strip().replace("R$", "").replace("%", "").replace(" ", "")
    if s in ("", "-", "nan", "None"):
        return None
    if "," in s:  # padrão brasileiro
        s = s.replace(".", "").replace(",", ".")
    # shortcut: "1.200" sem vírgula vira 1,2 (padrão US); use vírgula decimal ao digitar milhar.
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(f"número inválido: {valor!r}")


def normalizar(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [_chave(c) for c in df.columns]
    df = df.loc[:, ~df.columns.duplicated()]
    for c in COLUNAS_ENTRADA:
        if c not in df.columns:
            df[c] = None
    df = df[COLUNAS_ENTRADA]
    vazias = df.apply(lambda r: all(v is None or str(v).strip() in ("", "nan", "None") for v in r), axis=1)
    return df[~vazias].reset_index(drop=True)


# ---------- cálculo ----------

def _r2(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def calcular_linha(linha: dict, padrao: dict) -> dict:
    erros, n = [], {}
    for c in NUMERICAS:
        try:
            n[c] = num(linha.get(c))
        except ValueError as e:
            erros.append(f"{c}: {e}")
            n[c] = None
    for c in ("aliq_cbs", "aliq_ibs_uf", "aliq_ibs_mun"):
        if n[c] is None and not any(e.startswith(c) for e in erros):
            n[c] = Decimal(str(padrao.get(c, 0)))
    base, red = n["base_calculo"], n["reducao_pct"] or Decimal(0)

    if base is None and not erros:
        erros.append("base_calculo obrigatória")
    for c in NUMERICAS:
        if n[c] is not None and n[c] < 0:
            erros.append(f"{c} negativo")
    if not Decimal(0) <= red <= Decimal(100):
        erros.append("reducao_pct deve estar entre 0 e 100")
    if (n["is_ad_rem"] or 0) > 0 and n["quantidade"] is None:
        erros.append("quantidade obrigatória para IS ad rem")
    if erros:
        return {**{c: None for c in COLUNAS_SAIDA}, "status": "ERRO", "mensagem": "; ".join(erros)}

    fator = 1 - red / 100
    out = {}
    for trib, col in (("cbs", "aliq_cbs"), ("ibs_uf", "aliq_ibs_uf"), ("ibs_mun", "aliq_ibs_mun")):
        efet = n[col] * fator
        out[f"aliq_efet_{trib}"] = float(efet.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        out[f"v_{trib}"] = _r2(base * efet / 100)
    v_is = _r2(base * (n["is_ad_valorem"] or 0) / 100 + (n["quantidade"] or 0) * (n["is_ad_rem"] or 0))
    out["v_ibs"] = out["v_ibs_uf"] + out["v_ibs_mun"]
    out["v_is"] = v_is
    out["v_total_tributos"] = out["v_cbs"] + out["v_ibs"] + v_is
    for c in VALORES:
        out[c] = float(out[c])
    out["status"], out["mensagem"] = "OK", ""
    return out


def calcular(df: pd.DataFrame, padrao: dict) -> pd.DataFrame:
    df = normalizar(df)
    res = pd.DataFrame([calcular_linha(r, padrao) for r in df.to_dict("records")],
                       columns=COLUNAS_SAIDA, index=df.index)
    return pd.concat([df, res], axis=1)


def totais(res: pd.DataFrame) -> dict:
    ok = res[res["status"] == "OK"]
    base = sum((num(v) or Decimal(0)) for v in ok["base_calculo"])
    t = {"itens_ok": len(ok), "itens_erro": int((res["status"] == "ERRO").sum()), "base_calculo": float(base)}
    t.update({c: round(float(ok[c].sum()), 2) for c in VALORES})
    return t


# ---------- leitura ----------

def _ler_csv(dados: bytes, sep=None) -> pd.DataFrame:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(dados), sep=sep, engine="python", dtype=str, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("codificação do arquivo não reconhecida")


def _tabelas_para_df(tabelas) -> pd.DataFrame:
    """Une tabelas (listas de linhas). Cabeçalho = 1ª linha da tabela mais larga (ignora a de totais);
    tabelas de mesma largura continuam a de itens (quebra de página) e cabeçalhos repetidos são pulados."""
    tabelas = [t for t in tabelas if t and len(t) > 1]
    if not tabelas:
        raise ValueError("nenhuma tabela encontrada no documento")
    cab = [str(c or "").strip() for c in max(tabelas, key=lambda t: len(t[0]))[0]]
    linhas = []
    for t in tabelas:
        for lin in t:
            lin = [str(c or "").strip() for c in lin]
            if lin != cab and len(lin) == len(cab):
                linhas.append(lin)
    return pd.DataFrame(linhas, columns=cab)


def ler_arquivo(nome: str, dados: bytes) -> pd.DataFrame:
    ext = nome.rsplit(".", 1)[-1].lower()
    if ext in ("csv", "txt"):
        df = _ler_csv(dados)
    elif ext == "tsv":
        df = _ler_csv(dados, sep="\t")
    elif ext in ("xlsx", "xlsm"):
        df = pd.read_excel(io.BytesIO(dados), dtype=str, sheet_name=0)
    elif ext == "json":
        obj = json.loads(dados.decode("utf-8-sig"))
        if isinstance(obj, dict):  # aceita {"itens": [...]} ou {"Itens": [...]}
            obj = next((v for v in obj.values() if isinstance(v, list)), [obj])
        df = pd.DataFrame(obj).astype(str)
    elif ext == "xml":
        df = pd.read_xml(io.BytesIO(dados), parser="etree", dtype=str)
    elif ext == "docx":
        from docx import Document
        doc = Document(io.BytesIO(dados))
        df = _tabelas_para_df([[[c.text for c in r.cells] for r in t.rows] for t in doc.tables])
    elif ext == "pdf":
        import pdfplumber
        with pdfplumber.open(io.BytesIO(dados)) as pdf:
            df = _tabelas_para_df([t for p in pdf.pages for t in p.extract_tables()])
    else:
        raise ValueError(f"formato .{ext} não suportado. Use: {', '.join(FORMATOS_ENTRADA)}")
    return normalizar(df)


# ---------- escrita ----------

def _br(v, casas=2) -> str:
    if v is None or (isinstance(v, float) and v != v) or v == "":
        return ""
    try:
        f = float(num(v))
    except (ValueError, TypeError):
        return str(v)
    return f"{f:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _celulas(df: pd.DataFrame):
    # relatório de resultado: colunas-resumo; modelo/entrada: todas (para poder ser preenchido e reimportado)
    cols = COLUNAS_RELATORIO if "status" in df.columns else list(df.columns)
    casas = lambda c: 4 if c.startswith("aliq") else 2
    texto = {"item", "ncm_nbs", "cclasstrib", "status", "cst", "unidade", "descricao"}
    linhas = [[str(r[c] if r[c] is not None and str(r[c]) != "nan" else "") if c in texto
               else _br(r[c], casas(c)) for c in cols] for r in df.to_dict("records")]
    return cols, linhas


def _resumo(tot: dict | None):
    if not tot:
        return []
    rot = {"itens_ok": "Itens calculados", "itens_erro": "Itens com erro", "base_calculo": "Base de cálculo",
           "v_cbs": "CBS", "v_ibs_uf": "IBS estadual", "v_ibs_mun": "IBS municipal", "v_ibs": "IBS total",
           "v_is": "Imposto Seletivo", "v_total_tributos": "Total de tributos"}
    return [[rot[k], str(v) if k.startswith("itens") else "R$ " + _br(v)] for k, v in tot.items()]


def exportar(df: pd.DataFrame, fmt: str, titulo="Cálculo CBS/IBS/IS", tot: dict | None = None) -> bytes:
    df = df.where(df.notna(), None)
    if fmt == "csv":
        return df.to_csv(index=False, sep=";", decimal=",", encoding="utf-8-sig").encode("utf-8-sig")
    if fmt == "txt":
        return df.fillna("").to_string(index=False).encode("utf-8")
    if fmt == "json":
        return json.dumps({"titulo": titulo, "totais": tot, "itens": df.to_dict("records")},
                          ensure_ascii=False, indent=2, default=str).encode("utf-8")
    if fmt == "xml":
        return df.astype(str).replace("None", "").to_xml(index=False, root_name="itens", row_name="item",
                                                          parser="etree").encode("utf-8")
    if fmt == "html":
        res = "".join(f"<tr><th>{a}</th><td>{b}</td></tr>" for a, b in _resumo(tot))
        return (f"<!doctype html><meta charset='utf-8'><title>{titulo}</title>"
                "<style>body{font-family:sans-serif}table{border-collapse:collapse}"
                "td,th{border:1px solid #999;padding:4px 6px}</style>"
                f"<h1>{titulo}</h1><p>{AVISO}</p><table>{res}</table><br>"
                + df.to_html(index=False, na_rep="")).encode("utf-8")
    if fmt == "xlsx":
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            df.to_excel(xw, sheet_name="Itens", index=False)
            xw.sheets["Itens"].freeze_panes = "A2"
            if tot:
                rotulos = [r[0] for r in _resumo(tot)]  # valores numéricos, para somar no Excel
                pd.DataFrame({"Total": rotulos, "Valor": list(tot.values())}).to_excel(xw, sheet_name="Totais", index=False)
        return buf.getvalue()
    if fmt == "docx":
        return _docx(df, titulo, tot)
    if fmt == "pdf":
        return _pdf(df, titulo, tot)
    raise ValueError(f"formato de saída não suportado: {fmt}")


def _docx(df, titulo, tot) -> bytes:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt
    doc = Document()
    sec = doc.sections[0]
    sec.orientation, sec.page_width, sec.page_height = WD_ORIENT.LANDSCAPE, sec.page_height, sec.page_width
    sec.left_margin = sec.right_margin = Cm(1.5)
    doc.add_heading(titulo, 1)
    doc.add_paragraph(AVISO).runs[0].font.size = Pt(8)
    tabelas = [_celulas(df)]
    if tot:
        tabelas.insert(0, (["Total", "Valor"], _resumo(tot)))
    for cab, linhas in tabelas:
        t = doc.add_table(rows=1, cols=len(cab), style="Table Grid")
        for lin_tab, textos in zip([t.rows[0]] + [t.add_row() for _ in linhas], [cab] + linhas):
            for cel, txt in zip(lin_tab.cells, textos):
                cel.text = txt
                for run in cel.paragraphs[0].runs:
                    run.font.size = Pt(7)
        doc.add_paragraph()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pdf(df, titulo, tot) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    est = getSampleStyleSheet()
    grade = TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 7),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dde4ee"))])
    cols, linhas = _celulas(df)
    corpo = [Paragraph(titulo, est["Title"]), Paragraph(AVISO, est["Italic"]), Spacer(1, 8)]
    if tot:
        corpo += [Table([["Total", "Valor"]] + _resumo(tot), style=grade, hAlign="LEFT"), Spacer(1, 10)]
    corpo.append(Table([cols] + linhas, style=grade, repeatRows=1))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=1 * cm, rightMargin=1 * cm,
                      topMargin=1 * cm, bottomMargin=1 * cm, title=titulo).build(corpo)
    return buf.getvalue()


def modelo() -> pd.DataFrame:
    """Planilha-modelo com exemplos ilustrativos (não são alíquotas oficiais)."""
    return pd.DataFrame([
        {"item": "1", "descricao": "Arroz (exemplo, redução 100%)", "ncm_nbs": "10063021", "cst": "200",
         "cclasstrib": "200003", "quantidade": "20", "unidade": "KG", "base_calculo": "100,00",
         "reducao_pct": "100"},
        {"item": "2", "descricao": "Serviço com redução de 60% (exemplo)", "ncm_nbs": "122011200", "cst": "200",
         "base_calculo": "1.200,00", "aliq_cbs": "8,8", "aliq_ibs_uf": "0,05", "aliq_ibs_mun": "0,05",
         "reducao_pct": "60"},
        {"item": "3", "descricao": "Produto tributado integralmente (exemplo)", "ncm_nbs": "84713012",
         "cst": "000", "cclasstrib": "000001", "quantidade": "1", "unidade": "UN", "base_calculo": "3500"},
    ], columns=COLUNAS_ENTRADA)
