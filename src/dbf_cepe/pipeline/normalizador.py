"""Etapa 4 — normalização: recria o ato em um PDF limpo e linear com fpdf2.

Contrato: recebe o PDF do ato (o intermediário de `dados/pendentes` ou o
original da CEPE) e a identificação (etapa 2) e devolve o caminho de um PDF
novo em `pasta_saida` (pasta LOCAL, nunca a da DBF; quem grava na DBF é a
etapa 5), com o nome da espécie ("Decreto 60929.pdf").

Layout (decisão do projeto, 27/10/2026), copiado dos decretos-modelo da base
da DBF (G:): Times New Roman 12 (aqui, a Liberation Serif, de mesmas medidas e
licença livre), texto justificado, SEM negrito, itálico, sublinhado ou link.
Título (espécie, número e data) e assinaturas ficam centralizados; a ementa
fica no bloco da metade direita; artigos, incisos e o fecho têm recuo na
primeira linha; trechos citados (decretos de alteração) ficam recuados dos dois
lados; uma linha em branco separa os parágrafos. Logomarca e assinaturas não
são reproduzidas.

Como a estrutura é recuperada: o texto chega em linhas fixas (as do Diário ou
as do PDF intermediário), sem marca de parágrafo. Uma linha abre parágrafo novo
quando casa com um dos inícios da espécie (`Especie.inicios_com_recuo` e
`inicios_sem_recuo`: "Art. 1º", "I -", "a)", "CONSIDERANDO"...) e a linha
anterior termina uma frase (pontuação, "; e"). Todo o resto continua o
parágrafo. Só o espaço em branco muda: o texto é conferido depois de gerado e
qualquer diferença (por exemplo, um caractere que a fonte não tem) é erro.

Os seis modelos têm o mesmo layout; o que muda de um tipo para outro é só o
conteúdo, então não há um gerador por tipo. Os tipos sem modelo (alteração de
norma, PROIND, revogação) usam o mesmo layout.

Layout do edital (decisão de 30/11/2026: manter o formato da base): o da parte textual do PDF
que o SDOE da CEPE emite para o ato, que é o que a base guarda desde 2025 (medido no Edital
035/2026): Carta, Liberation Sans 9,5 com 11,8 pt entre linhas, margens laterais de 20 pt, sem
linha em branco entre parágrafos; título (cabeçalho e linha do tipo) em negrito e centralizado,
linha a linha; corpo justificado, sem recuo; data, nome (em negrito) e cargo centralizados. NÃO
são reproduzidos o brasão, o cabeçalho da edição, o selo "CERTIFICADO DIGITALMENTE" nem a página
de protocolo com o código de verificação: o PDF gerado não é o do SDOE e não pode parecer
certificado. Parágrafo: uma linha continua o parágrafo quando a anterior está "cheia" (perto da
largura da maior linha do ato); as linhas curtas ficam como estão, e a tabela de contribuintes
sai com uma célula por linha (decisão de 30/11/2026).

Casos de borda (viram aviso no log, nunca falha silenciosa):
  - ementa não encontrada (sem a abertura do corpo): o texto é gerado sem o
    bloco da ementa;
  - fecho não encontrado: nada é centralizado como assinatura;
  - trecho citado sem aspas de fechamento: segue como citação até o fecho;
  - anexo: título centralizado e linhas mantidas como estão (tabelas não são
    reorganizadas); conferir o resultado.
"""

from __future__ import annotations

import gc
import logging
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from pathlib import Path

import pymupdf
from fpdf import FPDF

from dbf_cepe import saida
from dbf_cepe.regras.especies import Especie
from dbf_cepe.leitura.identificador import (
    Identificacao,
    StatusIdentificacao,
    identificar,
    normalizar_espacos,
)
from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.leitura.separador import limpar_ligaduras

log = logging.getLogger("pipeline")

PASTA_FONTES = Path(__file__).resolve().parents[1] / "recursos" / "fontes"
FONTE_TEXTO = "LiberationSerif-Regular.ttf"
FONTE_TEXTO_NEGRITO = "LiberationSerif-Bold.ttf"
FONTE_EDITAL = "LiberationSans-Regular.ttf"
FONTE_EDITAL_NEGRITO = "LiberationSans-Bold.ttf"

# Medidas (pontos), conferidas nos decretos-modelo da DBF.
_MARGEM_ESQUERDA = 85.0
_MARGEM_DIREITA = 54.0
_MARGEM_SUPERIOR = 85.0
_MARGEM_INFERIOR = 70.0
_TAMANHO_FONTE = 12
_FATOR_LINHA = 1.15  # 12 pt x 1,15 = 13,8 pt, a altura de linha dos modelos
_RECUO_PRIMEIRA_LINHA = 28.3
_RECUO_EMENTA = 198.5
_RECUO_CITACAO = 42.5

_ABERTURA_DE_CITACAO = "“"
# Aspas de fechamento no fim da linha, tolerando a marca de alteração ("(NR)") e pontuação depois.
_FECHA_CITACAO = re.compile(r"”\s*(?:\([A-Z]{2}\))?\s*[.;,]?\s*$")
# Linha só de pontos ("........"): supressão de trecho dentro de uma citação.
_PONTILHADO = re.compile(r"^\.{4,}[”\"]?$")
_CONTEM_PONTILHADO = re.compile(r"\.{20,}")
_INICIO_DE_ANEXO = re.compile(r"^ANEXO\b")
# A linha anterior terminou uma frase: ponto, ponto e vírgula, dois-pontos,
# vírgula, fecha parênteses ("(NR)"), fecha aspas ou "; e" / "; ou".
_FIM_DE_FRASE = re.compile(r"(?:[.;:,)”]|[;,]\s*(?:e|ou))\s*$")
_PONTO_DO_TITULO = re.compile(r"[ \t]*\.")
# Hífen no fim da linha seguido de minúscula: palavra composta partida na
# quebra ("pré-\nfabricado"); a junção é sem espaço.
_HIFEN_DE_QUEBRA = re.compile(r"(?<=\w)-\s+(?=[a-zà-ÿ])")
_TERMINA_EM_HIFEN = re.compile(r"\w-$")
_COMECA_EM_MINUSCULA = re.compile(r"[a-zà-ÿ]")


class ErroNormalizacao(Exception):
    """O PDF normalizado não pôde ser gerado ou não passou na conferência."""


class Estilo(Enum):
    """Descreva o layout aprovado para cada tipo de bloco do PDF normalizado."""
    TITULO = "título"  # centralizado
    EMENTA = "ementa"  # bloco da metade direita, justificado
    CORPO = "corpo"  # justificado, sem recuo
    DISPOSITIVO = "dispositivo"  # justificado, recuo na primeira linha
    CITACAO = "citação"  # recuado dos dois lados, justificado
    ASSINATURA = "assinatura"  # centralizado
    ANEXO_TITULO = "anexo"  # centralizado
    ANEXO_LINHA = "linha de anexo"  # à esquerda, linha a linha
    NOME_ASSINANTE = "nome de quem assina"  # centralizado (no edital, em negrito)


@dataclass(frozen=True)
class Layout:
    """Medidas e fontes do PDF normalizado de uma espécie (`Especie.layout`)."""
    formato: str
    margem_esquerda: float
    margem_direita: float
    margem_superior: float
    margem_inferior: float
    fonte: str
    tamanho: float
    fator_linha: float
    linha_entre_blocos: bool  # uma linha em branco entre os blocos (os "colados" não)
    fonte_negrito: str | None = None
    negrito: frozenset[Estilo] = frozenset()


LAYOUT_DECRETO = Layout(
    formato="A4", margem_esquerda=_MARGEM_ESQUERDA, margem_direita=_MARGEM_DIREITA,
    margem_superior=_MARGEM_SUPERIOR, margem_inferior=_MARGEM_INFERIOR,
    fonte=FONTE_TEXTO, tamanho=_TAMANHO_FONTE, fator_linha=_FATOR_LINHA, linha_entre_blocos=True,
)
LAYOUT_EDITAL = Layout(
    formato="Letter", margem_esquerda=20.0, margem_direita=20.0, margem_superior=40.0, margem_inferior=40.0,
    fonte=FONTE_EDITAL, tamanho=9.5, fator_linha=11.8 / 9.5, linha_entre_blocos=False,
    fonte_negrito=FONTE_EDITAL_NEGRITO, negrito=frozenset({Estilo.TITULO, Estilo.NOME_ASSINANTE}),
)
LAYOUTS = {"decreto": LAYOUT_DECRETO, "edital": LAYOUT_EDITAL}
# Errata de decreto (exemplo da base: "Decreto 58509 Errata.pdf", Word): o layout do decreto, com
# o título do decreto e o "ERRATA" em negrito, como no exemplo.
LAYOUT_ERRATA_DE_DECRETO = Layout(
    formato="A4", margem_esquerda=_MARGEM_ESQUERDA, margem_direita=_MARGEM_DIREITA,
    margem_superior=_MARGEM_SUPERIOR, margem_inferior=_MARGEM_INFERIOR,
    fonte=FONTE_TEXTO, tamanho=_TAMANHO_FONTE, fator_linha=_FATOR_LINHA, linha_entre_blocos=True,
    fonte_negrito=FONTE_TEXTO_NEGRITO, negrito=frozenset({Estilo.TITULO}),
)


@dataclass(frozen=True)
class Bloco:
    """Represente texto e estilo de um bloco que será desenhado no PDF."""
    estilo: Estilo
    texto: str  # "\n" = quebra de linha obrigatória
    colado: bool = False  # sem linha em branco antes (assinaturas seguidas)


@dataclass(frozen=True)
class Documento:
    """Agrupe blocos normalizados e avisos gerados durante a reconstrução."""
    blocos: tuple[Bloco, ...]
    avisos: tuple[str, ...] = field(default=())


# ----------------------------------------------------------------------------
# Estrutura do texto
# ----------------------------------------------------------------------------


def _juntar(linhas: list[str]) -> str:
    """Junta as linhas de um parágrafo. Linha do pontilhado fica em linha própria;
    hífen de quebra ("pré-" + "fabricado") é junto, sem espaço."""
    texto = ""
    for linha in linhas:
        if not texto:
            texto = linha
        elif _PONTILHADO.match(linha) or _PONTILHADO.match(texto.rsplit("\n", 1)[-1]):
            texto += "\n" + linha
        elif _TERMINA_EM_HIFEN.search(texto) and _COMECA_EM_MINUSCULA.match(linha):
            texto += linha
        else:
            texto += " " + linha
    return texto


def _paragrafos(linhas: list[str], especie: Especie, avisos: list[str]) -> list[Bloco]:
    com_recuo, sem_recuo = especie.inicios_com_recuo, especie.inicios_sem_recuo

    def inicio(linha: str) -> Estilo | None:
        if sem_recuo and sem_recuo.match(linha):
            return Estilo.CORPO
        if com_recuo and com_recuo.match(linha):
            return Estilo.DISPOSITIVO
        if linha.startswith(_ABERTURA_DE_CITACAO):
            return Estilo.CITACAO
        return None

    blocos: list[Bloco] = []
    atual: list[str] = []
    estilo = Estilo.CORPO
    em_citacao = False
    anterior = ""

    def fechar() -> None:
        if atual:
            blocos.append(Bloco(estilo, _juntar(atual)))
            atual.clear()

    for bruta in linhas:
        linha = " ".join(bruta.split())
        if not linha:
            continue
        novo_estilo = inicio(linha) if _FIM_DE_FRASE.search(anterior) or not atual else None
        if not atual or novo_estilo is not None:
            fechar()
            estilo = novo_estilo or Estilo.CORPO
            if linha.startswith(_ABERTURA_DE_CITACAO):
                estilo = Estilo.CITACAO
                em_citacao = True
            elif em_citacao:
                estilo = Estilo.CITACAO
        atual.append(linha)
        if em_citacao and _FECHA_CITACAO.search(linha):
            em_citacao = False
        anterior = linha
    fechar()
    if em_citacao:
        avisos.append("trecho citado sem aspas de fechamento; o resto do ato saiu como citação")
    return blocos


def _assinaturas_e_anexos(texto: str, especie: Especie) -> list[Bloco]:
    """Linhas depois do fecho: assinaturas (centralizadas) e, se houver, anexos."""
    blocos: list[Bloco] = []
    em_anexo = False
    anterior_foi_cargo = False
    for bruta in texto.split("\n"):
        linha = " ".join(bruta.split())
        if not linha:
            continue
        if _INICIO_DE_ANEXO.match(linha):
            em_anexo = True
            blocos.append(Bloco(Estilo.ANEXO_TITULO, linha))
            anterior_foi_cargo = False
            continue
        if em_anexo:
            blocos.append(Bloco(Estilo.ANEXO_LINHA, linha, colado=True))
            continue
        blocos.append(Bloco(Estilo.ASSINATURA, linha, colado=bool(blocos) and not anterior_foi_cargo))
        anterior_foi_cargo = bool(especie.cargo_assinante and especie.cargo_assinante.match(linha))
    return blocos


def _regex_no_inicio_da_linha(padrao: re.Pattern[str]) -> re.Pattern[str]:
    return re.compile(rf"(?m)^[ \t]*(?:{padrao.pattern})", padrao.flags)


# Linha "cheia" do edital: a partir desta fração da maior linha do ato, a linha seguinte
# continua o mesmo parágrafo.
_LINHA_CHEIA = 0.8
_MAX_LINHAS_DO_TITULO = 2  # linhas em maiúsculas logo abaixo do cabeçalho ("CREDENCIAMENTO ...")


def _e_titulo(linha: str) -> bool:
    return any(c.isalpha() for c in linha) and not any(c.islower() for c in linha)


def _paragrafos_por_largura(linhas: list[str], inicio: re.Pattern[str] | None = None) -> list[Bloco]:
    """Parágrafos do edital: a linha continua o parágrafo se a anterior está cheia; a linha
    curta (fim de parágrafo, célula de tabela) fica como está. A linha que casa com `inicio`
    sempre abre parágrafo (na errata: "Onde se lê", "Leia-se")."""
    limpas = [" ".join(l.split()) for l in linhas if l.strip()]
    if not limpas:
        return []
    cheia = _LINHA_CHEIA * max(len(l) for l in limpas)
    blocos: list[Bloco] = []
    atual: list[str] = []
    for linha in limpas:
        if atual and (len(atual[-1]) < cheia or (inicio is not None and inicio.match(linha))):
            blocos.append(Bloco(Estilo.CORPO, _juntar(atual)))
            atual = []
        atual.append(linha)
    blocos.append(Bloco(Estilo.CORPO, _juntar(atual)))
    return blocos


def _estruturar_edital(texto: str, especie: Especie) -> Documento:
    avisos: list[str] = []
    blocos: list[Bloco] = []
    cabecalho = especie.cabecalho.search(texto)
    if not cabecalho and especie.cabecalhos_em_linhas:
        cabecalho = next(iter(especie.cabecalhos_em_linhas(texto)), None)
    if not cabecalho:
        raise ErroNormalizacao(f"cabeçalho de {especie.nome} não encontrado no texto")
    inicio_da_linha = texto.rfind("\n", 0, cabecalho.start()) + 1
    antes = texto[:inicio_da_linha]
    if antes.strip():
        avisos.append("havia texto antes do cabeçalho; foi mantido antes do título")
        blocos.extend(_paragrafos_por_largura(antes.split("\n")))

    # Título: as linhas do cabeçalho e as linhas em maiúsculas logo abaixo, uma a uma.
    fim_cabecalho = texto.find("\n", cabecalho.end())
    fim_cabecalho = len(texto) if fim_cabecalho == -1 else fim_cabecalho
    titulo = [" ".join(l.split()) for l in texto[inicio_da_linha:fim_cabecalho].split("\n") if l.strip()]
    linhas = [l for l in texto[fim_cabecalho:].split("\n") if l.strip()]
    for _ in range(_MAX_LINHAS_DO_TITULO):
        if not linhas or not _e_titulo(linhas[0]) or (especie.fecho and especie.fecho.match(linhas[0])):
            break
        titulo.append(" ".join(linhas.pop(0).split()))
    blocos.extend(Bloco(Estilo.TITULO, linha) for linha in titulo)
    blocos.extend(_corpo_e_assinatura_do_edital("\n".join(linhas), especie, avisos))
    return Documento(tuple(blocos), tuple(avisos))


def _corpo_e_assinatura_do_edital(
    resto: str, especie: Especie, avisos: list[str], inicio: re.Pattern[str] | None = None
) -> list[Bloco]:
    """Corpo (parágrafos pela largura) e, depois do fecho "Recife, <data>.", o nome e o cargo."""
    fecho = especie.fecho.search(resto) if especie.fecho else None
    if not fecho:
        avisos.append("fecho não encontrado; a assinatura não foi centralizada")
        return _paragrafos_por_largura(resto.split("\n"), inicio)
    blocos = _paragrafos_por_largura(resto[: fecho.start()].split("\n"), inicio)
    blocos.append(Bloco(Estilo.ASSINATURA, " ".join(fecho.group(0).split())))
    final = [" ".join(l.split()) for l in resto[fecho.end() :].split("\n") if l.strip()]
    for indice, linha in enumerate(final):
        seguinte = final[indice + 1] if indice + 1 < len(final) else ""
        e_nome = bool(especie.cargo_assinante and especie.cargo_assinante.match(seguinte))
        blocos.append(Bloco(Estilo.NOME_ASSINANTE if e_nome else Estilo.ASSINATURA, linha))
    return blocos


def estruturar(texto_bruto: str, especie: Especie) -> Documento:
    """Divide o texto do ato em blocos de layout. Só mexe em espaços em branco."""
    texto = unicodedata.normalize("NFC", limpar_ligaduras(texto_bruto)).replace("\r", "")
    if especie.layout == "edital":
        return _estruturar_edital(texto, especie)
    avisos: list[str] = []
    blocos: list[Bloco] = []

    cabecalho = especie.cabecalho.search(texto)
    if not cabecalho:
        raise ErroNormalizacao(f"cabeçalho de {especie.nome} não encontrado no texto")
    antes = texto[: cabecalho.start()]
    if antes.strip():
        avisos.append("havia texto antes do cabeçalho; foi mantido antes do título")
        blocos.extend(_paragrafos(antes.split("\n"), especie, avisos))

    # Título: o cabeçalho e o ponto final que o fecha na mesma linha ("... DE 2026.").
    ponto = _PONTO_DO_TITULO.match(texto, cabecalho.end())
    fim_titulo = ponto.end() if ponto else cabecalho.end()
    blocos.append(Bloco(Estilo.TITULO, " ".join(texto[cabecalho.start() : fim_titulo].split())))
    resto = texto[fim_titulo:]

    # Ementa: até a abertura do corpo ("A GOVERNADORA...").
    abertura = _regex_no_inicio_da_linha(especie.abertura_do_corpo).search(resto) if especie.abertura_do_corpo else None
    if abertura:
        ementa = " ".join(_juntar([" ".join(l.split()) for l in resto[: abertura.start()].split("\n") if l.strip()]).split())
        if ementa:
            blocos.append(Bloco(Estilo.EMENTA, ementa))
        resto = resto[abertura.start() :]
    else:
        avisos.append("abertura do corpo não encontrada; o ato saiu sem o bloco da ementa")

    # Fecho: o que vem depois são assinaturas (e anexos).
    fecho = especie.fecho.search(resto) if especie.fecho else None
    if fecho:
        corpo, final = resto[: fecho.end()], resto[fecho.end() :]
    else:
        corpo, final = resto, ""
        avisos.append("fecho não encontrado; assinaturas não foram centralizadas")

    blocos.extend(_paragrafos(corpo.split("\n"), especie, avisos))
    blocos.extend(_assinaturas_e_anexos(final, especie))
    if any(b.estilo is Estilo.ANEXO_TITULO for b in blocos):
        avisos.append("o ato tem anexo; as linhas foram mantidas como estão, confira o resultado")
    return Documento(tuple(blocos), tuple(avisos))


# ----------------------------------------------------------------------------
# Geração do PDF
# ----------------------------------------------------------------------------


def _montar_pdf(
    documento: Documento, titulo: str, pasta_fontes: Path, medidas: Layout = LAYOUT_DECRETO
) -> FPDF:
    for nome in filter(None, (medidas.fonte, medidas.fonte_negrito)):
        if not (pasta_fontes / nome).is_file():
            raise ErroNormalizacao(
                f"fonte não encontrada: {pasta_fontes / nome}. A pasta 'fontes/' do projeto precisa conter {nome}."
            )
    pdf = FPDF(unit="pt", format=medidas.formato)
    pdf.set_margins(medidas.margem_esquerda, medidas.margem_superior, medidas.margem_direita)
    pdf.c_margin = 0  # sem folga interna: o texto começa e termina nas margens, como no Word
    pdf.set_auto_page_break(True, medidas.margem_inferior)
    pdf.add_font("Texto", "", str(pasta_fontes / medidas.fonte))
    if medidas.fonte_negrito:
        pdf.add_font("Texto", "B", str(pasta_fontes / medidas.fonte_negrito))
    pdf.set_font("Texto", "", medidas.tamanho)
    pdf.set_title(titulo)
    pdf.set_lang("pt-BR")
    pdf.add_page()
    altura = medidas.tamanho * medidas.fator_linha

    # (alinhamento, margem esquerda extra, margem direita extra, recuo da 1ª linha)
    layout = {
        Estilo.TITULO: ("C", 0.0, 0.0, 0.0),
        Estilo.EMENTA: ("J", _RECUO_EMENTA, 0.0, 0.0),
        Estilo.CORPO: ("J", 0.0, 0.0, 0.0),
        Estilo.DISPOSITIVO: ("J", 0.0, 0.0, _RECUO_PRIMEIRA_LINHA),
        Estilo.CITACAO: ("J", _RECUO_CITACAO, _RECUO_CITACAO, 0.0),
        Estilo.ASSINATURA: ("C", 0.0, 0.0, 0.0),
        Estilo.ANEXO_TITULO: ("C", 0.0, 0.0, 0.0),
        Estilo.ANEXO_LINHA: ("L", 0.0, 0.0, 0.0),
        Estilo.NOME_ASSINANTE: ("C", 0.0, 0.0, 0.0),
    }
    for posicao, bloco in enumerate(documento.blocos):
        if posicao and not bloco.colado and medidas.linha_entre_blocos:
            pdf.ln(altura)
        pdf.set_font("Texto", "B" if bloco.estilo in medidas.negrito else "", medidas.tamanho)
        alinhamento, esquerda, direita, recuo = layout[bloco.estilo]
        pdf.set_x(pdf.l_margin)
        largura = pdf.w - pdf.l_margin - pdf.r_margin - esquerda - direita
        with pdf.text_columns(
            text_align=alinhamento,
            line_height=medidas.fator_linha,
            l_margin=pdf.l_margin + esquerda,
            r_margin=pdf.r_margin + direita,
        ) as colunas:
            # Cada linha obrigatória ("\n", só existe com pontilhado) é um
            # parágrafo próprio, para ajustar o corpo da fonte à largura.
            for numero, segmento in enumerate(bloco.texto.split("\n")):
                pdf.set_font_size(_corpo_que_cabe(pdf, segmento, largura, medidas.tamanho))
                with colunas.paragraph(first_line_indent=recuo if numero == 0 else 0) as paragrafo:
                    paragrafo.write(segmento)
                pdf.set_font_size(medidas.tamanho)
    return pdf


def _corpo_que_cabe(pdf: FPDF, segmento: str, largura: float, tamanho: float = _TAMANHO_FONTE) -> float:
    """Corpo da fonte para uma linha de pontos caber inteira na largura (nos
    modelos, ela vai de margem a margem). Texto comum mantém o corpo normal e
    quebra em linhas."""
    if not _CONTEM_PONTILHADO.search(segmento):
        return tamanho
    pdf.set_font_size(tamanho)
    necessaria = pdf.get_string_width(segmento)
    if necessaria <= largura * 0.995:
        return tamanho
    return round(tamanho * largura * 0.99 / necessaria, 2)


def _para_conferencia(texto: str) -> str:
    return normalizar_espacos(_HIFEN_DE_QUEBRA.sub("-", limpar_ligaduras(texto)))


def _conferir(parcial: Path, esperado: str, ident: Identificacao) -> None:
    leitura = ler_pdf(parcial)
    if leitura.status is not StatusLeitura.OK:
        raise ErroNormalizacao(
            f"PDF gerado não pôde ser relido ({leitura.status.value}): {leitura.detalhe}"
        )
    nova = identificar(leitura.texto, (ident.especie,))
    if nova.status is not StatusIdentificacao.IDENTIFICADO or nova.numero != ident.numero:
        raise ErroNormalizacao(
            f"PDF gerado foi identificado como {nova.numero!r} ({nova.status.value}), "
            f"esperado {ident.numero!r}"
        )
    if (nova.tipo and nova.tipo.nome) != (ident.tipo and ident.tipo.nome):
        raise ErroNormalizacao("o tipo do ato mudou no PDF gerado")
    if _para_conferencia(leitura.texto) != esperado:
        raise ErroNormalizacao(
            "o texto do PDF gerado difere do texto do ato (caractere sem glifo na fonte?)"
        )


def _remover(caminho: Path) -> None:
    try:
        caminho.unlink(missing_ok=True)
    except PermissionError:  # Windows: identificador do PyMuPDF ainda aberto
        gc.collect()
        try:
            caminho.unlink(missing_ok=True)
        except OSError:
            pass


def _gerar(
    texto: str, ident: Identificacao, destino: Path, pasta_fontes: Path
) -> Documento:
    especie = ident.especie
    documento = estruturar(texto, especie)
    esperado = _para_conferencia(texto)
    parcial = destino.with_name(destino.name + ".part")
    destino.parent.mkdir(parents=True, exist_ok=True)
    try:
        medidas = LAYOUTS[especie.layout]
        _montar_pdf(documento, f"{especie.nome} {ident.numero}", pasta_fontes, medidas).output(str(parcial))
        _conferir(parcial, esperado, ident)
        parcial.replace(destino)
    except ErroNormalizacao:
        _remover(parcial)
        raise
    except Exception as erro:
        _remover(parcial)
        raise ErroNormalizacao(f"{type(erro).__name__}: {erro}") from erro
    return documento


def gerar_pdf_normalizado(
    original: Path,
    ident: Identificacao,
    pasta_saida: Path,
    simular: bool = False,
    pasta_fontes: Path = PASTA_FONTES,
    nome_saida: str | None = None,
) -> Path:
    """Gera o PDF normalizado do ato em `pasta_saida` e devolve o caminho.

    `nome_saida`: nome do arquivo gerado (padrão: o nome da espécie e do número; numa
    republicação, 'Decreto N (republicação).pdf').

    Um arquivo anterior com o mesmo nome em `pasta_saida` (sobra de uma
    execução em que a etapa 5 não terminou) é substituído: é cópia derivada,
    não a base da DBF. Em `simular`, o PDF é gerado e conferido em uma pasta
    temporária que é apagada em seguida, e `pasta_saida` não é tocada.
    """
    if ident.status is not StatusIdentificacao.IDENTIFICADO or ident.especie is None:
        raise ErroNormalizacao("ato não identificado; nada a normalizar")
    leitura = ler_pdf(original)
    if leitura.status is not StatusLeitura.OK:
        raise ErroNormalizacao(
            f"{original.name} não pôde ser lido ({leitura.status.value}): {leitura.detalhe}"
        )
    nome = nome_saida or ident.nome_padrao
    destino = pasta_saida / nome
    if simular:
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            documento = _gerar(leitura.texto, ident, Path(pasta_temporaria) / nome, pasta_fontes)
    else:
        documento = _gerar(leitura.texto, ident, destino, pasta_fontes)
    for aviso in documento.avisos:
        saida.aviso(log, "normalização de %s: %s", nome, aviso)
    return destino

# ----------------------------------------------------------------------------
# Errata (fase 5, 01/12/2026)
# ----------------------------------------------------------------------------
# Formatos da base (exemplos enviados pela responsável pelo projeto):
#   - errata de EDITAL ("Edital 064-2025 Errata.pdf"): só a errata, no layout do edital: "ERRATA"
#     em negrito e centralizado, o texto e, depois do "Recife, <data>.", o nome e o cargo;
#   - errata de DECRETO ("Decreto 58509 Errata.pdf"): o decreto da base inteiro, com "(Vide errata
#     no final do texto.)" logo abaixo do título e, no fim, "ERRATA", "(Publicada no Diário Oficial
#     de 14 de maio de 2025, pág. 10, coluna 2.)" e o texto da errata, em parágrafos. O decreto
#     original continua na base; este é um arquivo novo.

NOTA_VIDE_ERRATA = "(Vide errata no final do texto.)"
_MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
# Parágrafo novo no texto da errata de decreto: "Onde se lê:", "Leia-se:" e o trecho citado, que
# abre com aspas; ou depois de uma linha que termina em dois-pontos.
_INICIO_NA_ERRATA = re.compile(r"(?:Onde\s+se\s+l[êe]|ONDE\s+SE\s+L[ÊE]|Leia-se|LEIA-SE|[“\"])")


def nota_da_publicacao(data: date, pagina: int, coluna: int) -> str:
    """'(Publicada no Diário Oficial de 14 de maio de 2025, pág. 10, coluna 2.)'."""
    return f"(Publicada no Diário Oficial de {data.day} de {_MESES[data.month - 1]} de {data.year}, pág. {pagina}, coluna {coluna}.)"


def _paragrafos_da_errata(linhas: list[str]) -> list[Bloco]:
    blocos: list[Bloco] = []
    atual: list[str] = []
    for bruta in linhas:
        linha = " ".join(bruta.split())
        if not linha:
            continue
        if atual and (_INICIO_NA_ERRATA.match(linha) or atual[-1].endswith(":")):
            blocos.append(Bloco(Estilo.CORPO, _juntar(atual)))
            atual = []
        atual.append(linha)
    if atual:
        blocos.append(Bloco(Estilo.CORPO, _juntar(atual)))
    return blocos


def estruturar_errata(
    texto_errata: str,
    especie: Especie,
    nota: str,
    texto_do_original: str | None = None,
    so_a_errata: bool = False,
) -> Documento:
    """Blocos do arquivo da errata. `texto_errata` começa pela linha "ERRATA"; `nota` é a da
    publicação (`nota_da_publicacao`); `texto_do_original` (só no decreto) é o texto do decreto
    da base, que abre o arquivo. `so_a_errata` (decreto cujo original na base é imagem): só os
    blocos da errata, que vão depois das páginas do original (`gerar_pdf_da_errata`)."""
    texto = unicodedata.normalize("NFC", limpar_ligaduras(texto_errata)).replace("\r", "")
    linhas = [l for l in texto.split("\n") if l.strip()]
    if not linhas:
        raise ErroNormalizacao("errata sem texto")
    titulo, resto = " ".join(linhas[0].split()), linhas[1:]
    avisos: list[str] = []
    if especie.layout == "edital":
        corpo = _corpo_e_assinatura_do_edital("\n".join(resto), especie, avisos, _INICIO_NA_ERRATA)
        blocos = [Bloco(Estilo.TITULO, titulo), *corpo]
        return Documento(tuple(blocos), tuple(avisos))
    if so_a_errata:
        blocos = [Bloco(Estilo.TITULO, titulo), Bloco(Estilo.ASSINATURA, nota), *_paragrafos_da_errata(resto)]
        return Documento(tuple(blocos), ())
    if texto_do_original is None:
        raise ErroNormalizacao(f"a errata de {especie.nome.lower()} precisa do texto do original")
    original = estruturar(texto_do_original, especie)
    blocos = list(original.blocos)
    depois_do_titulo = next(i for i, b in enumerate(blocos) if b.estilo is Estilo.TITULO) + 1
    blocos.insert(depois_do_titulo, Bloco(Estilo.CORPO, NOTA_VIDE_ERRATA))
    blocos += [Bloco(Estilo.TITULO, titulo), Bloco(Estilo.ASSINATURA, nota), *_paragrafos_da_errata(resto)]
    return Documento(tuple(blocos), original.avisos)


def _antes_das_paginas_da_errata(original: Path, errata: Path, esperado: str) -> None:
    """Põe as páginas de `original` antes das de `errata` (no próprio arquivo `errata`) e confere
    que as páginas finais trazem o texto esperado da errata."""
    with pymupdf.open(original) as doc_original, pymupdf.open(errata) as doc_errata:
        n_original, n_errata = doc_original.page_count, doc_errata.page_count
        if n_original == 0:
            raise ErroNormalizacao(f"{original.name} sem páginas")
        juntado = pymupdf.open()
        juntado.insert_pdf(doc_original)
        juntado.insert_pdf(doc_errata)
        juntado.set_metadata(doc_errata.metadata)
        dados = juntado.tobytes(garbage=3, deflate=True)
        juntado.close()
    errata.write_bytes(dados)
    with pymupdf.open(errata) as relido:
        if relido.page_count != n_original + n_errata:
            raise ErroNormalizacao("o PDF da errata juntado com o original não tem todas as páginas")
        final = "\n".join(relido[i].get_text("text") for i in range(n_original, relido.page_count))
    if _para_conferencia(final) != esperado:
        raise ErroNormalizacao("as páginas da errata juntadas ao original não trazem o texto esperado")


def gerar_pdf_da_errata(
    texto_errata: str,
    especie: Especie,
    pasta_saida: Path,
    nome: str,
    nota: str,
    texto_do_original: str | None = None,
    simular: bool = False,
    pasta_fontes: Path = PASTA_FONTES,
    original_em_imagem: Path | None = None,
) -> Path:
    """Gera o PDF da errata em `pasta_saida / nome` e confere o texto relido (o mesmo dos blocos,
    só com outros espaços). Em `simular`, gera numa pasta temporária que é apagada.

    `original_em_imagem` (decreto cujo PDF da base é imagem, sem texto para reescrever): o arquivo
    é a cópia das páginas desse PDF seguida das páginas da errata (título, nota e texto), sem a
    nota "vide errata" depois do título do original (decisão de 09/12/2026)."""
    so_a_errata = original_em_imagem is not None
    documento = estruturar_errata(texto_errata, especie, nota, texto_do_original, so_a_errata)
    medidas = LAYOUT_EDITAL if especie.layout == "edital" else LAYOUT_ERRATA_DE_DECRETO
    esperado = _para_conferencia("\n".join(b.texto for b in documento.blocos))

    def gerar(destino: Path) -> Path:
        parcial = destino.with_name(destino.name + ".part")
        destino.parent.mkdir(parents=True, exist_ok=True)
        try:
            _montar_pdf(documento, nome.rpartition(".")[0], pasta_fontes, medidas).output(str(parcial))
            relido = ler_pdf(parcial)
            if relido.status is not StatusLeitura.OK or _para_conferencia(relido.texto) != esperado:
                raise ErroNormalizacao("o texto do PDF da errata difere do esperado (caractere sem glifo na fonte?)")
            if original_em_imagem is not None:
                _antes_das_paginas_da_errata(original_em_imagem, parcial, esperado)
            parcial.replace(destino)
        except ErroNormalizacao:
            _remover(parcial)
            raise
        except Exception as erro:
            _remover(parcial)
            raise ErroNormalizacao(f"{type(erro).__name__}: {erro}") from erro
        return destino

    if simular:
        with tempfile.TemporaryDirectory() as pasta_temporaria:
            gerar(Path(pasta_temporaria) / nome)
        destino = pasta_saida / nome
    else:
        destino = gerar(pasta_saida / nome)
    for aviso in documento.avisos:
        log.warning("%s | AVISO (normalização): %s", nome, aviso)
    return destino
