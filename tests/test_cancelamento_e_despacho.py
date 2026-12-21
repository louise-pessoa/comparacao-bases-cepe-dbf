"""Atos da DBF que tiram o efeito de um edital (pedido de 21/12/2026).

A DBF faz isso por EDITAL (tipos CANCELAMENTO e REVOGACAO), não por despacho: nos cadernos de
2010 a 2026 não há despacho da DBF/DBM. Os trechos abaixo vêm dos cadernos reais citados em cada
teste (sem os nomes das empresas). O DESPACHO é presumido: reconhecido só pelo catálogo, fora do
pipeline."""

from __future__ import annotations

import pytest

from dbf_cepe import catalogo
from dbf_cepe.leitura import criterio
from dbf_cepe.leitura.separador import separar_texto
from dbf_cepe.regras import regras_atos as ra
from dbf_cepe.regras.especies import DESPACHO, EDITAL, ESPECIES_ATIVAS, EVIDENCIA_PRESUMIDO
from dbf_cepe.regras.programas import em_escopo, programas_do_ato
from dbf_cepe.regras.regras_atos import identificar

FECHO = "Recife, 22 de agosto de 2022.\nFulana de Tal\nDiretora\n"

# Caderno de 23/08/2022 (também 161/2022, 005/2023 e 158/2023, no mesmo formato).
CANCELAMENTO_148_2022 = (
    "EDITAL DBF 148/2022\nCANCELAMENTO DE EDITAL\n"
    "A Diretoria de Controle e Acompanhamento de Benefícios Fiscais – DBF torna sem efeito o Edital DBF\n"
    "nº 142/2022 publicado no Diário Oficial do Estado de Pernambuco em 17 de agosto de 2022, contribuinte\n"
    "EMPRESA X LTDA, CNPJ nº 00.000.000/0001-00, CACEPE nº 0000000-00, Processo nº 1500000073.001300/2022-71.\n"
) + FECHO
# Caderno de 29/08/2024: cita o programa (PEAP) e cancela outro edital.
CANCELAMENTO_249_2024 = (
    "EDITAL DBF Nº 249/2024\nCANCELAMENTO DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n"
    "A Diretoria de Controle e Acompanhamento de Benefícios Fiscais – DBF, nos termos da Lei nº 13.942, de\n"
    "04.12.2009, e do Anexo 27 do Decreto nº 44.650, de 30.06.2017, e tendo em vista as informações fiscais\n"
    "no processo nº 1500000073.001222/2024-76, resolve CANCELAR o Edital DBF nº 244/2024 de 28.08.2024 do\n"
    "contribuinte EMPRESA X LTDA.\n"
) + FECHO


def _unico(texto: str, especie: str):
    achados = [a for a in identificar(texto) if a.especie == especie]
    assert len(achados) == 1, achados
    return achados[0]


# ---------------------------------------------------------------------------
# Edital de cancelamento e de revogação
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cabecalho", "orgao", "tipo"),
    [
        ("EDITAL DBF 148/2022\nCANCELAMENTO DE EDITAL\n", "DBF", "CANCELAMENTO"),  # 23/08/2022
        ("EDITAL DBF Nº 130/2014\nCANCELAMENTO\n", "DBF", "CANCELAMENTO"),  # 17/10/2014
        (
            "EDITAL DBF Nº 068/2014\nCANCELAMENTO DE EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n",
            "DBF", "CANCELAMENTO",
        ),  # 06/06/2014
        ("EDITAL DE CANCELAMENTO DBM Nº 001/2012\nA Diretoria\n", "DBM", "CANCELAMENTO"),  # 19/07/2012
        (
            "EDITAL DE REVOGAÇÃO DBM Nº 001/2011 - CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n",
            "DBM", "REVOGACAO",
        ),  # 26/11/2011
        (
            "EDITAL DBF Nº 075/2015\nREVOGAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n",
            "DBF", "REVOGACAO",
        ),  # 07/08/2015
    ],
)
def test_tipo_do_edital_que_cancela_ou_revoga(cabecalho, orgao, tipo):
    a = _unico(cabecalho, "Edital")
    assert (a.orgao, a.tipo, a.sefaz) == (orgao, tipo, True)


def test_cancelamento_nao_rouba_o_credenciamento():
    def tipo(titulo: str):
        return next((t.nome for t in EDITAL.tipos if t.padrao.match(titulo)), None)

    assert tipo("CREDENCIAMENTO PRODEAUTO") == "CREDENCIAMENTO"
    assert tipo("CANCELAMENTO DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA") == "CANCELAMENTO"
    assert tipo("RENOVAÇÃO DO CREDENCIAMENTO") == "RENOVACAO"  # "REVOGAÇÃO" não pega "RENOVAÇÃO"


@pytest.mark.parametrize(
    ("frase", "rotulo", "numero", "ano", "orgao"),
    [
        ("torna sem efeito o Edital DBF nº 142/2022 publicado", "Edital DBF 142/2022", "142", "2022", "DBF"),
        ("resolve CANCELAR o Edital DBF nº 244/2024 de 28.08.2024", "Edital DBF 244/2024", "244", "2024", "DBF"),
        ("manter o credenciamento [...] e cancelar o Edital DBF nº 128/2014", "Edital DBF 128/2014", "128", "2014",
         "DBF"),
        ("dá ciência que ficam revogados o edital de credenciamento nº 105/2011, publicado", "Edital 105/2011",
         "105", "2011", None),
        ("fica cancelado o edital do PROINFRA nº 001/2012 publicado no DOE", "Edital 001/2012", "001", "2012", None),
        ("Fica revogado, a partir da data de publicação deste edital, o Edital DBF nº 066 de 13.04.2023",
         "Edital DBF 066", "066", None, "DBF"),
        ("resolve tornar sem efeito o edital de\ncredenciamento nº 048/2011 referente", "Edital 048/2011", "048",
         "2011", None),
    ],
)
def test_edital_anulado_formatos_reais(frase, rotulo, numero, ano, orgao):
    anulado = ra.edital_anulado(frase)
    assert anulado is not None
    assert (anulado.rotulo, anulado.numero, anulado.ano, anulado.orgao) == (rotulo, numero, ano, orgao)


@pytest.mark.parametrize(
    "frase",
    [
        # Credenciamento PROINFRA 027/2022, que substitui o cancelado: o substantivo não conta.
        "considerando o cancelamento do Edital DBF n° 034/2021 pelo Edital DBF n° 026/2022, resolve credenciar",
        "Art. 2º Revogam-se as disposições em contrário. Edital nº 3/2026",
        "torna sem efeito a publicação. O Edital nº 5/2026 continua",  # o ponto separa as frases
        "resolve credenciar o contribuinte, nos termos do Edital DBF nº 019/2012",
    ],
)
def test_nao_e_anulacao_de_edital(frase):
    assert ra.edital_anulado(frase) is None


def test_edital_de_cancelamento_traz_o_edital_anulado():
    a = _unico(CANCELAMENTO_148_2022, "Edital")
    assert (a.numero, a.ano, a.tipo, a.ato_referido) == ("148", "2022", "CANCELAMENTO", "Edital DBF 142/2022")
    assert (a.ref_numero, a.ref_ano, a.ref_orgao) == ("142", "2022", "DBF")


def test_credenciamento_nao_traz_ato_referido():
    texto = "EDITAL DBF Nº 017/2026\nCREDENCIAMENTO PRODEAUTO\nA Diretoria resolve credenciar.\n" + FECHO
    assert _unico(texto, "Edital").ato_referido is None


# ---------------------------------------------------------------------------
# Escopo: o cancelamento entra mesmo sem citar programa
# ---------------------------------------------------------------------------


def _ato_separado(texto: str):
    atos, _ = separar_texto(texto, especies=(EDITAL,))
    assert len(atos) == 1, atos
    return atos[0]


def test_cancelamento_sem_programa_entra_no_escopo_do_pipeline():
    ato = _ato_separado(CANCELAMENTO_148_2022)
    assert programas_do_ato(ato.texto, EDITAL) == ()
    assert criterio.da_dbf(ato)
    assert criterio.motivos_de_reprovacao(ato) == []  # tem tipo: não vai mais para revisão


def test_cancelamento_que_cita_programa_tem_tipo_e_passa_no_criterio():
    ato = _ato_separado(CANCELAMENTO_249_2024)
    assert criterio.da_dbf(ato)
    assert criterio.motivos_de_reprovacao(ato) == []  # antes: "DBF sem tipo"


def test_cancelamento_de_outro_orgao_continua_fora():
    texto = CANCELAMENTO_148_2022.replace("EDITAL DBF 148/2022", "EDITAL DPC 148/2022")
    assert not criterio.da_dbf(_ato_separado(texto))


def test_credenciamento_sem_programa_continua_fora():
    texto = "EDITAL DBF Nº 5/2026\nCREDENCIAMENTO\nA Diretoria de Benefícios Fiscais resolve credenciar.\n" + FECHO
    assert not criterio.da_dbf(_ato_separado(texto))


def test_em_escopo_sem_texto_nao_muda():
    # Quem não passa o texto (chamadas antigas) continua exigindo o programa.
    assert not em_escopo(EDITAL, (), "DBF")
    assert em_escopo(EDITAL, (), "DBF", CANCELAMENTO_148_2022)
    assert not em_escopo(EDITAL, (), "DPC", CANCELAMENTO_148_2022)


def _situacao_de(texto: str, especie: str) -> str:
    achado = next(a for a in identificar(texto) if a.especie == especie)
    return catalogo._situacao(achado, texto[achado.posicao : achado.fim], catalogo._motivo_de_conferencia(achado))


def test_catalogo_poe_o_cancelamento_no_escopo():
    assert _situacao_de(CANCELAMENTO_148_2022, "Edital") == (
        "no_escopo: órgão DBF; tira o efeito do Edital DBF 142/2022"
    )


def test_catalogo_cancelamento_com_programa_fica_pelo_programa():
    assert _situacao_de(CANCELAMENTO_249_2024, "Edital") == "no_escopo: órgão DBF; PEAP"


# ---------------------------------------------------------------------------
# Despacho (presumido; só o catálogo)
# ---------------------------------------------------------------------------

DESPACHO_DBF = (
    "DESPACHO DBF Nº 004/2026\n"
    "A Diretoria de Benefícios Fiscais - DBF torna sem efeito o Edital DBF nº 017/2026, publicado no Diário\n"
    "Oficial do Estado de Pernambuco em 03 de julho de 2026.\n"
    "Recife, 10 de julho de 2026.\nFulano de Tal\nDiretor\n"
)


def test_despacho_fora_do_pipeline_e_presumido():
    assert DESPACHO not in ESPECIES_ATIVAS
    assert not DESPACHO.arquivada_na_base
    assert all(evidencia == EVIDENCIA_PRESUMIDO for _, _, evidencia in ra.TIPOS_DESPACHO)
    assert DESPACHO.orgaos_do_escopo == frozenset({"DBF", "DBM"})


def test_despacho_da_dbf_que_torna_sem_efeito_um_edital():
    a = _unico(DESPACHO_DBF, "Despacho")
    assert (a.numero, a.ano, a.orgao, a.tipo, a.sefaz) == ("004", "2026", "DBF", "TORNA_SEM_EFEITO", True)
    assert a.ato_referido == "Edital DBF 017/2026"
    assert a.data_do_ato == "2026-07-10"
    assert _situacao_de(DESPACHO_DBF, "Despacho") == "no_escopo: órgão DBF; tira o efeito do Edital DBF 017/2026"


@pytest.mark.parametrize(
    ("frase", "tipo"),
    [
        ("torna sem efeito o Edital DBF nº 1/2026", "TORNA_SEM_EFEITO"),
        ("resolve tornar sem efeito o Edital DBF nº 1/2026", "TORNA_SEM_EFEITO"),
        ("resolve cancelar o Edital DBF nº 1/2026", "CANCELAMENTO"),
        ("fica revogado o Edital DBF nº 1/2026", "REVOGACAO"),
        ("Revogam-se as disposições em contrário.", None),  # "Revogam" não é "revoga"
    ],
)
def test_tipo_do_despacho_pelo_primeiro_verbo(frase, tipo):
    assert ra.tipo_do_despacho(frase) == tipo


@pytest.mark.parametrize(
    ("cabecalho", "numero", "ano", "orgao"),
    [
        # Despachos reais de outros órgãos (cadernos de 2026): reconhecidos, mas fora da DBF.
        # "23 DE JANEIRO 2026" (sem o segundo "DE") não é lida como data: fica sem ano.
        ("DESPACHO HOMOLOGATÓRIO Nº 38, DO DIA 23 DE JANEIRO 2026.", "38", None, "HOMOLOGATÓRIO"),
        ("DESPACHO CREDITO EXPORTAÇÃO Nº 001/2026", "001", "2026", "CREDITO EXPORTAÇÃO"),
        ("DESPACHO DBM Nº 12/2011", "12", "2011", "DBM"),
    ],
)
def test_despacho_cabecalhos(cabecalho, numero, ano, orgao):
    a = _unico(cabecalho + "\nTexto.\n", "Despacho")
    assert (a.numero, a.ano, a.orgao) == (numero, ano, orgao)
    assert a.sefaz is (orgao in ("DBF", "DBM"))


@pytest.mark.parametrize(
    "linha",
    [
        "DESPACHO DA DIRETORIA DE RECURSOS HUMANOS",  # sem número: não vira linha do catálogo
        "DESPACHO DE 16.08.01. CONFORME SOLICITAÇÃO NO PROCESSO",
        "DESPACHO / DATA.",  # cabeçalho de tabela de edital (17/04/2012)
        "o despacho DBF nº 4/2026",  # minúsculas: citação
    ],
)
def test_despacho_sem_numero_ou_citado_nao_e_reconhecido(linha):
    assert [a for a in identificar(linha + "\nTexto.\n") if a.especie == "Despacho"] == []


def test_despacho_de_outro_orgao_sem_programa_fica_fora_do_catalogo():
    texto = "DESPACHO CREDITO EXPORTAÇÃO Nº 001/2026\nReconhecer o crédito acumulado.\n"
    assert _situacao_de(texto, "Despacho").startswith("fora_do_escopo")


def test_despacho_encerra_o_edital_anterior():
    texto = CANCELAMENTO_148_2022 + DESPACHO_DBF
    edital = _unico(texto, "Edital")
    despacho = _unico(texto, "Despacho")
    assert edital.fim == despacho.posicao


def test_despacho_nao_entra_no_separador_do_pipeline():
    atos, _ = separar_texto(DESPACHO_DBF)
    assert atos == []
