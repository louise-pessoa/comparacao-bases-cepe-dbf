"""Ferramenta auxiliar: junta os itens "revisar" do conferencia.csv de cada mês do acervo
digitalizado de um ano numa página HTML (com a imagem da página de cada item) e numa planilha
(para anotar o valor correto), para a revisão humana dos CNPJs e CACEPEs que o OCR não
conseguiu conferir.

Em que etapa entra: depois do download e do OCR dos meses do acervo (etapa 1 do lote histórico,
ferramentas/acervo_sdoe.py). Só lê as pastas dos meses e grava a planilha; não usa a rede, não
muda nada do OCR e não grava nada na base.

Por que existe (decisão de 18/12/2026): o OCR deixa os números que não passaram no dígito
verificador como "revisar" no conferencia.csv da pasta de cada mês, mas a linha só diz o dia e o
número da página. Para conferir, era preciso achar à mão a pasta do dia e a imagem certa, mês a
mês. Aqui, a página HTML mostra a imagem de cada item ao lado do que o OCR leu.

Recebe: a pasta do histórico (dados/historico) e o ano. Lê dados/historico/AAAA/AAAA-MM/
conferencia.csv (e acha a página em AAAA-MM/<dia>/pNNNN.jpg e o PDF do dia ao lado da pasta).
Devolve, em dados/historico/AAAA:
  - revisao_AAAA.html: um quadro por item (nº, dia, página, decreto, o que o OCR leu, as
    releituras, o motivo), com a imagem da página (clique para abrir em tamanho original) e o
    link para o PDF do dia, que é pesquisável (Ctrl+F com o número lido acha o lugar dele);
  - revisao_AAAA.csv (";" e BOM, para o Excel): uma linha por item, com o mesmo nº, e as colunas
    valor_correto e observacao em branco, para preencher.

Rodar de novo (com mais meses baixados) mantém o que já foi preenchido: as respostas são
levadas pela coluna id. A planilha anterior fica em revisao_AAAA.csv.bak.

O texto lido pelo OCR é dado externo: no HTML ele é escapado (não vira marcação), e na
planilha a célula que começaria com =, +, - ou @ ganha um apóstrofo na frente (senão o Excel
a executaria como fórmula). Nenhuma fórmula com nome de função vai para a planilha (o nome e o
separador mudam com o idioma do Excel).

Cuidados com o Excel:
  - números só com algarismos (CNPJ com zero à esquerda) vão como texto, sem perder o zero;
  - ao preencher valor_correto, digite com a pontuação (12.345.678/0001-90), para o Excel não
    transformar o número;
  - salve como "CSV UTF-8 (delimitado por vírgulas)" para a ferramenta ler as respostas.

Uso (da raiz do repositório):
    python -m ferramentas.revisao_do_acervo --ano 1999
"""

from __future__ import annotations

import argparse
import csv
import html
import re
import urllib.parse
import sys
from dataclasses import dataclass
from pathlib import Path

PASTA_HISTORICO = Path("dados/historico")
NOME_DA_CONFERENCIA = "conferencia.csv"  # o de ferramentas/acervo_sdoe.py
REVISAR = "revisar"  # ferramentas/acervo_ocr.py
COLUNAS = ("n", "id", "mes", "data", "pagina", "decreto", "tipo", "lido", "leituras", "motivo",
           "imagem", "pdf", "valor_correto", "observacao")
RESPOSTAS = ("valor_correto", "observacao")
_MES = re.compile(r"^\d{4}-\d{2}$")
_INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class Item:
    mes: str
    data: str
    pagina: str
    decreto: str
    tipo: str
    lido: str
    leituras: str
    motivo: str
    imagem: Path | None
    pdf: Path | None

    @property
    def id(self) -> str:
        """Identifica o item entre uma geração e a seguinte da planilha (leva as respostas)."""
        return f"{self.data}|p{self.pagina}|{self.tipo}|{self.lido}"


def itens_do_mes(pasta: Path) -> list[Item]:
    """Os itens "revisar" do conferencia.csv da pasta do mês (vazio se ele não existe)."""
    arquivo = pasta / NOME_DA_CONFERENCIA
    if not arquivo.is_file():
        return []
    with arquivo.open(encoding="utf-8-sig", newline="") as entrada:
        linhas = list(csv.DictReader(entrada, delimiter=";"))
    itens = []
    for linha in linhas:
        if (linha.get("situacao") or "").strip() != REVISAR:
            continue
        pagina = (linha.get("pagina") or "").strip()
        imagem = _imagem_da_pagina(pasta, pagina)
        pdf = imagem.parent.with_suffix(".pdf") if imagem is not None else None
        itens.append(Item(pasta.name, (linha.get("data") or "").strip(), pagina,
                          (linha.get("decreto") or "").strip(), (linha.get("tipo") or "").strip(),
                          (linha.get("lido") or "").strip(), (linha.get("leituras") or "").strip(),
                          (linha.get("motivo") or "").strip(), imagem,
                          pdf if pdf is not None and pdf.is_file() else None))
    return itens


def _imagem_da_pagina(pasta: Path, pagina: str) -> Path | None:
    """pNNNN.jpg numa das pastas de dia do mês (o número da página é corrido no mês)."""
    if not pagina.isdigit():
        return None
    return next(iter(sorted(pasta.glob(f"*/p{int(pagina):04d}.jpg"))), None)


def itens_do_ano(historico: Path, ano: int) -> list[Item]:
    pasta_do_ano = historico / f"{ano:04d}"
    meses = sorted(p for p in pasta_do_ano.glob(f"{ano:04d}-*") if p.is_dir() and _MES.match(p.name))
    return [item for mes in meses for item in itens_do_mes(mes)]


def ler_respostas(planilha: Path) -> dict[str, dict[str, str]]:
    """As respostas já preenchidas na planilha (por id). Aceita o CSV salvo pelo Excel (";" ou
    ",", UTF-8 com ou sem BOM, ou Windows-1252)."""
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
        valores = {coluna: (linha.get(coluna) or "").strip() for coluna in RESPOSTAS}
        if id_ and any(valores.values()):
            respostas[id_] = valores
    return respostas


def gravar_planilha(itens: list[Item], planilha: Path) -> tuple[int, int]:
    """Grava a planilha, levando as respostas da anterior (que fica em .bak). Devolve (itens,
    itens já respondidos)."""
    respostas = ler_respostas(planilha)
    planilha.parent.mkdir(parents=True, exist_ok=True)
    parcial = planilha.with_name(planilha.name + ".part")
    respondidos = 0
    with parcial.open("w", encoding="utf-8-sig", newline="") as saida:
        escritor = csv.writer(saida, delimiter=";")
        escritor.writerow(COLUNAS)
        for n, item in enumerate(itens, 1):
            resposta = respostas.get(item.id, {})
            respondidos += any(resposta.values())
            escritor.writerow([
                n, _texto(item.id), item.mes, _texto(item.data), item.pagina, _seguro(item.decreto),
                _seguro(item.tipo), _texto(item.lido), _seguro(item.leituras), _seguro(item.motivo),
                _seguro(str(item.imagem.resolve())) if item.imagem else "",
                _seguro(str(item.pdf.resolve())) if item.pdf else "",
                _seguro(resposta.get("valor_correto", "")), _seguro(resposta.get("observacao", "")),
            ])
    if planilha.exists():
        planilha.replace(planilha.with_name(planilha.name + ".bak"))
    parcial.replace(planilha)
    return len(itens), respondidos


def _seguro(valor: str) -> str:
    """Texto que o Excel não executa como fórmula (o OCR é dado externo)."""
    return "'" + valor if valor.startswith(_INICIO_DE_FORMULA) else valor


def _texto(valor: str) -> str:
    """Só algarismos (ou data): vai como texto, para o Excel não tirar o zero nem virar data."""
    if valor and re.fullmatch(r"[\d/|.\-p]+", valor) and '"' not in valor:
        return f'="{valor}"'
    return _seguro(valor)


def _sem_protecao(valor: str) -> str:
    valor = valor.strip()
    if valor.startswith('="') and valor.endswith('"'):
        return valor[2:-1]
    return valor[1:] if valor.startswith("'") else valor


def gravar_pagina(itens: list[Item], destino: Path, ano: int) -> None:
    """A página HTML da revisão: um quadro por item, com a imagem da página (caminho relativo à
    página, que fica na pasta do ano). Todo texto do OCR é escapado."""
    quadros = []
    for n, item in enumerate(itens, 1):
        e = html.escape
        imagem = _relativo(item.imagem, destino.parent)
        pdf = _relativo(item.pdf, destino.parent)
        figura = (f'<a href="{imagem}" target="_blank"><img src="{imagem}" loading="lazy" '
                  f'alt="página {e(item.pagina)}"></a>' if imagem else "<p class=falta>imagem da página não encontrada na pasta</p>")
        quadros.append(f"""<section id="n{n}">
<h2>nº {n} — {e(item.mes)}, dia {e(item.data)}, página {e(item.pagina)}</h2>
<dl>
<dt>Decreto</dt><dd>{e(item.decreto) or "—"}</dd>
<dt>Tipo</dt><dd>{e(item.tipo)}</dd>
<dt>O OCR leu</dt><dd class=num>{e(item.lido) or "—"}</dd>
<dt>Releituras</dt><dd class=num>{e(item.leituras) or "—"}</dd>
<dt>Motivo</dt><dd>{e(item.motivo)}</dd>
<dt>PDF do dia</dt><dd>{f'<a href="{pdf}" target="_blank">abrir (Ctrl+F com o número lido)</a>' if pdf else "—"}</dd>
</dl>
{figura}
</section>""")
    conteudo = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'">
<title>Revisão do acervo {ano}</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 1.5rem; max-width: 70rem; }}
section {{ border-top: 1px solid #ccc; padding: 1rem 0; }}
h2 {{ font-size: 1.1rem; }}
dl {{ display: grid; grid-template-columns: 9rem 1fr; gap: .2rem .8rem; }}
dt {{ font-weight: 600; }}
dd {{ margin: 0; }}
.num {{ font-family: ui-monospace, monospace; font-size: 1.05rem; }}
img {{ max-width: 100%; border: 1px solid #999; }}
.falta {{ color: #a00; }}
</style></head><body>
<h1>Revisão do acervo digitalizado — {ano}</h1>
<p>{len(itens)} item(ns) a revisar. Para cada nº, confira o número na imagem (clique para abrir em
tamanho original) e anote em <b>revisao_{ano}.csv</b>, na linha do mesmo nº: <b>valor_correto</b>
(com a pontuação, por exemplo 12.345.678/0001-90) e, se precisar, <b>observacao</b> (por exemplo,
"ilegível no carimbo").</p>
{chr(10).join(quadros)}
</body></html>
"""
    parcial = destino.with_name(destino.name + ".part")
    parcial.write_text(conteudo, encoding="utf-8")
    parcial.replace(destino)


def _relativo(caminho: Path | None, base: Path) -> str:
    """O caminho de `caminho` a partir de `base`, para usar num href/src (codificado)."""
    if caminho is None:
        return ""
    try:
        relativo = caminho.resolve().relative_to(base.resolve())
    except ValueError:
        return ""
    return html.escape(urllib.parse.quote(relativo.as_posix()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ano", type=int, required=True, help="ano do acervo (1999 a 2003)")
    parser.add_argument("--historico", type=Path, default=PASTA_HISTORICO, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1990 <= args.ano <= 2003:
        parser.error("o acervo digitalizado vai até 2003")
    itens = itens_do_ano(args.historico, args.ano)
    if not itens:
        print(f"Nenhum item a revisar nos meses de {args.ano} em {args.historico / str(args.ano)} "
              f"(sem {NOME_DA_CONFERENCIA}, ou nada para revisar).")
        return 0
    planilha = args.historico / f"{args.ano:04d}" / f"revisao_{args.ano:04d}.csv"
    pagina = planilha.with_suffix(".html")
    total, respondidos = gravar_planilha(itens, planilha)
    gravar_pagina(itens, pagina, args.ano)
    sem_imagem = sum(item.imagem is None for item in itens)
    por_mes: dict[str, int] = {}
    for item in itens:
        por_mes[item.mes] = por_mes.get(item.mes, 0) + 1
    print(f"{total} item(ns) a revisar ({respondidos} já respondido(s)).")
    print(f"Abra no navegador: {pagina}")
    print(f"Anote no Excel:    {planilha}")
    print("Por mês: " + ", ".join(f"{mes}: {n}" for mes, n in por_mes.items()))
    if sem_imagem:
        print(f"{sem_imagem} item(ns) sem a imagem da página na pasta (o link fica em branco).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
