"""Etapa 1 da base nova: os atos de 1999 a 2003 citados pela base. Só pastas temporárias."""

from __future__ import annotations

import csv
import hashlib
from datetime import date

import pytest

import citacoes_antigas as ferramenta
from conftest import criar_pdf_imagem, criar_pdf_texto
from dbf_cepe.config import Configuracao
from dbf_cepe.pipeline import citacoes
from dbf_cepe.pipeline.citacoes import (
    ANO_A_CONFIRMAR, BASE_DA_DBF, BASE_NOVA, NO_PERIODO, citacoes_no_texto, estimar_ano, levantar, pares_do_registro,
)
from dbf_cepe.pipeline.publicacao import Publicacao
from dbf_cepe.pipeline.registro import CONFERIR, GRAVADO, REPUBLICACAO_CONFIRMADA, Entrada, Registro

TEXTO = """DECRETO Nº 26.500, DE 10 DE MARÇO DE 2004.
Prorroga o prazo do Decreto nº 21.959, de 27 de dezembro de 1999, que concede estímulo do PRODEPE.
CONSIDERANDO a Lei nº 11.675, de 11 de outubro de 1999, e os Decretos nºs 23.239/2001, 24.001, de 05.01.2002 e 22.100;
Art. 1º Fica revogado o Decreto Estadual nº 25.010/03.
Art. 2º Nos termos do Edital DBF nº 05/2003, do Decreto-Lei nº 1.234, do Decreto Federal nº 3.000 e do Decreto nº 26.500.
Art. 3º O Anexo do Decreto nº 44.650/2017."""


def _por_numero(achadas):
    return {(c.especie, c.numero): c for c in achadas}


def test_citacoes_com_data_barra_lista_e_tipo():
    achadas = _por_numero(citacoes_no_texto(TEXTO, "Decreto 26500.pdf", BASE_NOVA))
    assert set(achadas) == {
        ("Decreto", "21959"), ("Decreto", "23239"), ("Decreto", "24001"), ("Decreto", "22100"),
        ("Decreto", "25010"), ("Decreto", "44650"), ("Edital", "005"),
    }
    assert (achadas["Decreto", "21959"].ano, achadas["Decreto", "21959"].data) == (1999, "27/12/1999")
    assert achadas["Decreto", "21959"].tipo == "prorrogação"
    assert achadas["Decreto", "23239"].ano == 2001
    assert (achadas["Decreto", "24001"].ano, achadas["Decreto", "24001"].data) == (2002, "05/01/2002")
    assert achadas["Decreto", "22100"].ano is None  # o último da lista, sem ano
    assert (achadas["Decreto", "25010"].ano, achadas["Decreto", "25010"].tipo) == (2003, "revogação")  # "/03"
    assert (achadas["Edital", "005"].ano, achadas["Edital", "005"].orgao) == (2003, "DBF")
    assert "22.100" in achadas["Decreto", "22100"].trecho


def test_formas_do_texto_real():
    # Das amostras de tests/amostras: só o ano, a data quebrada em linhas e o "nº" repetido na lista.
    texto = ("o art. 1º do Decreto nº 38.202, de 2012, \npassa a vigorar; o Decreto nº 21.959, de 27 \nde dezembro "
             "de 1999; Introduz alterações nos Decretos nº 48.564, de 23 de \njaneiro de 2020, e nº 50.135, de 28 "
             "de janeiro de \n2021, e o Decreto n° 44.650, de 30.6.2017.")
    achadas = {c.numero: (c.ano, c.data) for c in citacoes_no_texto(texto, "Decreto 60951.pdf", BASE_NOVA)}
    assert achadas == {
        "38202": (2012, ""), "21959": (1999, "27/12/1999"), "48564": (2020, "23/01/2020"),
        "50135": (2021, "28/01/2021"), "44650": (2017, "30/06/2017"),
    }


def test_decreto_lei_federal_e_o_proprio_ato_nao_contam():
    achadas = _por_numero(citacoes_no_texto(TEXTO, "Decreto 26500.pdf", BASE_NOVA))
    assert ("Decreto", "1234") not in achadas and ("Decreto", "3000") not in achadas
    assert ("Decreto", "26500") not in achadas
    # Em outro arquivo, o 26.500 é uma citação como as outras.
    assert ("Decreto", "26500") in _por_numero(citacoes_no_texto(TEXTO, "Decreto 30000.pdf", BASE_NOVA))


@pytest.mark.parametrize(("trecho", "tipo"), [
    ("Altera o Decreto nº 21.959, de 27 de dezembro de 1999", "alteração"),
    ("dá nova redação ao art. 2º do Decreto nº 21.959/1999", "alteração"),
    ("Regulamenta o Decreto nº 21.959/1999", "regulamentação"),
    ("Republica-se, por incorreção, o Decreto nº 21.959/1999", "republicação"),
    ("Fica prorrogado. Considerando o Decreto nº 21.959/1999", "citação"),  # o "prorrogado" é de outra frase
])
def test_tipo_da_referencia_pelo_periodo(trecho, tipo):
    (achada,) = citacoes_no_texto(trecho, "Decreto 30000.pdf", BASE_NOVA)
    assert achada.tipo == tipo


def test_errata_conta_como_errata():
    (achada,) = citacoes_no_texto("Onde se lê no Decreto nº 21.959/1999", "Decreto 30000 Errata.pdf", BASE_NOVA)
    assert achada.tipo == "errata"


def test_estimar_ano_pelo_numero():
    conhecidos = [(21959, 1999), (23239, 2001), (26100, 2004)]
    assert estimar_ano(22100, conhecidos) == (1999, 2001)
    assert estimar_ano(23239, conhecidos) == (2001, 2001)
    assert estimar_ano(30000, conhecidos) == (2004, None)
    assert estimar_ano(100, conhecidos) == (None, 1999)
    assert estimar_ano(24000, conhecidos + [(23000, 2005)]) == (None, None)  # pares em conflito


def _entrada(numero, dia, arquivo=None, situacao=GRAVADO, republicada=False, decisao=""):
    publicacao = Publicacao(date.fromisoformat(dia), "caderno.pdf", 1, republicada)
    return Entrada("Decreto", numero, None, publicacao, "h" + numero, arquivo or f"Decreto {numero}.pdf", situacao,
                   decisao=decisao)


def test_pares_do_registro_ignoram_republicacao_conferencia_e_errata(tmp_path):
    registro = Registro(tmp_path / "r.json", [
        _entrada("26100", "2004-01-05"),
        _entrada("21959", "2004-02-01", "Decreto 21959 (republicação).pdf", republicada=True),
        _entrada("21960", "2004-02-02", decisao=REPUBLICACAO_CONFIRMADA),
        _entrada("26200", "2004-02-03", "Decreto 26200 (conferir duplicata).pdf", CONFERIR),
        Entrada("Errata de Decreto", "26300", None, Publicacao(date(2004, 3, 1), "c.pdf", 1), "h", "x.pdf", GRAVADO),
    ])
    assert pares_do_registro(registro) == [(26100, 2004)]


# ----------------------------------------------------------------------------
# A base inteira
# ----------------------------------------------------------------------------


@pytest.fixture
def bases(tmp_path):
    nova, dbf = tmp_path / "nova", tmp_path / "dbf"
    nova.mkdir()
    dbf.mkdir()
    criar_pdf_texto(nova / "Decreto 26500.pdf",
                    "Prorroga o Decreto nº 21.959, de 27 de dezembro de 1999, e cita o Decreto nº 22.100.")
    criar_pdf_texto(nova / "Decreto 26501.pdf", "Altera o Decreto nº 21.959/1999 e o Decreto nº 26.100/2004.")
    criar_pdf_texto(nova / "Decreto 23239.pdf", "Decreto antigo já trazido para a base nova.")
    criar_pdf_texto(nova / "Decreto 26502.pdf", "Cita o Decreto nº 23.239, de 2 de maio de 2001.")
    criar_pdf_texto(nova / "Edital 010-2005.pdf", "Revoga o Edital DBF nº 7 e o Edital DBF nº 05/2003.")
    criar_pdf_imagem(nova / "Decreto 26503.pdf")
    criar_pdf_texto(dbf / "Decreto 30000.pdf", "Prorroga o Decreto nº 24.500, de 3 de março de 2002.")
    criar_pdf_texto(dbf / "Decreto 30001.pdf", "Prorroga o Decreto nº 21.959, de 27 de dezembro de 1999.")
    criar_pdf_texto(dbf / "leia-me.txt", "não é PDF")
    return nova, dbf


def _por_ato(resultado):
    return {(a.especie, a.numero): a for a in resultado.atos}


def test_levantar_junta_as_citacoes_e_estima_o_ano(bases, tmp_path):
    nova, dbf = bases
    registro = Registro(tmp_path / "r.json", [_entrada("26100", "2004-01-05")])
    resultado = levantar(nova, registro, dbf)
    atos = _por_ato(resultado)
    assert set(atos) == {("Decreto", "21959"), ("Decreto", "22100"), ("Decreto", "23239"), ("Decreto", "24500"),
                         ("Edital", "005")}
    d21959 = atos["Decreto", "21959"]
    assert (d21959.ano, d21959.situacao, len(d21959.citacoes)) == (1999, NO_PERIODO, 3)
    assert {c.origem for c in d21959.citacoes} == {BASE_NOVA, BASE_DA_DBF}
    # Sem ano: entre 1999 (21.959) e 2001 (23.239), pelos números citados com data.
    d22100 = atos["Decreto", "22100"]
    assert (d22100.ano, d22100.ano_estimado, d22100.situacao) == (None, "1999 a 2001", NO_PERIODO)
    assert atos["Decreto", "23239"].na_base_nova and not d21959.na_base_nova
    assert {c.origem for c in atos["Decreto", "24500"].citacoes} == {BASE_DA_DBF}
    # O 26.100/2004 é de fora do período; o "Edital DBF nº 7" sem ano só é contado.
    assert resultado.fora_do_periodo == 1 and resultado.editais_sem_ano == 1
    assert resultado.arquivos_lidos == {BASE_NOVA: 5, BASE_DA_DBF: 2}
    assert resultado.sem_texto == {BASE_NOVA: ["Decreto 26503.pdf"], BASE_DA_DBF: []}


def test_sem_numero_conhecido_acima_o_ano_fica_a_confirmar(tmp_path):
    nova = tmp_path / "nova"
    nova.mkdir()
    criar_pdf_texto(nova / "Decreto 26500.pdf", "Cita o Decreto nº 21.959, de 27 de dezembro de 1999, e o Decreto nº 25.900.")
    atos = _por_ato(levantar(nova, Registro(tmp_path / "r.json")))
    assert (atos["Decreto", "25900"].situacao, atos["Decreto", "25900"].ano_estimado) == (ANO_A_CONFIRMAR, "1999 a ?")
    # O registro diz que o 26.100 é de 2004: o 25.900 pode ser de 1999 a 2004, ainda a confirmar.
    registro = Registro(tmp_path / "r.json", [_entrada("26100", "2004-01-05")])
    assert _por_ato(levantar(nova, registro))["Decreto", "25900"].ano_estimado == "1999 a 2004"
    # Com um número maior citado com data de 2003, ele cabe no período.
    criar_pdf_texto(nova / "Decreto 26501.pdf", "Cita o Decreto nº 26.000, de 30 de dezembro de 2003.")
    d25900 = _por_ato(levantar(nova, registro))["Decreto", "25900"]
    assert (d25900.situacao, d25900.ano_estimado) == (NO_PERIODO, "1999 a 2003")


def test_decreto_citado_com_anos_diferentes_fica_a_confirmar(tmp_path):
    nova = tmp_path / "nova"
    nova.mkdir()
    criar_pdf_texto(nova / "Decreto 26500.pdf", "Cita o Decreto nº 21.959/1999.")
    criar_pdf_texto(nova / "Decreto 26501.pdf", "Cita o Decreto nº 21.959/1999.")
    criar_pdf_texto(nova / "Decreto 26502.pdf", "Cita o Decreto nº 21.959/2009.")
    (ato,) = levantar(nova, Registro(tmp_path / "r.json")).atos
    assert (ato.ano, ato.ano_estimado, ato.situacao) == (1999, "1999 ou 2009", ANO_A_CONFIRMAR)


def _hashes(pasta):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in pasta.iterdir()}


def test_levantar_nao_altera_as_bases(bases, tmp_path):
    nova, dbf = bases
    antes = (_hashes(nova), _hashes(dbf))
    levantar(nova, Registro(tmp_path / "r.json"), dbf)
    assert (_hashes(nova), _hashes(dbf)) == antes


def test_pasta_inexistente(tmp_path):
    with pytest.raises(citacoes.ErroCitacoes, match="não encontrada"):
        levantar(tmp_path / "nao existe", Registro(tmp_path / "r.json"))


def test_csv(bases, tmp_path):
    nova, dbf = bases
    destino = tmp_path / "saida" / "citacoes.csv"
    citacoes.gravar_csv(levantar(nova, Registro(tmp_path / "r.json"), dbf).atos, destino)
    with destino.open(encoding="utf-8-sig", newline="") as arquivo:
        linhas = list(csv.DictReader(arquivo, delimiter=";"))
    assert list(linhas[0]) == list(citacoes.COLUNAS)
    d21959 = next(linha for linha in linhas if linha["numero"] == "21959")
    assert d21959["tipos_de_referencia"] == "alteração | prorrogação"
    assert d21959["origem"] == "base nova e base da DBF" and d21959["na_base_nova"] == "não"
    assert d21959["citado_por"] == "Decreto 26500.pdf | Decreto 26501.pdf | Decreto 30001.pdf"
    assert not list(destino.parent.glob("*.tmp"))


# ----------------------------------------------------------------------------
# Ferramenta
# ----------------------------------------------------------------------------


def _cfg(tmp_path, nova, dbf=None):
    return Configuracao(
        pasta_temp=tmp_path / "pendentes", pasta_cadernos=tmp_path / "cadernos", pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "ocr", pasta_normalizados=tmp_path / "normalizados", pasta_logs=tmp_path / "logs",
        pasta_dbf=nova, pasta_dbf_referencia=dbf, arquivo_registro=tmp_path / "base_nova" / "registro.json",
    )


def test_ferramenta_grava_ao_lado_do_registro(bases, tmp_path, monkeypatch, capsys):
    nova, dbf = bases
    monkeypatch.setattr(ferramenta, "carregar_configuracao", lambda: _cfg(tmp_path, nova, dbf))
    assert ferramenta.main([]) == 0
    destino = tmp_path / "base_nova" / "citacoes_1999_a_2003.csv"
    assert destino.is_file()
    texto = capsys.readouterr().out
    assert "base da DBF: 2 PDF(s) lido(s)" in texto and "1 sem texto" in texto and str(destino) in texto
    assert ferramenta.main(["--sem-referencia"]) == 0
    assert "base da DBF" not in capsys.readouterr().out


@pytest.mark.parametrize("onde", ["nova", "dbf"])
def test_ferramenta_recusa_csv_dentro_de_uma_base(bases, tmp_path, monkeypatch, onde):
    nova, dbf = bases
    monkeypatch.setattr(ferramenta, "carregar_configuracao", lambda: _cfg(tmp_path, nova, dbf))
    pasta = nova if onde == "nova" else dbf
    antes = _hashes(pasta)
    assert ferramenta.main(["--saida", str(pasta / "citacoes.csv")]) == 2
    assert _hashes(pasta) == antes


def test_ferramenta_sem_pasta_dbf_e_anos_invertidos(tmp_path, monkeypatch):
    monkeypatch.setattr(ferramenta, "carregar_configuracao", lambda: _cfg(tmp_path, None))
    assert ferramenta.main([]) == 2
    with pytest.raises(SystemExit):
        ferramenta.main(["--de-ano", "2003", "--ate-ano", "1999"])
