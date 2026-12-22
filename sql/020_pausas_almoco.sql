-- Pausas semanais por profissional. Segunda = "0", domingo = "6".
-- Exemplo de valor para uma segunda: {"0":{"inicio":"12:00","fim":"12:40"}}
ALTER TABLE barbeiros ADD COLUMN IF NOT EXISTS pausas_almoco JSONB
    NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(pausas_almoco) = 'object');
