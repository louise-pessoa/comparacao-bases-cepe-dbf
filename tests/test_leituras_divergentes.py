"""Leituras divergentes de um decreto que a base já tem: a base decide (decisão de 07/12/2026)."""

from __future__ import annotations

import pytest

from conftest import criar_pdf_texto
from dbf_cepe.config import Configuracao
from dbf_cepe.leitura.cascata import LEITURAS_DIVERGENTES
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
