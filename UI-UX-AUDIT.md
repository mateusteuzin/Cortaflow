# Auditoria de interface e experiência

## Mapa do produto

| Superfície | Estrutura observada | O que validar |
| --- | --- | --- |
| Página comercial | `landing.html` usa CSS editorial, capturas do produto, chamadas de cadastro e login. A rota de avaliação em `preview-design.html` tem conteúdo próprio. | Validar navegação, carregamento das imagens essenciais, primeiro botão de cadastro e hierarquia de títulos. |
| Agendamento público | `cliente.html`, seu CSS e JavaScript mantêm marca da loja, serviços, disponibilidade, formulário, revisão e sucesso. **Minhas reservas** abre uma via de consulta pelo WhatsApp quando configurado. | Deixar seleção, resumo e ação claros em telas pequenas. Verificar indisponibilidade, conflitos, volta de etapa e contato com a loja. |
| Painel | `index.html` reúne acesso, resumo, agenda, clientes, profissionais, serviços, produtos, financeiro, insights, assinatura e conta. `product-system.css` complementa a base visual. | Priorizar agenda e caixa. Verificar navegação com teclado e toque, escopo de profissional e estados vazio, carregando e erro. |
| Configuração e acesso | O FastAPI mantém autenticação, planos, integração de dados, disponibilidade e regras de negócio. As páginas legais são estáticas. | Validar login, expiração e permissões em ambiente isolado. Preservar links legais e conteúdo contratual. |

## Prioridades

1. **Distinguir atendimento concluído de dinheiro recebido.** O financeiro precisa indicar o que entrou no dia e o que ainda está pendente. Relatórios históricos precisam preservar o significado dos registros existentes.
2. **Evitar correções ambíguas.** Ao revisar um pagamento, a equipe deve enxergar a forma anterior e a nova forma. Uma falha no salvamento precisa manter os dados e permitir nova tentativa.
3. **Diminuir o esforço na agenda.** Dar nome às ações, manter data e profissional visíveis e usar o mesmo fechamento de pagamento quando a equipe registra a reserva manualmente.
4. **Dar continuidade à reserva no celular.** Manter marca, etapa, decisão atual e resumo em uma sequência previsível. Usar fotos quando ajudam a escolher o serviço e só mostrar ações que podem ser executadas.
5. **Reutilizar padrões entre as demais áreas.** Aplicar os mesmos componentes de formulário, ações e estados em cadastros, relatórios e configurações enquanto as regras existentes seguem em vigor.

## Critérios de aceitação visual

| Largura | Verificação principal |
| --- | --- |
| 360 px e 390 px | Calendário e horários sem rolagem lateral acidental. Resumo, retorno e ação principal alcançáveis. Diálogo de pagamento cabe na altura e permite rolar. |
| 768 px | Agenda e filtros legíveis no ponto de transição. Listas e formulários sem espaços excessivos nem linhas cortadas. |
| 1024 px | Verificar colisões com a navegação do painel e largura dos nomes, valores e ações no financeiro. |
| 1440 px e 1920 px | Preservar a densidade de leitura. Usar largura máxima onde linhas longas dificultam a leitura. |

Teste o teclado nos diálogos e nas escolhas da reserva, com foco visível e ordem previsível. Verifique ampliação, movimento reduzido, contraste e tela sensível ao toque. Registre diferenças de responsividade por rota e largura, com a mesma massa fictícia em cada captura de comparação.

## Cenários isolados

- Reserva pública com seleção de serviço, profissional, data e horário. Revisão e confirmação com dados fictícios. Simule conflito ou indisponibilidade e confirme a preservação dos campos.
- Agenda administrativa com criação manual vinculada a cliente existente e cadastro de cliente fictício. Verifique o acesso do proprietário e do profissional conforme o escopo do ambiente.
- Conclusão com Pix, dinheiro e cartão, seguida de conferência do total diário. Conclusão pendente, recebimento posterior e correção de meio. Inspecione o histórico e os montantes de cada meio.
- Navegação, renovação de sessão e contato via WhatsApp com destino e mensagens de teste. Confirme que as formas de contato ausentes produzem um estado explícito.

Esta auditoria documenta a estrutura do código e os cenários de verificação. Resultados de navegador, suíte automatizada, capturas e status de publicação pertencem ao registro final da entrega.
