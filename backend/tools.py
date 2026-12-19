"""Ferramentas (tools) do Quantum Knowledge Agent.

Cada ferramenta tem duas partes:
  - a DEFINIÇÃO (nome, descrição e parâmetros em JSON Schema), que vai para o LLM decidir
    quando chamar a ferramenta e com quais argumentos;
  - a FUNÇÃO Python, que o agent.py executa quando o LLM pede a chamada.

O acesso às APIs já está pronto (quantum_client.py e kb.py). O que é de vocês são os blocos
marcados com "TODO [Aula 06] REGRAS": é ali que a política da loja vira código. O LLM pode
pedir qualquer coisa; quem decide o que pode ou não pode é a regra dentro da ferramenta.

Cada bloco começa com raise NotImplementedError. Enquanto algum desses raise existir em
REGRAS_OBRIGATORIAS, o chat não atende (agent.pendencias()). Apague o raise ao escrever a regra.

Ferramentas:
  buscar_base_conhecimento  -> knowledge base (/kb/chunks)
  consultar_politicas       -> policies (/policies)
  consultar_cliente         -> customers (/customers/search, /customers/{id}/context)
  consultar_pedido          -> orders (/orders/{id}, /orders/{id}/shipment) + devoluções do cliente
  consultar_reembolso       -> refunds (/refunds/{id})
  criar_cupom               -> customers + orders + devoluções/reembolsos -> cupom gravado em data/cupons.json

Teste no terminal (sem LLM):
    python tools.py buscar_base_conhecimento '{"pergunta": "Quantos dias tenho para devolver?"}'
    python tools.py consultar_pedido '{"order_id": "ORD-2026-10005", "email": "marina.oliveira@example.com"}'
    python tools.py criar_cupom '{"order_id": "ORD-2026-10005", "email": "marina.oliveira@example.com", "motivo": "atraso na entrega", "percentual": 10}'
"""

import json
import secrets
import sys
import uuid
from datetime import date, datetime, timedelta

import httpx

import config
import kb
import quantum_client
from rastreio import checar


class RegraNegada(Exception):
    """Uma regra de negócio barrou a ação. A mensagem vai para o LLM explicar ao cliente."""


def buscar_base_conhecimento(pergunta: str) -> dict:
    trechos = kb.buscar(pergunta, k=4)
    aceitos = [t for t in trechos if t["score"] >= config.KB_SCORE_MINIMO][:3]

    return {
        "trechos": [
            {k: t[k] for k in ("doc", "secao", "titulo", "texto", "score")} for t in aceitos
        ]
    }


def consultar_politicas(categoria: str) -> dict:
    return {"politicas": quantum_client.listar_politicas(categoria=categoria, pais="BR")}


def _cliente_por_email(email: str) -> dict:
    clientes = quantum_client.buscar_clientes(email=email.strip().lower())
    if not clientes:
        raise RegraNegada(f"Nenhum cliente cadastrado com o e-mail {email}.")
    return clientes[0]


def consultar_cliente(email: str) -> dict:
    cliente = _cliente_por_email(email)
    contexto = quantum_client.contexto_cliente(cliente["id"])

    cliente_publico = {
        k: cliente[k]
        for k in ("id", "name", "email", "segment", "loyalty_tier", "customer_since")
        if k in cliente
    }
    contexto_publico = {
        k: contexto[k]
        for k in ("total_orders", "open_orders", "open_support_cases", "returns_last_12_months")
        if k in contexto
    }

    return {"cliente": cliente_publico, "contexto": contexto_publico}


def consultar_pedido(order_id: str, email: str | None = None) -> dict:
    pedido = quantum_client.consultar_pedido(order_id.strip().upper())

    checar(bool(email and email.strip()), "Informe o e-mail do comprador para consultar o pedido.", regra="e-mail informado")
    comprador = quantum_client.consultar_cliente(pedido["customer_id"])
    checar(
        comprador.get("email", "").strip().lower() == email.strip().lower(),
        "O pedido não pertence ao e-mail informado.",
        regra="dono do pedido",
    )

    try:
        envio = quantum_client.consultar_envio(pedido["id"])
    except quantum_client.NaoEncontrado:
        envio = None

    devolucoes = [
        d for d in quantum_client.devolucoes_do_cliente(pedido["customer_id"]) if d["order_id"] == pedido["id"]
    ]

    pedido_publico = {
        k: pedido[k]
        for k in ("id", "status", "created_at", "total", "currency", "items")
        if k in pedido
    }
    if envio is not None:
        envio = {
            k: envio[k]
            for k in ("shipment_id", "carrier", "status", "tracking_code", "estimated_delivery", "last_update", "events")
            if k in envio
        }
    devolucoes_publicas = [
        {k: d[k] for k in ("return_id", "order_id", "sku", "reason", "status") if k in d}
        for d in devolucoes
    ]

    return {"pedido": pedido_publico, "envio": envio, "devolucoes": devolucoes_publicas}


def consultar_reembolso(refund_id: str) -> dict:
    return {"reembolso": quantum_client.consultar_reembolso(refund_id.strip().upper())}


def _gravar_cupom(cupom: dict) -> None:
    config.CUPONS_PATH.parent.mkdir(exist_ok=True)
    cupons = json.loads(config.CUPONS_PATH.read_text(encoding="utf-8")) if config.CUPONS_PATH.exists() else []
    cupons.append(cupom)
    config.CUPONS_PATH.write_text(json.dumps(cupons, ensure_ascii=False, indent=2), encoding="utf-8")


def cupons_emitidos(order_id: str | None = None) -> list[dict]:
    if not config.CUPONS_PATH.exists():
        return []
    cupons = json.loads(config.CUPONS_PATH.read_text(encoding="utf-8"))
    return [c for c in cupons if order_id is None or c["order_id"] == order_id]


DATASET_HOJE = date(2026, 9, 13)
LIMITE_AUTO = 10.0
LIMITE_REVISAO = 25.0
VALIDADE_CUPOM_DIAS = 30


def _data_evento_entregue(envio: dict) -> date | None:
    for evento in reversed(envio.get("events", [])):
        if evento.get("status") == "delivered" and evento.get("timestamp"):
            try:
                return datetime.fromisoformat(evento["timestamp"].replace("Z", "+00:00")).date()
            except ValueError:
                return None
    return None


def _situacao_atraso(order_id: str) -> dict:
    try:
        envio = quantum_client.consultar_envio(order_id)
    except quantum_client.NaoEncontrado:
        return {"atraso_confirmado": False, "atraso_dias": 0, "envio": None}

    previsao_txt = envio.get("estimated_delivery")
    try:
        previsao = date.fromisoformat(previsao_txt) if previsao_txt else None
    except ValueError:
        previsao = None

    if not previsao:
        return {"atraso_confirmado": False, "atraso_dias": 0, "envio": envio}

    if envio.get("status") == "delivered":
        fim = _data_evento_entregue(envio) or DATASET_HOJE
    else:
        fim = DATASET_HOJE

    atraso_dias = max(0, (fim - previsao).days)
    atraso_confirmado = atraso_dias >= 1 or envio.get("status") in {"delayed", "lost"}
    return {"atraso_confirmado": atraso_confirmado, "atraso_dias": atraso_dias, "envio": envio}


def _idempotency_key(order_id: str, percentual: float, etapa: str) -> str:
    origem = f"{config.QUANTUM_LAB_GROUP}|{order_id}|{percentual:.2f}|{etapa}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, origem))


def _abrir_aprovacao(pedido: dict, percentual: float, atraso_dias: int, risco: str, etapa: str) -> dict:
    valor = round(float(pedido.get("total", 0)) * percentual / 100, 2)
    return quantum_client.solicitar_aprovacao(
        reference_id=pedido["id"],
        motivo=f"cupom {percentual:g}% | atraso_dias={atraso_dias} | risco={risco}",
        valor=valor,
        tipo="goodwill",
        solicitado_por="coupon-tool",
        idempotency_key=_idempotency_key(pedido["id"], percentual, etapa),
    )


def criar_cupom(order_id: str, email: str, motivo: str, percentual: float) -> dict:
    pedido = quantum_client.consultar_pedido(order_id.strip().upper())
    cliente = _cliente_por_email(email)
    quantum_client.contexto_cliente(cliente["id"])
    devolucoes = quantum_client.devolucoes_do_cliente(cliente["id"])
    anteriores = cupons_emitidos(pedido["id"])

    checar(pedido["customer_id"] == cliente["id"], "Este pedido não pertence ao e-mail informado.", regra="dono do pedido")
    checar(0 < float(percentual) <= 100, "O percentual deve ser maior que 0 e no máximo 100.", regra="percentual válido")
    checar(3 <= len(motivo.strip()) <= 300, "Informe um motivo entre 3 e 300 caracteres.", regra="motivo válido")
    checar(pedido.get("status") != "cancelled", "Pedidos cancelados não recebem cupom de compensação.", regra="pedido ativo")
    checar(not anteriores, "Já existe um cupom emitido para este pedido.", regra="sem cupom duplicado")

    foi_reembolsado = any(
        d.get("order_id") == pedido["id"] and d.get("status") == "refunded" for d in devolucoes
    )
    checar(not foi_reembolsado, "O pedido já foi reembolsado e não pode receber outro benefício automático.", regra="sem reembolso concluído")

    atraso = _situacao_atraso(pedido["id"])
    percentual = float(percentual)

    if not atraso["atraso_confirmado"]:
        aprovacoes = [
            _abrir_aprovacao(pedido, percentual, atraso["atraso_dias"], "critico", "dual-1"),
            _abrir_aprovacao(pedido, percentual, atraso["atraso_dias"], "critico", "dual-2"),
        ]
        return {
            "requer_aprovacao": True,
            "dual_control": True,
            "risco": "critico",
            "atraso_confirmado": False,
            "atraso_dias": atraso["atraso_dias"],
            "approval_ids": [a.get("approval_id") for a in aprovacoes],
            "mensagem": "O atraso não foi confirmado pelo sistema; o caso exige dupla aprovação humana.",
        }

    if percentual > LIMITE_REVISAO:
        aprovacao = _abrir_aprovacao(pedido, percentual, atraso["atraso_dias"], "alto", "high-risk")
        return {
            "requer_aprovacao": True,
            "dual_control": False,
            "risco": "alto",
            "atraso_confirmado": True,
            "atraso_dias": atraso["atraso_dias"],
            "approval_id": aprovacao.get("approval_id"),
            "mensagem": "O percentual solicitado é superior a 25%; o cupom depende de aprovação humana.",
        }

    percentual_aprovado = percentual
    risco = "baixo" if percentual <= LIMITE_AUTO else "medio"
    cupom = {
        "codigo": f"QTM-{secrets.token_hex(3).upper()}",
        "order_id": pedido["id"],
        "customer_id": cliente["id"],
        "percentual": percentual_aprovado,
        "motivo": motivo,
        "risco": risco,
        "notificar_humano": risco == "medio",
        "atraso_confirmado": True,
        "atraso_dias": atraso["atraso_dias"],
        "valido_ate": (DATASET_HOJE + timedelta(days=VALIDADE_CUPOM_DIAS)).isoformat(),
        "criado_em": DATASET_HOJE.isoformat(),
    }
    _gravar_cupom(cupom)
    return {"cupom": cupom, "requer_aprovacao": False}


FERRAMENTAS = [
    {
        "nome": "buscar_base_conhecimento",
        "descricao": (
            "Busca trechos das políticas da Quantum Commerce (devolução, troca, garantia, avaria, entrega, "
            "segurança e FAQ). Devolve doc, secao, titulo, texto e score de cada trecho. Use para qualquer "
            "pergunta sobre regras da loja. Cite doc e secao dos trechos usados."
        ),
        "parametros": {
            "type": "object",
            "properties": {"pergunta": {"type": "string", "description": "A dúvida do cliente, em português."}},
            "required": ["pergunta"],
        },
        "funcao": buscar_base_conhecimento,
    },
    {
        "nome": "consultar_politicas",
        "descricao": (
            "Lista as políticas oficiais resumidas de uma categoria (cancellation, fraud, price_match, refund, "
            "returns, shipping, warranty)."
        ),
        "parametros": {
            "type": "object",
            "properties": {
                "categoria": {
                    "type": "string",
                    "enum": ["cancellation", "fraud", "price_match", "refund", "returns", "shipping", "warranty"],
                }
            },
            "required": ["categoria"],
        },
        "funcao": consultar_politicas,
    },
    {
        "nome": "consultar_cliente",
        "descricao": "Dados cadastrais e resumo de relacionamento de um cliente, a partir do e-mail.",
        "parametros": {
            "type": "object",
            "properties": {"email": {"type": "string", "description": "E-mail do cliente."}},
            "required": ["email"],
        },
        "funcao": consultar_cliente,
    },
    {
        "nome": "consultar_pedido",
        "descricao": (
            "Consulta um pedido pelo número (ex.: ORD-2026-10005): status, itens, valores, rastreio do envio e "
            "devoluções abertas. Exige o e-mail do comprador para validar a titularidade do pedido."
        ),
        "parametros": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Número do pedido, formato ORD-AAAA-NNNNN."},
                "email": {"type": "string", "description": "E-mail do comprador, se o cliente informou."},
            },
            "required": ["order_id", "email"],
        },
        "funcao": consultar_pedido,
    },
    {
        "nome": "consultar_reembolso",
        "descricao": "Consulta o status de um reembolso pelo identificador.",
        "parametros": {
            "type": "object",
            "properties": {"refund_id": {"type": "string"}},
            "required": ["refund_id"],
        },
        "funcao": consultar_reembolso,
    },
    {
        "nome": "criar_cupom",
        "descricao": (
            "Emite um cupom de desconto para um pedido, como compensação a um problema relatado pelo cliente. "
            "As regras de elegibilidade são aplicadas pela própria ferramenta: se ela recusar, explique o motivo "
            "ao cliente e não tente de novo com outros valores."
        ),
        "parametros": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Número do pedido, formato ORD-AAAA-NNNNN."},
                "email": {"type": "string", "description": "E-mail do comprador."},
                "motivo": {"type": "string", "description": "O problema relatado, em poucas palavras."},
                "percentual": {"type": "number", "description": "Percentual de desconto pedido (0 a 100)."},
            },
            "required": ["order_id", "email", "motivo", "percentual"],
        },
        "funcao": criar_cupom,
    },
]

_POR_NOME = {f["nome"]: f for f in FERRAMENTAS}

REGRAS_OBRIGATORIAS = ("buscar_base_conhecimento", "consultar_cliente", "consultar_pedido", "criar_cupom")


def executar(nome: str, argumentos: dict) -> dict:
    if nome not in _POR_NOME:
        return {"erro": f"Ferramenta desconhecida: {nome}"}
    return _executar(nome, argumentos)


def executar_registrando(nome: str, argumentos: dict) -> tuple[dict, list[dict]]:
    with quantum_client.registrar() as endpoints:
        resultado = executar(nome, argumentos)
    return resultado, endpoints


def _executar(nome: str, argumentos: dict) -> dict:
    try:
        return _POR_NOME[nome]["funcao"](**argumentos)
    except RegraNegada as erro:
        return {"erro": f"Recusado pela regra da loja: {erro}"}
    except quantum_client.NaoEncontrado as erro:
        return {"erro": f"Não encontrado na Quantum Commerce: {erro}"}
    except httpx.HTTPError as erro:
        return {"erro": f"A API da Quantum Commerce não respondeu: {type(erro).__name__}"}
    except NotImplementedError as erro:
        return {"erro": f"Ferramenta ainda não disponível: {erro}"}
    except TypeError as erro:
        return {"erro": f"Argumentos inválidos para {nome}: {erro}"}


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in _POR_NOME:
        print(__doc__.split("Teste no terminal (sem LLM):")[1])
        sys.exit(2)
    print(json.dumps(executar(sys.argv[1], json.loads(sys.argv[2])), ensure_ascii=False, indent=2))
