-- Keep products with confirmed sales out of the active catalog without
-- destroying the sales and movement records that reference them.
ALTER TABLE public.products
    ADD COLUMN IF NOT EXISTS archived integer NOT NULL DEFAULT 0
    CHECK (archived IN (0, 1));
