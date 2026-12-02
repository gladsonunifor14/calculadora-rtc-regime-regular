"""Apuração determinística dos créditos de IBS/CBS das compras de um período.

Lê as NF-e/NFC-e de compra da empresa e separa, item a item, o IBS e a CBS destacados em:

- creditável: entra no crédito do período;
- vedado: destacado, mas sem direito a crédito (tabela oficial da cClassTrib, uso ou consumo pessoal,
  combustível monofásico para revenda) ou sem grupo IBSCBS;
- em revisão: precisa de conferência antes de entrar no crédito (fornecedor do Simples Nacional,
  monofásico fora da revenda, destinação indefinida, item com erro na auditoria da nota, cClassTrib fora
  da tabela).

Regras, nesta ordem, para cada item:

1. sem grupo IBSCBS: nada a creditar;
2. cClassTrib sem os indicadores ``indicaApropriacaoCreditoAdquirenteCbs/Ibs`` na tabela oficial da data
   da nota: o tributo correspondente não gera crédito;
3. destinação ``uso_consumo_pessoal``: vedado (LC 214/2025, art. 47, que remete ao art. 57);
4. CST 620 (tributação monofásica de combustíveis) com destinação ``revenda``: vedado (art. 180); com
   outra destinação, em revisão, porque o valor monofásico (gMono) não é lido aqui;
5. destinação ``indefinido`` ou emitente do Simples Nacional (CRT 1, 2 ou 4): em revisão;
6. item com erro na auditoria da nota (quando pedida): em revisão;
7. caso contrário: creditável pelo vIBS e pelo vCBS destacados.

Notas emitidas para outro CNPJ (raiz diferente), fora do período pedido, repetidas ou anteriores a 2026
ficam de fora e aparecem em ``notasDesconsideradas``.

O total creditável sai no formato ``creditosCompras {ibs, cbs}`` aceito pelo comparador de regimes.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .auditoria import ErroAuditoria, auditar, extrair, ler_xml
from .client import CalculadoraError, RtcClient

Destino = Literal["insumo", "revenda", "ativo_imobilizado", "uso_consumo", "uso_consumo_pessoal", "indefinido"]
Situacao = Literal["creditavel", "vedado", "revisar", "parcial"]

ZERO = Decimal("0")
CST_MONOFASICO = "620"
CRT_SIMPLES = {"1", "2", "4"}

RESSALVAS = [
    "O crédito de IBS/CBS só pode ser apropriado depois que o débito do fornecedor for extinto (pagamento, "
    "split payment ou recolhimento pelo adquirente), conforme o art. 47 da LC 214/2025. A apuração considera os "
    "valores destacados; confira a extinção na apuração assistida antes de usar o crédito.",
    "Bens que pereceram, se deterioraram ou foram furtados, roubados ou extraviados exigem estorno do crédito "
    "(art. 47, § 6º); isso não aparece na nota e não é tratado aqui.",
    "Crédito presumido do adquirente, crédito de ativo imobilizado em parcelas e ajustes por devolução ou "
    "cancelamento não são calculados.",
    "A apuração é centralizada no CNPJ raiz: notas para qualquer estabelecimento da empresa entram no cálculo.",
]
RESSALVA_2026 = (
    "Há notas de 2026, ano de teste do IBS/CBS (CBS 0,9% e IBS 0,1%). Nesse ano os valores destacados são, em regra, "
    "dispensados de recolhimento para quem cumpre as obrigações acessórias, e o crédito apurado é informativo."
)


class Destinacao(BaseModel):
    """Destinação das mercadorias compradas. A mais específica vale: chave+item, depois chave, depois geral."""

    chave: str | None = Field(None, pattern=r"^\d{44}$", description="Chave da nota; vazio vale para todas")
    item: int | None = Field(None, ge=1, description="nItem; exige chave")
    destinacao: Destino
    justificativa: str | None = None


class ErroApuracao(Exception):
    """A apuração não pôde ser feita; a mensagem explica o motivo."""


def _dec(v: str | None) -> Decimal:
    try:
        return Decimal(v) if v else ZERO
    except ArithmeticError:
        return ZERO


def _txt(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.01")))


def _digitos(v: str | None) -> str:
    return re.sub(r"\D", "", v or "")


def mesma_empresa(cnpj_empresa: str, documento: str | None) -> bool:
    """CNPJ: compara a raiz (8 dígitos), porque a apuração é centralizada. CPF: compara inteiro."""
    a, b = _digitos(cnpj_empresa), _digitos(documento)
    if len(a) == 14 and len(b) == 14:
        return a[:8] == b[:8]
    return bool(a) and a == b


def _destinacao(destinacoes: list[Destinacao], chave: str | None, item: int) -> Destinacao | None:
    escolhida, peso = None, -1
    for d in destinacoes:
        if d.chave is not None and d.chave != chave:
            continue
        if d.item is not None and (d.chave is None or d.item != item):
            continue
        p = (d.chave is not None) + (d.item is not None)
        if p > peso:
            escolhida, peso = d, p
    return escolhida


def validar_entrada(cnpj: str, periodo: str | None) -> None:
    if len(_digitos(cnpj)) not in (11, 14):
        raise ErroApuracao("Informe o CNPJ (14 dígitos) ou CPF (11 dígitos) da empresa adquirente.")
    if periodo is not None and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", periodo):
        raise ErroApuracao("periodo deve estar no formato AAAA-MM.")


def ler_arquivos(caminhos: list[str]) -> list[str]:
    """Lê arquivos .xml; uma pasta entra com todos os .xml dela (sem subpastas)."""
    textos: list[str] = []
    for caminho in caminhos:
        origem = Path(caminho).expanduser()
        arquivos = sorted(origem.glob("*.xml")) if origem.is_dir() else [origem]
        if origem.is_dir() and not arquivos:
            raise ErroApuracao(f"A pasta {origem} não tem arquivos .xml.")
        for arquivo in arquivos:
            if arquivo.suffix.lower() != ".xml":
                raise ErroApuracao(f"{arquivo} não é um arquivo .xml.")
            try:
                textos.append(arquivo.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError) as exc:
                raise ErroApuracao(f"Não foi possível ler {arquivo}: {exc}") from exc
    return textos


async def _catalogo(cliente: RtcClient, data: str, cache: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if data not in cache:
        try:
            lista = (await cliente.regime_geral(
                "GET", "calculadora/dados-abertos/classificacoes-tributarias/cbs-ibs", params={"data": data}
            ))["dados"] or []
        except CalculadoraError as exc:
            raise ErroApuracao(f"Não foi possível ler a tabela de classificações de {data}: {exc}") from exc
        cache[data] = {c["codigo"]: c for c in lista}
    return cache[data]


def _classificar_item(
    item: dict[str, Any], crt: str | None, classificacao: dict[str, Any] | None, destino: Destinacao | None,
    erros_auditoria: list[str],
) -> dict[str, Any]:
    g = item["ibscbs"]
    destinacao = destino.destinacao if destino else None
    base = {
        "item": item["numero"],
        "descricao": item["descricao"],
        "ncm": item["ncm"],
        "cfop": item["cfop"],
        "destinacao": destinacao or "nao_informada",
        "justificativaDestinacao": destino.justificativa if destino else None,
    }
    if g is None:
        return {**base, "cst": None, "cClassTrib": None, "ibs": ZERO, "cbs": ZERO,
                "creditoIbs": ZERO, "creditoCbs": ZERO, "situacao": "vedado",
                "motivos": ["Item sem grupo IBSCBS: não há IBS/CBS destacado para creditar."]}

    ibs = _dec(g["vIBS"]) if g.get("vIBS") is not None else _dec(g["vIBSUF"]) + _dec(g["vIBSMun"])
    cbs = _dec(g["vCBS"])
    linha = {**base, "cst": g["CST"], "cClassTrib": g["cClassTrib"], "ibs": ibs, "cbs": cbs}
    motivos: list[str] = []
    credito = {"ibs": ibs, "cbs": cbs}
    revisar: list[str] = []

    if classificacao is None:
        revisar.append(f"cClassTrib {g['cClassTrib']} não está na tabela oficial da data da nota.")
    else:
        for tributo, campo in (("cbs", "indicaApropriacaoCreditoAdquirenteCbs"), ("ibs", "indicaApropriacaoCreditoAdquirenteIbs")):
            if not classificacao.get(campo):
                credito[tributo] = ZERO
                motivos.append(
                    f"A tabela oficial da cClassTrib {g['cClassTrib']} ({classificacao.get('descricaoTratamentoTributario')}) "
                    f"não dá crédito de {tributo.upper()} ao adquirente."
                )
        if classificacao.get("indicaCreditoPresumidoAdquirente"):
            motivos.append(f"A cClassTrib {g['cClassTrib']} prevê crédito presumido do adquirente, não calculado aqui.")

    if destinacao == "uso_consumo_pessoal":
        credito = {"ibs": ZERO, "cbs": ZERO}
        motivos.append("Uso ou consumo pessoal: crédito vedado (LC 214/2025, art. 47, que remete ao art. 57).")
    elif g["CST"] == CST_MONOFASICO:
        if destinacao == "revenda":
            credito = {"ibs": ZERO, "cbs": ZERO}
            motivos.append("Combustível com tributação monofásica adquirido para revenda: crédito vedado (LC 214/2025, art. 180).")
        else:
            revisar.append("Tributação monofásica (CST 620) fora da revenda: o crédito é do valor monofásico (gMono), "
                           "que esta apuração não lê.")
    if destinacao == "indefinido":
        revisar.append("Destinação indefinida: confirmar se o item é usado na atividade ou em uso/consumo pessoal.")
    if crt in CRT_SIMPLES and (credito["ibs"] or credito["cbs"]):
        revisar.append("Fornecedor do Simples Nacional: o crédito é o IBS/CBS pago no regime; confira os valores destacados.")
    revisar += erros_auditoria

    if revisar:
        situacao = "revisar"
        motivos += revisar
    elif credito["ibs"] == ibs and credito["cbs"] == cbs and (ibs or cbs):
        situacao = "creditavel"
    elif credito["ibs"] or credito["cbs"]:
        situacao = "parcial"
    else:
        situacao = "vedado"
        if not motivos:
            motivos.append("Sem IBS/CBS destacado.")
    if situacao == "creditavel" and not motivos:
        motivos.append("IBS/CBS destacado e cClassTrib com direito a crédito.")
    return {**linha, "creditoIbs": credito["ibs"], "creditoCbs": credito["cbs"], "situacao": situacao, "motivos": motivos}


async def apurar(
    cliente: RtcClient,
    cnpj: str,
    xmls: list[str],
    destinacoes: list[Destinacao] | None = None,
    periodo: str | None = None,
    auditar_notas: bool = False,
) -> dict[str, Any]:
    """Apura os créditos de IBS/CBS das notas de compra. ``periodo`` no formato AAAA-MM (opcional)."""
    validar_entrada(cnpj, periodo)
    if not xmls:
        raise ErroApuracao("Nenhuma nota informada.")
    destinacoes = destinacoes or []
    for d in destinacoes:
        if d.item is not None and d.chave is None:
            raise ErroApuracao("Destinação por item exige a chave da nota.")

    cache: dict[str, dict[str, Any]] = {}
    notas: list[dict[str, Any]] = []
    desconsideradas: list[dict[str, Any]] = []
    vistas: set[str] = set()
    totais = defaultdict(lambda: ZERO)
    ano_teste = False

    for indice, xml in enumerate(xmls, start=1):
        try:
            nota = extrair(ler_xml(xml))
        except ErroAuditoria as exc:
            desconsideradas.append({"nota": indice, "chave": None, "motivo": str(exc)})
            continue
        ref = {"nota": indice, "chave": nota["chave"], "numero": nota["numero"]}
        if nota["modelo"] not in ("55", "65"):
            desconsideradas.append({**ref, "motivo": f"Modelo {nota['modelo']} não suportado: só NF-e (55) e NFC-e (65)."})
            continue
        if not nota["data"] or nota["data"] < "2026-01-01":
            desconsideradas.append({**ref, "motivo": f"Nota de {nota['data']}: o IBS/CBS só existe a partir de 2026."})
            continue
        if periodo and not nota["data"].startswith(periodo):
            desconsideradas.append({**ref, "motivo": f"Nota de {nota['data']}, fora do período {periodo}."})
            continue
        if not mesma_empresa(cnpj, nota["destinatarioCnpj"]):
            desconsideradas.append({**ref, "motivo": f"Destinatário {nota['destinatarioCnpj'] or 'não informado'} não é a empresa {cnpj}."})
            continue
        if nota["chave"] and nota["chave"] in vistas:
            desconsideradas.append({**ref, "motivo": "Nota repetida (mesma chave)."})
            continue
        if nota["chave"]:
            vistas.add(nota["chave"])
        ano_teste |= nota["data"].startswith("2026")

        erros_por_item: dict[int | None, list[str]] = defaultdict(list)
        resumo_auditoria = None
        if auditar_notas:
            try:
                a = await auditar(cliente, xml)
                resumo_auditoria = {"situacao": a["situacao"], **a["resumo"]}
                for achado in a["achados"]:
                    if achado["gravidade"] == "erro":
                        erros_por_item[achado["item"]].append(f"Auditoria da nota: {achado['mensagem']}")
            except ErroAuditoria as exc:
                resumo_auditoria = {"situacao": "nao_auditavel", "motivo": str(exc)}

        catalogo = await _catalogo(cliente, nota["data"], cache)
        itens = []
        for item in nota["itens"]:
            g = item["ibscbs"]
            linha = _classificar_item(
                item, nota["crt"], catalogo.get(g["cClassTrib"]) if g else None,
                _destinacao(destinacoes, nota["chave"], item["numero"]),
                erros_por_item.get(item["numero"], []) + erros_por_item.get(None, []),
            )
            itens.append(linha)
            for t in ("ibs", "cbs"):
                destacado, credito = linha[t], linha[f"credito{t.capitalize()}"]
                totais[f"destacado_{t}"] += destacado
                if linha["situacao"] == "revisar":
                    totais[f"revisar_{t}"] += destacado
                else:
                    totais[f"credito_{t}"] += credito
                    totais[f"vedado_{t}"] += destacado - credito

        notas.append({
            "chave": nota["chave"],
            "numero": nota["numero"],
            "data": nota["data"],
            "emitente": {"cnpj": nota["emitenteCnpj"], "nome": nota["emitenteNome"], "crt": nota["crt"],
                         "simplesNacional": nota["crt"] in CRT_SIMPLES},
            "auditoria": resumo_auditoria,
            "itens": [{**i, **{k: _txt(i[k]) for k in ("ibs", "cbs", "creditoIbs", "creditoCbs")}} for i in itens],
        })

    def bloco(prefixo: str) -> dict[str, str]:
        return {"ibs": _txt(totais[f"{prefixo}_ibs"]), "cbs": _txt(totais[f"{prefixo}_cbs"]),
                "total": _txt(totais[f"{prefixo}_ibs"] + totais[f"{prefixo}_cbs"])}

    contagem = defaultdict(int)
    for n in notas:
        for i in n["itens"]:
            contagem[i["situacao"]] += 1
    premissas = []
    if any(i["destinacao"] == "nao_informada" for n in notas for i in n["itens"]):
        premissas.append("Itens sem destinação informada foram tratados como usados na atividade da empresa (não pessoal).")
    return {
        "empresa": _digitos(cnpj),
        "periodo": periodo,
        "notas": notas,
        "notasDesconsideradas": desconsideradas,
        "totais": {
            "destacado": bloco("destacado"),
            "creditavel": bloco("credito"),
            "vedado": bloco("vedado"),
            "emRevisao": bloco("revisar"),
        },
        "resumo": {"notas": len(notas), "desconsideradas": len(desconsideradas), "itens": sum(contagem.values()),
                   **{k: contagem[k] for k in ("creditavel", "parcial", "vedado", "revisar")}},
        "creditosCompras": {"ibs": float(totais["credito_ibs"]), "cbs": float(totais["credito_cbs"])},
        "premissas": premissas,
        "ressalvas": RESSALVAS + ([RESSALVA_2026] if ano_teste else []),
    }
