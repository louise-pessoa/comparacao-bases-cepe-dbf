"""Leituras divergentes: a base decide (decisão de 07/12/2026) e a regra da numeração (09/12/2026)."""

from __future__ import annotations

import pytest

from conftest import criar_pdf_texto
from dbf_cepe.config import Configuracao
from dbf_cepe.leitura.cascata import LEITURAS_DIVERGENTES, artigos_em_sequencia, leitura_pela_numeracao
from dbf_cepe.leitura.separador import AtoSeparado
from dbf_cepe.pipeline.relatorio import ResumoRelatorio, _decidido_pela_base
from dbf_cepe.regras.especies import DECRETO

CABECALHO = (
    "DECRETO Nº 37.487, DE 28 DE NOVEMBRO DE 2011.\nConcede estímulo previsto na Lei nº 11.675, de 11 de outubro "
    "de 1999, que dispõe sobre o PRODEPE, à empresa FAMASTIL TAURUS FERRAMENTAS S/A.\nDECRETA:\n"
    "Art. 1º Fica concedido o estímulo para os produtos:\n"
)
FECHO = "\nPalácio do Campo das Princesas, Recife, 28 de novembro do ano de 2011.\nEDUARDO HENRIQUE ACCIOLY CAMPOS\n"
LISTA_CERTA = "\n".join(f"{i} - ferramenta manual de aço código {8200 + i}" for i in range(25))
LISTA_TROCADA = "\n".join(f"{i} - tubo gotejador de irrigação modelo {3900 + i}" for i in range(25))
CERTO, TROCADO = CABECALHO + LISTA_CERTA + FECHO, CABECALHO + LISTA_TROCADA + FECHO


@pytest.fixture
def cfg(tmp_path):
    c = Configuracao(
        pasta_temp=tmp_path / "pendentes", pasta_cadernos=tmp_path / "cadernos", pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "ocr", pasta_normalizados=tmp_path / "normalizados", pasta_logs=tmp_path / "logs",
        pasta_dbf=tmp_path / "dbf",
    )
    c.pasta_dbf.mkdir()
    return c


def _divergente(normal: str, coluna: str) -> AtoSeparado:
    return AtoSeparado(DECRETO, "37487", "DECRETO Nº 37.487", normal, 5, 5, avisos=(
        "a leitura do nível 1 e a leitura por coluna aprovam, mas divergem (50% de palavras iguais): ...",),
        nivel_de_leitura=None, reprovacao=(LEITURAS_DIVERGENTES,), leitura_por_coluna=coluna)


@pytest.mark.parametrize(("normal", "coluna", "nivel"), [(TROCADO, CERTO, 3), (CERTO, TROCADO, 1)])
def test_vale_a_leitura_que_confere_com_a_base(cfg, normal, coluna, nivel):
    criar_pdf_texto(cfg.pasta_dbf / "Decreto 37487.pdf", CERTO)
    resumo = ResumoRelatorio()
    ato = _decidido_pela_base(cfg, _divergente(normal, coluna), {"decreto 37487.pdf"}, resumo)
    assert (ato.nivel_de_leitura, ato.reprovacao, ato.texto, ato.avisos) == (nivel, (), CERTO, ())
    assert resumo.avisos == 1


def test_nenhuma_confere_continua_reprovado(cfg):
    criar_pdf_texto(cfg.pasta_dbf / "Decreto 37487.pdf", CABECALHO + "outra coisa qualquer\n" * 25 + FECHO)
    ato = _decidido_pela_base(cfg, _divergente(TROCADO, CERTO), {"decreto 37487.pdf"}, ResumoRelatorio())
    assert ato.reprovacao == (LEITURAS_DIVERGENTES,) and ato.nivel_de_leitura is None
    assert "nenhuma confere com Decreto 37487.pdf da base" in ato.avisos[-1]


def test_sem_o_decreto_na_base_continua_reprovado(cfg):
    ato = _decidido_pela_base(cfg, _divergente(TROCADO, CERTO), set(), ResumoRelatorio())
    assert ato.reprovacao == (LEITURAS_DIVERGENTES,)


# Regra da numeração (decisão de 09/12/2026, Decreto 37.625/2011): sem a base para decidir.
INICIO_37625 = (
    "DECRETO Nº 37.625, DE 15 DE DEZEMBRO DE 2011.\nAutoriza a terceirização da industrialização.\nDECRETA:\n"
    "Art. 1º Fica autorizada a terceirização da industrialização de parte dos produtos incentivados.\n"
    "Art. 2º A autorização fica condicionada à observância das características do processo.\n"
    "Art. 3º Os efeitos ficam condicionados à não-fruição de qualquer outro benefício.\n"
)
FIM_37625 = (
    "Art. 4º Na hipótese de a Constituição Federal estabelecer condições diversas, prevalecem estas.\n"
    "Art. 5º Este Decreto entra em vigor na data de sua publicação.\n"
    "Palácio do Campo das Princesas, Recife, 15 de dezembro do ano de 2011.\n"
)
ESTAGIARIOS = "".join(
    f"Art. {n}º O estagiário de nível superior cumprirá a jornada prevista no termo de compromisso {n}.\n"
    for n in range(9, 19)
) + "Revoga-se o Decreto nº 32.948.\n"
LIMPA_37625 = INICIO_37625 + FIM_37625
MISTURADA_37625 = INICIO_37625 + ESTAGIARIOS + FIM_37625


@pytest.mark.parametrize(
    ("normal", "coluna", "esperada"),
    [
        (MISTURADA_37625, LIMPA_37625, "coluna"),
        (LIMPA_37625, MISTURADA_37625, "normal"),
        (LIMPA_37625, LIMPA_37625.replace("benefício", "incentivo fiscal"), None),  # as duas em sequência
        (MISTURADA_37625, MISTURADA_37625 + "x", None),  # nenhuma em sequência
        # A única em sequência, mas fora da outra (45.633/2018: as duas erradas).
        (MISTURADA_37625, INICIO_37625 + "Art. 4º Outro texto qualquer sem nada da outra leitura.\n"
         + "".join(f"Art. {n}º Lista de produtos diferentes, item {n} de aço inox.\n" for n in range(5, 12)), None),
    ],
)
def test_regra_da_numeracao(normal, coluna, esperada):
    assert leitura_pela_numeracao(normal, coluna) == esperada


def test_artigos_em_sequencia():
    assert artigos_em_sequencia(LIMPA_37625)
    assert not artigos_em_sequencia(MISTURADA_37625)
    assert not artigos_em_sequencia("Art. 1º a.\nArt. 2º b.\nArt. 2º c.\n")  # repetido (45.631)
    assert not artigos_em_sequencia("sem artigos")
