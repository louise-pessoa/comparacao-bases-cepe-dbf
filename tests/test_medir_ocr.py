"""Ferramenta de medição do OCR: pares caderno x base (diferenças não explicadas, controle e releitura)."""

from __future__ import annotations

from pathlib import Path

import pytest

import medir_ocr as mo
from conftest import criar_pdf_imagem, criar_pdf_texto
from dbf_cepe.leitura.ocr import PaginaOcr, Palavra


def _lida(*palavras: tuple[str, float]) -> PaginaOcr:
    return PaginaOcr(
        " ".join(t for t, _ in palavras),
        tuple(Palavra(t, c, (0, 0, 1, 1), (1, 1, 1)) for t, c in palavras),
        "5",
    )


# ----------------------------------------------------------------------------
# Pares da base
# ----------------------------------------------------------------------------

EMENTA = "Concede estímulo previsto na Lei nº 11.675, de 11 de outubro de 1999, que dispõe sobre o PRODEPE, à empresa {e}."
ABERTURA = "A GOVERNADORA DO ESTADO, no uso das atribuições que lhe são conferidas pelo inciso IV do art. 37,"
FECHO = (
    "Palácio do Campo das Princesas, Recife, 25 de junho do ano de 2026, 210º da Revolução Republicana "
    "Constitucionalista e 204º da Independência do Brasil."
)


def decreto(numero: str, empresa: str) -> str:
    return (
        f"DECRETO Nº {numero}, DE 25 DE JUNHO DE 2026.\n{EMENTA.format(e=empresa)}\n{ABERTURA}\nDECRETA:\n"
        f"Art. 1º Fica concedido à empresa {empresa} o estímulo do PRODEPE por doze anos.\n"
        "Art. 2º Este Decreto entra em vigor na data de sua publicação.\n"
        f"{FECHO}\nRAQUEL TEIXEIRA LYRA LUCENA\nGovernadora do Estado"
    )


class LeitorFalso:
    """OCR simulado da base: devolve um texto por nome de arquivo."""

    def __init__(self, textos: dict[str, str]):
        self.textos = textos
        self.lidos: list[str] = []

    def ler(self, pdf: Path, numero: int, ajustes=None) -> PaginaOcr:
        self.lidos.append(pdf.name)
        return _lida(*((p, 90.0) for p in self.textos[pdf.name].split()))


def test_pares_da_base_so_com_arquivo_em_imagem_e_controle(tmp_path):
    cadernos = tmp_path / "cad"
    cadernos.mkdir()
    criar_pdf_texto(
        cadernos / "20260626_PoderExecutivo.pdf",
        decreto("60.929", "ALFA LTDA") + "\n" + decreto("60.930", "BETA S.A.") + "\n" + decreto("60.931", "GAMA ME"),
    )
    base = tmp_path / "base"
    base.mkdir()
    criar_pdf_imagem(base / "Decreto 60929.pdf")
    criar_pdf_imagem(base / "Decreto 60930.pdf")
    criar_pdf_texto(base / "Decreto 60931.pdf", decreto("60.931", "GAMA ME"))  # tem texto: fora da calibração
    leitor = LeitorFalso({
        "Decreto 60929.pdf": decreto("60.929", "ALFA LTDA"),
        "Decreto 60930.pdf": decreto("60.930", "BETA S.A.").replace("doze", "dez"),
    })
    falhas: list[str] = []
    pares = mo.pares_da_base([cadernos], base, leitor, None, falhas)
    assert falhas == []
    assert [p.arquivo_base for p in pares] == ["Decreto 60929.pdf", "Decreto 60930.pdf"]
    assert "Decreto 60931.pdf" not in leitor.lidos
    assert pares[0].nao_explicadas == ()
    assert len(pares[1].nao_explicadas) == 1 and "doze" in pares[1].nao_explicadas[0]
    diferentes = mo.controles(pares)
    assert min(diferentes["nao_explicadas"]) >= 2  # outra empresa, outro número
    assert len(diferentes["nao_explicadas"]) == 2
    tabela = mo.tabela_base(pares, diferentes)
    assert "mesmo número (2 pares)" in tabela
    assert "DIFERENÇAS NÃO EXPLICADAS" in tabela and "1 de 2 pares de mesmo número ficam como duplicata" in tabela
    assert [p.periodo_ruim for p in pares] == ["duplicata", "não comparado"]  # "doze" -> "dez": palavra, não número
    assert "REGRA DO PERÍODO RUIM" in tabela and "mesmo número (2 pares): duplicata: 1; conferir: 0" in tabela
    assert diferentes["periodo_ruim"] == ["conferir", "conferir"]  # outro número lido com confiança
    assert "no controle, 2 de 2 pegos" in tabela
    assert mo.pares_da_base([cadernos], base, leitor, 1, []) == pares[:1]


def test_pares_da_base_com_edital_usa_o_ano(tmp_path, monkeypatch):
    """Edital ativo (#37): o nome na base exige o ano ("Edital 054-2010.pdf"); sem o ano no
    cabeçalho, o edital fica fora da medição em vez de quebrar."""
    from types import SimpleNamespace

    from dbf_cepe.leitura import cascata
    from dbf_cepe.regras.especies import EDITAL

    def edital(numero, ano):
        return SimpleNamespace(nivel_de_leitura=1, especie=EDITAL, numero=numero, chave_ano=ano,
                               texto=f"EDITAL DBF Nº {numero}/2010 credenciamento PEAP " * 5, pagina_inicial=1)

    cadernos = tmp_path / "cad"
    cadernos.mkdir()
    criar_pdf_texto(cadernos / "20100915_PoderExecutivo.pdf", "qualquer")
    monkeypatch.setattr(cascata, "separar_em_cascata",
                        lambda caminho: SimpleNamespace(atos=[edital("054", "2010"), edital("055", None)]))
    monkeypatch.setattr(mo, "da_dbf", lambda ato: True)
    base = tmp_path / "base"
    base.mkdir()
    criar_pdf_imagem(base / "Edital 054-2010.pdf")
    criar_pdf_imagem(base / "Edital 054-2009.pdf")
    leitor = LeitorFalso({"Edital 054-2010.pdf": edital("054", "2010").texto})
    falhas: list[str] = []
    pares = mo.pares_da_base([cadernos], base, leitor, None, falhas)
    assert falhas == [] and [p.arquivo_base for p in pares] == ["Edital 054-2010.pdf"]
    assert pares[0].rotulo == "20100915_PoderExecutivo.pdf p. 1 | Edital 054/2010"


def test_tabela_da_base_sem_pares():
    assert "nenhum decreto da DBF" in mo.tabela_base([], {})


def test_main_pasta_inexistente_e_opcoes_que_sairam(tmp_path):
    assert mo.main([str(tmp_path / "nao")]) == 2
    for opcao in (["--parte", "paginas"], ["--dpi", "300"], ["--paginas-por-ano", "5"]):
        with pytest.raises(SystemExit):
            mo.main([str(tmp_path), *opcao])


def test_tabela_mostra_a_releitura():
    pares = [
        mo.Par("c p. 1 | Decreto 1", "Decreto 1.pdf", "a", 90.0, nao_explicadas=(), releitura=(2, 0, 1)),
        mo.Par("c p. 2 | Decreto 2", "Decreto 2.pdf", "b", 90.0, nao_explicadas=("x",), releitura=(0, 1, 0)),
    ]
    tabela = mo.tabela_diferencas(pares, {"nao_explicadas": [5, 6], "releitura": [(0, 3, 0), (0, 0, 0)]})
    assert "releitura, mesmo número: 4 número(s) relido(s); 2 conferem com o caderno, 1 confirmam" in tabela
    assert "releitura, controle: 3 número(s) relido(s); 0 conferem com o caderno, 3 confirmam" in tabela
    sem = mo.tabela_diferencas(pares[:1] and [mo.Par("c", "d", "a", 90.0)], {"nao_explicadas": [5]})
    assert "releitura" not in sem


def test_tabela_mostra_cada_releitura():
    relidos = (("48.565", "48.585", ("48.565",)), ("3º", "2º", ("2",)), ("1999", "1909", ("1999.",)))
    pares = [mo.Par("c p. 1 | Decreto 1", "Decreto 1.pdf", "a", 90.0, releitura=(2, 1, 0), relidos=relidos)]
    controle = [("12", "15", ("15",))]
    tabela = mo.tabela_diferencas(pares, {"nao_explicadas": [5], "releitura": [(0, 1, 0)], "relidos": controle})
    assert "cada releitura, mesmo número (3), dá o caderno/dá a base: RapidOCR 2/1" in tabela
    assert "cada releitura, controle (1), dá o caderno/dá a base: RapidOCR 0/1" in tabela


def test_tabela_mostra_o_efeito_da_releitura():
    pares = [
        mo.Par("c p. 1 | Decreto 1", "Decreto 1.pdf", "a", 90.0, periodo_ruim="duplicata",
               sem_releitura=(1, "conferir")),
        mo.Par("c p. 2 | Decreto 2", "Decreto 2.pdf", "b", 90.0, nao_explicadas=("x",),
               periodo_ruim="conferir", sem_releitura=(1, "conferir")),
    ]
    diferentes = {"nao_explicadas": [4, 3], "periodo_ruim": ["conferir", "conferir"],
                  "sem_releitura": [(5, "conferir"), (3, "conferir")]}
    tabela = mo.tabela_diferencas(pares, diferentes)
    assert ("mesmo número (2 pares): duplicata (0 diferenças) 0 -> 1; período ruim duplicata: 0; conferir: 2; "
            "não comparado: 0 -> duplicata: 1; conferir: 1; não comparado: 0") in tabela
    assert "controle (2 pares): duplicata (0 diferenças) 0 -> 0" in tabela
    assert "a releitura NÃO é segura" not in tabela
    inseguro = mo.tabela_diferencas(pares, {**diferentes, "nao_explicadas": [0, 3]})
    assert "ATENÇÃO: com a releitura, par de números diferentes como duplicata" in inseguro
    sem = mo.tabela_diferencas([mo.Par("c", "d", "a", 90.0)], {"nao_explicadas": [5]})
    assert "EFEITO DA RELEITURA" not in sem


def test_pares_da_base_com_releitura_guardam_a_comparacao_sem_ela(tmp_path, monkeypatch):
    cadernos = tmp_path / "cad"
    cadernos.mkdir()
    criar_pdf_texto(cadernos / "20260626_PoderExecutivo.pdf",
                    decreto("60.929", "ALFA LTDA") + "\n" + decreto("60.930", "BETA S.A."))
    base = tmp_path / "base"
    base.mkdir()
    criar_pdf_imagem(base / "Decreto 60929.pdf")
    criar_pdf_imagem(base / "Decreto 60930.pdf")
    leitor = LeitorFalso({
        "Decreto 60929.pdf": decreto("60.929", "ALFA LTDA").replace("60.929", "60.920"),
        "Decreto 60930.pdf": decreto("60.930", "BETA S.A."),
    })
    # A origem de cada palavra só importa ao releitor (aqui, simulado).
    monkeypatch.setattr(mo, "palavras_com_origem",
                        lambda pdf, lidas, dpi: [(p.texto, p.confianca, "origem") for lida in lidas for p in lida.palavras])

    def releitor(origens):
        return ("60.929",)  # o RapidOCR lê o número do caderno

    pares = mo.pares_da_base([cadernos], base, leitor, None, [], releitor)
    assert pares[0].sem_releitura == (1, "conferir") and pares[0].nao_explicadas == ()
    assert pares[1].sem_releitura == (0, "duplicata")
    assert len(mo.controles(pares, 90.0, releitor)["sem_releitura"]) == 2


def test_main_motor_e_releitura_nas_opcoes(tmp_path):
    with pytest.raises(SystemExit):
        mo.main([str(tmp_path), "--motor", "easyocr"])
