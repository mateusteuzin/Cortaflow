# Revisão visual do painel — 5 de dezembro de 2026

Preparada na branch local `codex/atendimento-rapido`. O commit de publicação e a confirmação do deploy são informados no chat que acompanha esta revisão.

## Resultado

- Sidebar de 224px, navegação mais compacta, sem gradientes ou ícones em blocos decorativos.
- Resumo com cabeçalho curto, indicadores legíveis, menos apresentação duplicada e maior área operacional.
- Agenda com barras de ferramentas contínuas, profissionais em faixa rolável, dias compactos e cores de situação acompanhadas de texto.
- Mesma tipografia, raios e hierarquia de controles em listas, equipe, caixa e formulários.
- Superfícies e cores semânticas para claro e escuro, respeitando a marca carvão/amarelo.

Referência inspecionada: [visualização semanal do Fresha](https://www.fresha.com/help-center/knowledge-base/calendar/102254-how-you-see-your-calendar). Foram adaptadas hierarquia e organização; não foram copiados código, marca, fotos ou funcionalidades do Fresha. O nome “Franj App” não foi identificado com segurança na pesquisa, portanto Fresha foi usado como referência próxima, conforme comunicado no chat.

## Arquivos e preservação

`app/static/index.html` ganha somente um link para `panel-workspace.css`. O novo arquivo é isolado do agendamento público e do site comercial e preserva todos os IDs, eventos e controles do painel. Nenhuma alteração em `app.js`, backend, SQL, permissões, cadastros, confirmação, conclusão ou pagamento.

`DESIGN.md` documenta os tokens e o contrato visual. `scripts/verify_product.py` passa a capturar as imagens com `animations="disabled"`, como já era feito no caixa. Isso elimina capturas no meio da troca de tema, da entrada de tela ou do fechamento do menu. As animações do produto continuam ativas.

## Evidências

- `python -m pytest -q`: **184 passed**, **23 subtests passed**. Há cinco avisos de depreciação de dependências e startup/shutdown já existentes.
- `python -m scripts.verify_product`: passou em 360, 390, 768, 1024, 1440 e 1920px. Exercita reserva pública, conflito de horário, cadastro manual com cliente, confirmação/conclusão, pagamento pendente, recebimento posterior, caixa e histórico de correção. Usa APIs interceptadas e dados sintéticos, sem conexão ao banco de produção.
- `node --check app/static/app.js` e `git diff --check`: passaram.
- Inspeção manual por navegador de resumo populado, agenda, clientes, caixa e formulário de criação, em desktop e celular, nos temas claro e escuro.
- Revisão visual independente das capturas: nenhum bloqueador identificado após regenerar estados finais. Corrigido o truncamento do rótulo fixo “Toda a equipe”, aumentando a largura mínima dos filtros para 180px. Conferência final em 390px: texto dos três filtros cabe e documento sem overflow horizontal.
- Capturas da suíte em `artifacts/product-redesign/` (ignoradas pelo Git).

As verificações de navegador confirmam o funcionamento com dados sintéticos. Não são uma garantia de ausência de defeitos em produção. Não foram feitos auditoria completa WCAG, leitor de tela, dispositivo físico, benchmark de performance, zoom 75/150% ou probe automatizado de motion. Reduced motion tem fallback em CSS.

## Prévia local

Servidor separado em `http://127.0.0.1:8771/painel`, com respostas fictícias em memória. A rota `/antes` apresenta o HTML e o stylesheet anteriores, com os mesmos dados. O simulador de inspeção fica em `work/cortaflow_preview.py`, fora do repositório, e não faz parte da versão publicável. Não use essa prévia para dados reais. A página `/painel` publicada continua servida pelo FastAPI e pelos serviços existentes.

Para reverter o visual, basta retirar o link para o novo stylesheet em `index.html`; os arquivos de estilo originais foram preservados. Publicação depende de revisar e enviar a alteração ao repositório integrado à Vercel.
