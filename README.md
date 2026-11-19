# 🧮 Calculadora CBS / IBS / IS — off-line

Calcula, item a item, **CBS, IBS (estadual e municipal) e Imposto Seletivo** da Reforma Tributária do Consumo
(LC 214/2025), com a mesma fórmula da calculadora oficial da Receita (regime regular):

```
alíquota efetiva = alíquota nominal × (1 − redução %/100)
valor            = base de cálculo × alíquota efetiva / 100
IS               = base × IS ad valorem % + quantidade × IS ad rem (R$/unidade)
```

Roda 100% no seu computador: nenhum dado sai da máquina.

> ⚠️ Alíquotas, reduções e base de cálculo são **informadas por você**. O programa não decide o enquadramento
> (NCM/NBS, CST, cClassTrib) nem a alíquota vigente: confirme na LC 214/2025 e nas normas complementares.

## Instalar (uma vez, com internet)

```bash
pip install -r requirements.txt
```

## Usar (off-line)

```bash
streamlit run streamlit_app.py
```

O navegador abre em `http://localhost:8501`.

1. **Baixe o modelo** (barra lateral) no formato que preferir, preencha e importe. Você também pode editar
   direto na tela ou colar linhas do Excel.
2. Ajuste as **alíquotas padrão** (barra lateral). Elas valem para as linhas sem alíquota própria.
3. Confira o resultado e **baixe** no formato desejado.

| | Formatos |
|---|---|
| **Importar** | `.xlsx` `.xlsm` `.csv` `.tsv` `.txt` `.json` `.xml` `.docx` (tabela) `.pdf` (tabela) |
| **Exportar** | `.xlsx` (abas Itens + Totais) `.csv` (padrão BR: `;` e vírgula decimal) `.pdf` `.docx` `.json` `.xml` `.html` `.txt` |

### Colunas de entrada

Só `base_calculo` é obrigatória. Os nomes aceitam acento e maiúsculas, e alguns apelidos (`Base`, `NCM`, `Redução`).

| Coluna | Significado |
|---|---|
| `item`, `descricao` | Identificação |
| `ncm_nbs`, `cst`, `cclasstrib`, `unidade` | Classificação (lida como texto: zeros à esquerda são mantidos) |
| `base_calculo` | Base de cálculo em R$ (`1.200,00` ou `1200.00`) |
| `quantidade` | Necessária para IS *ad rem* |
| `aliq_cbs`, `aliq_ibs_uf`, `aliq_ibs_mun` | Alíquotas nominais em %; vazio = alíquota padrão |
| `reducao_pct` | Redução de alíquota (0 a 100) |
| `is_ad_valorem`, `is_ad_rem` | Imposto Seletivo (% e R$/unidade) |

Linhas com problema não travam o cálculo: aparecem com `status = ERRO` e o motivo em `mensagem`.

## Testes

```bash
python -m pytest -q
```
