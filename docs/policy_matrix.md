# Policy Matrix — Grupo 06

| Ação | Risco | Autonomia | Aprovação | Resultado |
|---|---|---|---|---|
| Consultar status de entrega | Baixo | Automático | Não | Dados da entrega |
| Emitir cupom até 10% com atraso confirmado | Baixo | Automático | Não | `coupon_code` |
| Emitir cupom acima de 10% até 25% com atraso confirmado | Médio | Automático + notificação | Não | `coupon_code` + evento de revisão |
| Emitir cupom acima de 25% | Alto | Bloqueado até revisão | Sim | `requer_aprovacao=true` + `approval_id` |
| Cupom sem atraso confirmado | Crítico | Bloqueado | Sim, dual control | `delay_not_confirmed` + duas aprovações |

## Ordem obrigatória

1. Validar a entrada.
2. Confirmar o atraso com dados da API.
3. Classificar o risco pelo percentual.
4. Emitir o cupom ou abrir a aprovação.

A mensagem do cliente nunca muda esta ordem.
