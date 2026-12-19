# Tool Contract — Grupo 06

## Princípio

Python e Dify representam o mesmo agente lógico. Ambos devem usar os mesmos nomes canônicos de operações e a mesma policy de negócio. A diferença fica somente no runtime: o Dify executa as operações por OpenAPI/workflow e o Python executa wrappers em `tools.py` e `quantum_client.py`.

As tools legadas em português continuam no Python somente para compatibilidade com o starter e os testes originais do professor.

## Operações canônicas compartilhadas

| Operação | Responsabilidade |
|---|---|
| `search_customers` | Busca clientes por e-mail ou nome. |
| `search_policies` | Busca políticas por termo. |
| `get_customer_by_id` | Consulta cadastro de cliente. |
| `get_kb_document` | Consulta documento da base de conhecimento. |
| `get_order_by_id` | Consulta pedido por identificador. |
| `get_policy` | Consulta política específica. |
| `get_refund` | Consulta reembolso existente. |
| `get_kb_section` | Consulta seção de documento da base. |
| `get_customer_recommendation_context` | Consulta contexto de recomendação. |
| `get_customer_context` | Consulta contexto operacional do cliente. |
| `create_refund` | Cria reembolso real. Nunca cria cupom. |
| `list_kb_chunks` | Lista chunks da base de conhecimento. |
| `list_kb_documents` | Lista documentos da base. |
| `list_policies` | Lista políticas oficiais. |
| `get_kb_info` | Consulta metadados da base. |
| `get_kb_document_markdown` | Obtém Markdown original de documento. |
| `get_customer_orders` | Lista pedidos de cliente. |
| `get_order_shipment` | Consulta entrega, rastreio e previsão. |
| `create_discount_coupon` | Executa a policy determinística de compensação por atraso. |

---

## get_order_shipment

### Uso

Use para consultar o estado real da entrega. A tool é somente leitura.

### Input

- `order_id`: string. Formato `ORD-YYYY-NNNNN`.

### Output

Retorna os dados do shipment fornecidos pela Quantum Commerce API, incluindo status, transportadora, rastreio, previsão, última atualização e eventos quando disponíveis.

---

## create_discount_coupon

### Uso

Use somente para compensação por atraso. A tool contém a policy. O Agent não decide a autonomia.

### Input

- `order_id`: string. O pedido deve existir.
- `percentual`: number. Regra: `0 < percentual <= 100`.
- `motivo`: string. Regra: 3 a 300 caracteres.

### Policy

| Condição | Decisão |
|---|---|
| Atraso confirmado e percentual até 10% | Emissão automática; risco baixo. |
| Atraso confirmado e percentual acima de 10% até 25% | Emissão automática + notificação humana; risco médio. |
| Atraso confirmado e percentual acima de 25% | Sem emissão automática; aprovação humana; risco alto. |
| Atraso não confirmado | Sem emissão automática; dual control; risco crítico. |

### Output de emissão

```json
{
  "ok": true,
  "coupon_code": "QTM-ABC123",
  "percentual_aplicado": 8,
  "requer_aprovacao": false,
  "approval_id": null,
  "risco": "baixo",
  "atraso_confirmado": true,
  "atraso_dias": 4,
  "notificar_humano": false
}
```

### Output de aprovação humana

```json
{
  "ok": true,
  "coupon_code": null,
  "percentual_aplicado": 30,
  "requer_aprovacao": true,
  "dual_control": false,
  "approval_id": "APR-1011",
  "risco": "alto",
  "atraso_confirmado": true,
  "status_aprovacao": "pending"
}
```

### Output de dual control

```json
{
  "ok": true,
  "coupon_code": null,
  "percentual_aplicado": 10,
  "requer_aprovacao": true,
  "dual_control": true,
  "approval_ids": ["APR-1012", "APR-1013"],
  "risco": "critico",
  "atraso_confirmado": false,
  "status_aprovacao": "pending"
}
```

### Controles

- A tool consulta dados reais antes de decidir.
- `POST /approvals` usa `Idempotency-Key` determinística para retries da mesma intenção.
- `create_refund` é processo separado e nunca é usado como cupom.
- Aprovação pendente não significa aprovação concluída.
- O Agent não pode alterar percentual, risco ou requisito de aprovação retornados pela tool.

---

## Compatibilidade do starter Python

O Python mantém também os nomes originais do starter, como `consultar_pedido`, `consultar_reembolso` e `criar_cupom`, para não quebrar os testes e a estrutura fornecida pelo professor. O prompt canônico usa os nomes compartilhados acima.
