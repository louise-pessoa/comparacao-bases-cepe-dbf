"""Conferência pelo terminal dos números do OCR do acervo (ferramentas/conferir_acervo.py), com as
respostas simuladas e sem abrir imagem de verdade."""

from __future__ import annotations

import csv
import json

import pytest

from ferramentas import acervo_ocr as ao
from ferramentas import conferir_acervo as ca
from ferramentas.acervo_ocr import CACEPE, CARIMBO, CNPJ, CONFERE, REVISADO, REVISAR, ItemDeConferencia

DATA, NOME, PAGINA = "1999/11/30", "19991130_PoderExecutivo", 1991
CACEPE_SO_UMA = ItemDeConferencia(
    DATA, PAGINA, "21.886", CACEPE, "18.1.170.0259408-5", "18.1.170.0259408-6", REVISAR,
    "só uma leitura passa no dígito verificador", "18.1.170.0259408-5 (6x); 18.1.170.0259408-6 (1x)",
    (100, 130, 800, 150))
CNPJ_NENHUMA = ItemDeConferencia(
    DATA, PAGINA, "21.886", CNPJ, "03.095.118/0001-38", "03.095.118/0001-38", REVISAR,
    "nenhuma das 7 leituras passa no dígito verificador", "03.095.118/0001-38 (7x)")  # sem caixa: dia antigo
CARIMBO_NO_PE = ItemDeConferencia(DATA, PAGINA, "21.886", CARIMBO, "NBM/SH 2201.10.00 - até", "", REVISAR,
                                  "o carimbo cobre o pé", "", (100, 1880, 800, 1900))
JA_CONFERE = ItemDeConferencia(DATA, PAGINA, "21.886", CNPJ, "01.297.552/0001-76", "01.297.552/0001-76", CONFERE, "")


@pytest.fixture
def mes(tmp_path):
    """dados/historico/1999/1999-11 com um dia: a página (JPEG), o PDF pesquisável e a conferência."""
    from PIL import Image

    pasta = tmp_path / "1999" / "1999-11"
    (pasta / NOME).mkdir(parents=True)
    jpeg = pasta / NOME / f"p{PAGINA:04d}.jpg"
    Image.new("L", (1651, 2013), 235).save(jpeg, "JPEG")
    (pasta / "dias_do_acervo.json").write_text(json.dumps(
        {"versao": 1, "dias": [{"data": DATA, "nome": NOME, "primeira": PAGINA, "ultima": PAGINA}]}), encoding="utf-8")
    palavras = (ao.Palavra(400, 600, 700, 630, "03.095.118/0001-38"),)
    ao.montar_pdf([ao.LeituraDaPagina(PAGINA, "", (), 2013, 1651, jpeg, palavras)], pasta / f"{NOME}.pdf",
                  pasta / f"{NOME}.txt")
    ao.gravar_conferencia_do_dia([JA_CONFERE, CACEPE_SO_UMA, CNPJ_NENHUMA, CARIMBO_NO_PE],
                                 pasta / f"{NOME}.conferencia.json")
    return pasta


class Conversa:
    def __init__(self, respostas):
        self.respostas, self.saida, self.abertas = list(respostas), [], []

    def perguntar(self, texto):
        self.saida.append(texto)
        if not self.respostas:
            raise EOFError
        return self.respostas.pop(0)

    def escrever(self, texto):
        self.saida.append(texto)

    def abrir(self, caminho):
        self.abertas.append(caminho)

    @property
    def texto(self):
        return "\n".join(self.saida)


def rodar(mes, respostas, *argumentos):
    conversa = Conversa(respostas)
    codigo = ca.main([str(mes), *argumentos], conversa.perguntar, conversa.escrever, conversa.abrir, base=mes.parent.parent)
    return codigo, conversa


def situacoes(mes):
    with (mes / "conferencia.csv").open(encoding="utf-8-sig", newline="") as arquivo:
        return [(linha["tipo"], linha["situacao"], linha["conferido"], linha["nota"])
                for linha in csv.DictReader(arquivo, delimiter=";")]


def test_confere_um_por_um_e_grava_no_csv(mes):
    codigo, conversa = rodar(mes, [
        "a",                                          # CACEPE: aceita a sugestão
        "03.095.118/0001-39",                         # CNPJ: digitado da imagem (passa no verificador)
        "o", "as duas últimas linhas estão legíveis",  # carimbo: conferido, com nota
    ])
    assert codigo == 0
    assert situacoes(mes) == [
        (CNPJ, CONFERE, "", ""),
        (CACEPE, REVISADO, "18.1.170.0259408-6", ""),
        (CNPJ, REVISADO, "03.095.118/0001-39", ""),
        (CARIMBO, REVISADO, ca.CONFERIDO_NA_IMAGEM, "as duas últimas linhas estão legíveis"),
    ]
    assert "3 item(ns) a revisar em 1 mês(es)" in conversa.texto and "3 revisado(s)" in conversa.texto
    # Recorte com a caixa guardada, recorte pela busca no PDF (dia antigo) e o do carimbo.
    assert [p.name for p in conversa.abertas] == ["recorte_0000.png", "recorte_0001.png", "recorte_0002.png"]
    # De novo: nada a revisar; o CSV foi refeito sem cópia de "editado à mão".
    codigo, conversa = rodar(mes, [])
    assert (codigo, conversa.texto) == (0, "Nada a revisar.")
    assert not list(mes.glob("conferencia_editado_*"))


def test_as_decisoes_sobrevivem_ao_ocr_do_mes_rodar_de_novo(mes):
    rodar(mes, ["a", "", "s"])
    ao.gravar_csv_do_mes(mes, mes / "conferencia.csv")  # o que o fazer_ocr_do_mes faz no fim
    assert [s for _, s, _, _ in situacoes(mes)] == [CONFERE, REVISADO, REVISAR, REVISAR]


def test_numero_que_nao_passa_no_verificador_pede_confirmacao(mes):
    codigo, conversa = rodar(mes, ["", "123", "03.095.118/0001-38", "n", "1", "s", "s"])
    assert codigo == 0
    assert "o CNPJ tem 14 algarismos; esse tem 3" in conversa.texto
    assert "Nada gravado" in conversa.texto  # respondeu "n" ao "impresso assim?"
    assert situacoes(mes)[2] == (CNPJ, REVISADO, "03.095.118/0001-38", ca.NAO_PASSA)
    assert situacoes(mes)[1][1] == REVISAR  # o CACEPE foi pulado


def test_desfazer_volta_ao_item_anterior(mes):
    codigo, conversa = rodar(mes, ["a", "d", "i", "s"])
    assert codigo == 0 and "Desfeita a decisão do item 1" in conversa.texto
    assert situacoes(mes)[1] == (CACEPE, REVISADO, ca.ILEGIVEL, "")
    assert "Nada a desfazer" in rodar(mes, ["d", "s"])[1].texto


def test_rever_mostra_o_ja_revisado_e_desfazer_volta_a_decisao_anterior(mes):
    rodar(mes, ["a", "s"])
    codigo, conversa = rodar(mes, ["2", "d", "s"], "--rever")
    assert "Já revisado: 18.1.170.0259408-6" in conversa.texto
    assert situacoes(mes)[1] == (CACEPE, REVISADO, "18.1.170.0259408-6", "")


def test_ver_de_novo_e_pagina_inteira(mes):
    codigo, conversa = rodar(mes, ["v", "g", "s"])
    assert [p.name for p in conversa.abertas] == ["recorte_0000.png", "recorte_0000.png", f"p{PAGINA:04d}.jpg"]
    assert not (mes / "conferencia_manual.json").exists()  # nada decidido


def test_sem_imagem_e_resposta_invalida(mes):
    codigo, conversa = rodar(mes, ["xyz", "s"], "--sem-imagem")
    assert codigo == 0 and conversa.abertas == [] and "Não entendi" in conversa.texto


def test_sem_mes_confere_todos_os_meses_da_base(mes):
    conversa = Conversa(["s"])
    assert ca.main([], conversa.perguntar, conversa.escrever, conversa.abrir, base=mes.parent.parent) == 0
    assert "em 1 mês(es): 1999-11" in conversa.texto
    assert ca.resolver_mes("1999-11", mes.parent.parent) == mes


def test_ctrl_c_guarda_o_que_ja_foi_decidido(mes):
    respostas = iter(["a"])

    def perguntar(texto):
        try:
            return next(respostas)
        except StopIteration:
            raise KeyboardInterrupt from None

    assert ca.main([str(mes)], perguntar, lambda texto: None, lambda caminho: None) == 130
    assert situacoes(mes)[1][1] == REVISADO


def test_decisoes_ilegiveis_param_antes_de_perguntar(mes, capsys):
    (mes / ao.NOME_DAS_DECISOES).write_text("{quebrado", encoding="utf-8")
    codigo, conversa = rodar(mes, ["a"])
    assert codigo == 2 and "ilegível" in capsys.readouterr().err
    assert (mes / ao.NOME_DAS_DECISOES).read_text(encoding="utf-8") == "{quebrado"  # não sobrescrito


def test_mes_que_nao_existe(tmp_path, capsys):
    assert ca.main(["1999-13"], lambda t: "", lambda t: None, lambda c: None, base=tmp_path) == 2
    assert "não existe" in capsys.readouterr().err


def test_caixa_no_pdf_acha_o_numero_pelo_texto(mes):
    caixa = ca.caixa_no_pdf(mes / f"{NOME}.pdf", 0, "03.095.118/0001-38")
    assert caixa is not None and abs(caixa[0] - 400) < 6 and abs(caixa[1] - 600) < 20
    assert ca.caixa_no_pdf(mes / f"{NOME}.pdf", 0, "não está na página") is None
    assert ca.caixa_no_pdf(mes / f"{NOME}.pdf", 5, "03.095.118/0001-38") is None


def _id_na_planilha(item):
    """Como a antiga revisao_do_acervo gravava o id (protegido do Excel: ="...")."""
    return f'="{item.data}|p{item.pagina}|{item.tipo}|{item.lido}"'


def test_respostas_da_planilha_do_ano_vem_sozinhas(mes):
    planilha = ca.planilha_do_ano(mes)
    ao.gravar_csv_do_mes(mes, mes / "conferencia.csv")  # o que o OCR do mês grava
    with planilha.open("w", encoding="utf-8-sig", newline="") as arquivo:  # anotada no Excel
        escritor = csv.DictWriter(arquivo, ("n", "id", "tipo", "valor_correto", "observacao"), delimiter=";")
        escritor.writeheader()
        escritor.writerow({"n": 1, "id": _id_na_planilha(CACEPE_SO_UMA), "tipo": CACEPE,
                           "valor_correto": "18.1.170.0259408-6", "observacao": ""})
        escritor.writerow({"n": 2, "id": _id_na_planilha(CNPJ_NENHUMA), "tipo": CNPJ,
                           "valor_correto": "", "observacao": ""})
        escritor.writerow({"n": 3, "id": _id_na_planilha(CARIMBO_NO_PE), "tipo": CARIMBO,
                           "valor_correto": "", "observacao": "ilegível no carimbo"})
    antes = planilha.read_bytes()
    codigo, conversa = rodar(mes, ["s"])
    assert codigo == 0 and "1999-11: 2 resposta(s) trazida(s) de revisao_1999.csv" in conversa.texto
    assert "1 item(ns) a revisar" in conversa.texto  # só o CNPJ ficou para perguntar
    assert situacoes(mes)[1] == (CACEPE, REVISADO, "18.1.170.0259408-6", "anotado em revisao_1999.csv")
    assert situacoes(mes)[3] == (CARIMBO, REVISADO, ca.VER_NOTA, "ilegível no carimbo; anotado em revisao_1999.csv")
    assert planilha.read_bytes() == antes  # a planilha não é alterada
    # De novo: nada é trazido outra vez (já é decisão).
    assert "trazida" not in rodar(mes, ["s"])[1].texto


@pytest.mark.parametrize("conteudo", [
    # Como o Excel salva: ";" e UTF-8 com BOM, a proteção ="..." já virou o valor.
    "n;id;valor_correto;observacao\r\n1;1999/01/05|p12|CNPJ|012;12.345.678/0001-90;ção\r\n2;x|p1|CNPJ|1;;\r\n"
    .encode("utf-8-sig"),
    # "," e Windows-1252; o id ainda protegido.
    'n,id,valor_correto,observacao\r\n1,"=""1999/01/05|p12|CNPJ|012""",12.345.678/0001-90,ção\r\n'.encode("cp1252"),
])
def test_le_a_planilha_do_ano_salva_pelo_excel(tmp_path, conteudo):
    planilha = tmp_path / "revisao_1999.csv"
    planilha.write_bytes(conteudo)
    assert ca.ler_respostas(planilha) == {
        "1999/01/05|p12|CNPJ|012": {"valor_correto": "12.345.678/0001-90", "observacao": "ção"}}  # sem resposta: fora
    assert ca.ler_respostas(tmp_path / "nao_existe.csv") == {}


def test_itens_de_decreto_fora_da_dbf_ficam_de_fora(mes):
    (mes / f"{NOME}.txt").write_text(
        "DECRETO Nº 21.886, DE 29 DE NOVEMBRO DE 1999.\nAbre crédito suplementar.\nDECRETA:\nArt. 1º Fica aberto\n"
        "PALÁCIO DO CAMPO DAS PRINCESAS, em 29 de novembro de 1999.", encoding="utf-8")
    codigo, conversa = rodar(mes, [])
    assert (codigo, conversa.texto) == (0, "Nada a revisar.")
    codigo, conversa = rodar(mes, ["s"], "--incluir-fora-da-dbf")
    assert "3 item(ns) a revisar" in conversa.texto and "Escopo: provavelmente fora da DBF" in conversa.texto


@pytest.mark.parametrize("estrago", ["sem lista", "dia fora da lista", "lista ilegível"])
def test_acha_a_imagem_na_pasta_do_dia_sem_a_lista_dos_dias(mes, estrago):
    lista = mes / "dias_do_acervo.json"
    if estrago == "sem lista":
        lista.unlink()
    elif estrago == "dia fora da lista":
        lista.write_text(json.dumps({"versao": 1, "dias": []}), encoding="utf-8")
    else:
        lista.write_text("{", encoding="utf-8")
    fila = ca.fila_do_mes(mes, {})
    assert fila and all(e.imagem == mes / NOME / f"p{PAGINA:04d}.jpg" for e in fila)
    assert all((e.pdf, e.pagina_no_pdf) == (mes / f"{NOME}.pdf", 0) for e in fila)


def test_sem_a_imagem_o_aviso_diz_qual_arquivo_falta(mes):
    (mes / "dias_do_acervo.json").unlink()
    (mes / NOME / f"p{PAGINA:04d}.jpg").unlink()
    assert all(e.imagem is None for e in ca.fila_do_mes(mes, {}))
    codigo, conversa = rodar(mes, ["s"])
    assert codigo == 0 and f"falta p{PAGINA:04d}.jpg na pasta do dia" in conversa.texto


@pytest.mark.parametrize("data", ["1999/11/30/../..", "../1999/11/30", "19991130", "*"])
def test_so_data_valida_monta_o_caminho_da_imagem(mes, data):
    assert ca._pagina_na_pasta(mes, data, PAGINA) == (None, None, None)
