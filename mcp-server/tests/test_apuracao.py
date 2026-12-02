"""Testes da apuração de créditos (apuracao.py, ferramenta apurar_creditos) e do agente rtc-apurador.

As regras por item são testadas sem calculadora, com itens e classificações montados à mão. Os testes
com as notas de exemplo (tests/fixtures) usam a tabela oficial de cClassTrib da calculadora.
"""

from __future__ import annotations

import json
import re
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from rtc_mcp.agente_apurador import FERRAMENTAS, Parecer, apurar_creditos, formatar, formato_resposta, para_destinacoes, verificar
from rtc_mcp.apuracao import Destinacao, ErroApuracao, _classificar_item, _destinacao, apurar, ler_arquivos, mesma_empresa
from rtc_mcp.client import RtcClient
from rtc_mcp.comparador import CreditosCompras
from test_auditoria import NFE_2026, NFE_2027, calculadora, mudar_item
from test_classificador import _parametros_servidor

EMPRESA = "22.222.222/0001-22"
CHAVE_2026 = "21250911111111000111558890000000051003360290"
CHAVE_2027 = "21250911111111000111558890000000051003360299"
NFE_2027_OUTRA = NFE_2027.replace(CHAVE_2026, CHAVE_2027)


def _itens(r: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    return {(n["chave"], i["item"]): i for n in r["notas"] for i in n["itens"]}


# ----------------------------------------------------------------------
# Regras por item (sem calculadora)
# ----------------------------------------------------------------------


def _item(cst="000", cclass="000001", ibs="1.00", cbs="9.00", com_grupo=True) -> dict[str, Any]:
    return {
        "numero": 1, "descricao": "x", "ncm": "48202000", "cfop": "5102",
        "ibscbs": {"CST": cst, "cClassTrib": cclass, "vIBS": ibs, "vIBSUF": None, "vIBSMun": None, "vCBS": cbs}
        if com_grupo else None,
    }


def _classe(cbs=True, ibs=True, presumido=False) -> dict[str, Any]:
    return {"indicaApropriacaoCreditoAdquirenteCbs": cbs, "indicaApropriacaoCreditoAdquirenteIbs": ibs,
            "indicaCreditoPresumidoAdquirente": presumido, "descricaoTratamentoTributario": "Teste"}


def _regra(item=None, crt="3", classe=None, destinacao=None, erros=None):
    destino = Destinacao(destinacao=destinacao, justificativa="motivo") if destinacao else None
    return _classificar_item(item or _item(), crt, _classe() if classe is None else classe, destino, erros or [])


def test_item_tributado_e_creditavel():
    r = _regra()
    assert (r["situacao"], r["creditoIbs"], r["creditoCbs"]) == ("creditavel", Decimal("1.00"), Decimal("9.00"))
    assert r["destinacao"] == "nao_informada"


def test_item_sem_grupo_ibscbs():
    r = _regra(_item(com_grupo=False))
    assert r["situacao"] == "vedado" and "sem grupo IBSCBS" in r["motivos"][0]


def test_tabela_oficial_sem_credito_e_credito_parcial():
    r = _regra(classe=_classe(cbs=False, ibs=False))
    assert r["situacao"] == "vedado" and r["creditoIbs"] == r["creditoCbs"] == 0
    assert any("não dá crédito de CBS" in m for m in r["motivos"])
    r = _regra(classe=_classe(cbs=False, ibs=True))
    assert (r["situacao"], r["creditoIbs"], r["creditoCbs"]) == ("parcial", Decimal("1.00"), 0)


def test_uso_e_consumo_pessoal_e_vedado():
    r = _regra(destinacao="uso_consumo_pessoal")
    assert r["situacao"] == "vedado" and any("art. 47" in m for m in r["motivos"])
    assert _regra(destinacao="uso_consumo")["situacao"] == "creditavel"


def test_monofasico_revenda_vedado_e_fora_da_revenda_em_revisao():
    r = _regra(_item(cst="620", cclass="620001"), destinacao="revenda")
    assert r["situacao"] == "vedado" and any("art. 180" in m for m in r["motivos"])
    r = _regra(_item(cst="620", cclass="620001"), destinacao="insumo")
    assert r["situacao"] == "revisar" and any("gMono" in m for m in r["motivos"])


def test_casos_em_revisao():
    assert _regra(destinacao="indefinido")["situacao"] == "revisar"
    assert _regra(crt="1")["situacao"] == "revisar"
    assert _regra(crt="1", classe=_classe(False, False))["situacao"] == "vedado"  # nada a creditar, nada a revisar
    assert _regra(classe={})["situacao"] == "vedado"  # dict vazio = indicadores ausentes
    r = _classificar_item(_item(), "3", None, None, [])
    assert r["situacao"] == "revisar" and "tabela oficial" in r["motivos"][0]
    assert _regra(erros=["Auditoria da nota: erro"])["situacao"] == "revisar"


def test_credito_presumido_e_so_mencionado():
    r = _regra(classe=_classe(presumido=True))
    assert r["situacao"] == "creditavel" and any("crédito presumido" in m for m in r["motivos"])


def test_mesma_empresa_pela_raiz_do_cnpj():
    assert mesma_empresa(EMPRESA, "22222222000203")  # filial
    assert not mesma_empresa(EMPRESA, "33333333000133")
    assert mesma_empresa("123.456.789-01", "12345678901") and not mesma_empresa("12345678901", None)


def test_destinacao_mais_especifica_vale():
    geral = Destinacao(destinacao="revenda")
    nota = Destinacao(chave=CHAVE_2026, destinacao="insumo")
    item = Destinacao(chave=CHAVE_2026, item=2, destinacao="uso_consumo")
    lista = [item, geral, nota]
    assert _destinacao(lista, CHAVE_2026, 2) is item
    assert _destinacao(lista, CHAVE_2026, 1) is nota
    assert _destinacao(lista, CHAVE_2027, 2) is geral
    assert _destinacao([], CHAVE_2026, 1) is None


async def test_entradas_invalidas():
    with pytest.raises(ErroApuracao, match="CNPJ"):
        await apurar(RtcClient(), "123", [NFE_2026])
    with pytest.raises(ErroApuracao, match="AAAA-MM"):
        await apurar(RtcClient(), EMPRESA, [NFE_2026], periodo="2026-13")
    with pytest.raises(ErroApuracao, match="Nenhuma nota"):
        await apurar(RtcClient(), EMPRESA, [])
    with pytest.raises(ErroApuracao, match="exige a chave"):
        await apurar(RtcClient(), EMPRESA, [NFE_2026], [Destinacao(item=1, destinacao="insumo")])


def test_ler_arquivos(tmp_path):
    (tmp_path / "a.xml").write_text(NFE_2026)
    (tmp_path / "b.xml").write_text(NFE_2027)
    (tmp_path / "c.txt").write_text("x")
    assert len(ler_arquivos([str(tmp_path)])) == 2
    with pytest.raises(ErroApuracao, match="não é um arquivo .xml"):
        ler_arquivos([str(tmp_path / "c.txt")])
    with pytest.raises(ErroApuracao, match="Não foi possível ler"):
        ler_arquivos([str(tmp_path / "nao_existe.xml")])
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    with pytest.raises(ErroApuracao, match="não tem arquivos"):
        ler_arquivos([str(vazia)])


# ----------------------------------------------------------------------
# Apuração com as notas de exemplo e a tabela oficial
# ----------------------------------------------------------------------


@calculadora
async def test_apuracao_da_nota_de_2026():
    r = await apurar(RtcClient(), EMPRESA, [NFE_2026])
    itens = _itens(r)
    arroz, sabonete, caderno = (itens[(CHAVE_2026, n)] for n in (1, 2, 3))
    assert arroz["situacao"] == "vedado" and any("200003" in m for m in arroz["motivos"])
    assert sabonete["situacao"] == caderno["situacao"] == "creditavel"
    assert r["totais"]["creditavel"] == {"ibs": "1.78", "cbs": "16.04", "total": "17.82"}
    assert r["totais"]["emRevisao"]["total"] == "0.00"
    assert r["creditosCompras"] == {"ibs": 1.78, "cbs": 16.04}
    assert CreditosCompras(**r["creditosCompras"]).cbs == 16.04  # entra direto no comparador
    assert any("ano de teste" in x for x in r["ressalvas"])
    assert r["premissas"] and r["resumo"] == {"notas": 1, "desconsideradas": 0, "itens": 3,
                                              "creditavel": 2, "parcial": 0, "vedado": 1, "revisar": 0}


@calculadora
async def test_notas_desconsideradas_e_periodo():
    outra_empresa = NFE_2027_OUTRA.replace("22222222000122", "33333333000133")
    antiga = NFE_2026.replace("2026-06-10T", "2025-06-10T")
    r = await apurar(RtcClient(), EMPRESA, [NFE_2026, NFE_2027_OUTRA, NFE_2026, outra_empresa, antiga, "<x/>"])
    motivos = [d["motivo"] for d in r["notasDesconsideradas"]]
    assert len(r["notas"]) == 2 and len(motivos) == 4
    assert any("repetida" in m for m in motivos) and any("não é a empresa" in m for m in motivos)
    assert any("a partir de 2026" in m for m in motivos) and any("infNFe" in m for m in motivos)
    assert r["totais"]["creditavel"]["cbs"] == "192.83"  # 16,04 + 176,79

    r = await apurar(RtcClient(), EMPRESA, [NFE_2026, NFE_2027_OUTRA], periodo="2026-06")
    assert [n["chave"] for n in r["notas"]] == [CHAVE_2026]
    assert [d["chave"] for d in r["notasDesconsideradas"]] == [CHAVE_2027]
    assert "fora do período 2026-06" in r["notasDesconsideradas"][0]["motivo"]


@calculadora
async def test_destinacao_pessoal_veda_e_indefinida_vai_para_revisao():
    destinos = [
        Destinacao(chave=CHAVE_2026, item=3, destinacao="uso_consumo_pessoal", justificativa="presente para o sócio"),
        Destinacao(chave=CHAVE_2026, item=2, destinacao="indefinido"),
    ]
    r = await apurar(RtcClient(), EMPRESA, [NFE_2026], destinos)
    itens = _itens(r)
    assert itens[(CHAVE_2026, 3)]["situacao"] == "vedado"
    assert itens[(CHAVE_2026, 3)]["justificativaDestinacao"] == "presente para o sócio"
    assert itens[(CHAVE_2026, 2)]["situacao"] == "revisar"
    assert r["totais"]["vedado"] == {"ibs": "1.49", "cbs": "13.42", "total": "14.91"}
    assert r["totais"]["emRevisao"] == {"ibs": "0.29", "cbs": "2.62", "total": "2.91"}
    assert r["totais"]["creditavel"]["total"] == "0.00"
    assert r["premissas"]  # o item 1 ficou sem destinação


@calculadora
async def test_fornecedor_do_simples_vai_para_revisao():
    assert "<CRT>3</CRT>" in NFE_2026
    r = await apurar(RtcClient(), EMPRESA, [NFE_2026.replace("<CRT>3</CRT>", "<CRT>1</CRT>")])
    assert r["notas"][0]["emitente"]["simplesNacional"] is True
    assert r["totais"]["emRevisao"]["total"] == "17.82" and r["totais"]["creditavel"]["total"] == "0.00"


@calculadora
async def test_item_com_erro_na_auditoria_vai_para_revisao():
    xml = mudar_item(NFE_2026, 3, "<vCBS>13.42</vCBS>", "<vCBS>20.00</vCBS>")
    sem = await apurar(RtcClient(), EMPRESA, [xml])
    assert _itens(sem)[(CHAVE_2026, 3)]["situacao"] == "creditavel"
    com = await apurar(RtcClient(), EMPRESA, [xml], auditar_notas=True)
    caderno = _itens(com)[(CHAVE_2026, 3)]
    assert com["notas"][0]["auditoria"]["situacao"] == "com_divergencias"
    assert caderno["situacao"] == "revisar" and any(m.startswith("Auditoria da nota") for m in caderno["motivos"])


@calculadora
async def test_ferramenta_mcp_apurar_creditos(tmp_path):
    from rtc_mcp.server import criar_servidor
    from test_server import chamar

    (tmp_path / "a.xml").write_text(NFE_2026)
    (tmp_path / "b.xml").write_text(NFE_2027_OUTRA)
    erro, corpo = await chamar(criar_servidor(), "apurar_creditos", {
        "cnpj": EMPRESA, "caminhos_xml": [str(tmp_path)],
        "destinacoes": [{"destinacao": "revenda"}],
    })
    assert not erro and corpo["dados"]["resumo"]["notas"] == 2
    assert all(i["destinacao"] == "revenda" for n in corpo["dados"]["notas"] for i in n["itens"])
    erro, texto = await chamar(criar_servidor(), "apurar_creditos", {"cnpj": EMPRESA})
    assert erro and "Informe as notas" in texto
    erro, texto = await chamar(criar_servidor(), "apurar_creditos", {"cnpj": "1", "xmls": [NFE_2026]})
    assert erro and "CNPJ" in texto


# ----------------------------------------------------------------------
# Agente: conferência do parecer (sem modelo)
# ----------------------------------------------------------------------


def _parecer(**kw) -> dict[str, Any]:
    base = {"resumo": "ok", "destinacoes": [], "observacoes": [], "perguntas": [], "ressalvas": []}
    return base | kw


def _destino(item, destinacao="revenda", justificativa="supermercado revende o produto", chave=CHAVE_2026):
    return {"chave": chave, "item": item, "destinacao": destinacao, "justificativa": justificativa}


def test_esquema_do_parecer():
    assert formato_resposta()["type"] == "json_schema"


def test_para_destinacoes_aponta_problemas():
    p = Parecer(**_parecer(destinacoes=[
        _destino(1, chave="123"), _destino(2, chave=None), _destino(3, "uso_consumo_pessoal", "sócio"),
        {"chave": None, "item": None, "destinacao": "insumo", "justificativa": "fábrica"},
    ]))
    validas, problemas = para_destinacoes(p)
    assert len(validas) == 2
    assert any("chave inválida" in x for x in problemas) and any("sem chave" in x for x in problemas)
    assert any("pessoal sem justificativa" in x for x in problemas)


@calculadora
async def test_verificar_parecer_contra_a_apuracao():
    apuracao = await apurar(RtcClient(), EMPRESA, [NFE_2026], [Destinacao(chave=CHAVE_2026, item=1, destinacao="revenda")])
    p = Parecer(**_parecer(
        destinacoes=[_destino(1), _destino(9), _destino(1, chave=CHAVE_2027)],
        observacoes=[{"chave": CHAVE_2026, "item": 1, "situacao": "creditavel", "explicacao": "x"},
                     {"chave": CHAVE_2026, "item": 7, "situacao": "vedado", "explicacao": "x"}],
    ))
    problemas = verificar(p, apuracao)
    assert any("item inexistente: nota" in x and "item 9" in x for x in problemas)
    assert any("não está na apuração" in x for x in problemas)
    assert any("diz 'creditavel', mas a apuração diz 'vedado'" in x for x in problemas)
    assert any("Observação sobre item inexistente" in x for x in problemas)
    assert any("sem destinação decidida" in x and "/2" in x and "/3" in x for x in problemas)


# ----------------------------------------------------------------------
# Agente: API simulada + rtc-mcp real + calculadora real
# ----------------------------------------------------------------------


class ApiApurador(BaseHTTPRequestHandler):
    parecer: dict[str, Any] = {}
    requisicoes: list[dict[str, Any]] = []
    conversas: dict[str, list[dict[str, Any]]] = {}

    def log_message(self, *a):
        pass

    def do_POST(self):  # noqa: N802
        corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ApiApurador.requisicoes.append(corpo)
        thread = corpo.get("thread") or {}
        anteriores = ApiApurador.conversas.get(thread.get("previous_message_id"), []) if thread.get("type") == "continue" else []
        historico = anteriores + corpo["messages"]
        if not any(m["role"] == "assistant" for m in historico):
            pedido = historico[0]["content"]
            cnpj = re.search(r"CNPJ (\S+)\.", pedido).group(1)
            caminhos = re.search(r"caminhos_xml\): (.+)", pedido).group(1).split(", ")
            entrada = {"cnpj": cnpj, "caminhos_xml": caminhos,
                       "destinacoes": [{k: v for k, v in d.items() if v is not None} for d in ApiApurador.parecer["destinacoes"]]}
            conteudo = [{"type": "tool_use", "id": "t1", "name": "apurar_creditos", "input": entrada}]
            parada = "tool_use"
        else:
            conteudo = [{"type": "text", "text": json.dumps(ApiApurador.parecer)}]
            parada = "end_turn"
        id_ = f"msg_{len(ApiApurador.requisicoes)}"
        ApiApurador.conversas[id_] = historico + [{"role": "assistant", "content": conteudo}]
        dados = json.dumps({"id": id_, "type": "message", "role": "assistant", "model": corpo["model"],
                            "content": conteudo, "stop_reason": parada, "stop_sequence": None,
                            "usage": {"input_tokens": 10, "output_tokens": 10}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)


@pytest.fixture
def api():
    ApiApurador.requisicoes, ApiApurador.conversas, ApiApurador.parecer = [], {}, _parecer()
    srv = HTTPServer(("127.0.0.1", 0), ApiApurador)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


async def _rodar(api_url: str, xmls: list[str], tmp_path: Path, perfil="supermercado"):
    from anthropic import AsyncAnthropic

    caminhos = []
    for n, xml in enumerate(xmls):
        arquivo = tmp_path / f"nota{n}.xml"
        arquivo.write_text(xml)
        caminhos.append(str(arquivo))
    return await apurar_creditos(
        EMPRESA, caminhos, perfil, cliente=AsyncAnthropic(base_url=api_url, api_key="teste", max_retries=0),
        parametros_servidor=_parametros_servidor(),
    )


@calculadora
async def test_agente_com_destinacoes_completas(api, tmp_path):
    ApiApurador.parecer = _parecer(
        destinacoes=[_destino(n) for n in (1, 2, 3)],
        observacoes=[{"chave": CHAVE_2026, "item": 1, "situacao": "vedado", "explicacao": "cesta básica, alíquota zero"}],
    )
    r = await _rodar(api, [NFE_2026], tmp_path)
    assert r.verificacoes == ["Parecer conferido com a apuração determinística."]
    assert r.revisaoHumanaRecomendada is False
    assert r.apuracao["creditosCompras"] == {"ibs": 1.78, "cbs": 16.04}
    primeira = ApiApurador.requisicoes[0]
    assert [t["name"] for t in primeira["tools"]] == list(FERRAMENTAS)
    assert primeira["fallbacks"] == "default" and primeira["output_config"]["format"]["type"] == "json_schema"
    # a ferramenta rodou de verdade e devolveu a apuração ao modelo
    resultado_ferramenta = json.dumps(ApiApurador.conversas[f"msg_{len(ApiApurador.requisicoes)}"])
    assert "creditosCompras" in resultado_ferramenta
    texto = formatar(r)
    assert "R$ 17,82" in texto and "creditosCompras" in texto and "Apuração conferida." in texto


@calculadora
async def test_agente_que_veda_sem_justificar_e_esquece_itens_vai_para_revisao(api, tmp_path):
    ApiApurador.parecer = _parecer(destinacoes=[_destino(3, "uso_consumo_pessoal", "pessoal")])
    r = await _rodar(api, [NFE_2026], tmp_path)
    assert r.revisaoHumanaRecomendada is True
    assert any("pessoal sem justificativa" in v for v in r.verificacoes)
    assert any("sem destinação decidida" in v for v in r.verificacoes)
    assert r.apuracao["totais"]["vedado"]["total"] == "14.91"  # o código aplica a destinação do parecer


@calculadora
async def test_agente_com_pergunta_ou_valor_em_revisao_vai_para_revisao(api, tmp_path):
    ApiApurador.parecer = _parecer(
        destinacoes=[_destino(1), _destino(2), _destino(3, "indefinido", "pode ser presente para cliente")],
        perguntas=["Os cadernos são revendidos ou usados no escritório?"],
    )
    r = await _rodar(api, [NFE_2026], tmp_path)
    assert r.revisaoHumanaRecomendada is True
    assert r.verificacoes == ["Parecer conferido com a apuração determinística."]
    assert r.apuracao["totais"]["emRevisao"]["total"] == "14.91"


async def test_agente_sem_perfil_ou_sem_notas(tmp_path):
    from rtc_mcp.classificador import ErroClassificador

    arquivo = tmp_path / "n.xml"
    arquivo.write_text(NFE_2026)
    with pytest.raises(ErroClassificador, match="perfil"):
        await apurar_creditos(EMPRESA, [str(arquivo)], " ")
    with pytest.raises(ErroClassificador, match="Não foi possível ler"):
        await apurar_creditos(EMPRESA, [str(tmp_path / "x.xml")], "loja")
    with pytest.raises(ErroApuracao, match="CNPJ"):
        await apurar_creditos("123", [str(arquivo)], "loja")
