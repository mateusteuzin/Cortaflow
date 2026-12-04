# CortaFlow

CortaFlow usa FastAPI, PostgreSQL no Supabase e páginas estáticas com HTML, CSS e JavaScript. A Vercel publica o projeto integrado ao GitHub.

## Desenvolvimento

- Consulte DESIGN.md para manter os padrões da reserva pública e do painel.
- Use os endpoints e as regras de negócio existentes ao alterar a interface. Consultas e operações do painel devem respeitar o estabelecimento e o papel do usuário autenticado.
- Preserve a diferença entre concluir um atendimento e receber um pagamento. O Caixa de Hoje usa a data de recebimento no fuso do aplicativo. Uma correção precisa manter o registro anterior e guardar o motivo.
- Use dados sintéticos em testes. O script de navegador intercepta as APIs e exercita os fluxos sem depender da produção.
- Verifique com python -m pytest -q e python -m scripts.verify_product. Use node --check nos arquivos JavaScript alterados.
- Consulte UI-UX-AUDIT.md para a matriz de telas e os critérios de responsividade e acessibilidade.
