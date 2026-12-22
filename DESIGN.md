# Design do CortaFlow

O CortaFlow tem duas tarefas centrais. O cliente precisa encontrar um horário e sair com uma confirmação clara. A equipe precisa registrar o atendimento e entender o que entrou no caixa. A identidade visual aproxima a reserva de uma barbearia contemporânea e dá ao painel a densidade de uma ferramenta de trabalho.

## Identidade

| Elemento | Aplicação |
| --- | --- |
| Carvão `#121212` e grafite `#1C1C1C` | Base escura da reserva e referências para o tema escuro do painel. Diferencie superfícies com linhas e contraste, usando elevação apenas quando houver sobreposição. |
| Off-white `#F5F2EB` | Texto principal na reserva e referência para fundos editoriais claros. O tema claro do painel segue seus tokens semânticos. |
| Amarelo da marca `#F1FF0A`, com variante `#F1EE75` na reserva | Avançar, confirmar e indicar seleção na reserva. Use texto escuro sobre o botão amarelo. No painel, preserve a variante e o foco definidos em `product-system.css`. |
| Latão envelhecido `#B89B72`, com variante de texto `#CFB48F` na reserva | Acento editorial pontual sobre fundo escuro. Em papel, use uma variante com contraste verificado para texto. |
| Cinza neutro `#8A8A8A` | Referência para informação de suporte em superfícies escuras. Defina o texto secundário pelo contraste com a superfície em que aparece. |

Use Inter para interface, valores e formulários. Mantenha Archivo na apresentação do produto e Oswald apenas em títulos editoriais da reserva onde o corte do tipo ajuda a leitura. Use números tabulares para preços, horários e totais. Organize o ritmo em múltiplos de 4 px e comece com margens móveis de 16 px. Use barra inferior fixa apenas quando ela tiver uma ação de etapa e reserve espaço equivalente no fluxo.

Preserve os SVGs de Pix, dinheiro e cartão. Em ações e estados, combine ícone com texto ou nome acessível. Priorize as fotografias autorizadas do próprio estabelecimento para profissionais e trabalhos. Use fotos de referência apenas quando houver direitos e contexto claros. Reserve o enquadramento das imagens e adie o carregamento das que ficam abaixo da dobra.

## Reserva do cliente

- Apresente nome e localização da barbearia no cabeçalho. A identidade do parceiro acompanha o seu link de reserva.
- Organize as escolhas na ordem da disponibilidade real. Mostre preço e duração perto de cada serviço, marque o profissional escolhido e mantenha o contexto visível ao voltar de etapa.
- Diferencie no calendário o dia atual, a seleção, a indisponibilidade e o foco de teclado. Use data completa no nome acessível e destaque os horários como botões com alvo de toque de 44 px. Preserve o dia escolhido quando a disponibilidade for atualizada.
- Mostre o resumo antes da confirmação e os detalhes da reserva depois. Exiba o WhatsApp quando houver um número configurado. Nomeie o caminho de consulta, cancelamento e reagendamento conforme a capacidade disponível na rota.
- Em caso de conflito, mantenha os dados já preenchidos e conduza o cliente de volta à seleção de horários. Apresente o erro junto da decisão necessária para seguir.

## Operação da barbearia

- **Agenda.** Deixe o dia e o profissional visíveis. No celular, prefira uma lista legível do dia. Dê nomes aos controles de reagendar, concluir, registrar falta e cancelar. Use o mesmo fluxo de conclusão para agendamentos públicos e manuais.
- **Caixa de hoje.** Mostre data, escopo e total recebido primeiro. Em seguida, mostre a distribuição por Pix, dinheiro e cartão e o valor pendente com seu contexto. Organize a lista por recebimento. Preserve o valor e o método na mesma área visual, inclusive na ordem de leitura mobile.
- **Pagamento.** Ao concluir, permita escolher um dos três meios ou marcar **Ainda não pagou**. Indique valores pendentes e recebimentos antigos sem método com rótulos próprios. Na correção, mostre o registro anterior, a nova escolha e o motivo quando aplicável. No histórico, mostre data, autor e valores alterados conforme disponíveis.
- **Cadastros.** Proporcione busca e ação principal no topo. Na criação manual, use a busca de clientes existentes perto da opção de cadastrar. Exiba vínculos entre serviço, duração e profissionais antes de salvar.
- **Resumo, relatórios e configurações.** Mostre período, escopo e estado vazio com a mesma hierarquia em todas as páginas. Mantenha configurações da loja e configurações pessoais identificáveis. Respeite as permissões do proprietário e do profissional.

## Acessibilidade e movimento

Almeje WCAG AA nas combinações efetivamente publicadas. Verifique contraste de 4,5:1 em texto normal e 3:1 em texto grande e limites de controles quando necessário. Preserve foco visível, nomes acessíveis, sequência de tabulação e retorno de foco ao fechar diálogos. Mantenha rótulos visíveis junto aos campos e comunique erros perto de sua origem. Use transições curtas para dar retorno a uma ação e respeite `prefers-reduced-motion`.

## Referências aplicadas

### Painel de trabalho (2026-12-05)

Escopo: apresentação interna, sem mudança em endpoints, estados, permissões, pagamento ou cadastro. `panel-workspace.css`, carregado apenas por `index.html`, complementa os estilos existentes. Reserva e página comercial não carregam esta camada. Todos os IDs e eventos são conservados.

Referência observada: [agenda semanal do Fresha](https://www.fresha.com/help-center/knowledge-base/calendar/102254-how-you-see-your-calendar), com barra de ferramentas compacta, área de agenda contínua e cores por situação. Adaptação de princípios, não reprodução literal da marca ou de funcionalidades ausentes.

Direção: ferramenta de bancada no computador, com navegação persistente, linhas de leitura alinhadas e menos altura gasta em apresentação. Mantém a marca amarela e o carvão. Sidebar 224px; conteúdo flexível com respiro lateral de 32px (40px acima de 1700px), reduzido a 24px em desktop estreito e 16px em celular. Cabeçalho de 88px/76px; controles 44px, com botões de linha desktop de 36px e controles compactos de agenda de 40px. Texto 12px metadados, 14px interface, 16px corpo, 18px seção, 20px saudação/mobile, 24px título, 26px indicador mobile, 30px indicador desktop. Raios 7px controles, 10px superfícies, 14px diálogo. Espaços 4/8/12/16/20/24/32/40px.

Tokens `--ws-*` no stylesheet são a fonte de valores desta camada: superfície clara #fff, apoio #f8f9fb, borda #e1e4ea, texto #202329, secundário #606771; sidebar #191b20, separador #30333a, texto #c2c7cf e secundário #929ba8. Seleção #303425 com texto #e5ed38. Semântica claro: amarelo #f6f8de/#586019, alerta #fff4e4/#92541b, sucesso #eaf5ef/#256b4b, andamento #edf2fc/#365f9d, cancelamento #fceef0/#a53c4b. O tema escuro tem pares próprios declarados no mesmo arquivo, sem fundos brancos fixos nos novos componentes.

Motion: retorno seco e rápido de ferramenta de trabalho; hover 140ms, press 80ms, diálogo 220ms, curva cubic-bezier(.2,0,0,1). Press reduz escala a .98 com leve escurecimento; reduced motion mantém somente feedback de cor. Não adiciona movimento ocioso. O resumo elimina destaque duplicado, a equipe perde sombras e retratos grandes, e a agenda usa faixas de cor legíveis com texto de situação.

Verificar desktop 1024/1440/1920px, tablet 768px e telefone 360/390px, temas claro/escuro, agenda filtrada, diálogo de criação, confirmação/conclusão e caixa. Dados de inspeção são fictícios, em servidor local separado. A legenda da prévia não faz parte do produto. Zoom 75/100/150% integra a matriz; registrar limites se indisponível.

| Referência | Princípio aplicado |
| --- | --- |
| [Mobbin, reservas mobile](https://mobbin.com/explore/mobile/flows/booking-reserving) | Escolhas progressivas e resumo de reserva. |
| [Mobbin, Fresha](https://mobbin.com/explore/screens/ac73bf46-1171-42da-8223-2a1fc39a7c3e) | Hierarquia entre identificação, histórico e ação operacional. |
| [Awwwards, galeria de fotografia](https://www.awwwards.com/websites/photography/) e [Metropolis, Tweed Barbers](https://www.metropoliscreative.com/projects/tweed-barbers/) | O case premiado do Tweed descreve o uso conjunto de fotografia local e identidade editorial. |
| [Landbook, fotografia](https://land-book.com/design/website/photography) e [Cosmos, tipografia](https://www.cosmos.so/explore/typography) | Referências de composição e hierarquia para as áreas editoriais. |
| [Dribbble, Conceptzilla](https://dribbble.com/shots/20928161-Barber-Booking-Mobile-App) e [Behance, Sof Supply](https://www.behance.net/gallery/195713861/BarberShop-App) | Separação entre escolha do profissional, da data e do horário. |
| [21st, Scheduler](https://21st.dev/%40ruixen.ui/components/scheduler) | Leitura das disponibilidades e distinção entre seleção, foco e estado inativo. |
| [React Bits](https://www.reactbits.dev/get-started/introduction), [Magic UI, Number Ticker](https://v3.magicui.design/docs/components/number-ticker) e [Motion, acessibilidade](https://motion.dev/docs/react-accessibility) | Retorno visual contido e respeito à preferência de movimento. Totais financeiros são exibidos diretamente. |
| Referência mobile enviada pelo usuário | Reserva em carvão com ação amarela, calendário compacto e uma decisão principal por etapa. |

### Painel e Insights

O menu usa carvão nos dois temas. O amarelo identifica a seção aberta, a ação principal e os pontos de destaque nos gráficos. No resumo, o próximo horário e os atalhos para agendar aparecem antes das métricas.

Em Insights, mantenha os filtros acima dos gráficos. Coloque o total perto da série correspondente e reserve os valores pontuais para toque, mouse, teclado e tabela. O faturamento diário vem da soma dos serviços concluídos no dia. O acumulado soma esses valores em centavos. A média do período em curso considera os dias ou meses transcorridos, inclusive os sem movimento.

O profissional consulta a própria comissão. A gestão vê o ticket médio e a participação de cada profissional no faturamento filtrado. O histórico de fidelidade da barbearia abrange todos os períodos e recebe um rótulo próprio.

### Consulta do caixa por dia

O campo nativo “Dia do recebimento” e as ações Hoje/Atualizar ficam agrupados no cabeçalho, com quebra de linha no celular. A seleção filtra os pagamentos pela data de recebimento no fuso do aplicativo; pendências atuais continuam separadas e explicitamente identificadas. Durante a consulta, o resultado anterior fica oculto para não atribuir valores à data errada.

### Agenda e Financeiro

A Agenda abre no dia selecionado. Os sete botões indicam a quantidade de atendimentos de cada dia e permitem trocar de data sem consultar a semana novamente. A busca por cliente ou serviço e o filtro de situação abrangem a semana. O menu de cada atendimento mantém a ação principal visível e separa as ações de edição e cancelamento. Lançar corte abre o registro de serviço realizado, sem consultar horários livres.

No Financeiro, o gráfico alterna entre faturamento e despesas cadastradas. Serviços e produtos compõem a receita. Comissões, custos de produtos e despesas compõem as saídas. Mostre separadamente os pagamentos por método, as pendências e os valores sem método registrado. Use o Caixa para consultar recebimentos pela data em que foram pagos.

No celular, deslizar horizontalmente na agenda troca o dia, inclusive ao cruzar o limite da semana. Em telas a partir de 1024 px, a opção Colunas mantém os sete dias alinhados e permite abrir um dia pelo cabeçalho. O destaque Próximo considera o horário da barbearia e o profissional selecionado. Só entram agendamentos e confirmações do dia, incluindo horários simultâneos. O atalho leva ao atendimento sem alterar seu estado.
