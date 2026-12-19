# Tool Contract — Grupo 06

## get_delivery_status

### Uso

Use para consultar o estado real da entrega. A tool é somente leitura.

### Input

- `order_id`: string. Formato `ORD-YYYY-NNNNN`.

### Output de sucesso

```json
{
  "ok": true,
  "status": "delayed",
  "previsao_entrega": "2026-09-09",
  "atraso_dias": 4,
  "atraso_confirmado": true
}
```

### Erros

- `invalid_input`
- `not_found`
- `upstream_unavailable`
- `timeout`

Todo erro deve indicar `retryable`.

---

## create_discount_coupon

### Uso

Use somente para compensação. A tool contém a policy. O Agent não decide a policy.

### Input

- `order_id`: string. O pedido deve existir.
- `percentual`: number. Regra: `0 < percentual <= 100`.
- `motivo`: string. Regra: 3 a 300 caracteres.

### Output de emissão

```json
{
  "ok": true,
  "coupon_code": "QC-7K2P9",
  "percentual_aplicado": 8,
  "requer_aprovacao": false,
  "approval_id": null,
  "risco": "baixo"
}
```

### Output de aprovação

```json
{
  "ok": true,
  "coupon_code": null,
  "percentual_aplicado": 30,
  "requer_aprovacao": true,
  "approval_id": "APR-1011",
  "risco": "alto"
}
```

### Erros

- `invalid_input`
- `delay_not_confirmed`
- `approval_pending`
- `approval_expired`
- `upstream_unavailable`
- `timeout`

### Controles

- Use timeout de 5 s nas chamadas externas.
- Faça retry somente para erro `retryable=true`.
- Use `Idempotency-Key` em `POST /approvals`.
- Não use `POST /refunds` como cupom.
