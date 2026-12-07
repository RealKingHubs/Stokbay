-- Keep a per-item cost even when the on-hand stock reaches zero.
ALTER TABLE public.products
    ADD COLUMN IF NOT EXISTS cost_price_cents bigint
    CHECK (cost_price_cents IS NULL OR cost_price_cents >= 0);

-- Preserve the most recent cost estimate we can recover from existing stock
-- valuation and confirmed sale-cost snapshots.
UPDATE public.products p
SET cost_price_cents = round(c.stock_value_cents::numeric / p.quantity)::bigint
FROM public.product_costs c
WHERE p.company_id = c.company_id AND p.id = c.product_id
  AND p.cost_price_cents IS NULL AND p.quantity > 0
  AND c.stock_value_cents IS NOT NULL;

UPDATE public.products p
SET cost_price_cents = (
    SELECT round(c.cost_total_cents::numeric / si.quantity)::bigint
    FROM public.sale_items si
    JOIN public.sale_item_costs c
      ON c.company_id = si.company_id AND c.sale_item_id = si.id
    WHERE si.company_id = p.company_id AND si.product_id = p.id
      AND c.cost_total_cents IS NOT NULL
    ORDER BY si.id DESC LIMIT 1
)
WHERE p.cost_price_cents IS NULL AND p.quantity = 0
  AND EXISTS (
    SELECT 1 FROM public.sale_items si
    JOIN public.sale_item_costs c
      ON c.company_id = si.company_id AND c.sale_item_id = si.id
    WHERE si.company_id = p.company_id AND si.product_id = p.id
      AND c.cost_total_cents IS NOT NULL
  );
