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
    url = unquote(str(resp.request.url))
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


def buscar_clientes(email: str | None = None, nome: str | None = None) -> list[dict]:
    return _get("/customers/search", email=email, name=nome)


def consultar_cliente(customer_id: str) -> dict:
    return _get(f"/customers/{customer_id}")


def contexto_cliente(customer_id: str) -> dict:
    return _get(f"/customers/{customer_id}/context")


def pedidos_do_cliente(customer_id: str, status: str | None = None, limite: int = 20) -> list[dict]:
    return _get(f"/customers/{customer_id}/orders", status=status, limit=limite)


def devolucoes_do_cliente(customer_id: str) -> list[dict]:
    return _get(f"/customers/{customer_id}/returns")


def consultar_pedido(order_id: str) -> dict:
    return _get(f"/orders/{order_id}")


def consultar_envio(order_id: str) -> dict:
    return _get(f"/orders/{order_id}/shipment")


def listar_politicas(categoria: str | None = None, pais: str | None = "BR") -> list[dict]:
    return _get("/policies", category=categoria, country=pais)


def buscar_politicas(termo: str) -> list[dict]:
    return _get("/policies/search", q=termo)


def consultar_politica(policy_id: str) -> dict:
    return _get(f"/policies/{policy_id}")


def consultar_reembolso(refund_id: str) -> dict:
    return _get(f"/refunds/{refund_id}")


def criar_reembolso(order_id: str, valor: float, motivo: str, approval_id: str | None = None) -> dict:
    corpo = {"order_id": order_id, "amount": valor, "reason": motivo, "approval_id": approval_id}
    return _post("/refunds", corpo)


def solicitar_aprovacao(
    reference_id: str,
    motivo: str,
    valor: float = 0,
    tipo: str = "goodwill",
    solicitado_por: str = "coupon-tool",
    idempotency_key: str | None = None,
) -> dict:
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


def info_kb() -> dict:
    return _get("/kb")


def documentos_kb(categoria: str | None = None) -> list[dict]:
    return _get("/kb/documents", categoria=categoria)


def chunks_kb(doc: str | None = None, categoria: str | None = None) -> list[dict]:
    return _get("/kb/chunks", doc=doc, categoria=categoria)


def secao_kb(doc: str, secao: str) -> dict:
    return _get(f"/kb/documents/{doc}/sections/{secao}")


def buscar_produtos(termo: str) -> list[dict]:
    return _get("/products/search", q=termo)


def listar_promocoes(pais: str = "BR") -> list[dict]:
    return _get("/promotions", country=pais)


def checar_devolucao(order_id: str, sku: str) -> dict:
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
