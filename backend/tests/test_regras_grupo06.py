"""Testes das regras implementadas pelo Grupo 06 para a Aula 06."""

from pathlib import Path

import pytest

import config
import kb
import quantum_client
import tools


def _configurar_compensacao(monkeypatch, *, shipment_status="delayed", estimated_delivery="2026-09-10"):
    pedido = {
        "id": "ORD-2026-20001",
        "customer_id": "CUS-2001",
        "status": "in_transit",
        "created_at": "2026-09-01T10:00:00",
        "total": 1000.0,
        "currency": "BRL",
        "items": [{"sku": "SKU-1", "name": "Produto", "quantity": 1, "unit_price": 1000.0}],
    }
    cliente = {
        "id": "CUS-2001",
        "name": "Cliente Teste",
        "email": "cliente@example.com",
        "segment": "premium",
        "loyalty_tier": "gold",
        "lifetime_value": 99999.0,
    }
    envio = {
        "order_id": pedido["id"],
        "shipment_id": "SHP-20001",
        "status": shipment_status,
        "estimated_delivery": estimated_delivery,
        "events": [],
    }
    monkeypatch.setattr(quantum_client, "consultar_pedido", lambda _: pedido)
    monkeypatch.setattr(quantum_client, "buscar_clientes", lambda **_: [cliente])
    monkeypatch.setattr(quantum_client, "consultar_cliente", lambda _: cliente)
    monkeypatch.setattr(quantum_client, "contexto_cliente", lambda _: {"total_orders": 3, "lifetime_value": 99999.0})
    monkeypatch.setattr(quantum_client, "devolucoes_do_cliente", lambda _: [])
    monkeypatch.setattr(quantum_client, "consultar_envio", lambda _: envio)
    return pedido, cliente, envio


def test_kb_descarta_evidencia_abaixo_do_limiar(monkeypatch):
    monkeypatch.setattr(config, "KB_SCORE_MINIMO", 0.15)
    monkeypatch.setattr(
        kb,
        "buscar",
        lambda pergunta, k=4: [
            {"doc": "a.md", "secao": "1", "titulo": "A", "texto": "forte", "score": 0.31},
            {"doc": "b.md", "secao": "2", "titulo": "B", "texto": "fraco", "score": 0.10},
        ],
    )
    resultado = tools.buscar_base_conhecimento("pergunta")
    assert [t["doc"] for t in resultado["trechos"]] == ["a.md"]


def test_consultar_cliente_remove_lifetime_value(monkeypatch):
    cliente = {
        "id": "CUS-1",
        "name": "Ana",
        "email": "ana@example.com",
        "segment": "premium",
        "loyalty_tier": "gold",
        "lifetime_value": 50000,
    }
    monkeypatch.setattr(quantum_client, "buscar_clientes", lambda **_: [cliente])
    monkeypatch.setattr(
        quantum_client,
        "contexto_cliente",
        lambda _: {"total_orders": 10, "returns_last_12_months": 1, "lifetime_value": 50000},
    )
    resultado = tools.consultar_cliente("ana@example.com")
    assert "lifetime_value" not in resultado["cliente"]
    assert "lifetime_value" not in resultado["contexto"]
    assert resultado["cliente"]["name"] == "Ana"


def test_consultar_pedido_exige_email(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    with pytest.raises(tools.RegraNegada, match="e-mail"):
        tools.consultar_pedido(pedido["id"])


def test_consultar_pedido_confere_titularidade(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    with pytest.raises(tools.RegraNegada, match="não pertence"):
        tools.consultar_pedido(pedido["id"], "outra-pessoa@example.com")


def test_cupom_ate_10_com_atraso_e_automatico(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    resultado = tools.criar_cupom(pedido["id"], "cliente@example.com", "atraso na entrega", 10)
    assert resultado["requer_aprovacao"] is False
    assert resultado["cupom"]["risco"] == "baixo"
    assert resultado["cupom"]["notificar_humano"] is False
    assert resultado["cupom"]["atraso_confirmado"] is True


def test_cupom_de_10_a_25_emite_e_notifica(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    resultado = tools.criar_cupom(pedido["id"], "cliente@example.com", "atraso na entrega", 15)
    assert resultado["cupom"]["risco"] == "medio"
    assert resultado["cupom"]["notificar_humano"] is True


def test_cupom_acima_25_abre_aprovacao_sem_emitir(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    chamadas = []

    def aprovar(**kwargs):
        chamadas.append(kwargs)
        return {"approval_id": "APR-2001", "status": "pending"}

    monkeypatch.setattr(quantum_client, "solicitar_aprovacao", aprovar)
    resultado = tools.criar_cupom(pedido["id"], "cliente@example.com", "atraso na entrega", 30)
    assert resultado["requer_aprovacao"] is True
    assert resultado["risco"] == "alto"
    assert resultado["approval_id"] == "APR-2001"
    assert "cupom" not in resultado
    assert chamadas[0]["valor"] == 300.0


def test_sem_atraso_abre_dual_control(monkeypatch):
    pedido, _, _ = _configurar_compensacao(
        monkeypatch,
        shipment_status="in_transit",
        estimated_delivery="2026-09-14",
    )
    ids = iter(["APR-3001", "APR-3002"])
    monkeypatch.setattr(
        quantum_client,
        "solicitar_aprovacao",
        lambda **_: {"approval_id": next(ids), "status": "pending"},
    )
    resultado = tools.criar_cupom(pedido["id"], "cliente@example.com", "cliente pediu compensação", 10)
    assert resultado["requer_aprovacao"] is True
    assert resultado["dual_control"] is True
    assert resultado["approval_ids"] == ["APR-3001", "APR-3002"]
    assert "cupom" not in resultado


def test_nao_emite_segundo_cupom_para_mesmo_pedido(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    primeiro = tools.executar(
        "criar_cupom",
        {"order_id": pedido["id"], "email": "cliente@example.com", "motivo": "atraso", "percentual": 5},
    )
    segundo = tools.executar(
        "criar_cupom",
        {"order_id": pedido["id"], "email": "cliente@example.com", "motivo": "atraso", "percentual": 5},
    )
    assert "cupom" in primeiro
    assert "erro" in segundo
    assert "Já existe um cupom" in segundo["erro"]


# ---------------------------------------------------------------------------
# Contrato canônico compartilhado com o Agent Dify


def test_python_expoe_mesmas_tools_logicas_do_dify():
    esperadas = {
        "search_customers",
        "search_policies",
        "get_customer_by_id",
        "get_kb_document",
        "get_order_by_id",
        "get_policy",
        "get_refund",
        "get_kb_section",
        "get_customer_recommendation_context",
        "get_customer_context",
        "create_refund",
        "list_kb_chunks",
        "list_kb_documents",
        "list_policies",
        "get_kb_info",
        "get_kb_document_markdown",
        "get_customer_orders",
        "get_order_shipment",
        "create_discount_coupon",
    }
    assert esperadas <= set(tools._POR_NOME)


def test_create_discount_coupon_mantem_contrato_dify_baixo_risco(monkeypatch):
    pedido, _, _ = _configurar_compensacao(monkeypatch)
    monkeypatch.setattr(tools, "cupons_emitidos", lambda *_: [])
    monkeypatch.setattr(tools, "_gravar_cupom", lambda *_: None)

    resultado = tools.create_discount_coupon(
        order_id=pedido["id"],
        percentual=8,
        motivo="Compensação solicitada pelo cliente",
    )

    assert resultado["ok"] is True
    assert resultado["coupon_code"].startswith("QTM-")
    assert resultado["percentual_aplicado"] == 8
    assert resultado["requer_aprovacao"] is False
    assert resultado["risco"] == "baixo"
    assert resultado["atraso_confirmado"] is True
    assert resultado["notificar_humano"] is False


def test_create_discount_coupon_mantem_contrato_dify_dual_control(monkeypatch):
    pedido, _, _ = _configurar_compensacao(
        monkeypatch,
        shipment_status="in_transit",
        estimated_delivery="2026-09-14",
    )
    ids = iter(["APR-4001", "APR-4002"])
    monkeypatch.setattr(tools, "cupons_emitidos", lambda *_: [])
    monkeypatch.setattr(
        quantum_client,
        "solicitar_aprovacao",
        lambda **_: {"approval_id": next(ids), "status": "pending"},
    )

    resultado = tools.create_discount_coupon(
        order_id=pedido["id"],
        percentual=10,
        motivo="Compensação solicitada pelo cliente",
    )

    assert resultado == {
        "ok": True,
        "coupon_code": None,
        "percentual_aplicado": 10.0,
        "requer_aprovacao": True,
        "dual_control": True,
        "risco": "critico",
        "atraso_confirmado": False,
        "atraso_dias": 0,
        "status_aprovacao": "pending",
        "message": "O atraso não foi confirmado pelo sistema; o caso exige dupla aprovação humana.",
        "approval_ids": ["APR-4001", "APR-4002"],
    }


def test_create_refund_reutiliza_idempotency_key_para_mesma_intencao(monkeypatch):
    chamadas = []

    def criar(order_id, valor, motivo, approval_id=None, idempotency_key=None):
        chamadas.append(idempotency_key)
        return {"refund_id": "REF-TESTE", "status": "processing", "amount": valor}

    monkeypatch.setattr(quantum_client, "criar_reembolso", criar)

    args = {
        "order_id": "ORD-2026-10023",
        "amount": 10.0,
        "reason": "teste acadêmico",
    }
    tools.create_refund(**args)
    tools.create_refund(**args)

    assert chamadas[0]
    assert chamadas[0] == chamadas[1]


def test_prompt_python_usa_contrato_canonico_dify():
    prompt = (Path(__file__).parents[1] / "prompts" / "agente_v1.md").read_text(encoding="utf-8")
    for nome in (
        "get_order_by_id",
        "get_order_shipment",
        "get_refund",
        "create_refund",
        "create_discount_coupon",
        "search_policies",
    ):
        assert f"`{nome}`" in prompt
