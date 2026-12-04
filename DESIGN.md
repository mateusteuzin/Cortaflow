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
