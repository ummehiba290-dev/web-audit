-- Orders & Autonomous Fulfillment Table
CREATE TABLE IF NOT EXISTS client_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id TEXT UNIQUE NOT NULL,
    client_email TEXT NOT NULL,
    target_url TEXT NOT NULL,
    package_type TEXT NOT NULL, -- 'core_fix_199' ya 'growth_suite_499'
    amount_usd NUMERIC NOT NULL,
    pay_currency TEXT DEFAULT 'usdtbsc',
    payment_status TEXT DEFAULT 'PENDING', -- 'PENDING', 'PAID', 'FAILED'
    txid TEXT,
    payment_verified_at TIMESTAMPTZ,
    delivery_status TEXT DEFAULT 'QUEUED', -- 'QUEUED', 'PROCESSING', 'DELIVERED', 'FAILED'
    delivery_url TEXT,
    delivery_sent_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Index for fast queue polling
CREATE INDEX IF NOT EXISTS idx_orders_delivery ON client_orders(payment_status, delivery_status); 
