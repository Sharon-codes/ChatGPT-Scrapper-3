-- Create internal schema for production
CREATE SCHEMA IF NOT EXISTS internal;

-- =========================
-- NEW TABLES (TWO-TABLE MODEL)
-- =========================

-- Raw ChatGPT conversation captures + visible carousel items (development)
CREATE TABLE IF NOT EXISTS public.chatgpt_raw (
  id BIGSERIAL PRIMARY KEY,
  captured_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
  source VARCHAR(50) NOT NULL,
  conversation_id TEXT,
  title TEXT,
  raw_chatgpt_text TEXT NOT NULL,
  carousel_items JSONB
);

-- Clicked products captured from carousel clicks / product entities (development)
CREATE TABLE IF NOT EXISTS public.chatgpt_clicked_products (
  id BIGSERIAL PRIMARY KEY,
  captured_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
  source VARCHAR(50) NOT NULL,
  conversation_id TEXT,
  product_id TEXT,
  title TEXT,
  product_object JSONB NOT NULL
);

-- Raw table (production)
CREATE TABLE IF NOT EXISTS internal.raw (
  id BIGSERIAL PRIMARY KEY,
  captured_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
  source VARCHAR(50) NOT NULL,
  conversation_id TEXT,
  title TEXT,
  raw_chatgpt_text TEXT NOT NULL,
  carousel_items JSONB
);

-- Clicked products table (production)
CREATE TABLE IF NOT EXISTS internal.clicked_products (
  id BIGSERIAL PRIMARY KEY,
  captured_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
  source VARCHAR(50) NOT NULL,
  conversation_id TEXT,
  product_id TEXT,
  title TEXT,
  product_object JSONB NOT NULL
);

-- Indexes (development)
CREATE INDEX IF NOT EXISTS idx_chatgpt_raw_conv ON public.chatgpt_raw(conversation_id);
CREATE INDEX IF NOT EXISTS idx_chatgpt_raw_captured ON public.chatgpt_raw(captured_at);
CREATE INDEX IF NOT EXISTS idx_clicked_conv ON public.chatgpt_clicked_products(conversation_id);
CREATE INDEX IF NOT EXISTS idx_clicked_product_id ON public.chatgpt_clicked_products(product_id);
CREATE INDEX IF NOT EXISTS idx_clicked_captured ON public.chatgpt_clicked_products(captured_at);

-- New columns for prompt capture and idempotency (development)
ALTER TABLE public.chatgpt_raw
  ADD COLUMN IF NOT EXISTS user_prompt_text TEXT,
  ADD COLUMN IF NOT EXISTS content_hash TEXT;
ALTER TABLE public.chatgpt_clicked_products
  ADD COLUMN IF NOT EXISTS content_hash TEXT;

-- Unique indexes for idempotency (development)
CREATE UNIQUE INDEX IF NOT EXISTS ux_chatgpt_raw_content_hash ON public.chatgpt_raw(content_hash);
CREATE UNIQUE INDEX IF NOT EXISTS ux_chatgpt_clicked_content_hash ON public.chatgpt_clicked_products(content_hash);

-- Indexes (production)
CREATE INDEX IF NOT EXISTS idx_internal_raw_conv ON internal.raw(conversation_id);
CREATE INDEX IF NOT EXISTS idx_internal_raw_captured ON internal.raw(captured_at);
CREATE INDEX IF NOT EXISTS idx_internal_clicked_conv ON internal.clicked_products(conversation_id);
CREATE INDEX IF NOT EXISTS idx_internal_clicked_pid ON internal.clicked_products(product_id);
CREATE INDEX IF NOT EXISTS idx_internal_clicked_captured ON internal.clicked_products(captured_at);

-- New columns for prompt capture and idempotency (production)
ALTER TABLE internal.raw
  ADD COLUMN IF NOT EXISTS user_prompt_text TEXT,
  ADD COLUMN IF NOT EXISTS content_hash TEXT;
ALTER TABLE internal.clicked_products
  ADD COLUMN IF NOT EXISTS content_hash TEXT;

-- Unique indexes for idempotency (production)
CREATE UNIQUE INDEX IF NOT EXISTS ux_internal_raw_content_hash ON internal.raw(content_hash);
CREATE UNIQUE INDEX IF NOT EXISTS ux_internal_clicked_content_hash ON internal.clicked_products(content_hash);

-- =========================
-- CLEANUP: DROP UNWANTED COLUMNS FROM OLD TABLES (if they exist)
-- =========================

-- Development old table cleanup
DO $$ BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.tables 
    WHERE table_schema = 'public' AND table_name = 'chatgpt_products'
  ) THEN
    -- Drop unwanted columns
    ALTER TABLE public.chatgpt_products 
      DROP COLUMN IF EXISTS merchant_default,
      DROP COLUMN IF EXISTS price_text,
      DROP COLUMN IF EXISTS price_numeric,
      DROP COLUMN IF EXISTS currency,
      DROP COLUMN IF EXISTS delivery_by,
      DROP COLUMN IF EXISTS free_delivery,
      DROP COLUMN IF EXISTS min_spend_for_free_delivery,
      DROP COLUMN IF EXISTS avg_rating,
      DROP COLUMN IF EXISTS num_ratings,
      DROP COLUMN IF EXISTS geotags,
      DROP COLUMN IF EXISTS extras;
    -- Drop related indexes if present
    DROP INDEX IF EXISTS idx_chatgpt_products_product_id;
    DROP INDEX IF EXISTS idx_chatgpt_products_captured_at;
    DROP INDEX IF EXISTS ux_chatgpt_products_conv_hash;
  END IF;
END $$;

-- Production old table cleanup
DO $$ BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.tables 
    WHERE table_schema = 'internal' AND table_name = 'products'
  ) THEN
    ALTER TABLE internal.products 
      DROP COLUMN IF EXISTS merchant_default,
      DROP COLUMN IF EXISTS price_text,
      DROP COLUMN IF EXISTS price_numeric,
      DROP COLUMN IF EXISTS currency,
      DROP COLUMN IF EXISTS delivery_by,
      DROP COLUMN IF EXISTS free_delivery,
      DROP COLUMN IF EXISTS min_spend_for_free_delivery,
      DROP COLUMN IF EXISTS avg_rating,
      DROP COLUMN IF EXISTS num_ratings,
      DROP COLUMN IF EXISTS geotags,
      DROP COLUMN IF EXISTS extras;
    DROP INDEX IF EXISTS idx_internal_products_product_id;
    DROP INDEX IF EXISTS idx_internal_products_captured_at;
    DROP INDEX IF EXISTS idx_internal_products_source;
    DROP INDEX IF EXISTS idx_internal_products_conversation_id;
    DROP INDEX IF EXISTS ux_internal_products_conv_hash;
  END IF;
END $$;

