"""Cliente das APIs da Quantum Commerce. Pronto: não precisa mexer.

Documentação da API: Swagger em https://tool-automation-fiap-production.up.railway.app/docs

Coleções cobertas:
  customers   -> buscar_clientes, consultar_cliente, contexto_cliente, pedidos_do_cliente,
                 devolucoes_do_cliente
  orders      -> consultar_pedido, consultar_envio
  policies    -> listar_politicas, buscar_politicas, consultar_politica
  refunds     -> consultar_reembolso, criar_reembolso
  kb          -> info_kb, documentos_kb, chunks_kb, secao_kb
  extras      -> buscar_produtos, listar_promocoes, checar_devolucao

Erros:
  NaoEncontrado (LookupError) -> a API respondeu 404; a mensagem traz o "detail" da API
  httpx.HTTPError             -> rede fora, timeout ou 5xx

Teste no terminal:
    python quantum_client.py pedido ORD-2026-10005
    python quantum_client.py envio ORD-2026-10005
    python quantum_client.py cliente CUS-1001
    python quantum_client.py email marina.oliveira@example.com
    python quantum_client.py politicas refund
    python quantum_client.py kb
"""

import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import unquote

import httpx

import config

TIMEOUT_S = 10.0


class NaoEncontrado(LookupError):
    """A API respondeu 404 (pedido, cliente, política ou reembolso inexistente)."""


def _cabecalhos() -> dict:
    # A API não tem autenticação. O X-Lab-Group identifica o grupo nos logs de auditoria.
    return {"X-Lab-Group": config.QUANTUM_LAB_GROUP}


def _tratar(resp: httpx.Response):
    if resp.status_code == 404:
        try:
            detalhe = resp.json().get("detail", "Not found")
        except ValueError:
            detalhe = "Not found"
        raise NaoEncontrado(detalhe)
    resp.raise_for_status()
    return resp.json()


# Chamadas feitas à API enquanto uma ferramenta roda (aparecem no painel Inspecionar do front).
_chamadas: ContextVar[list[dict] | None] = ContextVar("chamadas_api", default=None)


@contextmanager
def registrar():
    """Guarda numa lista cada chamada à API feita dentro do bloco with."""
    lista: list[dict] = []
    token = _chamadas.set(lista)
    try:
        yield lista
    finally:
        _chamadas.reset(token)


def anotar(metodo: str, rota: str, status: int | str) -> None:
    lista = _chamadas.get()
    if lista is not None:
        lista.append({"metodo": metodo, "rota": rota, "status": status})


def _rota(resp: httpx.Response) -> str:
    """Caminho a partir de /api/v1, com a query string (ex.: /customers/search?email=...)."""
    url = unquote(str(resp.request.url))  # legível: e-mail com @, espaço em vez de %20
    return url.removeprefix(config.QUANTUM_API_URL) or "/"


def _get(caminho: str, **params):
    params = {k: v for k, v in params.items() if v is not None}
    try:
        resp = httpx.get(
            f"{config.QUANTUM_API_URL}{caminho}", params=params, headers=_cabecalhos(), timeout=TIMEOUT_S
        )
    except httpx.HTTPError:
        anotar("GET", caminho, "sem resposta")
        raise
    anotar("GET", _rota(resp), resp.status_code)
    return _tratar(resp)


def _post(caminho: str, corpo: dict, idempotency_key: str | None = None):
    headers = _cabecalhos()
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        resp = httpx.post(
            f"{config.QUANTUM_API_URL}{caminho}", json=corpo, headers=headers, timeout=TIMEOUT_S
        )
    except httpx.HTTPError:
        anotar("POST", caminho, "sem resposta")
        raise
    anotar("POST", _rota(resp), resp.status_code)
    return _tratar(resp)


# ---------------------------------------------------------------- customers


def buscar_clientes(email: str | None = None, nome: str | None = None) -> list[dict]:
    """Clientes por e-mail exato ou parte do nome. Lista vazia se ninguém bate."""
    return _get("/customers/search", email=email, name=nome)


def consultar_cliente(customer_id: str) -> dict:
    """id, name, email, country, city, segment, loyalty_tier, customer_since, lifetime_value..."""
    return _get(f"/customers/{customer_id}")


def contexto_cliente(customer_id: str) -> dict:
    """Resumo: total_orders, open_orders, open_support_cases, returns_last_12_months, lifetime_value."""
    return _get(f"/customers/{customer_id}/context")


def contexto_recomendacao_cliente(customer_id: str) -> dict:
    """Contexto de recomendação do cliente."""
    return _get(f"/customers/{customer_id}/recommendation-context")


def pedidos_do_cliente(customer_id: str, status: str | None = None, limite: int = 20) -> list[dict]:
    return _get(f"/customers/{customer_id}/orders", status=status, limit=limite)


def devolucoes_do_cliente(customer_id: str) -> list[dict]:
    """Devoluções do cliente: return_id, order_id, sku, reason e status (requested, approved,
    awaiting_item, received, refunded, rejected)."""
    return _get(f"/customers/{customer_id}/returns")


# ---------------------------------------------------------------- orders


def consultar_pedido(order_id: str) -> dict:
    """id, customer_id, status, created_at, total, currency e items[]."""
    return _get(f"/orders/{order_id}")


def consultar_envio(order_id: str) -> dict:
    """carrier, status, tracking_code, estimated_delivery e events[].

    404 com detail "Order not found" ou "Shipment not found" (pedido ainda sem envio).
    """
    return _get(f"/orders/{order_id}/shipment")


# ---------------------------------------------------------------- policies


def listar_politicas(categoria: str | None = None, pais: str | None = "BR") -> list[dict]:
    """Políticas oficiais (id, category, title, country, content, effective_from).

    Categorias: cancellation, fraud, price_match, refund, returns, shipping, warranty...
    """
    return _get("/policies", category=categoria, country=pais)


def buscar_politicas(termo: str) -> list[dict]:
    return _get("/policies/search", q=termo)


def consultar_politica(policy_id: str) -> dict:
    return _get(f"/policies/{policy_id}")


# ---------------------------------------------------------------- refunds


def consultar_reembolso(refund_id: str) -> dict:
    return _get(f"/refunds/{refund_id}")


def criar_reembolso(
    order_id: str,
    valor: float,
    motivo: str,
    approval_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Cria um reembolso. Devolve refund_id, status e amount.

    Atenção: escreve na API. Valores acima do limite automático exigem approval_id.
    """
    corpo = {"order_id": order_id, "amount": valor, "reason": motivo, "approval_id": approval_id}
    return _post("/refunds", corpo, idempotency_key=idempotency_key)


# ---------------------------------------------------------------- approvals / HITL


def solicitar_aprovacao(
    reference_id: str,
    motivo: str,
    valor: float = 0,
    tipo: str = "goodwill",
    solicitado_por: str = "coupon-tool",
    idempotency_key: str | None = None,
) -> dict:
    """Abre uma aprovação humana para uma ação de risco.

    O endpoint aceita Idempotency-Key; a tool de cupom usa uma chave UUID determinística
    para não criar aprovações duplicadas em retries da mesma operação de negócio.
    """
    corpo = {
        "type": tipo,
        "reference_id": reference_id,
        "reason": motivo,
        "requested_by": solicitado_por,
        "amount": round(float(valor), 2),
    }
    return _post("/approvals", corpo, idempotency_key=idempotency_key)


def consultar_aprovacao(approval_id: str) -> dict:
    return _get(f"/approvals/{approval_id}")


def decidir_aprovacao(approval_id: str, decisao: str, comentario: str = "") -> dict:
    return _post(
        f"/approvals/{approval_id}/decision",
        {"decision": decisao, "comment": comentario},
    )


# ---------------------------------------------------------------- knowledge base


def info_kb() -> dict:
    return _get("/kb")


def documentos_kb(categoria: str | None = None) -> list[dict]:
    return _get("/kb/documents", categoria=categoria)


def documento_kb(doc: str) -> dict:
    return _get(f"/kb/documents/{doc}")


def markdown_kb(doc: str):
    return _get(f"/kb/documents/{doc}/markdown")


def chunks_kb(doc: str | None = None, categoria: str | None = None) -> list[dict]:
    """Trechos da base: chunk_id, doc, secao, titulo, categoria, versao, vigencia e texto."""
    return _get("/kb/chunks", doc=doc, categoria=categoria)


def secao_kb(doc: str, secao: str) -> dict:
    return _get(f"/kb/documents/{doc}/sections/{secao}")


# ---------------------------------------------------------------- extras


def buscar_produtos(termo: str) -> list[dict]:
    return _get("/products/search", q=termo)


def listar_promocoes(pais: str = "BR") -> list[dict]:
    return _get("/promotions", country=pais)


def checar_devolucao(order_id: str, sku: str) -> dict:
    """Elegibilidade de devolução calculada pela API (só leitura, apesar do POST)."""
    return _post("/returns/check-eligibility", {"order_id": order_id, "sku": sku})


if __name__ == "__main__":
    comandos = {
        "pedido": consultar_pedido,
        "envio": consultar_envio,
        "cliente": consultar_cliente,
        "email": lambda email: buscar_clientes(email=email),
        "politicas": listar_politicas,
        "kb": lambda: info_kb(),
    }
    if len(sys.argv) < 2 or sys.argv[1] not in comandos:
        print(__doc__.split("Teste no terminal:")[1])
        sys.exit(2)
    try:
        resultado = comandos[sys.argv[1]](*sys.argv[2:])
    except (LookupError, httpx.HTTPError) as erro:
        print(f"{type(erro).__name__}: {erro}")
        sys.exit(1)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
