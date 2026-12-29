"""Ferramenta auxiliar: confere pelo terminal, um por um, os CNPJs e CACEPEs do OCR do acervo
digitalizado (até 2003) que ficaram para revisar, no lugar de editar o conferencia.csv à mão.

Por que existe (decisão de 21/12/2026): o conferencia.csv é refeito a partir dos .conferencia.json
dos dias sempre que o OCR do mês roda (também no --so-processar do lote histórico), e o que se
colava nele se perdia. Aqui cada decisão vai para conferencia_manual.json, na pasta do mês, assim
que é tomada; o CSV passa a mostrá-la (situação "revisado", colunas conferido e nota) e o resumo
do lote não a conta mais como "a revisar" (ferramentas/acervo_ocr.py, "Conferência humana").

O que já foi anotado na planilha do ano (revisao_AAAA.csv, da antiga ferramentas/revisao_do_acervo.py,
removida em 23/12/2026: valor_correto e observacao) vem sozinho, sem perguntar de novo: a resposta vira
decisão, com a nota dizendo de onde veio. A planilha não é alterada.

Para cada item, a ferramenta mostra o dia, a página, o decreto, o motivo e as leituras do OCR
(dizendo quais passam no dígito verificador) e abre o recorte da imagem com a linha marcada em
vermelho. Quando o dia foi lido antes de 21/12/2026 (sem a posição da linha guardada), a linha é
procurada no texto do PDF do dia; não achando, abre a página inteira.

Respostas, num CNPJ ou CACEPE:
  a          aceita a sugestão (a leitura que passa no dígito verificador)
  1, 2...    escolhe uma das leituras listadas
  o número   digitado como está na imagem, com ou sem pontos; se não passar no dígito
             verificador, a ferramenta pergunta se está impresso assim
  i          ilegível na imagem
E num pé de decreto sob o carimbo ou numa página sem OCR:
  o          conferido na imagem (nada se perdeu)
  i          ilegível na imagem
  (as duas pedem uma nota, opcional: o texto das linhas cobertas, por exemplo)
Em qualquer item: Enter pula (o item continua para revisar), v abre o recorte de novo, g abre
a página inteira, d desfaz a decisão anterior (do mesmo mês) e s sai. Ctrl+C também sai, sem
perder o que já foi decidido.

Uso (da raiz do repositório):
    python -m ferramentas.conferir_acervo                    # todos os meses do acervo com algo a revisar
    python -m ferramentas.conferir_acervo 1999-11 1999-12    # só estes meses (de dados/historico)
    python -m ferramentas.conferir_acervo dados/historico/1999/1999-11
    python -m ferramentas.conferir_acervo 1999-11 --rever    # mostra também o que já foi revisado
    python -m ferramentas.conferir_acervo 1999-11 --sem-imagem
    python -m ferramentas.conferir_acervo 1999-01 --incluir-fora-da-dbf  # também os de decretos fora da DBF

Os itens de decretos cujo cabeçalho não cita programa da DBF (situação "fora da DBF", ver
ferramentas/acervo_ocr.py, "Escopo da DBF") ficam de fora, a não ser com --incluir-fora-da-dbf.

Sai com 0 ao terminar (ou ao sair com s), 2 em erro de uso ou com conferencia_manual.json
ilegível, 130 com Ctrl+C.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dbf_cepe import saida
from ferramentas import acervo_ocr, acervo_sdoe
from ferramentas.acervo_ocr import CACEPE, CNPJ, FORA_DA_DBF, REVISADO, REVISAR, ItemDeConferencia

PASTA_HISTORICO = Path("dados/historico")
_MES = re.compile(r"^(\d{4})-(\d{2})$")
_LEITURA = re.compile(r"^(.*) \((\d+)x\)$")
_NUMERO_DIGITADO = re.compile(r"^[\d\s./\-–]+$")
ILEGIVEL = "ilegível"
CONFERIDO_NA_IMAGEM = "conferido na imagem"
VER_NOTA = "ver nota"  # resposta da planilha só com observacao
NAO_PASSA = "não passa no dígito verificador; impresso assim na imagem"
# Recorte: margem em volta da linha (pixels da imagem original) e ampliação para ler os algarismos.
MARGEM_LATERAL = 220
LINHAS_DE_CONTEXTO = 5
AMPLIACAO_DO_RECORTE = 2

Perguntar = Callable[[str], str]
Escrever = Callable[[str], None]
Abrir = Callable[[Path], None]


class ErroDeUso(Exception):
    """Mês ou pasta que não existe, ou sem conferência."""


# ----------------------------------------------------------------------------
# Os itens a conferir
# ----------------------------------------------------------------------------


@dataclass
class ItemNaFila:
    item: ItemDeConferencia  # com a decisão aplicada, se houver
    chave: str
    imagem: Path | None  # o JPEG da página
    pdf: Path | None  # o PDF pesquisável do dia
    pagina_no_pdf: int | None  # índice da página no PDF do dia (0 = primeira)

    @property
    def e_numero(self) -> bool:
        return self.item.tipo in (CNPJ, CACEPE)


def resolver_mes(texto: str, base: Path = PASTA_HISTORICO) -> Path:
    """AAAA-MM -> dados/historico/AAAA/AAAA-MM; outra coisa é o caminho da pasta."""
    casamento = _MES.match(texto)
    return base / casamento.group(1) / texto if casamento else Path(texto)


def meses_com_conferencia(base: Path = PASTA_HISTORICO) -> list[Path]:
    """As pastas de mês de `base` com conferência do OCR do acervo, em ordem."""
    return sorted(p for p in base.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9][0-9][0-9]-[0-9][0-9]")
                  if p.is_dir() and any(p.glob("*.conferencia.json")))


def fila_do_mes(pasta: Path, decisoes: dict[str, dict[str, str]], rever: bool = False,
                incluir_fora: bool = False) -> list[ItemNaFila]:
    """Os itens a revisar do mês (com `rever`, também os já revisados; com `incluir_fora`, também
    os de decretos fora da DBF), na ordem do CSV."""
    try:
        dias = {dia.data: dia for dia in acervo_sdoe.dias_baixados(pasta)}
    except OSError:  # sem a lista dos dias, só não há imagem para abrir
        dias = {}
    fila = []
    for arquivo in sorted(pasta.glob("*.conferencia.json")):
        crus = acervo_ocr.ler_conferencia_do_dia(arquivo) or []
        com_escopo = acervo_ocr.aplicar_escopo(crus, acervo_ocr.escopo_do_dia(arquivo))
        for chave, item in zip(acervo_ocr.chaves(crus), acervo_ocr.aplicar_decisoes(com_escopo, decisoes), strict=True):
            if not (item.situacao == REVISAR or (rever and item.situacao == REVISADO)
                    or (incluir_fora and item.situacao == FORA_DA_DBF)):
                continue
            imagem = pdf = indice = None
            dia = dias.get(item.data)
            if dia is not None:
                nomes = [p.name for p in dia.paginas]
                nome = f"p{item.pagina:04d}.jpg"
                if nome in nomes:
                    indice = nomes.index(nome)
                    imagem = dia.paginas[indice] if dia.paginas[indice].exists() else None
                pdf = pasta / f"{dia.nome}.pdf"
                pdf = pdf if pdf.exists() else None
            if imagem is None:  # sem a lista dos dias (pasta antiga), ou o dia ou a página fora dela
                imagem, achado_pdf, achado_indice = _pagina_na_pasta(pasta, item.data, item.pagina)
                if imagem is not None:
                    pdf, indice = achado_pdf, achado_indice
            fila.append(ItemNaFila(item, chave, imagem, pdf, indice))
    return fila


_DATA_DO_ITEM = re.compile(r"(\d{4})/(\d{2})/(\d{2})")


def _pagina_na_pasta(pasta: Path, data: str, pagina: int) -> tuple[Path | None, Path | None, int | None]:
    """O JPEG da página direto na pasta do dia (AAAAMMDD_*/pNNNN.jpg), sem o dias_do_acervo.json; o
    PDF do dia e o índice da página nele (a ordem dos JPEGs da pasta, que é a ordem em que o PDF foi
    montado). A data vem do .conferencia.json: só uma data AAAA/MM/DD monta o caminho."""
    achado = _DATA_DO_ITEM.fullmatch(data)
    if achado is None or pagina < 0:
        return None, None, None
    nome = f"p{pagina:04d}.jpg"
    for dia in sorted(pasta.glob(f"{''.join(achado.groups())}_*")):
        imagem = dia / nome
        if dia.is_dir() and imagem.is_file():
            jpegs = sorted(p.name for p in dia.glob("p[0-9][0-9][0-9][0-9].jpg"))
            pdf = pasta / f"{dia.name}.pdf"
            return imagem, pdf if pdf.is_file() else None, jpegs.index(nome)
    return None, None, None


def planilha_do_ano(pasta: Path) -> Path:
    """A planilha da antiga ferramentas/revisao_do_acervo.py: dados/historico/AAAA/revisao_AAAA.csv."""
    return pasta.parent / f"revisao_{pasta.parent.name}.csv"


RESPOSTAS_DA_PLANILHA = ("valor_correto", "observacao")


def ler_respostas(planilha: Path) -> dict[str, dict[str, str]]:
    """As respostas já preenchidas na planilha do ano (por id: "dia|pNNNN|tipo|lido"). Aceita o CSV
    salvo pelo Excel (";" ou ",", UTF-8 com ou sem BOM, ou Windows-1252)."""
    if not planilha.is_file():
        return {}
    bruto = planilha.read_bytes()
    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = bruto.decode("cp1252", errors="replace")
    primeira = texto.splitlines()[0] if texto else ""
    separador = ";" if primeira.count(";") >= primeira.count(",") else ","
    respostas = {}
    for linha in csv.DictReader(texto.splitlines(), delimiter=separador):
        id_ = _sem_protecao(linha.get("id") or "")
        valores = {coluna: (linha.get(coluna) or "").strip() for coluna in RESPOSTAS_DA_PLANILHA}
        if id_ and any(valores.values()):
            respostas[id_] = valores
    return respostas


def _sem_protecao(valor: str) -> str:
    """Tira a proteção contra o Excel que a planilha punha no texto (="..." ou o ' do início)."""
    valor = valor.strip()
    if valor.startswith('="') and valor.endswith('"'):
        return valor[2:-1]
    return valor[1:] if valor.startswith("'") else valor


def trazer_da_planilha(pasta: Path, decisoes: dict[str, dict[str, str]], escrever: Escrever) -> int:
    """Passa para `decisoes` as respostas da planilha do ano para os itens do mês ainda a revisar
    (pelo id da planilha: dia, página, tipo e o que o OCR leu); devolve quantas."""
    planilha = planilha_do_ano(pasta)
    try:
        respostas = ler_respostas(planilha)
    except (OSError, csv.Error) as erro:  # aberta no Excel, no Windows
        saida.imprimir_aviso(f"não deu para ler {planilha} ({erro}): as respostas dela não vieram desta vez.")
        return 0
    trazidas = 0
    for arquivo in sorted(pasta.glob("*.conferencia.json")):
        crus = acervo_ocr.ler_conferencia_do_dia(arquivo) or []
        for chave, item in zip(acervo_ocr.chaves(crus), crus, strict=True):
            if item.situacao != REVISAR or chave in decisoes:
                continue
            resposta = respostas.get(f"{item.data}|p{item.pagina}|{item.tipo}|{item.lido}")
            if not resposta:
                continue
            valor = resposta.get("valor_correto", "").removeprefix("'").strip()
            notas = [resposta.get("observacao", "").removeprefix("'").strip()]
            if item.tipo in (CNPJ, CACEPE) and len(_algarismos(item.tipo, valor)) == 14:
                valor = acervo_ocr.formatar(item.tipo, _algarismos(item.tipo, valor))
                if not _valido(item.tipo, valor):
                    notas.append("não passa no dígito verificador")
            notas.append(f"anotado em {planilha.name}")
            decisoes[chave] = {"conferido": valor or VER_NOTA, "nota": "; ".join(n for n in notas if n),
                               "quando": datetime.now().isoformat(timespec="seconds")}
            trazidas += 1
    if trazidas:
        acervo_ocr.gravar_decisoes(pasta, decisoes)
        escrever(f"{pasta.name}: {trazidas} resposta(s) trazida(s) de {planilha.name}.")
    return trazidas


# ----------------------------------------------------------------------------
# A imagem
# ----------------------------------------------------------------------------


def caixa_no_pdf(pdf: Path, indice: int, texto: str) -> tuple[int, int, int, int] | None:
    """A caixa (pixels da imagem original) de `texto` na página `indice` do PDF do dia, pelo texto
    invisível do OCR: para os dias lidos antes de a caixa ser guardada na conferência. Procura o
    texto inteiro e, não achando, o pedaço mais longo com algarismos."""
    import pymupdf

    pedacos = [texto.strip()] + sorted((p for p in texto.split() if sum(c.isdigit() for c in p) >= 4),
                                       key=len, reverse=True)
    escala = acervo_ocr.DPI_DO_ACERVO / 72  # ponto -> pixel
    try:
        with acervo_ocr.TRAVA_DO_PYMUPDF, pymupdf.open(pdf) as documento:
            if not 0 <= indice < documento.page_count:
                return None
            pagina = documento[indice]
            for pedaco in (p for p in pedacos if p):
                achados = pagina.search_for(pedaco)
                if achados:
                    r = achados[0]
                    return (int(r.x0 * escala), int(r.y0 * escala), int(r.x1 * escala), int(r.y1 * escala))
    except Exception:  # PDF quebrado: abre a página inteira
        return None
    return None


def recortar(imagem: Path, caixa: tuple[int, int, int, int], destino: Path) -> Path:
    """O pedaço da página em volta da linha, com a linha marcada em vermelho, ampliado."""
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = caixa
    altura = max(y1 - y0, 20)
    with Image.open(imagem) as original:
        pagina = original.convert("RGB")
    corte = (max(x0 - MARGEM_LATERAL, 0), max(y0 - LINHAS_DE_CONTEXTO * altura, 0),
             min(x1 + MARGEM_LATERAL, pagina.width), min(y1 + LINHAS_DE_CONTEXTO * altura, pagina.height))
    ImageDraw.Draw(pagina).rectangle((x0 - 6, y0 - 4, x1 + 6, y1 + 4), outline=(220, 0, 0), width=3)
    pedaco = pagina.crop(corte)
    pedaco = pedaco.resize((pedaco.width * AMPLIACAO_DO_RECORTE, pedaco.height * AMPLIACAO_DO_RECORTE),
                           Image.LANCZOS)
    pedaco.save(destino)
    return destino


def abrir_no_visualizador(caminho: Path) -> None:
    """Abre a imagem no programa padrão do sistema (sem shell)."""
    if sys.platform == "win32":
        os.startfile(str(caminho))  # type: ignore[attr-defined]  # noqa: S606
        return
    programa = "open" if sys.platform == "darwin" else shutil.which("xdg-open")
    if programa:
        subprocess.Popen([programa, str(caminho)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603


def _mostrar_imagem(entrada: ItemNaFila, temporaria: Path, numero: int, abrir: Abrir | None,
                    escrever: Escrever, pagina_inteira: bool = False) -> None:
    if entrada.imagem is None:
        escrever(f"  (a imagem da página não está na pasta do mês: falta p{entrada.item.pagina:04d}.jpg na pasta do dia)")
        return
    caminho = entrada.imagem
    pagina_inteira = pagina_inteira or entrada.item.tipo == acervo_ocr.PAGINA  # sem OCR: não há linha
    caixa = None if pagina_inteira else entrada.item.caixa
    if caixa is None and not pagina_inteira and entrada.pdf is not None and entrada.pagina_no_pdf is not None:
        caixa = caixa_no_pdf(entrada.pdf, entrada.pagina_no_pdf, entrada.item.lido)
    if caixa is not None:
        try:
            caminho = recortar(entrada.imagem, caixa, temporaria / f"recorte_{numero:04d}.png")
        except OSError as erro:  # imagem quebrada: tenta a página inteira
            escrever(f"  (não deu para recortar a imagem: {erro})")
            caminho = entrada.imagem
    elif not pagina_inteira:
        escrever("  (a linha não foi localizada: abrindo a página inteira)")
    escrever(f"  Imagem: {caminho}")
    if abrir is not None:
        try:
            abrir(caminho)
        except OSError as erro:
            escrever(f"  (não deu para abrir a imagem: {erro}; abra o arquivo acima)")


# ----------------------------------------------------------------------------
# A conversa
# ----------------------------------------------------------------------------


def _leituras(item: ItemDeConferencia) -> list[tuple[str, int]]:
    """As leituras do OCR ("18.1.170.0259408-6 (4x); ..."), da mais lida para a menos."""
    resultado = []
    for parte in filter(None, (p.strip() for p in item.leituras.split(";"))):
        casamento = _LEITURA.match(parte)
        resultado.append((casamento.group(1), int(casamento.group(2))) if casamento else (parte, 1))
    return resultado


def _algarismos(tipo: str, texto: str) -> str:
    algarismos = re.sub(r"\D", "", texto)
    if tipo == CNPJ and len(algarismos) == 15 and algarismos[0] == "0":  # como os de 1999
        algarismos = algarismos[1:]
    return algarismos


def _valido(tipo: str, texto: str) -> bool:
    return acervo_ocr.VALIDADORES[tipo](_algarismos(tipo, texto))


def _data(data: str) -> str:
    ano, mes, dia = data.split("/")
    return f"{dia}/{mes}/{ano}"


def descrever(entrada: ItemNaFila, posicao: int, total: int, mes: str) -> list[str]:
    item = entrada.item
    onde = f"{_data(item.data)}, página {item.pagina}"
    if entrada.pdf is not None and entrada.pagina_no_pdf is not None:
        onde += f" (página {entrada.pagina_no_pdf + 1} de {entrada.pdf.name})"
    linhas = ["", saida.subtitulo(f"{mes}: {posicao} de {total}"), f"  {onde}"]
    linhas.append(f"  Decreto {item.decreto or '?'} | {item.tipo}")
    linhas.append(f"  Por que revisar: {item.motivo}")
    if item.situacao == FORA_DA_DBF:
        linhas.append(f"  Escopo: provavelmente fora da DBF ({item.nota})")
    if entrada.e_numero:
        if item.lido:
            linhas.append(f"  OCR da página: {item.lido}")
        leituras = _leituras(item)
        if leituras:
            linhas.append("  Leituras:")
            for k, (numero, vezes) in enumerate(leituras, start=1):
                situacao = "passa no dígito verificador" if _valido(item.tipo, numero) else "não passa"
                linhas.append(f"    ({k}) {numero}  {vezes}x  {situacao}")
        if item.escolhido and _valido(item.tipo, item.escolhido):
            linhas.append(f"  Sugestão: {item.escolhido}")
    elif item.lido:
        linhas.append(f"  Linha do OCR: {item.lido}")
    if item.situacao == REVISADO:
        linhas.append(f"  Já revisado: {item.conferido}" + (f" ({item.nota})" if item.nota else ""))
    return linhas


def _opcoes(entrada: ItemNaFila) -> list[str]:
    comuns = "(Enter) pular  (v) ver o recorte  (g) página inteira  (d) desfazer a anterior  (s) sair"
    if not entrada.e_numero:
        return ["  (o) conferido na imagem, nada se perdeu  (i) ilegível na imagem", f"  {comuns}"]
    primeira = []
    if entrada.item.escolhido and _valido(entrada.item.tipo, entrada.item.escolhido):
        primeira.append("(a) aceitar a sugestão")
    if _leituras(entrada.item):
        primeira.append(f"(1-{len(_leituras(entrada.item))}) escolher uma leitura")
    primeira += ["ou digite o número da imagem", "(i) ilegível"]
    return ["  " + "  ".join(primeira), f"  {comuns}"]


@dataclass(frozen=True)
class _Resposta:
    acao: str  # "decidir", "pular", "ver", "pagina", "desfazer", "sair"
    conferido: str = ""
    nota: str = ""


def _numero(entrada: ItemNaFila, texto: str, perguntar: Perguntar, escrever: Escrever) -> _Resposta | None:
    """O número escolhido ou digitado, conferido pelo dígito verificador; None para perguntar de novo."""
    tipo = entrada.item.tipo
    algarismos = _algarismos(tipo, texto)
    if len(algarismos) != 14:
        escrever(f"  o {tipo} tem 14 algarismos; esse tem {len(algarismos)}. Digite de novo.")
        return None
    formatado = acervo_ocr.formatar(tipo, algarismos)
    if acervo_ocr.VALIDADORES[tipo](algarismos):
        return _Resposta("decidir", formatado)
    escrever(f"  {formatado} não passa no dígito verificador.")
    if perguntar("  Está impresso assim na imagem? (s/N) ").strip().lower() == "s":
        return _Resposta("decidir", formatado, NAO_PASSA)
    escrever("  Nada gravado. Confira na imagem e digite de novo.")
    return None


def perguntar_item(entrada: ItemNaFila, perguntar: Perguntar, escrever: Escrever) -> _Resposta:
    for linha in _opcoes(entrada):
        escrever(linha)
    leituras = _leituras(entrada.item)
    while True:
        resposta = perguntar("> ").strip()
        letra = resposta.lower()
        if letra in ("", "p"):
            return _Resposta("pular")
        if letra in ("v", "g", "d", "s"):
            return _Resposta({"v": "ver", "g": "pagina", "d": "desfazer", "s": "sair"}[letra])
        if letra == "i":
            nota = perguntar("  Nota (opcional, Enter para nenhuma): ").strip() if not entrada.e_numero else ""
            return _Resposta("decidir", ILEGIVEL, nota)
        if not entrada.e_numero:
            if letra == "o":
                return _Resposta("decidir", CONFERIDO_NA_IMAGEM,
                                 perguntar("  Nota (opcional, Enter para nenhuma): ").strip())
        elif letra == "a" and entrada.item.escolhido and _valido(entrada.item.tipo, entrada.item.escolhido):
            return _Resposta("decidir", entrada.item.escolhido)
        elif resposta.isdigit() and 1 <= int(resposta) <= len(leituras) and len(resposta) <= 2:
            decidida = _numero(entrada, leituras[int(resposta) - 1][0], perguntar, escrever)
            if decidida is not None:
                return decidida
            continue
        elif _NUMERO_DIGITADO.match(resposta) and sum(c.isdigit() for c in resposta) > 2:  # 1-2: uma leitura
            decidida = _numero(entrada, resposta, perguntar, escrever)
            if decidida is not None:
                return decidida
            continue
        escrever("  Não entendi. " + _opcoes(entrada)[0].strip())


def conferir_mes(pasta: Path, perguntar: Perguntar, escrever: Escrever, abrir: Abrir | None,
                 temporaria: Path, rever: bool = False, incluir_fora: bool = False) -> tuple[Counter[str], bool]:
    """Conversa sobre os itens do mês; devolve (quantos de cada resultado, se a pessoa pediu para
    sair). Cada decisão é gravada na hora em conferencia_manual.json; no fim, o CSV é refeito."""
    decisoes = acervo_ocr.ler_decisoes(pasta)  # ilegível: ErroDecisoes, antes de perguntar
    fila = fila_do_mes(pasta, decisoes, rever, incluir_fora)
    resumo: Counter[str] = Counter()
    if not fila:
        return resumo, False
    historico: list[tuple[int, dict[str, str] | None]] = []  # (posição, decisão que havia antes), para o (d)
    mudou = sair = False
    posicao = 0
    try:
        while posicao < len(fila):
            entrada = fila[posicao]
            for linha in descrever(entrada, posicao + 1, len(fila), pasta.name):
                escrever(linha)
            _mostrar_imagem(entrada, temporaria, posicao, abrir, escrever)
            while True:
                resposta = perguntar_item(entrada, perguntar, escrever)
                if resposta.acao == "ver":
                    _mostrar_imagem(entrada, temporaria, posicao, abrir, escrever)
                    continue
                if resposta.acao == "pagina":
                    _mostrar_imagem(entrada, temporaria, posicao, abrir, escrever, pagina_inteira=True)
                    continue
                break
            if resposta.acao == "sair":
                sair = True
                break
            if resposta.acao == "desfazer":
                if not historico:
                    escrever("  Nada a desfazer neste mês.")
                    continue
                anterior, havia = historico.pop()
                if havia is None:
                    decisoes.pop(fila[anterior].chave, None)
                else:  # com --rever: volta a decisão de antes
                    decisoes[fila[anterior].chave] = havia
                acervo_ocr.gravar_decisoes(pasta, decisoes)
                mudou = True
                resumo["revisado(s)"] -= 1
                escrever(f"  Desfeita a decisão do item {anterior + 1}.")
                posicao = anterior
                continue
            if resposta.acao == "pular":
                resumo["pulado(s)"] += 1
                posicao += 1
                continue
            historico.append((posicao, decisoes.get(entrada.chave)))
            decisoes[entrada.chave] = {"conferido": resposta.conferido, "nota": resposta.nota,
                                       "quando": datetime.now().isoformat(timespec="seconds")}
            acervo_ocr.gravar_decisoes(pasta, decisoes)
            mudou = True
            resumo["revisado(s)"] += 1
            escrever(f"  Gravado: {resposta.conferido}" + (f" ({resposta.nota})" if resposta.nota else ""))
            posicao += 1
    finally:
        if mudou:
            _refazer_csv(pasta, decisoes, escrever)
    return +resumo, sair


def _refazer_csv(pasta: Path, decisoes: dict[str, dict[str, str]], escrever: Escrever) -> None:
    destino = pasta / acervo_sdoe.NOME_DA_CONFERENCIA
    try:
        resultado = acervo_ocr.gravar_csv_do_mes(pasta, destino, decisoes)
    except OSError as erro:  # o CSV aberto no Excel, no Windows
        saida.imprimir_aviso(f"não deu para refazer {destino} ({erro}); feche-o no Excel. As decisões estão "
                             f"em {pasta / acervo_ocr.NOME_DAS_DECISOES} e entram no CSV na próxima vez.")
        return
    if resultado.copia is not None:
        saida.imprimir_aviso(f"{destino.name} tinha sido editado à mão: guardado em {resultado.copia.name}.")
    escrever(f"{destino}: {resultado.revisados} revisado(s), {resultado.a_revisar} ainda a revisar.")


# ----------------------------------------------------------------------------
# Linha de comando
# ----------------------------------------------------------------------------


def main(argv: list[str] | None = None, perguntar: Perguntar = input, escrever: Escrever = print,
         abrir: Abrir = abrir_no_visualizador, base: Path = PASTA_HISTORICO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("meses", nargs="*", metavar="MES_OU_PASTA",
                        help=f"AAAA-MM (de {base}) ou a pasta do mês; padrão: todos os meses com conferência")
    parser.add_argument("--rever", action="store_true", help="mostra também os itens já revisados")
    parser.add_argument("--sem-imagem", action="store_true", help="não abre as imagens (só mostra o caminho)")
    parser.add_argument("--incluir-fora-da-dbf", action="store_true",
                        help="mostra também os itens de decretos cujo cabeçalho não cita programa da DBF")
    args = parser.parse_args(argv)
    try:
        pastas = [resolver_mes(m, base) for m in args.meses] if args.meses else meses_com_conferencia(base)
        for pasta in pastas:
            if not pasta.is_dir():
                raise ErroDeUso(f"{pasta} não existe")
            if not any(pasta.glob("*.conferencia.json")):
                raise ErroDeUso(f"{pasta} não tem conferência do OCR do acervo (rode o OCR do mês antes)")
        decisoes = {pasta: acervo_ocr.ler_decisoes(pasta) for pasta in pastas}
    except (ErroDeUso, acervo_ocr.ErroDecisoes) as erro:
        saida.imprimir_erro(str(erro))
        return 2
    for pasta in pastas:
        if trazer_da_planilha(pasta, decisoes[pasta], escrever):
            _refazer_csv(pasta, decisoes[pasta], escrever)
    filas = {pasta: fila_do_mes(pasta, decisoes[pasta], args.rever, args.incluir_fora_da_dbf) for pasta in pastas}
    com_itens = [pasta for pasta, fila in filas.items() if fila]
    total = sum(len(filas[p]) for p in com_itens)
    if not com_itens:
        escrever("Nada a revisar." if pastas else f"Nenhum mês do acervo com conferência em {base}.")
        return 0
    escrever(saida.titulo("CONFERÊNCIA DOS NÚMEROS DO OCR DO ACERVO"))
    escrever(f"{total} item(ns) a revisar em {len(com_itens)} mês(es): {', '.join(p.name for p in com_itens)}.")
    escrever("Cada decisão é gravada na hora; pode sair (s) e continuar outro dia.")
    geral: Counter[str] = Counter()
    with tempfile.TemporaryDirectory(prefix="conferir_acervo_", ignore_cleanup_errors=True) as pasta_temporaria:
        temporaria = Path(pasta_temporaria)
        try:
            for pasta in com_itens:
                do_mes = temporaria / pasta.name
                do_mes.mkdir(exist_ok=True)
                resumo, sair = conferir_mes(pasta, perguntar, escrever, None if args.sem_imagem else abrir, do_mes,
                                            args.rever, args.incluir_fora_da_dbf)
                geral.update(resumo)
                if sair:
                    break
        except (KeyboardInterrupt, EOFError):
            escrever("")
            escrever("Interrompido. O que já foi decidido está gravado.")
            return 130
        except acervo_ocr.ErroDecisoes as erro:
            saida.imprimir_erro(str(erro))
            return 2
    escrever("")
    escrever("Nesta vez: " + (", ".join(f"{n} {o}" for o, n in geral.most_common()) or "nada decidido") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(main())
