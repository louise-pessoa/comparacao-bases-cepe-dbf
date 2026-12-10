"""Leitura das respostas do acervo digitalizado (ferramentas/acervo_sdoe.py), sem rede. Os trechos
são das respostas reais de novembro de 1999 (teste de 10/12/2026)."""

from __future__ import annotations

import argparse

import pytest

from acervo_sdoe import (
    Acervo, Caderno, ErroAcervo, _mes, cadernos_do_dia, campos_do_formulario, decretos_no_texto, dias_do_mes,
    imagem_da_resposta,
)

ARVORE = """
<span id="PastaTxt" title="Dia 04" OnClick="PastaListaAbre();return false;">Dia 04</span>
<div id="T1"><ul>
<li class="rtLI rtFirst"><div class="rtTop rtSelected"><img src="x.png" class="rtImg" /><span class="rtIn">Dia 04</span></div></li>
<li class="rtLI"><div class="rtMid"><img src="x.png" class="rtImg" /><span class="rtIn">Dia 05</span></div></li>
<li class="rtLI rtLast"><div class="rtBot"><img src="x.png" class="rtImg" /><span class="rtIn">Dia 30</span></div></li>
</ul></div>
"""

MARCADORES = """
<table id="MarcadorRadGrid_ctl00"><tbody>
<tr class="rgRow" id="r0"><td>1999/11/30;LXXVI-223;PODER EXECUTIVO</td></tr>
<tr class="rgAltRow" id="r1"><td>1999/11/30;LXXVI-223;PODER LEGISLATIVO</td></tr>
<tr class="rgRow" id="r2"><td>1999/11/30;LXXVI-223;PODER JUDICI&#193;RIO</td></tr>
<tr class="rgAltRow" id="r3"><td>1999/11/30;XI-59;LEG. MUN.</td></tr>
</tbody></table>
"_clientKeyValues":{"0":{"PagFis":"1969"},"1":{"PagFis":"2001"},"2":{"PagFis":"2009"},"3":{"PagFis":"2107"}},"_x":1
"""


def test_campos_do_formulario():
    pagina = (
        '<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="/wEP&amp;x" />'
        '<input name="PagAtualTxt" type="text" value="22" id="PagAtualTxt" />'
        '<input type="image" name="ZoomInBtn" id="ZoomInBtn" src="" />'
        '<input type="hidden" name="hZoomLevel" id="hZoomLevel" />'
    )
    assert campos_do_formulario(pagina) == {"__VIEWSTATE": "/wEP&x", "PagAtualTxt": "22", "hZoomLevel": ""}


def test_dias_do_mes_vem_so_da_arvore():
    # O "Dia 04" do <span id="PastaTxt"> (a pasta aberta) não entra: deslocaria o índice do clique.
    assert dias_do_mes(ARVORE) == [4, 5, 30]


def test_cadernos_do_dia():
    data, cadernos = cadernos_do_dia(MARCADORES)
    assert data == "1999/11/30"
    assert cadernos[0] == Caderno("PODER EXECUTIVO", "LXXVI-223", 1969, 2000)
    assert cadernos[2].nome == "PODER JUDICIÁRIO" and (cadernos[2].primeira, cadernos[2].ultima) == (2009, 2106)
    assert cadernos[-1].ultima is None  # o último do dia: o fim não aparece nos marcadores
    assert cadernos[0].nome_de_arquivo == "PoderExecutivo"


def test_cadernos_do_dia_ilegiveis():
    with pytest.raises(ErroAcervo):
        cadernos_do_dia(MARCADORES.replace('"PagFis":"2107"', ""))


def test_imagem_da_resposta():
    resposta = '|<img id="DocumentoImg" src="cache/3272606241373/I0001990-2-0-001517-001244-002013-001651.JPG" />|'
    caminho, tamanho = imagem_da_resposta(resposta)
    assert caminho == "cache/3272606241373/I0001990-2-0-001517-001244-002013-001651.JPG"
    assert tamanho == (1651, 2013)  # o original, não o mostrado (1244 x 1517)
    with pytest.raises(ErroAcervo):
        imagem_da_resposta("179|error|500|...|")


def test_decretos_no_texto_so_os_titulos():
    texto = (
        "DECRETO Nº 21.878, DE 29 DE NOVEMBRO DE 1999.\n"
        "o estímulo de que trata o art. 11 do Decreto nº 19.085, de 29 de abril de 1996\n"
        "DECRETO Nº 2+.880, DE 29 DE NOVEMBRO DE 1999.\n"
        "DECRETO Nº 21.878, DE 29 DE NOVEMBRO DE 1999.\n"
    )
    assert decretos_no_texto(texto) == ["21.878", "2+.880"]


def test_url_do_acervo():
    assert Acervo.url("1999-11", 30, 1969) == (
        "https://acervo.sdoe.com.br/docreader/docreader.aspx?bib=DO_199911&pasta=Dia+30&pagfis=1969"
    )


def test_recusa_url_fora_do_acervo():
    with pytest.raises(ErroAcervo):
        Acervo()._abrir("https://exemplo.com/docreader/cache/1/I0001-2-0-1-1-1-1.JPG")


@pytest.mark.parametrize("mes", ["2004-01", "1915-12", "1999-13", "1999-1"])
def test_mes_fora_do_periodo_do_acervo(mes):
    with pytest.raises(argparse.ArgumentTypeError):
        _mes(mes)


@pytest.mark.parametrize("mes", ["1916-01", "1990-06", "2003-12"])
def test_mes_do_acervo(mes):
    assert _mes(mes) == mes
