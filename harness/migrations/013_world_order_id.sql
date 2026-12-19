-- Sim Hours reuses order ids across runs (every Halden Trail run sends
-- halden-order-1). orders.order_id is the harness's own key; world_order_id
-- is the id the world sent, unique together with run_id.
ALTER TABLE orders ADD COLUMN world_order_id TEXT;
CREATE INDEX orders_world_order ON orders (world_order_id, run_id);
