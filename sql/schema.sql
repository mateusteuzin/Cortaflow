CREATE TABLE IF NOT EXISTS usuarios (
 id SERIAL PRIMARY KEY, email VARCHAR(160) UNIQUE NOT NULL, senha_hash TEXT NOT NULL,
 nome VARCHAR(120) NOT NULL, telefone VARCHAR(30), email_verificado BOOLEAN NOT NULL DEFAULT FALSE,
 email_verification_token_hash VARCHAR(64), email_verification_expires_at TIMESTAMPTZ,
 password_reset_token_hash VARCHAR(64), password_reset_expires_at TIMESTAMPTZ,
 auth_version INTEGER NOT NULL DEFAULT 1, google_subject VARCHAR(255),
 criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS barbearias (
 id SERIAL PRIMARY KEY, usuario_id INTEGER UNIQUE NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
 nome VARCHAR(160) NOT NULL, slug VARCHAR(160) UNIQUE NOT NULL, telefone VARCHAR(30), endereco TEXT, cnpj VARCHAR(24), logo_url TEXT,
 email_notificacoes VARCHAR(254), notificar_novos_agendamentos BOOLEAN NOT NULL DEFAULT TRUE,
 public_booking_enabled BOOLEAN NOT NULL DEFAULT TRUE,
 booking_theme text NOT NULL DEFAULT 'fluxo'
    CHECK (booking_theme IN ('fluxo','jade','noite','ambar','iris','rosa','terra','lima')
           OR booking_theme ~ '^#[0-9A-Fa-f]{6}$'),
  booking_mode text NOT NULL DEFAULT 'light'
    CHECK (booking_mode IN ('light','dark','auto')),
 plano_ativo BOOLEAN DEFAULT TRUE, data_assinatura DATE DEFAULT CURRENT_DATE,
 subscription_plan VARCHAR(24), subscription_status VARCHAR(24) NOT NULL DEFAULT 'active',
 stripe_customer_id VARCHAR(120), stripe_subscription_id VARCHAR(120),
 subscription_current_period_end TIMESTAMPTZ,
 subscription_cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
 criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS cadastros_pendentes (
 id SERIAL PRIMARY KEY, email VARCHAR(160) UNIQUE NOT NULL, senha_hash TEXT NOT NULL,
 nome VARCHAR(120) NOT NULL, telefone VARCHAR(30), barbearia_nome VARCHAR(160) NOT NULL,
 plano VARCHAR(24) NOT NULL, email_verificado BOOLEAN NOT NULL DEFAULT FALSE,
 email_verification_token_hash VARCHAR(64), email_verification_expires_at TIMESTAMPTZ,
 checkout_token_hash VARCHAR(64), checkout_token_expires_at TIMESTAMPTZ,
 stripe_checkout_session_id VARCHAR(160), usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
 status VARCHAR(32) NOT NULL DEFAULT 'pending_email', checkout_idempotency_key VARCHAR(64),
 google_subject VARCHAR(255), checkout_login_consumed_at TIMESTAMPTZ,
 concluido_em TIMESTAMPTZ, criado_em TIMESTAMPTZ DEFAULT NOW(), atualizado_em TIMESTAMPTZ DEFAULT NOW());
CREATE UNIQUE INDEX IF NOT EXISTS idx_usuarios_google_subject ON usuarios(google_subject) WHERE google_subject IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_cadastros_pendentes_google_subject ON cadastros_pendentes(google_subject) WHERE google_subject IS NOT NULL AND usuario_id IS NULL;
CREATE TABLE IF NOT EXISTS stripe_webhook_events (
 event_id VARCHAR(255) PRIMARY KEY, event_type VARCHAR(120) NOT NULL,
 status VARCHAR(20) NOT NULL DEFAULT 'processing', attempts INTEGER NOT NULL DEFAULT 1,
 last_error TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 processed_at TIMESTAMPTZ, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
CREATE TABLE IF NOT EXISTS barbeiros (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL, nome VARCHAR(120) NOT NULL,
 cargo VARCHAR(80) NOT NULL DEFAULT 'Barbeiro', notification_email VARCHAR(254),
 telefone VARCHAR(30), whatsapp VARCHAR(30) NOT NULL DEFAULT '',
 comissao_percentual NUMERIC(5,2) DEFAULT 40,
 pausas_almoco JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(pausas_almoco) = 'object'),
 foto_url TEXT, ativo BOOLEAN DEFAULT TRUE, criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS horarios_funcionamento (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 dia_semana SMALLINT NOT NULL CHECK (dia_semana BETWEEN 0 AND 6), hora_inicio TIME NOT NULL, hora_fim TIME NOT NULL,
 UNIQUE(barbearia_id, dia_semana));
CREATE TABLE IF NOT EXISTS agendamentos (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 barbeiro_id INTEGER NOT NULL REFERENCES barbeiros(id), servico_id INTEGER, cliente_nome VARCHAR(120) NOT NULL,
 cliente_telefone VARCHAR(30), cliente_email VARCHAR(254), data_hora TIMESTAMP NOT NULL, duracao_minutos INTEGER DEFAULT 30,
 servico VARCHAR(100) DEFAULT 'Corte', preco NUMERIC(10,2) NOT NULL DEFAULT 45,
 status VARCHAR(20) DEFAULT 'agendado' CHECK(status IN ('agendado','confirmado','em_andamento','concluido','realizado','cancelado','nao_compareceu')),
 observacoes VARCHAR(500) NOT NULL DEFAULT '',
 pago_em TIMESTAMPTZ, criado_em TIMESTAMPTZ DEFAULT NOW(), atualizado_em TIMESTAMPTZ DEFAULT NOW(), concluido_em TIMESTAMPTZ,
 forma_pagamento TEXT CHECK (forma_pagamento IN ('pix', 'dinheiro', 'cartao')),
 whatsapp_autorizado BOOLEAN NOT NULL DEFAULT FALSE,
 whatsapp_enviado BOOLEAN NOT NULL DEFAULT FALSE,
 whatsapp_enviado_em TIMESTAMPTZ, whatsapp_message_id TEXT,
 whatsapp_status VARCHAR(20) NOT NULL DEFAULT 'PENDENTE', whatsapp_erro TEXT,
 whatsapp_tentativas INTEGER NOT NULL DEFAULT 0,
 whatsapp_proxima_tentativa TIMESTAMPTZ DEFAULT NOW(), whatsapp_telefone VARCHAR(20),
 email_enviado BOOLEAN NOT NULL DEFAULT FALSE, email_enviado_em TIMESTAMPTZ,
 email_message_id TEXT, email_erro TEXT, email_dono_enviado BOOLEAN NOT NULL DEFAULT FALSE,
 email_dono_message_id TEXT, email_dono_erro TEXT);
CREATE TABLE IF NOT EXISTS notificacoes_email (
 id BIGSERIAL PRIMARY KEY, agendamento_id INTEGER NOT NULL REFERENCES agendamentos(id) ON DELETE CASCADE,
 barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 barbeiro_id INTEGER REFERENCES barbeiros(id) ON DELETE SET NULL,
 evento VARCHAR(24) NOT NULL CHECK(evento IN ('novo','reagendado','cancelado')),
 event_key VARCHAR(80) NOT NULL, destinatario VARCHAR(254) NOT NULL,
 origem_destinatario VARCHAR(20) NOT NULL CHECK(origem_destinatario IN ('barbeiro','administrativo')),
 status VARCHAR(20) NOT NULL DEFAULT 'processando' CHECK(status IN ('processando','enviado','erro')),
 resend_message_id TEXT, erro VARCHAR(500), criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 enviado_em TIMESTAMPTZ, atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(agendamento_id,evento,event_key,destinatario));
CREATE UNIQUE INDEX IF NOT EXISTS agenda_slot_ativo ON agendamentos(barbeiro_id, data_hora) WHERE status <> 'cancelado';
CREATE INDEX IF NOT EXISTS idx_agenda_whatsapp_fila ON agendamentos(whatsapp_status,whatsapp_proxima_tentativa) WHERE whatsapp_autorizado AND NOT whatsapp_enviado;
CREATE TABLE IF NOT EXISTS clientes (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 nome VARCHAR(120) NOT NULL, telefone VARCHAR(30) NOT NULL, email VARCHAR(254),
 total_visitas INTEGER NOT NULL DEFAULT 0, total_gasto NUMERIC(12,2) NOT NULL DEFAULT 0,
 ultima_visita TIMESTAMPTZ, ultimo_servico VARCHAR(120), faltas INTEGER NOT NULL DEFAULT 0,
 cancelamentos INTEGER NOT NULL DEFAULT 0, whatsapp_autorizado BOOLEAN NOT NULL DEFAULT FALSE,
 criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(), atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(barbearia_id, telefone));
CREATE TABLE IF NOT EXISTS produtos (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 nome VARCHAR(120) NOT NULL, preco NUMERIC(10,2) NOT NULL, custo_unitario NUMERIC(10,2) NOT NULL DEFAULT 0,
 quantidade_estoque INTEGER DEFAULT 0, criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS servicos (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 nome VARCHAR(120) NOT NULL, descricao VARCHAR(240), duracao_minutos INTEGER NOT NULL DEFAULT 30 CHECK(duracao_minutos BETWEEN 10 AND 480),
 preco NUMERIC(10,2) NOT NULL CHECK(preco >= 0), imagem_url TEXT,
 ativo BOOLEAN DEFAULT TRUE, criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS vendas_produto (
 id SERIAL PRIMARY KEY, agendamento_id INTEGER NOT NULL REFERENCES agendamentos(id), produto_id INTEGER NOT NULL REFERENCES produtos(id),
 quantidade INTEGER NOT NULL CHECK(quantidade > 0), preco_unitario NUMERIC(10,2) NOT NULL,
 custo_unitario NUMERIC(10,2) NOT NULL DEFAULT 0, criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS despesas (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 descricao VARCHAR(160) NOT NULL, categoria VARCHAR(30) NOT NULL, valor NUMERIC(12,2) NOT NULL CHECK(valor > 0),
 data DATE NOT NULL, recorrente BOOLEAN NOT NULL DEFAULT FALSE, observacao VARCHAR(500) NOT NULL DEFAULT '',
 criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(), atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW());
CREATE TABLE IF NOT EXISTS fidelidade_cliente (
 id SERIAL PRIMARY KEY, barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 cliente_telefone VARCHAR(30), cliente_nome VARCHAR(120), total_cortes INTEGER DEFAULT 0, criado_em TIMESTAMPTZ DEFAULT NOW(),
 UNIQUE(barbearia_id, cliente_telefone));
CREATE TABLE IF NOT EXISTS pagamentos (
 id SERIAL PRIMARY KEY, agendamento_id INTEGER NOT NULL REFERENCES agendamentos(id), valor NUMERIC(10,2) NOT NULL,
 status VARCHAR(20) DEFAULT 'pendente', chave_pix VARCHAR(160), referencia VARCHAR(80) UNIQUE NOT NULL, criado_em TIMESTAMPTZ DEFAULT NOW());
CREATE INDEX IF NOT EXISTS idx_agenda_data ON agendamentos(barbearia_id, data_hora);
CREATE INDEX IF NOT EXISTS idx_agenda_barbearia_barbeiro_data_ativa ON agendamentos(barbearia_id, barbeiro_id, data_hora) WHERE status <> 'cancelado';
CREATE INDEX IF NOT EXISTS idx_agenda_barbearia_status_data ON agendamentos(barbearia_id, status, data_hora);

CREATE TABLE IF NOT EXISTS push_subscriptions (
 id BIGSERIAL PRIMARY KEY,
 barbearia_id INTEGER NOT NULL REFERENCES barbearias(id) ON DELETE CASCADE,
 usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
 barbeiro_id INTEGER REFERENCES barbeiros(id) ON DELETE CASCADE,
 endpoint TEXT UNIQUE NOT NULL,
 p256dh VARCHAR(512) NOT NULL,
 auth VARCHAR(256) NOT NULL,
 ativo BOOLEAN NOT NULL DEFAULT TRUE,
 criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 ultimo_envio_em TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_push_subscriptions_destino
 ON push_subscriptions(barbearia_id,barbeiro_id) WHERE ativo;
CREATE INDEX IF NOT EXISTS idx_clientes_barbearia_atualizado ON clientes(barbearia_id, atualizado_em DESC);
CREATE INDEX IF NOT EXISTS idx_barbeiros_barbearia_ativos ON barbeiros(barbearia_id, nome) WHERE ativo;
CREATE UNIQUE INDEX IF NOT EXISTS idx_barbeiros_usuario ON barbeiros(usuario_id) WHERE usuario_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_notificacoes_email_agendamento ON notificacoes_email(agendamento_id, criado_em DESC);
CREATE INDEX IF NOT EXISTS idx_servicos_barbearia_ativos ON servicos(barbearia_id, nome) WHERE ativo;
CREATE INDEX IF NOT EXISTS idx_vendas_produto_agendamento ON vendas_produto(agendamento_id);
CREATE INDEX IF NOT EXISTS idx_despesas_barbearia_data ON despesas(barbearia_id, data DESC);
CREATE INDEX IF NOT EXISTS idx_pagamentos_agendamento ON pagamentos(agendamento_id);
CREATE INDEX IF NOT EXISTS idx_agenda_relatorios_finalizados ON agendamentos(barbearia_id, data_hora) INCLUDE (barbeiro_id, preco) WHERE status IN ('concluido', 'realizado');
CREATE INDEX IF NOT EXISTS idx_agenda_cliente_proximo ON agendamentos(barbearia_id, cliente_telefone, data_hora) INCLUDE (barbeiro_id, servico, whatsapp_status) WHERE status IN ('agendado', 'confirmado', 'em_andamento');
CREATE INDEX IF NOT EXISTS idx_produtos_barbearia_nome ON produtos(barbearia_id, nome);
CREATE INDEX IF NOT EXISTS idx_fidelidade_barbearia_total ON fidelidade_cliente(barbearia_id, total_cortes DESC);
CREATE INDEX IF NOT EXISTS idx_push_subscriptions_usuario_ativo ON push_subscriptions(usuario_id, barbearia_id) WHERE ativo;

-- No browser database policies: all access goes through authenticated FastAPI.
-- The backend connection must use a table-owner or BYPASSRLS role.
ALTER TABLE usuarios ENABLE ROW LEVEL SECURITY;
ALTER TABLE barbearias ENABLE ROW LEVEL SECURITY;
ALTER TABLE cadastros_pendentes ENABLE ROW LEVEL SECURITY;
ALTER TABLE stripe_webhook_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE barbeiros ENABLE ROW LEVEL SECURITY;
ALTER TABLE horarios_funcionamento ENABLE ROW LEVEL SECURITY;
ALTER TABLE agendamentos ENABLE ROW LEVEL SECURITY;
ALTER TABLE notificacoes_email ENABLE ROW LEVEL SECURITY;
ALTER TABLE clientes ENABLE ROW LEVEL SECURITY;
ALTER TABLE produtos ENABLE ROW LEVEL SECURITY;
ALTER TABLE servicos ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendas_produto ENABLE ROW LEVEL SECURITY;
ALTER TABLE despesas ENABLE ROW LEVEL SECURITY;
ALTER TABLE fidelidade_cliente ENABLE ROW LEVEL SECURITY;
ALTER TABLE pagamentos ENABLE ROW LEVEL SECURITY;
ALTER TABLE push_subscriptions ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.agendamentos
  ADD COLUMN IF NOT EXISTS preco_original NUMERIC(10,2) CHECK (preco_original >= 0),
  ADD COLUMN IF NOT EXISTS pago_em TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS valor_recebido NUMERIC(10,2),
  ADD COLUMN IF NOT EXISTS pagamento_pendente BOOLEAN NOT NULL DEFAULT FALSE
    CHECK (NOT pagamento_pendente OR forma_pagamento IS NULL);

CREATE TABLE IF NOT EXISTS public.agendamento_pagamento_historico (
  id BIGSERIAL PRIMARY KEY,
  -- Preserve the ledger if the appointment is removed from the agenda.
  agendamento_id INTEGER NOT NULL,
  barbearia_id INTEGER NOT NULL REFERENCES public.barbearias(id) ON DELETE CASCADE,
  acao VARCHAR(12) NOT NULL CHECK (acao IN ('pendente', 'registrado', 'corrigido')),
  forma_anterior TEXT CHECK (forma_anterior IN ('pix', 'dinheiro', 'cartao')),
  forma_nova TEXT CHECK (forma_nova IN ('pix', 'dinheiro', 'cartao')),
  usuario_id INTEGER REFERENCES public.usuarios(id) ON DELETE SET NULL,
  usuario_nome VARCHAR(120) NOT NULL,
  motivo VARCHAR(240),
  valor_anterior NUMERIC(10,2) CHECK (valor_anterior >= 0),
  valor_novo NUMERIC(10,2) CHECK (valor_novo >= 0),
  cliente_id INTEGER REFERENCES public.clientes(id) ON DELETE SET NULL,
  criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CONSTRAINT historico_pagamento_alteracao_check CHECK (
    (acao = 'pendente' AND forma_anterior IS NULL AND forma_nova IS NULL) OR
    (acao = 'registrado' AND forma_anterior IS NULL AND forma_nova IS NOT NULL) OR
    (acao = 'corrigido' AND forma_anterior IS NOT NULL AND forma_nova IS NOT NULL
      AND (forma_anterior <> forma_nova OR
           (valor_anterior IS NOT NULL AND valor_novo IS NOT NULL AND valor_anterior <> valor_novo))
      AND length(btrim(coalesce(motivo, ''))) > 0)
  )
);

CREATE INDEX IF NOT EXISTS idx_agendamento_pagamento_historico
  ON public.agendamento_pagamento_historico (barbearia_id, agendamento_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_agendamentos_caixa_pago
  ON public.agendamentos (barbearia_id, (COALESCE(pago_em, concluido_em)))
  WHERE status IN ('concluido', 'realizado') AND forma_pagamento IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agendamentos_caixa_pendente
  ON public.agendamentos (barbearia_id, data_hora DESC)
  WHERE status IN ('concluido', 'realizado') AND pagamento_pendente;

ALTER TABLE public.agendamento_pagamento_historico ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.agendamento_pagamento_historico FROM PUBLIC;
REVOKE ALL ON SEQUENCE public.agendamento_pagamento_historico_id_seq FROM PUBLIC;
DO $$
DECLARE browser_role text;
BEGIN
  FOREACH browser_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = browser_role) THEN
      EXECUTE format('REVOKE ALL ON TABLE public.agendamento_pagamento_historico FROM %I', browser_role);
      EXECUTE format('REVOKE ALL ON SEQUENCE public.agendamento_pagamento_historico_id_seq FROM %I', browser_role);
    END IF;
  END LOOP;
END $$;
