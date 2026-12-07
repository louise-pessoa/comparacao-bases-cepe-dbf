"""Leitura em cascata (leitura/cascata.py): o que passa no critério sai como veio; o que
reprova é relido nos níveis de recuperação, em ordem; o que nenhum nível aprova vai para
revisão manual."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pymupdf
import pytest

from dbf_cepe.leitura import cascata, criterio
from dbf_cepe.leitura.cascata import Nivel, avaliar, separar_em_cascata
from dbf_cepe.leitura.separador import AtoSeparado, separar_caderno
from dbf_cepe.regras.especies import DECRETO

TRECHO = Path(__file__).parent / "amostras_cadernos" / "Caderno 2026-06-26 (paginas 24 a 26).pdf"
PAGINA_9 = Path(__file__).parent / "amostras_cadernos" / "Caderno 2026-06-26 (pagina 9).pdf"

BOM = (
    "DECRETO Nº 61.000, DE 1 DE JULHO DE 2026.\nAbre crédito suplementar.\n"
    "A GOVERNADORA DO ESTADO, no uso das atribuições,\nDECRETA:\nArt. 1º Fica aberto.\n"
    "Palácio do Campo das Princesas, Recife, 1º de julho do ano de 2026, 210º da Revolução "
    "Republicana Constitucionalista e 204º da Independência do Brasil.\nRAQUEL TEIXEIRA LYRA LUCENA"
)
CORTADO = BOM.split("\nPalácio")[0]  # sem o fecho


def ato(texto: str, numero: str = "61000") -> AtoSeparado:
    return AtoSeparado(DECRETO, numero, f"DECRETO Nº {numero}", texto, 3, 3)


def nivel(numero: int, texto: str | None, chamadas: list[int] | None = None, outro_numero: str | None = None) -> Nivel:
    def reler(caminho: Path, original: AtoSeparado) -> AtoSeparado | None:
        if chamadas is not None:
            chamadas.append(numero)
        if texto is None:
            return None
        return replace(original, texto=texto, numero=outro_numero or original.numero)

    return Nivel(numero, f"teste {numero}", reler)


def test_aprovado_no_nivel_1_sai_identico_e_nenhum_nivel_e_chamado():
    chamadas: list[int] = []
    original = ato(BOM)
    assert avaliar(original, (nivel(2, BOM, chamadas),), Path("c.pdf")) is original
    assert chamadas == []


def test_reprovado_e_recuperado_no_primeiro_nivel_que_aprova():
    chamadas: list[int] = []
    final = avaliar(ato(CORTADO), (nivel(2, CORTADO, chamadas), nivel(3, BOM, chamadas), nivel(4, BOM, chamadas)), Path("c.pdf"))
    assert chamadas == [2, 3]
    assert (final.nivel_de_leitura, final.texto, final.reprovacao) == (3, BOM, ())


def test_nivel_que_nao_acha_o_ato_ou_acha_outro_numero_nao_conta():
    final = avaliar(ato(CORTADO), (nivel(2, None), nivel(3, BOM, outro_numero="61001")), Path("c.pdf"))
    assert final.nivel_de_leitura is None


def test_reprovado_em_todos_os_niveis_vai_para_revisao_com_os_motivos_do_nivel_1():
    final = avaliar(ato(CORTADO), (nivel(2, CORTADO),), Path("c.pdf"))
    assert final.nivel_de_leitura is None
    assert final.reprovacao == (criterio.SEM_FECHO,)
    assert final.texto == CORTADO
    assert final.avisos[-1] == "reprovado no critério de leitura (sem fecho) em todos os níveis; revisão manual"


def test_sem_niveis_de_recuperacao_o_reprovado_so_ganha_o_aviso():
    final = avaliar(ato(CORTADO), (), Path("c.pdf"))
    assert final.nivel_de_leitura is None and final.texto == CORTADO and len(final.avisos) == 1


def test_niveis_de_recuperacao_hoje():
    assert [(n.numero, n.aceita_fechos_anteriores) for n in cascata.NIVEIS] == [(2, True), (3, True)]


def test_caderno_real_de_2026_passa_inteiro_no_nivel_1():
    em_cascata = separar_em_cascata(TRECHO)
    direto = separar_caderno(TRECHO)
    assert em_cascata.atos == direto.atos
    assert all(a.nivel_de_leitura == 1 and not a.reprovacao for a in em_cascata.atos)


def test_decreto_cortado_pelo_fim_da_amostra_reprova():
    atos = {a.numero: a for a in separar_em_cascata(PAGINA_9).atos}
    assert atos["60905"].nivel_de_leitura is None and atos["60905"].reprovacao == (criterio.SEM_FECHO,)
    assert atos["60903"].nivel_de_leitura == 1


def test_niveis_passados_na_chamada_valem_no_lugar_dos_padrao():
    atos = {a.numero: a for a in separar_em_cascata(PAGINA_9, niveis=(nivel(2, None),)).atos}
    assert atos["60905"].nivel_de_leitura is None


# ----------------------------------------------------------------------------
# Níveis reais, com cadernos sintéticos
# ----------------------------------------------------------------------------

ANTIGO = (
    "DECRETO Nº 34.700, DE 5 DE MAIO DE 2010.\nConcede incentivo do PRODEPE à empresa Exemplo Ltda.\n"
    "O GOVERNADOR DO ESTADO, no uso das atribuições,\nDECRETA:\nArt. 1º Fica concedido o incentivo.\n"
    "Art. 2º Este Decreto entra em vigor na data de sua publicação.\n"
    "PALÁCIO DO CAMPO DAS PRINCESAS, em 5 de maio de 2010.\nEDUARDO HENRIQUE ACCIOLY CAMPOS"
)
ESQUERDA = (
    "DECRETO Nº 47.200, DE 3 DE MARÇO DE 2019.\nConcede incentivo do PRODEPE à empresa Exemplo Ltda.\n"
    "O GOVERNADOR DO ESTADO, no uso das atribuições,\nDECRETA:\nArt. 1º Fica concedido o incentivo."
)
DIREITA = (
    "Art. 2º Este Decreto entra em vigor na data de sua publicação.\n"
    "Palácio do Campo das Princesas, Recife, 3 de março do ano de 2019, 203º da Revolução Republicana "
    "Constitucionalista e 197º da Independência do Brasil.\nPAULO HENRIQUE SARAIVA CÂMARA"
)


def _caderno(caminho: Path, *caixas: tuple[tuple[float, float, float, float], str]) -> Path:
    doc = pymupdf.open()
    pagina = doc.new_page()
    for retangulo, texto in caixas:  # a ordem das caixas é a ordem em que o PDF guarda o texto
        pagina.insert_textbox(pymupdf.Rect(*retangulo), texto, fontsize=9)
    doc.save(caminho)
    return caminho


def test_nivel_2_recupera_o_decreto_com_o_fecho_de_ate_2010(tmp_path):
    caminho = _caderno(tmp_path / "2010.pdf", ((40, 40, 560, 800), ANTIGO))
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura == 2 and lido.reprovacao == ()
    assert lido.texto.rstrip().endswith("EDUARDO HENRIQUE ACCIOLY CAMPOS")
    assert lido.avisos[-1].startswith("lido no nível 2 (fecho de até 2010): a leitura atual reprovou (fecho antigo)")


def test_nivel_3_le_por_coluna_a_pagina_guardada_com_a_coluna_da_direita_primeiro(tmp_path):
    caminho = _caderno(tmp_path / "2019.pdf", ((310, 40, 570, 800), DIREITA), ((40, 40, 300, 800), ESQUERDA))
    (direto,) = separar_caderno(caminho).atos
    assert criterio.motivos_de_reprovacao(direto)  # a leitura atual mistura as colunas
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura == 3 and lido.reprovacao == ()
    assert lido.texto.index("Art. 1º") < lido.texto.index("Art. 2º") < lido.texto.index("Palácio")


def test_sem_fecho_em_nenhuma_leitura_vai_para_revisao_manual(tmp_path):
    caminho = _caderno(tmp_path / "2009.pdf", ((40, 40, 560, 800), ANTIGO.split("\nPALÁCIO")[0]))
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura is None and lido.reprovacao == (criterio.SEM_FECHO,)


def test_releitura_de_caderno_que_nao_abre_nao_acha_o_ato(tmp_path):
    falso = tmp_path / "falso.pdf"
    falso.write_bytes(b"nao e pdf")
    assert cascata.NIVEIS[0].reler(falso, ato(CORTADO)) is None
    assert cascata.NIVEIS[1].reler(tmp_path / "nao_existe.pdf", ato(CORTADO)) is None


def test_especie_sem_fecho_anterior_fica_como_esta():
    sem_anterior = replace(DECRETO, fechos_anteriores=())
    assert cascata.com_fechos_anteriores(sem_anterior) is sem_anterior
    assert cascata.com_fechos_anteriores(replace(DECRETO, fecho=None)).fecho is None
    juntos = cascata.com_fechos_anteriores(DECRETO).fecho
    assert juntos.search("PALÁCIO DO CAMPO DAS PRINCESAS, em 5 de maio de 2010.")


# ----------------------------------------------------------------------------
# Trecho de outro ato no meio do decreto aprovado (intruso)
# ----------------------------------------------------------------------------

TEXTO_BASE = " ".join(f"palavra{i}" for i in range(200))
INTRUSO = " ".join(f"intruso{i}" for i in range(40))
I1, I2 = " ".join(INTRUSO.split()[:20]), " ".join(INTRUSO.split()[20:])


@pytest.mark.parametrize(
    ("aceito", "por_coluna", "esperado"),
    [
        (TEXTO_BASE, TEXTO_BASE, None),
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO), TEXTO_BASE, INTRUSO),
        # 29 palavras: pequeno demais para ser um trecho de outro ato
        (TEXTO_BASE.replace("palavra100", "palavra100 " + " ".join(INTRUSO.split()[:29])), TEXTO_BASE, None),
        # 30 palavras: o limite
        (TEXTO_BASE.replace("palavra100", "palavra100 " + " ".join(INTRUSO.split()[:30])), TEXTO_BASE,
         " ".join(INTRUSO.split()[:30])),
        # o trecho existe só na leitura por coluna: não é intruso do aceito
        (TEXTO_BASE, TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO), None),
        # além do trecho, 5 palavras diferentes: ainda vale; 6, não
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO).replace(" ".join(f"palavra{i}" for i in range(5)),
         " ".join(f"outra{i}" for i in range(5))), TEXTO_BASE, INTRUSO),
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO).replace(" ".join(f"palavra{i}" for i in range(6)),
         " ".join(f"outra{i}" for i in range(6))), TEXTO_BASE, None),
        # um bloco trocado (40 palavras diferentes nas duas leituras) não é trecho sobrando
        (TEXTO_BASE.replace("palavra100", INTRUSO), TEXTO_BASE.replace("palavra100", INTRUSO.replace("intruso", "x")),
         None),
        # o bloco no lugar do número da página (Decreto 35.503/2010): 1 palavra na leitura por coluna
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO), TEXTO_BASE.replace("palavra100", "palavra100 4"),
         INTRUSO),
        # no lugar, 5 palavras ainda valem (entram nas outras diferenças); 6, não
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO),
         TEXTO_BASE.replace("palavra100", "palavra100 a b c d e"), INTRUSO),
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO),
         TEXTO_BASE.replace("palavra100", "palavra100 a b c d e f"), None),
        # o trecho partido por palavras que coincidem por acaso com o decreto (Decreto 35.629/2010: o "5"
        # de "5.811.272,00"): até 2 juntam os pedaços num bloco só; com 3, ficam dois pedaços de 20
        *[
            (TEXTO_BASE.replace("palavra100", f"palavra100 {I1} {comum} {I2}"),
             TEXTO_BASE.replace("palavra100", f"palavra100 {comum}"), esperado)
            for comum, esperado in [
                ("5", f"{I1} 5 {I2}"), ("5 6", f"{I1} 5 6 {I2}"), ("5 6 7", None),
            ]
        ],
        # as palavras no lugar do segundo pedaço também contam: 6 é demais
        (TEXTO_BASE.replace("palavra100", f"palavra100 {I1} 5 {I2}"),
         TEXTO_BASE.replace("palavra100", "palavra100 5 a b c d e f"), None),
        # 6 palavras só na leitura por coluna, em outro ponto: diferença demais
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO),
         TEXTO_BASE.replace("palavra150", "palavra150 a b c d e f"), None),
        # caixa e pontuação não contam como diferença
        (TEXTO_BASE.replace("palavra100", "palavra100 " + INTRUSO).upper() + " .", TEXTO_BASE, INTRUSO.upper()),
    ],
)
def test_trecho_intruso(aceito, por_coluna, esperado):
    assert cascata.trecho_intruso(aceito, por_coluna) == esperado


TABELA_DE_OUTRO_ATO = "PLANILHA DE CÁLCULO ANALÍTICO\n" + "\n".join(
    f"{i}º ZP-{i:02d} 282.507,648 9.088.304,355 112º 34' 12'' 56,99 m" for i in range(1, 9)
)
INICIO = (
    "DECRETO Nº 35.173, DE 16 DE JUNHO DE 2010.\nConcede estímulo previsto na Lei nº 11.675, de 11 de outubro de "
    "1999, que dispõe sobre o PRODEPE, à empresa EXEMPLO LTDA.\nO GOVERNADOR DO ESTADO, no uso das atribuições,\n"
    "DECRETA:\nArt. 1º Fica concedido à empresa EXEMPLO LTDA. o estímulo, com os produtos beneficiados:"
)
CONTINUACAO = "\n".join(f"produto {i} - NBM/SH 3004.90.{i:02d};" for i in range(1, 25))
FIM = (
    "Art. 2º Este Decreto entra em vigor na data de sua publicação.\n"
    "PALÁCIO DO CAMPO DAS PRINCESAS, em 16 de junho de 2010.\nEDUARDO HENRIQUE ACCIOLY CAMPOS"
)


def _caderno_com_intruso(caminho: Path, intruso: str = TABELA_DE_OUTRO_ATO, fim: str = FIM) -> Path:
    """Como o caderno de 17/06/2010: o decreto começa na coluna da direita da página 1 e
    termina na página 2; a tabela de outro ato, no alto da coluna da esquerda da página 1, é
    guardada por último na página."""
    doc = pymupdf.open()
    pagina = doc.new_page()
    pagina.insert_textbox(pymupdf.Rect(40, 400, 300, 800), "Fim de outro ato que não é da DBF.", fontsize=8)
    pagina.insert_textbox(pymupdf.Rect(310, 40, 570, 800), INICIO + "\n" + CONTINUACAO, fontsize=8)
    pagina.insert_textbox(pymupdf.Rect(40, 40, 300, 390), intruso, fontsize=8)
    doc.new_page().insert_textbox(pymupdf.Rect(40, 40, 300, 800), "outros produtos - NBM/SH 3005.10.10;\n" + fim,
                                  fontsize=8)
    doc.save(caminho)
    return caminho


def test_decreto_aprovado_com_trecho_de_outro_ato_e_lido_por_coluna(tmp_path):
    caminho = _caderno_com_intruso(tmp_path / "20100617_PoderExecutivo.pdf")
    (direto,) = separar_caderno(caminho).atos
    assert "PLANILHA" in direto.texto  # a leitura atual põe a tabela no meio do decreto
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura == 3 and "PLANILHA" not in lido.texto
    assert lido.texto.index("produto 24") < lido.texto.index("outros produtos") < lido.texto.index("PALÁCIO")
    assert lido.avisos[-2].startswith("lido no nível 2")  # o fecho antigo continua avisado
    assert lido.avisos[-1].startswith('trecho de outro ato removido (') and "PLANILHA DE CÁLCULO" in lido.avisos[-1]


def test_trecho_curto_de_outro_ato_nao_troca_a_leitura(tmp_path):
    caminho = _caderno_com_intruso(tmp_path / "20100617_PoderExecutivo.pdf", "PLANILHA 1º ZP-01")
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura == 2 and "PLANILHA" in lido.texto


def test_decreto_fora_da_dbf_nao_e_conferido(tmp_path, monkeypatch):
    chamadas = []
    monkeypatch.setattr(cascata, "_reler_por_coluna", lambda caminho, ato: chamadas.append(ato.numero))
    original = ato(BOM.replace("Abre crédito suplementar.", "Abre crédito suplementar ao Orçamento."))
    assert avaliar(original, (), Path("c.pdf")) is original
    assert avaliar(ato(CORTADO), (nivel(2, BOM),), Path("c.pdf")).nivel_de_leitura == 2  # recuperado, fora da DBF
    assert chamadas == []


def test_decreto_atual_com_trecho_de_outro_ato(tmp_path):
    """Nível 1 (fecho de hoje), como o Decreto 48.719/2020 com o aviso da Casa Civil."""
    fecho_de_hoje = (
        "Palácio do Campo das Princesas, Recife, 16 de junho do ano de 2020, 204º da Revolução Republicana "
        "Constitucionalista e 198º da Independência do Brasil."
    )
    fim = FIM.replace("PALÁCIO DO CAMPO DAS PRINCESAS, em 16 de junho de 2010.", fecho_de_hoje)
    caminho = _caderno_com_intruso(tmp_path / "20200221_PoderExecutivo.pdf", fim=fim)
    (direto,) = separar_caderno(caminho).atos
    assert criterio.motivos_de_reprovacao(direto) == [] and "PLANILHA" in direto.texto
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura == 3 and "PLANILHA" not in lido.texto
    assert len(lido.avisos) == 1 and lido.avisos[0].startswith("trecho de outro ato removido")


def test_leitura_por_coluna_reprovada_nao_substitui(tmp_path, monkeypatch):
    caminho = _caderno_com_intruso(tmp_path / "20100617_PoderExecutivo.pdf")
    original = cascata._reler_por_coluna

    def sem_abertura(caminho, ato):  # uma palavra diferente: só o critério barra
        relido = original(caminho, ato)
        return replace(relido, texto=relido.texto.replace("O GOVERNADOR DO ESTADO", "O GOVERNADORX DO ESTADO"))

    monkeypatch.setattr(cascata, "_reler_por_coluna", sem_abertura)
    monkeypatch.setattr(cascata, "NIVEIS", cascata.NIVEIS[:1])  # o nível 2 aprova; o 3 só confere
    (lido,) = separar_em_cascata(caminho).atos
    assert lido.nivel_de_leitura == 2 and "PLANILHA" in lido.texto


# Leituras divergentes (Decretos 37.487 e 37.489/2011: as duas leituras aprovam, com listas de
# produtos trocadas entre decretos vizinhos)
DA_DBF = BOM.replace(
    "Abre crédito suplementar.",
    "Concede estímulo previsto na Lei nº 11.675, que dispõe sobre o PRODEPE, à empresa X LTDA.",
)
PRODUTOS_DELE = " ".join(f"produto{i} - NBM/SH 3004.{i:02d}.10;" for i in range(60))
PRODUTOS_DO_VIZINHO = " ".join(f"ferramenta{i} - NBM/SH 8205.{i:02d}.00;" for i in range(60))


def _por_coluna(monkeypatch, texto: str | None) -> None:
    monkeypatch.setattr(cascata, "_reler_por_coluna", lambda caminho, original: (
        None if texto is None else replace(original, texto=texto)))


def test_leituras_divergentes_vao_para_revisao_manual(monkeypatch):
    _por_coluna(monkeypatch, DA_DBF.replace("Art. 1º Fica aberto.", "Art. 1º Fica aberto. " + PRODUTOS_DELE))
    misturado = ato(DA_DBF.replace("Art. 1º Fica aberto.", "Art. 1º Fica aberto. " + PRODUTOS_DO_VIZINHO))
    lido = avaliar(misturado, (), Path("c.pdf"))
    assert lido.nivel_de_leitura is None and lido.reprovacao == (cascata.LEITURAS_DIVERGENTES,)
    assert lido.texto == misturado.texto  # nenhuma das duas leituras é escolhida
    assert "divergem" in lido.avisos[-1] and "revisão manual" in lido.avisos[-1]


def test_leituras_parecidas_ou_coluna_que_reprova_nao_mudam_nada(monkeypatch):
    original = ato(DA_DBF.replace("Art. 1º Fica aberto.", "Art. 1º Fica aberto. " + PRODUTOS_DELE))
    _por_coluna(monkeypatch, original.texto.replace("produto3 ", "produto 3 "))  # quase igual
    assert avaliar(original, (), Path("c.pdf")).nivel_de_leitura == 1
    _por_coluna(monkeypatch, CORTADO)  # a leitura por coluna reprova: fica a do nível 1
    assert avaliar(original, (), Path("c.pdf")).nivel_de_leitura == 1
    _por_coluna(monkeypatch, None)  # a leitura por coluna não acha o ato
    assert avaliar(original, (), Path("c.pdf")).nivel_de_leitura == 1


def test_releitura_escolhe_entre_atos_de_mesmo_numero_pelo_inicio_do_texto():
    """Caderno de 14/06/2011, página 15: dois editais 007/2011 de séries diferentes."""
    from dbf_cepe.regras.especies import EDITAL

    def edital(texto: str) -> AtoSeparado:
        return AtoSeparado(EDITAL, "007", "EDITAL", texto, 15, 15)

    renovacao = edital("EDITAL DE RENOVAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA DBM Nº 007/2011 A Diretoria")
    prodeauto = edital("EDITAL DE CREDENCIAMENTO PRODEAUTO DBM Nº 007/2011 A Diretoria")
    outra_pagina = replace(prodeauto, pagina_inicial=20, pagina_final=20)
    assert cascata._mesmo_ato([renovacao, prodeauto], prodeauto) is prodeauto
    assert cascata._mesmo_ato([prodeauto, renovacao], renovacao) is renovacao
    assert cascata._mesmo_ato([renovacao, outra_pagina], prodeauto) is renovacao  # a página vem antes
